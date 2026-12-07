"""T-001.12 a T-001.18 — rotas HTML e de dados.

Sem banco: os repositorios sao dublês em memoria, injetados por
`dependency_overrides`. O que se verifica e a borda — status, redirecionamento,
template renderizado e a presenca do rotulo de proxy (CA-001.5b).
"""

from __future__ import annotations

import csv
import dataclasses
import io
import json
from collections.abc import AsyncIterator

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from geo_analyzer.domain.criteria.score import PROXY_LABEL
from geo_analyzer.domain.entities.criterion import CriterionName, CriterionResult
from geo_analyzer.domain.entities.job import Job, JobStatus
from geo_analyzer.domain.entities.page import Badge, Page
from geo_analyzer.domain.entities.skipped_url import SkippedUrl, SkipReason
from geo_analyzer.interface.deps import (
    get_host_resolver,
    get_job_repository,
    get_page_repository,
    get_runner,
)
from geo_analyzer.main import create_app
from geo_analyzer.settings import Settings
from tests.doubles import InMemoryJobRepository, InMemoryPageRepository, StubResolver

SITE = "https://site.com/"


def _banner(corpo: str, nome: str) -> str:
    """Recorta a `<div id="nome">` do parcial de banners (CA-003.2)."""
    inicio = corpo.index(f'id="{nome}"')
    return corpo[inicio : corpo.index("</div>", inicio)]


def _escondido(banner: str) -> bool:
    """O atributo `hidden` do proprio div — nao o `aria-hidden` do emoji."""
    return "hidden>" in banner.split(">", 1)[0] + ">"


class SpyRunner:
    """Registra os jobs disparados, sem rodar nada."""

    def __init__(self) -> None:
        self.started: list[str] = []

    async def run(self, job_id: str) -> None:
        self.started.append(job_id)


@pytest.fixture
def jobs() -> InMemoryJobRepository:
    return InMemoryJobRepository()


@pytest.fixture
def pages() -> InMemoryPageRepository:
    return InMemoryPageRepository()


@pytest.fixture
def runner() -> SpyRunner:
    return SpyRunner()


@pytest.fixture
def web_app(
    jobs: InMemoryJobRepository, pages: InMemoryPageRepository, runner: SpyRunner
) -> FastAPI:
    """App com as portas trocadas por dublês: nenhuma rota toca o banco."""
    app = create_app(
        Settings(
            DATABASE_URL="postgresql+asyncpg://geo:geo@127.0.0.1:5433/geo_test",
            _env_file=None,  # type: ignore[call-arg]
        )
    )
    app.dependency_overrides[get_job_repository] = lambda: jobs
    app.dependency_overrides[get_page_repository] = lambda: pages
    app.dependency_overrides[get_runner] = lambda: runner
    # resolver dublado por padrao: nenhum teste faz DNS de verdade
    app.dependency_overrides[get_host_resolver] = lambda: StubResolver()
    return app


