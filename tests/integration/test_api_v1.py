"""T-015.1 a T-015.8 — a API local em `/api/v1`.

Sem banco: as portas sao dublês injetados por `dependency_overrides`, como nos
testes das rotas HTML. O que se verifica e a borda — status, corpo JSON,
cabecalhos e o formato unico de erro da CA-015.7.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from geo_analyzer.domain.criteria.score import PROXY_LABEL
from geo_analyzer.domain.entities.activity import ActivityAction
from geo_analyzer.domain.entities.criterion import CriterionName, CriterionResult
from geo_analyzer.domain.entities.job import Job, JobStatus
from geo_analyzer.domain.entities.page import Badge, Page
from geo_analyzer.interface.api.errors import API_VERSION, API_VERSION_HEADER
from geo_analyzer.interface.api.security import API_KEY_HEADER
from geo_analyzer.interface.api.v1 import (
    IDEMPOTENCY_HEADER,
    IDEMPOTENCY_KEY_MAX_CHARS,
    IDEMPOTENCY_REPLAYED_HEADER,
)
from geo_analyzer.interface.deps import (
    get_activity_log,
    get_host_resolver,
    get_idempotency_keys,
    get_job_repository,
    get_page_repository,
    get_queue_notifier,
)
from geo_analyzer.main import create_app
from geo_analyzer.settings import Settings
from tests.doubles import (
    InMemoryActivityLog,
    InMemoryIdempotencyKeys,
    InMemoryJobRepository,
    InMemoryPageRepository,
    StubResolver,
)

SITE = "https://exemplo.com/"


class SpyQueue:
    def __init__(self) -> None:
        self.notified = 0

    def notify(self) -> None:
        self.notified += 1


def _settings(**overrides: object) -> Settings:
    base: dict[str, object] = {
        "DATABASE_URL": "postgresql+asyncpg://geo:geo@127.0.0.1:5433/geo_test",
        "_env_file": None,
    }
    base.update(overrides)
    return Settings(**base)  # type: ignore[arg-type]


@pytest.fixture
def jobs() -> InMemoryJobRepository:
    return InMemoryJobRepository()


@pytest.fixture
def pages() -> InMemoryPageRepository:
    return InMemoryPageRepository()


@pytest.fixture
def activity() -> InMemoryActivityLog:
    return InMemoryActivityLog()


@pytest.fixture
def idempotency() -> InMemoryIdempotencyKeys:
    return InMemoryIdempotencyKeys()


@pytest.fixture
def queue() -> SpyQueue:
    return SpyQueue()


def _app(
    settings: Settings,
    jobs: InMemoryJobRepository,
    pages: InMemoryPageRepository,
    activity: InMemoryActivityLog,
    idempotency: InMemoryIdempotencyKeys,
    queue: SpyQueue,
) -> FastAPI:
    app = create_app(settings)
    app.dependency_overrides[get_job_repository] = lambda: jobs
    app.dependency_overrides[get_page_repository] = lambda: pages
    app.dependency_overrides[get_activity_log] = lambda: activity
    app.dependency_overrides[get_idempotency_keys] = lambda: idempotency
    app.dependency_overrides[get_queue_notifier] = lambda: queue
    app.dependency_overrides[get_host_resolver] = lambda: StubResolver()
    return app


@pytest.fixture
def api_app(
    jobs: InMemoryJobRepository,
    pages: InMemoryPageRepository,
    activity: InMemoryActivityLog,
    idempotency: InMemoryIdempotencyKeys,
    queue: SpyQueue,
) -> FastAPI:
    return _app(_settings(), jobs, pages, activity, idempotency, queue)


@pytest.fixture
async def api(api_app: FastAPI) -> AsyncIterator[AsyncClient]:
    transport = ASGITransport(app=api_app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        yield client


async def _client(app: FastAPI) -> AsyncClient:
    return AsyncClient(transport=ASGITransport(app=app), base_url="http://test")


async def _seed_completed(jobs: InMemoryJobRepository, pages: InMemoryPageRepository) -> Job:
    job = await jobs.add(
        Job(
            id="j1",
            url=SITE,
            status=JobStatus.COMPLETED,
            total_pages=2,
            processed_pages=2,
            created_at=datetime.now(UTC) - timedelta(minutes=5),
            finished_at=datetime.now(UTC),
            warning_message="1 URL(s) ignorada(s).",
        )
    )
    await pages.add(
        Page(
            id="p1",
            job_id="j1",
            url=f"{SITE}a",
            title="A",
            word_count=420,
            geo_score=76.5,
            badge=Badge.YELLOW,
            llm_summary="resumo da pagina",
        ),
        [
            CriterionResult(
                name=CriterionName.CITE_SOURCES,
                score=80.0,
                passed=True,
                details="3 fontes externas",
                evidence=("https://a.org",),
            )
        ],
    )
    await pages.add(Page(id="p2", job_id="j1", url=f"{SITE}b", fetch_error="HTTP 500"), [])
    return job


# ------------------------------------------------------------------ criar


async def test_cria_job_devolve_202_e_status_url(
    api: AsyncClient, jobs: InMemoryJobRepository, queue: SpyQueue
) -> None:
    """CA-015.2."""
    response = await api.post("/api/v1/jobs", json={"url": "exemplo.com", "auto_select": True})

    assert response.status_code == 202
    body = response.json()
    assert body["status"] == "pending"
    assert body["status_url"] == f"/api/v1/jobs/{body['job_id']}"
    assert jobs.jobs[body["job_id"]].url == SITE
    assert jobs.jobs[body["job_id"]].auto_select is True
    assert queue.notified == 1


async def test_auto_select_falso_deixa_o_job_para_a_selecao(
    api: AsyncClient, jobs: InMemoryJobRepository
) -> None:
    """CA-015.2: sem `auto_select` o job espera a escolha pela UI."""
    response = await api.post("/api/v1/jobs", json={"url": SITE, "auto_select": False})

    job = jobs.jobs[response.json()["job_id"]]
    assert job.auto_select is False
    assert job.status is JobStatus.PENDING


async def test_criacao_entra_no_log_de_atividades_com_origem_api(
    api: AsyncClient, activity: InMemoryActivityLog
) -> None:
    await api.post("/api/v1/jobs", json={"url": SITE})

    assert activity.actions() == [ActivityAction.JOB_CREATED]
    assert activity.entries[0].details["origin"] == "api"


async def test_url_bloqueada_pela_politica_da_400_no_formato_padrao(
    api_app: FastAPI, jobs: InMemoryJobRepository
) -> None:
    """CA-015.2 + CA-015.7: a mesma checagem de SSRF da tela."""
    api_app.dependency_overrides[get_host_resolver] = lambda: StubResolver(
        {"exemplo.com": ("127.0.0.1",)}
    )
    async with await _client(api_app) as client:
        response = await client.post("/api/v1/jobs", json={"url": SITE})

    assert response.status_code == 400
    assert response.json()["error"] == "invalid_request"
    assert "127.0.0.1" in response.json()["message"]
    assert jobs.jobs == {}


async def test_esquema_invalido_da_400(api: AsyncClient) -> None:
    response = await api.post("/api/v1/jobs", json={"url": "ftp://exemplo.com"})
    assert response.status_code == 400
    assert response.json()["error"] == "invalid_request"


async def test_corpo_sem_url_da_400_e_nao_422(api: AsyncClient) -> None:
    """CA-015.7: input invalido e `400`, o unico codigo que a CA lista."""
    response = await api.post("/api/v1/jobs", json={"auto_select": True})

    assert response.status_code == 400
    assert response.json()["error"] == "invalid_request"
    assert "url" in response.json()["message"]


async def test_campo_desconhecido_no_corpo_da_400(api: AsyncClient) -> None:
    response = await api.post("/api/v1/jobs", json={"url": SITE, "profundidade": 3})
    assert response.status_code == 400


# ------------------------------------------------------------------ idempotencia


async def test_mesma_idempotency_key_devolve_200_e_o_mesmo_job(
    api: AsyncClient, jobs: InMemoryJobRepository
) -> None:
    """CA-014.2 fechada: o par `202`/`200` que a rota de formulario nao tem."""
    headers = {IDEMPOTENCY_HEADER: "deploy-42"}
    primeira = await api.post("/api/v1/jobs", json={"url": SITE}, headers=headers)
    segunda = await api.post("/api/v1/jobs", json={"url": SITE}, headers=headers)

    assert primeira.status_code == 202
    assert IDEMPOTENCY_REPLAYED_HEADER not in primeira.headers
    assert segunda.status_code == 200
    assert segunda.headers[IDEMPOTENCY_REPLAYED_HEADER] == "true"
    assert segunda.json()["job_id"] == primeira.json()["job_id"]
    assert len(jobs.jobs) == 1


async def test_dez_envios_da_mesma_chave_criam_um_job_so(
    api: AsyncClient, jobs: InMemoryJobRepository
) -> None:
    headers = {IDEMPOTENCY_HEADER: "cron-noturno"}
    for _ in range(10):
        await api.post("/api/v1/jobs", json={"url": SITE}, headers=headers)
    assert len(jobs.jobs) == 1


async def test_chave_longa_demais_e_recusada(api: AsyncClient, jobs: InMemoryJobRepository) -> None:
    response = await api.post(
        "/api/v1/jobs",
        json={"url": SITE},
        headers={IDEMPOTENCY_HEADER: "k" * (IDEMPOTENCY_KEY_MAX_CHARS + 1)},
    )
    assert response.status_code == 400
    assert jobs.jobs == {}


async def test_chave_de_job_excluido_e_liberada(
    api: AsyncClient, jobs: InMemoryJobRepository, idempotency: InMemoryIdempotencyKeys
) -> None:
    headers = {IDEMPOTENCY_HEADER: "deploy-43"}
    primeira = await api.post("/api/v1/jobs", json={"url": SITE}, headers=headers)
    await jobs.delete(primeira.json()["job_id"])

    segunda = await api.post("/api/v1/jobs", json={"url": SITE}, headers=headers)

    assert segunda.status_code == 202
    assert segunda.json()["job_id"] != primeira.json()["job_id"]
    assert idempotency.keys[headers[IDEMPOTENCY_HEADER]][0] == segunda.json()["job_id"]


async def test_sem_chave_duas_chamadas_criam_dois_jobs(
    api: AsyncClient, jobs: InMemoryJobRepository
) -> None:
    """A deduplicacao de 5 min da CA-014.1 e do formulario, nao da API."""
    await api.post("/api/v1/jobs", json={"url": SITE})
    await api.post("/api/v1/jobs", json={"url": SITE})
    assert len(jobs.jobs) == 2


# ------------------------------------------------------------------ consultar


async def test_detalhe_do_job_tem_os_campos_da_ca(
    api: AsyncClient, jobs: InMemoryJobRepository, pages: InMemoryPageRepository
) -> None:
    """CA-015.3."""
    await _seed_completed(jobs, pages)

    body = (await api.get("/api/v1/jobs/j1")).json()

    assert set(body) == {
        "job_id",
        "url",
        "status",
        "total_pages",
        "processed_pages",
        "created_at",
        "finished_at",
        "warning_message",
        "error_message",
    }
    assert body["job_id"] == "j1"
    assert body["status"] == "completed"
    assert body["warning_message"] == "1 URL(s) ignorada(s)."


async def test_job_inexistente_da_404_no_formato_padrao(api: AsyncClient) -> None:
    response = await api.get("/api/v1/jobs/nao-existe")

    assert response.status_code == 404
    assert response.json() == {
        "error": "not_found",
        "message": "nenhum job com o id 'nao-existe'",
    }


async def test_listagem_filtra_por_site_e_status(
    api: AsyncClient, jobs: InMemoryJobRepository
) -> None:
    """CA-015.4."""
    agora = datetime.now(UTC)
    await jobs.add(
        Job(id="a", url=SITE, status=JobStatus.COMPLETED, created_at=agora - timedelta(minutes=3))
    )
    await jobs.add(
        Job(id="b", url=SITE, status=JobStatus.FAILED, created_at=agora - timedelta(minutes=2))
    )
    await jobs.add(
        Job(
            id="c",
            url="https://outro.com/",
            status=JobStatus.COMPLETED,
            created_at=agora - timedelta(minutes=1),
        )
    )

    body = (await api.get("/api/v1/jobs?site=exemplo.com&status=completed")).json()

    assert body["total"] == 1
    assert [item["job_id"] for item in body["items"]] == ["a"]


async def test_listagem_aceita_url_inteira_no_filtro_de_site(
    api: AsyncClient, jobs: InMemoryJobRepository
) -> None:
    await jobs.add(Job(id="a", url=SITE, created_at=datetime.now(UTC)))

    body = (await api.get("/api/v1/jobs?site=https://exemplo.com/qualquer")).json()

    assert body["total"] == 1


async def test_filtro_de_site_nao_casa_dominio_parecido(
    api: AsyncClient, jobs: InMemoryJobRepository
) -> None:
    """`exemplo.com.br` e outro site, e um `LIKE` de prefixo os confundiria."""
    await jobs.add(Job(id="a", url="https://exemplo.com.br/", created_at=datetime.now(UTC)))

    assert (await api.get("/api/v1/jobs?site=exemplo.com")).json()["total"] == 0


async def test_listagem_pagina_e_conta_o_filtro_inteiro(
    api: AsyncClient, jobs: InMemoryJobRepository
) -> None:
    agora = datetime.now(UTC)
    for n in range(5):
        await jobs.add(Job(id=f"j{n}", url=SITE, created_at=agora + timedelta(seconds=n)))

    body = (await api.get("/api/v1/jobs?limit=2&offset=1")).json()

    assert body["total"] == 5
    assert [item["job_id"] for item in body["items"]] == ["j3", "j2"]


async def test_limit_acima_de_cem_e_truncado(api: AsyncClient, jobs: InMemoryJobRepository) -> None:
    """CA-015.4: `limit=500` vira 100, em vez de erro."""
    agora = datetime.now(UTC)
    for n in range(101):
        await jobs.add(Job(id=f"j{n}", url=SITE, created_at=agora + timedelta(seconds=n)))

    body = (await api.get("/api/v1/jobs?limit=500")).json()

    assert body["total"] == 101
    assert len(body["items"]) == 100


async def test_limit_invalido_da_400(api: AsyncClient) -> None:
    assert (await api.get("/api/v1/jobs?limit=0")).status_code == 400
    assert (await api.get("/api/v1/jobs?status=inventado")).status_code == 400


# ------------------------------------------------------------------ resultados


async def test_resultados_trazem_paginas_e_criterios(
    api: AsyncClient, jobs: InMemoryJobRepository, pages: InMemoryPageRepository
) -> None:
    """CA-015.5."""
    await _seed_completed(jobs, pages)

    body = (await api.get("/api/v1/jobs/j1/results")).json()

    assert body["job"]["job_id"] == "j1"
    assert body["score_disclaimer"] == PROXY_LABEL
    primeira = body["pages"][0]
    assert primeira["url"] == f"{SITE}a"
    assert primeira["geo_score"] == 76.5
    assert primeira["word_count"] == 420
    assert primeira["llm_summary"] == "resumo da pagina"
    assert primeira["criteria"]["cite_sources"] == {
        "score": 80.0,
        "passed": True,
        "details": "3 fontes externas",
    }


async def test_pagina_com_erro_vem_sem_criterio(
    api: AsyncClient, jobs: InMemoryJobRepository, pages: InMemoryPageRepository
) -> None:
    await _seed_completed(jobs, pages)
    com_erro = (await api.get("/api/v1/jobs/j1/results")).json()["pages"][1]
    assert com_erro["geo_score"] is None
    assert com_erro["criteria"] == {}


async def test_resultados_de_job_em_andamento_da_409(
    api: AsyncClient, jobs: InMemoryJobRepository
) -> None:
    """CA-015.5: resultado parcial levaria o pipeline a decidir errado."""
    await jobs.add(Job(id="j9", url=SITE, status=JobStatus.ANALYZING))

    response = await api.get("/api/v1/jobs/j9/results")

    assert response.status_code == 409
    assert response.json()["error"] == "job_not_completed"
    assert "analyzing" in response.json()["message"]


async def test_resultados_de_job_cancelado_tambem_da_409(
    api: AsyncClient, jobs: InMemoryJobRepository
) -> None:
    await jobs.add(Job(id="j9", url=SITE, status=JobStatus.CANCELLED))
    assert (await api.get("/api/v1/jobs/j9/results")).status_code == 409


async def test_resultados_de_job_inexistente_da_404(api: AsyncClient) -> None:
    assert (await api.get("/api/v1/jobs/nada/results")).status_code == 404


# ------------------------------------------------------------------ cancelar


async def test_cancela_job_ativo(api: AsyncClient, jobs: InMemoryJobRepository) -> None:
    """CA-015.6."""
    await jobs.add(Job(id="j1", url=SITE, status=JobStatus.CRAWLING))

    response = await api.post("/api/v1/jobs/j1/cancel")

    assert response.status_code == 200
    assert response.json()["status"] == "cancelled"
    assert jobs.jobs["j1"].status is JobStatus.CANCELLED
    assert jobs.jobs["j1"].cancelled_at is not None


async def test_cancelar_job_terminado_da_400(api: AsyncClient, jobs: InMemoryJobRepository) -> None:
    await jobs.add(Job(id="j1", url=SITE, status=JobStatus.COMPLETED))

    response = await api.post("/api/v1/jobs/j1/cancel")

    assert response.status_code == 400
    assert response.json()["error"] == "job_already_finished"


async def test_cancelar_job_inexistente_da_404(api: AsyncClient) -> None:
    assert (await api.post("/api/v1/jobs/nada/cancel")).status_code == 404


# ------------------------------------------------------------------ chave de API


async def test_sem_api_key_configurada_a_api_responde_sem_autenticacao(
    api: AsyncClient,
) -> None:
    """CA-015.1: default vazio = uso em localhost."""
    assert (await api.get("/api/v1/jobs")).status_code == 200


async def test_com_api_key_a_chamada_sem_header_da_401(
    jobs: InMemoryJobRepository,
    pages: InMemoryPageRepository,
    activity: InMemoryActivityLog,
    idempotency: InMemoryIdempotencyKeys,
    queue: SpyQueue,
) -> None:
    app = _app(_settings(API_KEY="s3gr3do"), jobs, pages, activity, idempotency, queue)
    async with await _client(app) as client:
        response = await client.get("/api/v1/jobs")

    assert response.status_code == 401
    assert response.json()["error"] == "unauthorized"
    assert API_KEY_HEADER in response.json()["message"]


async def test_chave_errada_da_401_e_chave_certa_passa(
    jobs: InMemoryJobRepository,
    pages: InMemoryPageRepository,
    activity: InMemoryActivityLog,
    idempotency: InMemoryIdempotencyKeys,
    queue: SpyQueue,
) -> None:
    app = _app(_settings(API_KEY="s3gr3do"), jobs, pages, activity, idempotency, queue)
    async with await _client(app) as client:
        errada = await client.get("/api/v1/jobs", headers={API_KEY_HEADER: "outra"})
        certa = await client.get("/api/v1/jobs", headers={API_KEY_HEADER: "s3gr3do"})

    assert errada.status_code == 401
    assert certa.status_code == 200


async def test_a_chave_protege_tambem_a_criacao(
    jobs: InMemoryJobRepository,
    pages: InMemoryPageRepository,
    activity: InMemoryActivityLog,
    idempotency: InMemoryIdempotencyKeys,
    queue: SpyQueue,
) -> None:
    app = _app(_settings(API_KEY="s3gr3do"), jobs, pages, activity, idempotency, queue)
    async with await _client(app) as client:
        response = await client.post("/api/v1/jobs", json={"url": SITE})

    assert response.status_code == 401
    assert jobs.jobs == {}


async def test_a_chave_nao_protege_a_ui(
    jobs: InMemoryJobRepository,
    pages: InMemoryPageRepository,
    activity: InMemoryActivityLog,
    idempotency: InMemoryIdempotencyKeys,
    queue: SpyQueue,
) -> None:
    """A protecao e da API: a tela local continua aberta (premissa global 2)."""
    app = _app(_settings(API_KEY="s3gr3do"), jobs, pages, activity, idempotency, queue)
    async with await _client(app) as client:
        assert (await client.get("/")).status_code == 200


# ------------------------------------------------------------------ rate limit


async def test_requisicao_acima_do_limite_da_429_com_retry_after(
    jobs: InMemoryJobRepository,
    pages: InMemoryPageRepository,
    activity: InMemoryActivityLog,
    idempotency: InMemoryIdempotencyKeys,
    queue: SpyQueue,
) -> None:
    """CA-015.9."""
    app = _app(_settings(API_RATE_LIMIT=3), jobs, pages, activity, idempotency, queue)
    async with await _client(app) as client:
        for _ in range(3):
            assert (await client.get("/api/v1/jobs")).status_code == 200
        barrada = await client.get("/api/v1/jobs")

    assert barrada.status_code == 429
    assert barrada.json()["error"] == "rate_limited"
    assert int(barrada.headers["Retry-After"]) >= 1


async def test_rate_limit_nao_alcanca_a_ui(
    jobs: InMemoryJobRepository,
    pages: InMemoryPageRepository,
    activity: InMemoryActivityLog,
    idempotency: InMemoryIdempotencyKeys,
    queue: SpyQueue,
) -> None:
    app = _app(_settings(API_RATE_LIMIT=1), jobs, pages, activity, idempotency, queue)
    async with await _client(app) as client:
        await client.get("/api/v1/jobs")
        assert (await client.get("/api/v1/jobs")).status_code == 429
        assert (await client.get("/")).status_code == 200


# ------------------------------------------------------------------ versao e docs


async def test_toda_resposta_da_api_carimba_a_versao(
    api: AsyncClient, jobs: InMemoryJobRepository
) -> None:
    """CA-015.8."""
    ok = await api.get("/api/v1/jobs")
    erro = await api.get("/api/v1/jobs/nada")

    assert ok.headers[API_VERSION_HEADER] == API_VERSION == "1"
    assert erro.headers[API_VERSION_HEADER] == "1"


async def test_a_ui_nao_carimba_a_versao_da_api(api: AsyncClient) -> None:
    assert API_VERSION_HEADER not in (await api.get("/")).headers


async def test_openapi_descreve_todos_os_endpoints(api: AsyncClient) -> None:
    """CA-015.8: Swagger lista os endpoints com schema."""
    schema = (await api.get("/api/openapi.json")).json()

    assert set(schema["paths"]) == {
        "/api/v1/jobs",
        "/api/v1/jobs/{job_id}",
        "/api/v1/jobs/{job_id}/results",
        "/api/v1/jobs/{job_id}/cancel",
    }
    criar = schema["paths"]["/api/v1/jobs"]["post"]
    assert "202" in criar["responses"]
    assert (
        "CreateJobRequest" in criar["requestBody"]["content"]["application/json"]["schema"]["$ref"]
    )
    assert "ErrorResponse" in str(criar["responses"]["400"])


async def test_swagger_ui_responde(api: AsyncClient) -> None:
    response = await api.get("/api/docs")
    assert response.status_code == 200
    assert "swagger" in response.text.lower()


async def test_a_ui_nao_aparece_na_openapi(api: AsyncClient) -> None:
    """As rotas HTML sao `include_in_schema=False`: a doc e da API."""
    schema = (await api.get("/api/openapi.json")).json()
    assert all(path.startswith("/api/v1") for path in schema["paths"])


# ------------------------------------------------------------------ erro interno


class BrokenJobs(InMemoryJobRepository):
    """Repositorio que explode, para exercer o `500` da CA-015.7."""

    async def get(self, job_id: str) -> Job | None:
        raise RuntimeError("banco fora")


async def test_falha_inesperada_na_api_vira_500_no_formato_padrao(
    api_app: FastAPI, pages: InMemoryPageRepository
) -> None:
    """CA-015.7: `500` também sai como `{"error","message"}`, sem vazar o traceback."""
    api_app.dependency_overrides[get_job_repository] = lambda: BrokenJobs()
    transport = ASGITransport(app=api_app, raise_app_exceptions=False)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.get("/api/v1/jobs/j1")

    assert response.status_code == 500
    assert response.json() == {
        "error": "internal_error",
        "message": "erro interno; consulte o log do servidor",
    }
    assert "RuntimeError" not in response.text
    assert "banco fora" not in response.text


async def test_falha_na_ui_nao_e_convertida_em_json(api_app: FastAPI) -> None:
    """Fora da API a exceção é relançada: a tela mantém o tratamento do FastAPI."""
    api_app.dependency_overrides[get_job_repository] = lambda: BrokenJobs()
    transport = ASGITransport(app=api_app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        with pytest.raises(RuntimeError, match="banco fora"):
            await client.get("/jobs/j1")