@pytest.fixture
async def web(web_app: FastAPI) -> AsyncIterator[AsyncClient]:
    """Cliente sem lifespan: as dependencias ja estao injetadas."""
    transport = ASGITransport(app=web_app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        yield client


async def _seed(
    jobs: InMemoryJobRepository,
    pages: InMemoryPageRepository,
    *,
    status: JobStatus = JobStatus.COMPLETED,
) -> Job:
    job = await jobs.add(Job(id="j1", url=SITE, status=status, total_pages=2, processed_pages=2))
    await pages.add(
        Page(
            id="p1",
            job_id="j1",
            url=f"{SITE}a",
            title="Pagina A",
            word_count=420,
            geo_score=76.5,
            badge=Badge.YELLOW,
        ),
        [
            CriterionResult(
                name=CriterionName.CITE_SOURCES,
                score=80.0,
                passed=True,
                details="3 fontes externas",
                evidence=("https://a.org",),
            ),
            CriterionResult(
                name=CriterionName.CONTENT_DEPTH,
                score=40.0,
                passed=False,
                details="texto curto",
            ),
        ],
    )
    await pages.add(Page(id="p2", job_id="j1", url=f"{SITE}b", fetch_error="HTTP 500"), [])
    return job


# ------------------------------------------------------------------ home


async def test_home_lista_recentes_e_nao_fala_de_conta(
    web: AsyncClient, jobs: InMemoryJobRepository
) -> None:
    await jobs.add(Job(id="j1", url=SITE, status=JobStatus.COMPLETED))

    response = await web.get("/")
    corpo = response.text

    assert response.status_code == 200
    assert SITE in corpo
    assert PROXY_LABEL in corpo
    for proibido in ("login", "Entrar", "plano", "assinatura", "cadastro"):
        assert proibido.lower() not in corpo.lower()


# --------------------------------------------------------------- analyze


async def test_analyze_cria_job_e_redireciona(
    web: AsyncClient, jobs: InMemoryJobRepository, runner: SpyRunner
) -> None:
    response = await web.post(
        "/analyze", data={"url": "https://exemplo.com", "weight_profile": "factual"}
    )

    assert response.status_code == 303
    criado = next(iter(jobs.jobs.values()))
    assert response.headers["location"] == f"/jobs/{criado.id}/progress"
    assert criado.url == "https://exemplo.com/"
    assert criado.weight_profile == "factual"
    assert criado.status is JobStatus.PENDING
    assert runner.started == [criado.id]


async def test_analyze_rejeita_esquema_invalido(
    web: AsyncClient, jobs: InMemoryJobRepository, runner: SpyRunner
) -> None:
    response = await web.post("/analyze", data={"url": "ftp://exemplo.com"})

    assert response.status_code == 400
    assert jobs.jobs == {}
    assert runner.started == []


async def test_analyze_rejeita_url_sem_host(web: AsyncClient, jobs: InMemoryJobRepository) -> None:
    """Host unico sem ponto e aceito (intranet); o que nao passa e URL sem host."""
    response = await web.post("/analyze", data={"url": "https:///so-caminho"})

    assert response.status_code == 400
    assert jobs.jobs == {}


async def test_analyze_cai_no_perfil_default_se_desconhecido(
    web: AsyncClient, jobs: InMemoryJobRepository
) -> None:
    await web.post("/analyze", data={"url": "https://exemplo.com", "weight_profile": "roxo"})

    assert next(iter(jobs.jobs.values())).weight_profile == "geral"


# -------------------------------------------------------------- progresso


async def test_progress_renderiza_stepper(
    web: AsyncClient, jobs: InMemoryJobRepository, pages: InMemoryPageRepository
) -> None:
    await _seed(jobs, pages, status=JobStatus.PENDING)

    response = await web.get("/jobs/j1/progress")

    assert response.status_code == 200
    assert "descobrindo URLs" in response.text
    assert "/jobs/j1/status" in response.text


async def test_progress_de_job_inexistente_da_404(web: AsyncClient) -> None:
    assert (await web.get("/jobs/nao-existe/progress")).status_code == 404


# -------------------------------------------------------------- dashboard


async def test_dashboard_mostra_tabela_contadores_e_rotulo(
    web: AsyncClient, jobs: InMemoryJobRepository, pages: InMemoryPageRepository
) -> None:
    await _seed(jobs, pages)

    response = await web.get("/jobs/j1")
    corpo = response.text

    assert response.status_code == 200
    assert "Pagina A" in corpo
    assert "76.5" in corpo
    assert "HTTP 500" in corpo
    assert PROXY_LABEL in corpo


async def test_dashboard_com_filtro_mantem_contadores(
    web: AsyncClient, jobs: InMemoryJobRepository, pages: InMemoryPageRepository
) -> None:
    """CA-001.7: filtro muda a tabela, nao os contadores."""
    await _seed(jobs, pages)

    sem_filtro = (await web.get("/jobs/j1")).text
    com_filtro = (await web.get("/jobs/j1?filter=green")).text

    assert 'id="total-pages" class="text-lg font-semibold">2' in sem_filtro
    assert 'id="total-pages" class="text-lg font-semibold">2' in com_filtro
    assert "Pagina A" not in com_filtro  # amarela, fora do filtro verde


async def test_dashboard_distingue_aviso_de_falha(
    web: AsyncClient, jobs: InMemoryJobRepository, pages: InMemoryPageRepository
) -> None:
    """CA-003.2: completed com aviso e amarelo; failed e vermelho."""
    await _seed(jobs, pages)
    job = await jobs.get("j1")
    assert job is not None
    await jobs.save(dataclasses.replace(job, warning_message="Sitemap nao encontrado"))

    corpo = (await web.get("/jobs/j1")).text
    aviso = _banner(corpo, "warning")
    falha = _banner(corpo, "error")

    assert "⚠️" in aviso
    assert "Sitemap nao encontrado" in aviso
    assert "amber" in aviso
    assert not _escondido(aviso)
    assert _escondido(falha)  # nada de banner vermelho em job concluido


async def test_dashboard_de_job_falho_mostra_banner_vermelho(
    web: AsyncClient, jobs: InMemoryJobRepository, pages: InMemoryPageRepository
) -> None:
    await _seed(jobs, pages, status=JobStatus.FAILED)
    job = await jobs.get("j1")
    assert job is not None
    await jobs.save(dataclasses.replace(job, error_message="DNS fora do ar"))

    corpo = (await web.get("/jobs/j1")).text
    falha = _banner(corpo, "error")

    assert "🔴" in falha
    assert "DNS fora do ar" in falha
    assert "rose" in falha
    assert not _escondido(falha)
    assert _escondido(_banner(corpo, "warning"))


async def test_job_falho_sem_mensagem_ainda_mostra_banner(
    web: AsyncClient, jobs: InMemoryJobRepository, pages: InMemoryPageRepository
) -> None:
    """Falhar em silencio seria pior do que falhar: sempre ha texto vermelho."""
    await _seed(jobs, pages, status=JobStatus.FAILED)

    falha = _banner((await web.get("/jobs/j1")).text, "error")

    assert not _escondido(falha)
    assert "A analise falhou." in falha


async def test_progress_esconde_banners_sem_mensagem(
    web: AsyncClient, jobs: InMemoryJobRepository, pages: InMemoryPageRepository
) -> None:
    await _seed(jobs, pages, status=JobStatus.CRAWLING)

    corpo = (await web.get("/jobs/j1/progress")).text

    assert _escondido(_banner(corpo, "warning"))
    assert _escondido(_banner(corpo, "error"))


async def test_progress_mostra_aviso_em_amarelo(
    web: AsyncClient, jobs: InMemoryJobRepository, pages: InMemoryPageRepository
) -> None:
    """CA-003.2: a distincao vale tambem na tela de progresso."""
    await _seed(jobs, pages, status=JobStatus.CRAWLING)
    job = await jobs.get("j1")
    assert job is not None
    await jobs.save(dataclasses.replace(job, warning_message="robots_disallow (1)"))

    aviso = _banner((await web.get("/jobs/j1/progress")).text, "warning")

    assert "⚠️" in aviso
    assert "robots_disallow (1)" in aviso
    assert not _escondido(aviso)


async def test_home_marca_aviso_e_falha_na_lista(
    web: AsyncClient, jobs: InMemoryJobRepository
) -> None:
    await jobs.add(
        Job(
            id="j1",
            url=SITE,
            status=JobStatus.COMPLETED,
            warning_message="Sitemap nao encontrado",
        )
    )
    await jobs.add(Job(id="j2", url=SITE, status=JobStatus.FAILED, error_message="DNS fora do ar"))

    corpo = (await web.get("/")).text

    assert "⚠️ completed com aviso" in corpo
    assert "🔴 failed" in corpo


async def test_dashboard_lista_urls_ignoradas_com_motivo(
    web: AsyncClient, jobs: InMemoryJobRepository, pages: InMemoryPageRepository
) -> None:
    """CA-003.3: a URL ignorada aparece listada, com o motivo legivel e o codigo."""
    await _seed(jobs, pages)
    await jobs.add_skipped(
        "j1",
        [
            SkippedUrl(url=f"{SITE}privado", reason=SkipReason.ROBOTS_DISALLOW),
            SkippedUrl(url="https://outro.com/x", reason=SkipReason.OFF_SITE),
        ],
    )

    corpo = (await web.get("/jobs/j1")).text
    inicio = corpo.index('id="skipped-urls"')
    secao = corpo[inicio : corpo.index("</section>", inicio)]

    assert "URLs ignoradas na descoberta (2)" in secao
    assert f"{SITE}privado" in secao
    assert 'data-reason="robots_disallow"' in secao
    assert "bloqueada pelo robots.txt" in secao
    assert 'data-reason="off_site"' in secao


async def test_dashboard_sem_ignoradas_nao_mostra_a_secao(
    web: AsyncClient, jobs: InMemoryJobRepository, pages: InMemoryPageRepository
) -> None:
    await _seed(jobs, pages)

    assert 'id="skipped-urls"' not in (await web.get("/jobs/j1")).text


async def test_export_json_traz_as_ignoradas(
    web: AsyncClient, jobs: InMemoryJobRepository, pages: InMemoryPageRepository
) -> None:
    await _seed(jobs, pages)
    await jobs.add_skipped(
        "j1", [SkippedUrl(url=f"{SITE}privado", reason=SkipReason.ROBOTS_DISALLOW)]
    )

    payload = (await web.get("/jobs/j1/export?format=json")).json()

    assert payload["skipped_urls"] == [{"url": f"{SITE}privado", "reason": "robots_disallow"}]


async def test_dashboard_de_job_inexistente_da_404(web: AsyncClient) -> None:
    assert (await web.get("/jobs/nao-existe")).status_code == 404


# ---------------------------------------------------------- detalhe pagina


async def test_detalhe_mostra_criterios_evidencias_e_grupos(
    web: AsyncClient, jobs: InMemoryJobRepository, pages: InMemoryPageRepository
) -> None:
    """CA-001.8 e CA-001.4: SEO classico aparece separado do GEO Score."""
    await _seed(jobs, pages)

    response = await web.get("/jobs/j1/pages/p1")
    corpo = response.text

    assert response.status_code == 200
    assert "3 fontes externas" in corpo
    assert "https://a.org" in corpo
    assert "Critérios do estudo GEO" in corpo
    assert "SEO clássico (fora do GEO Score)" in corpo
    assert PROXY_LABEL in corpo


async def test_detalhe_de_pagina_de_outro_job_da_404(
    web: AsyncClient, jobs: InMemoryJobRepository, pages: InMemoryPageRepository
) -> None:
    await _seed(jobs, pages)
    await jobs.add(Job(id="j2", url="https://outro.com/"))

    assert (await web.get("/jobs/j2/pages/p1")).status_code == 404


async def test_detalhe_de_pagina_com_erro_nao_mostra_score(
    web: AsyncClient, jobs: InMemoryJobRepository, pages: InMemoryPageRepository
) -> None:
    await _seed(jobs, pages)

    corpo = (await web.get("/jobs/j1/pages/p2")).text

    assert "Falha no download: HTTP 500" in corpo
    assert 'id="page-score"' not in corpo


# ------------------------------------------------------------------ delete


async def test_delete_remove_e_redireciona(
    web: AsyncClient, jobs: InMemoryJobRepository, pages: InMemoryPageRepository
) -> None:
    await _seed(jobs, pages)

    response = await web.post("/jobs/j1/delete")

    assert response.status_code == 303
    assert response.headers["location"] == "/"
    assert jobs.jobs == {}


async def test_delete_de_job_inexistente_da_404(web: AsyncClient) -> None:
    assert (await web.post("/jobs/nao-existe/delete")).status_code == 404


# ------------------------------------------------------------------ export


async def test_export_csv_tem_anexo_e_uma_linha_por_pagina(
    web: AsyncClient, jobs: InMemoryJobRepository, pages: InMemoryPageRepository
) -> None:
    await _seed(jobs, pages)

    response = await web.get("/jobs/j1/export?format=csv")
    linhas = list(csv.reader(io.StringIO(response.text)))[1:]

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/csv")
    assert 'attachment; filename="geo-analyzer-j1.csv"' in response.headers["content-disposition"]
    assert len(linhas) == 3  # cabecalho + 2 paginas
    assert PROXY_LABEL in response.text


async def test_export_json_declara_proxy(
    web: AsyncClient, jobs: InMemoryJobRepository, pages: InMemoryPageRepository
) -> None:
    await _seed(jobs, pages)

    response = await web.get("/jobs/j1/export?format=json")
    payload = json.loads(response.text)

    assert response.status_code == 200
    assert "attachment" in response.headers["content-disposition"]
    assert payload["score_type"] == "heuristic_proxy"
    assert payload["paper_metric"] is None
    assert len(payload["pages"]) == 2


async def test_export_formato_invalido_da_422(
    web: AsyncClient, jobs: InMemoryJobRepository, pages: InMemoryPageRepository
) -> None:
    await _seed(jobs, pages)

    assert (await web.get("/jobs/j1/export?format=xml")).status_code == 422


# --------------------------------------------------------------------- SSE


async def test_sse_envia_estado_e_encerra_em_terminal(
    web: AsyncClient, jobs: InMemoryJobRepository, pages: InMemoryPageRepository
) -> None:
    """CA-001.6: evento com o payload do job e `retry: 3000`."""
    await _seed(jobs, pages)

    async with web.stream("GET", "/jobs/j1/status") as response:
        corpo = "".join([bloco async for bloco in response.aiter_text()])

    assert response.status_code == 200
    assert "retry: 3000" in corpo
    assert '"status": "completed"' in corpo
    assert '"processed_pages": 2' in corpo


async def test_sse_de_job_inexistente_da_404(web: AsyncClient) -> None:
    assert (await web.get("/jobs/nao-existe/status")).status_code == 404


async def test_sobre_o_score_explica_a_diferenca(web: AsyncClient) -> None:
    """CA-001.5b: o rotulo linka para esta pagina."""
    response = await web.get("/sobre-o-score")

    assert response.status_code == 200
    assert "Position-Adjusted Word" in response.text  # quebra de linha no HTML
    assert "182.1" in response.text or "182,1" in response.text


# -------------------------------------------------------------------- SSRF


async def test_analyze_rejeita_host_privado_com_400(
    web_app: FastAPI, web: AsyncClient, jobs: InMemoryJobRepository, runner: SpyRunner
) -> None:
    """CA-001.2: host que resolve para IP privado e barrado com 400, antes de criar job."""
    from geo_analyzer.interface.deps import get_host_resolver

    web_app.dependency_overrides[get_host_resolver] = lambda: StubResolver(
        {"interno.exemplo": ("10.0.0.5",)}
    )

    response = await web.post("/analyze", data={"url": "https://interno.exemplo/"})

    assert response.status_code == 400
    assert jobs.jobs == {}
    assert runner.started == []


async def test_analyze_rejeita_loopback_e_link_local(
    web_app: FastAPI, web: AsyncClient, jobs: InMemoryJobRepository
) -> None:
    """Loopback e o endereco de metadados de nuvem sao os alvos classicos de SSRF."""
    from geo_analyzer.interface.deps import get_host_resolver

    web_app.dependency_overrides[get_host_resolver] = lambda: StubResolver(
        {"127.0.0.1": ("127.0.0.1",), "169.254.169.254": ("169.254.169.254",)}
    )

    for alvo in ("http://127.0.0.1:8000/admin", "http://169.254.169.254/latest/meta-data/"):
        response = await web.post("/analyze", data={"url": alvo})
        assert response.status_code == 400, alvo

    assert jobs.jobs == {}


async def test_analyze_de_host_que_nao_resolve_da_400(
    web_app: FastAPI, web: AsyncClient, jobs: InMemoryJobRepository
) -> None:
    """DNS que falha nunca libera a requisicao."""
    from geo_analyzer.interface.deps import get_host_resolver

    web_app.dependency_overrides[get_host_resolver] = lambda: StubResolver(
        {"nao-existe.invalid": ()}, default=()
    )

    response = await web.post("/analyze", data={"url": "https://nao-existe.invalid/"})

    assert response.status_code == 400
    assert jobs.jobs == {}


async def test_allow_private_hosts_libera_a_intranet_no_analyze(
    jobs: InMemoryJobRepository, pages: InMemoryPageRepository, runner: SpyRunner
) -> None:
    """ALLOW_PRIVATE_HOSTS=true e a unica valvula de escape (CA-001.2)."""
    from geo_analyzer.interface.deps import get_host_resolver

    app = create_app(
        Settings(
            DATABASE_URL="postgresql+asyncpg://geo:geo@127.0.0.1:5433/geo_test",
            ALLOW_PRIVATE_HOSTS=True,
            _env_file=None,  # type: ignore[call-arg]
        )
    )
    app.dependency_overrides[get_job_repository] = lambda: jobs
    app.dependency_overrides[get_page_repository] = lambda: pages
    app.dependency_overrides[get_runner] = lambda: runner
    app.dependency_overrides[get_host_resolver] = lambda: StubResolver(
        {"interno.exemplo": ("10.0.0.5",)}
    )

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.post("/analyze", data={"url": "https://interno.exemplo/"})

    assert response.status_code == 303
    assert len(jobs.jobs) == 1


async def test_sse_entrega_a_sequencia_de_eventos_ate_completed(
    web_app: FastAPI, web: AsyncClient, jobs: InMemoryJobRepository
) -> None:
    """T-001.13: o cliente ve o job avancar, nao so o estado final.

    O repositorio devolve um estado diferente a cada leitura, simulando o job
    progredindo enquanto o stream esta aberto.
    """
    from geo_analyzer.interface.api import routes as api_routes

    base = Job(id="j1", url=SITE, status=JobStatus.PENDING, total_pages=2)
    sequencia = [
        base,
        base.transition_to(JobStatus.DISCOVERING),
        base.transition_to(JobStatus.DISCOVERING).transition_to(JobStatus.SELECTING),
    ]
    crawling = sequencia[-1].transition_to(JobStatus.CRAWLING)
    analisando = crawling.transition_to(JobStatus.ANALYZING)
    sequencia += [
        crawling,
        analisando,
        dataclasses.replace(analisando, processed_pages=1),
        dataclasses.replace(analisando, processed_pages=2),
        dataclasses.replace(analisando, processed_pages=2).transition_to(JobStatus.COMPLETED),
    ]
    leituras = iter(sequencia)

    async def avancando(job_id: str) -> Job:
        return next(leituras, sequencia[-1])

    jobs.get = avancando  # type: ignore[method-assign]
    web_app.dependency_overrides[api_routes.JobRepositoryDep.__metadata__[0].dependency] = lambda: (
        jobs
    )

    async with web.stream("GET", "/jobs/j1/status") as response:
        corpo = "".join([bloco async for bloco in response.aiter_text()])

    status_recebidos = [
        json.loads(linha.removeprefix("data: "))["status"]
        for linha in corpo.splitlines()
        if linha.startswith("data: ")
    ]

    # a rota le o job uma vez para o 404 antes de abrir o stream: esse estado
    # (`pending`) e consumido pela checagem, nao emitido
    assert status_recebidos == [
        "discovering",
        "selecting",
        "crawling",
        "analyzing",
        "analyzing",
        "analyzing",
        "completed",
    ]
    assert corpo.count("retry: 3000") == len(status_recebidos)
