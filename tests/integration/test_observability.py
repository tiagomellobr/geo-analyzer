"""T-018.2, T-018.4 e T-019.3 — `/metrics` e os spans no fluxo real.

O app e montado com os repositorios em memoria e um `SystemStats` duble, como
nos demais testes de integracao sem banco; o `SqlSystemStats` de verdade tem
teste proprio em `test_repositories_sql.py`.
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Iterator, Mapping, Sequence
from datetime import UTC, datetime
from typing import Any

import httpx
import pytest
import respx
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from geo_analyzer.domain.entities.job import Job, JobStatus
from geo_analyzer.domain.ports.stats import WorkerBeat
from geo_analyzer.infrastructure import metrics
from geo_analyzer.infrastructure.http.resolver import SystemHostResolver
from geo_analyzer.interface.deps import (
    get_activity_log,
    get_host_resolver,
    get_job_repository,
    get_page_repository,
    get_queue_notifier,
    get_system_stats,
)
from geo_analyzer.interface.runner import AnalysisRunner
from geo_analyzer.main import create_app
from geo_analyzer.observability import tracing
from geo_analyzer.settings import Settings
from geo_analyzer.worker import Worker
from tests.builders import settings_with
from tests.doubles import (
    InMemoryActivityLog,
    InMemoryJobRepository,
    InMemoryPageRepository,
    InMemoryWorkerHeartbeats,
)

SITEMAP = """<?xml version="1.0" encoding="UTF-8"?>
<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">
  <url><loc>https://metricas.exemplo/a</loc></url>
</urlset>
"""

PAGINA = """
<!doctype html><html><head><title>Um artigo</title>
<meta name="description" content="Com fontes e dados."></head>
<body><main><h1>Um artigo</h1>
<p>Segundo o IBGE, 62% das empresas adotaram a pratica em 2024.</p>
<p>"A mudanca foi clara", afirma a pesquisadora. Fonte: <a href="https://ibge.gov.br">IBGE</a>.</p>
</main></body></html>
"""


class StatsDuble:
    """`SystemStats` com numeros fixos, trocaveis entre uma coleta e outra."""

    def __init__(self, **valores: Any) -> None:
        self.jobs: Mapping[str, int] = valores.get("jobs", {"completed": 2, "failed": 1})
        self.pages = valores.get("pages", 5)
        self.ready = valores.get("ready", 3)
        self.workers: Sequence[WorkerBeat] = valores.get("workers", ())
        self.stuck: Sequence[Job] = valores.get("stuck", ())
        self.failed: Sequence[Job] = valores.get("failed", ())
        self.latency = valores.get("latency", 1.25)
        self.erro: Exception | None = valores.get("erro")
        self.consultas = 0

    async def db_latency_ms(self) -> float:
        if self.erro is not None:
            raise self.erro
        return self.latency

    async def jobs_by_status(self, *, since: datetime | None = None) -> Mapping[str, int]:
        if self.erro is not None:
            raise self.erro
        self.consultas += 1
        return self.jobs

    async def count_ready(self) -> int:
        return self.ready

    async def count_pages(self) -> int:
        return self.pages

    async def list_workers(self) -> Sequence[WorkerBeat]:
        return self.workers

    async def list_stuck(self, *, older_than_secs: float) -> Sequence[Job]:
        return self.stuck

    async def list_failed(self, *, limit: int) -> Sequence[Job]:
        return self.failed

    async def postgres_version(self) -> str:
        return "16.4"


@pytest.fixture(autouse=True)
def registry_limpo() -> Iterator[None]:
    metrics.reset()
    yield
    metrics.reset()


@pytest.fixture
def jobs() -> InMemoryJobRepository:
    return InMemoryJobRepository()


@pytest.fixture
def pages() -> InMemoryPageRepository:
    return InMemoryPageRepository()


@pytest.fixture
def stats() -> StatsDuble:
    return StatsDuble()


@pytest.fixture
def worker(
    jobs: InMemoryJobRepository, pages: InMemoryPageRepository, settings: Settings
) -> Worker:
    return Worker(
        jobs=jobs,
        runner=AnalysisRunner(settings=settings, jobs=jobs, pages=pages, llm=None),
        heartbeats=InMemoryWorkerHeartbeats(),
        concurrency=1,
    )


def _app(
    settings: Settings,
    jobs: InMemoryJobRepository,
    pages: InMemoryPageRepository,
    stats: StatsDuble,
    worker: Worker,
) -> FastAPI:
    app = create_app(settings)
    app.dependency_overrides[get_job_repository] = lambda: jobs
    app.dependency_overrides[get_page_repository] = lambda: pages
    app.dependency_overrides[get_system_stats] = lambda: stats
    app.dependency_overrides[get_activity_log] = InMemoryActivityLog
    app.dependency_overrides[get_queue_notifier] = lambda: worker
    app.dependency_overrides[get_host_resolver] = SystemHostResolver
    return app


@pytest.fixture
async def client_metricas(
    settings: Settings,
    jobs: InMemoryJobRepository,
    pages: InMemoryPageRepository,
    stats: StatsDuble,
    worker: Worker,
) -> AsyncIterator[AsyncClient]:
    app = _app(settings_with(settings, METRICS_ENABLED=True), jobs, pages, stats, worker)
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        yield client


@pytest.fixture
async def client_sem_metricas(
    settings: Settings,
    jobs: InMemoryJobRepository,
    pages: InMemoryPageRepository,
    stats: StatsDuble,
    worker: Worker,
) -> AsyncIterator[AsyncClient]:
    app = _app(settings, jobs, pages, stats, worker)
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        yield client


def _mock_site() -> None:
    respx.get("https://metricas.exemplo/robots.txt").mock(
        return_value=httpx.Response(200, text="User-agent: *\nAllow: /\n")
    )
    respx.get("https://metricas.exemplo/sitemap.xml").mock(
        return_value=httpx.Response(200, text=SITEMAP)
    )
    respx.get("https://metricas.exemplo/a").mock(return_value=httpx.Response(200, html=PAGINA))


async def _resolvido() -> tuple[str, ...]:
    """O `HostResolver` e async e devolve os IPs do host."""
    return ("93.184.216.34",)


class TestEndpoint:
    """CA-018.1 — a rota so responde com `METRICS_ENABLED=true`."""

    async def test_desabilitado_responde_404(self, client_sem_metricas: AsyncClient) -> None:
        resposta = await client_sem_metricas.get("/metrics")
        assert resposta.status_code == 404

    async def test_habilitado_responde_no_formato_texto_do_prometheus(
        self, client_metricas: AsyncClient
    ) -> None:
        resposta = await client_metricas.get("/metrics")

        assert resposta.status_code == 200
        assert resposta.headers["content-type"].startswith("text/plain")
        assert "# HELP" in resposta.text

    async def test_o_default_e_desabilitado(self, settings: Settings) -> None:
        assert settings.METRICS_ENABLED is False


class TestSeriesDepoisDeUmJob:
    """CA-018.2 — todas as series aparecem depois de um job completo."""

    @respx.mock
    async def test_todas_as_series_aparecem(
        self,
        client_metricas: AsyncClient,
        worker: Worker,
        jobs: InMemoryJobRepository,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        from geo_analyzer.infrastructure.http import resolver as resolver_module

        monkeypatch.setattr(
            resolver_module.SystemHostResolver, "resolve", lambda self, host: _resolvido()
        )
        _mock_site()

        criar = await client_metricas.post(
            "/analyze", data={"url": "https://metricas.exemplo", "auto_select": "true"}
        )
        assert criar.status_code == 303
        assert await worker.process_next() is True
        job = next(iter(jobs.jobs.values()))
        assert job.status is JobStatus.COMPLETED

        saida = (await client_metricas.get("/metrics")).text

        for serie in (
            "geo_jobs_total",
            "geo_job_duration_seconds",
            "geo_pages_analyzed_total",
            "geo_llm_requests_total",
            "geo_llm_tokens_total",
            "geo_db_pool_in_use",
            "geo_queue_pending_jobs",
            "geo_http_requests_total",
            "geo_http_request_duration_seconds",
        ):
            assert serie in saida, serie

    @respx.mock
    async def test_duracao_do_job_e_medida(
        self,
        client_metricas: AsyncClient,
        worker: Worker,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        from geo_analyzer.infrastructure.http import resolver as resolver_module

        monkeypatch.setattr(
            resolver_module.SystemHostResolver, "resolve", lambda self, host: _resolvido()
        )
        _mock_site()
        await client_metricas.post(
            "/analyze", data={"url": "https://metricas.exemplo", "auto_select": "true"}
        )
        await worker.process_next()

        contagem = metrics.METRICS.registry.get_sample_value("geo_job_duration_seconds_count")
        assert contagem == 1.0


class TestInfraestrutura:
    """CA-018.3 — HTTP, pool do banco e tamanho da fila."""

    async def test_requisicao_http_e_contada_com_o_padrao_da_rota(
        self, client_metricas: AsyncClient
    ) -> None:
        resposta = await client_metricas.get("/sobre-o-score")
        assert resposta.status_code == 200

        valor = metrics.METRICS.registry.get_sample_value(
            "geo_http_requests_total",
            {"method": "GET", "path": "/sobre-o-score", "status": "200"},
        )
        assert valor == 1.0

    async def test_url_com_id_nao_vira_serie_propria(self, client_metricas: AsyncClient) -> None:
        """Restricao da SPEC-018: nenhum label carrega URL completa."""
        await client_metricas.get("/jobs/nao-existe-1")
        await client_metricas.get("/jobs/nao-existe-2")

        saida = (await client_metricas.get("/metrics")).text
        assert "nao-existe-1" not in saida
        assert "nao-existe-2" not in saida

    async def test_fila_e_pool_vem_da_consulta(
        self, client_metricas: AsyncClient, stats: StatsDuble
    ) -> None:
        stats.ready = 7
        await client_metricas.get("/metrics")

        assert metrics.METRICS.registry.get_sample_value("geo_queue_pending_jobs") == 7.0
        assert metrics.METRICS.registry.get_sample_value("geo_db_pool_in_use") == 0.0


class TestRecontagem:
    """CA-018.4 — os contadores com valor no banco sao relidos a cada coleta."""

    async def test_valores_acompanham_o_banco_sem_passar_por_contador_em_memoria(
        self, client_metricas: AsyncClient, stats: StatsDuble
    ) -> None:
        stats.jobs = {"completed": 10, "failed": 1, "cancelled": 0}
        stats.pages = 40
        await client_metricas.get("/metrics")
        assert (
            metrics.METRICS.registry.get_sample_value("geo_jobs_total", {"status": "completed"})
            == 10.0
        )

        # "Restart": o processo esqueceria tudo, mas o banco nao.
        metrics.reset()
        stats.jobs = {"completed": 11, "failed": 1, "cancelled": 2}
        stats.pages = 44
        await client_metricas.get("/metrics")

        assert (
            metrics.METRICS.registry.get_sample_value("geo_jobs_total", {"status": "completed"})
            == 11.0
        )
        assert (
            metrics.METRICS.registry.get_sample_value("geo_jobs_total", {"status": "cancelled"})
            == 2.0
        )
        assert metrics.METRICS.registry.get_sample_value("geo_pages_analyzed_total") == 44.0

    async def test_cada_coleta_consulta_de_novo(
        self, client_metricas: AsyncClient, stats: StatsDuble
    ) -> None:
        await client_metricas.get("/metrics")
        await client_metricas.get("/metrics")
        assert stats.consultas == 2

    async def test_banco_fora_omite_as_series_em_vez_de_publicar_zeros(
        self, client_metricas: AsyncClient, stats: StatsDuble
    ) -> None:
        stats.erro = RuntimeError("banco fora")

        resposta = await client_metricas.get("/metrics")

        assert resposta.status_code == 200, "a raspagem continua respondendo"
        assert "geo_jobs_total" not in resposta.text
        assert "geo_llm_requests_total" in resposta.text, "as metricas de evento seguem valendo"


class TestSpansDoFluxo:
    """CA-019.1 — o trace mostra o tempo por subsistema."""

    @pytest.fixture
    def exportador(self) -> Iterator[Any]:
        pytest.importorskip("opentelemetry.sdk.trace")
        from opentelemetry.sdk.resources import Resource
        from opentelemetry.sdk.trace import TracerProvider
        from opentelemetry.sdk.trace.export import SimpleSpanProcessor
        from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

        memoria = InMemorySpanExporter()
        provider = TracerProvider(resource=Resource.create({"service.name": tracing.SERVICE_NAME}))
        provider.add_span_processor(SimpleSpanProcessor(memoria))
        tracing._tracer = provider.get_tracer(tracing.SERVICE_NAME)
        tracing._provider = provider
        yield memoria
        tracing.shutdown()

    @respx.mock
    async def test_um_job_produz_os_spans_da_ca_019_1(
        self,
        exportador: Any,
        client_metricas: AsyncClient,
        worker: Worker,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        from geo_analyzer.infrastructure.http import resolver as resolver_module

        monkeypatch.setattr(
            resolver_module.SystemHostResolver, "resolve", lambda self, host: _resolvido()
        )
        _mock_site()
        await client_metricas.post(
            "/analyze", data={"url": "https://metricas.exemplo", "auto_select": "true"}
        )
        await worker.process_next()

        nomes = {span.name for span in exportador.get_finished_spans()}
        assert {
            "analyze_job",
            "discover_urls",
            "crawl_page",
            "analyze_page",
            "save_results",
        } <= nomes

    @respx.mock
    async def test_o_span_raiz_leva_o_job_id(
        self,
        exportador: Any,
        client_metricas: AsyncClient,
        worker: Worker,
        jobs: InMemoryJobRepository,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        from geo_analyzer.infrastructure.http import resolver as resolver_module

        monkeypatch.setattr(
            resolver_module.SystemHostResolver, "resolve", lambda self, host: _resolvido()
        )
        _mock_site()
        await client_metricas.post(
            "/analyze", data={"url": "https://metricas.exemplo", "auto_select": "true"}
        )
        await worker.process_next()

        raiz = next(s for s in exportador.get_finished_spans() if s.name == "analyze_job")
        assert raiz.attributes["job_id"] == next(iter(jobs.jobs))


def _job(**kwargs: Any) -> Job:
    base: dict[str, Any] = {
        "id": "job-1",
        "url": "https://exemplo.com",
        "status": JobStatus.FAILED,
        "created_at": datetime.now(UTC),
        "updated_at": datetime.now(UTC),
    }
    base.update(kwargs)
    return Job(**base)


class TestPainelDeSaude:
    """CA-020.1 a CA-020.5 — `GET /system`."""

    async def test_mostra_os_blocos_do_painel(
        self, client_sem_metricas: AsyncClient, stats: StatsDuble
    ) -> None:
        stats.workers = (
            WorkerBeat(worker_id="host:1:abc", last_seen_at=datetime.now(UTC), age_secs=2.0),
        )
        stats.jobs = {"completed": 4, "failed": 1}
        stats.ready = 2

        pagina = await client_sem_metricas.get("/system")

        assert pagina.status_code == 200
        for bloco in (
            'id="system-db"',
            'id="system-workers"',
            'id="system-queue"',
            'id="system-llm"',
            'id="system-jobs-24h"',
            'id="system-env"',
        ):
            assert bloco in pagina.text, bloco
        assert "1.2 ms" in pagina.text
        assert "PostgreSQL 16.4" in pagina.text
        assert "2</p>" in pagina.text, "o tamanho da fila aparece"

    async def test_job_preso_aparece_com_botao_de_cancelamento(
        self, client_sem_metricas: AsyncClient, stats: StatsDuble
    ) -> None:
        """CA-020.3 — o botao chama `POST /jobs/{id}/cancel`."""
        stats.stuck = (_job(id="preso-1", status=JobStatus.CRAWLING),)

        pagina = await client_sem_metricas.get("/system")

        assert 'action="/jobs/preso-1/cancel"' in pagina.text
        assert "Forçar cancelamento" in pagina.text

    async def test_sem_job_preso_a_secao_diz_que_esta_tudo_bem(
        self, client_sem_metricas: AsyncClient
    ) -> None:
        pagina = await client_sem_metricas.get("/system")
        assert 'id="system-stuck-empty"' in pagina.text

    async def test_ultimas_falhas_trazem_url_e_erro(
        self, client_sem_metricas: AsyncClient, stats: StatsDuble
    ) -> None:
        """CA-020.4."""
        stats.failed = (
            _job(id="falho-1", url="https://quebrado.exemplo", error_message="sitemap fora"),
        )

        pagina = await client_sem_metricas.get("/system")

        assert "https://quebrado.exemplo" in pagina.text
        assert "sitemap fora" in pagina.text

    async def test_diagnostico_nao_mostra_nenhum_segredo(
        self,
        settings: Settings,
        jobs: InMemoryJobRepository,
        pages: InMemoryPageRepository,
        stats: StatsDuble,
        worker: Worker,
    ) -> None:
        """CA-020.5 — chave e senha aparecem mascaradas, nunca em claro."""
        com_segredos = settings_with(
            settings,
            DATABASE_URL="postgresql+asyncpg://geo:senha-da-tela@127.0.0.1:5433/geo",
            OPENROUTER_API_KEY="sk-or-v1-chave-da-tela",
            API_KEY="api-key-da-tela",
        )
        app = _app(com_segredos, jobs, pages, stats, worker)
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            pagina = await client.get("/system")

        assert pagina.status_code == 200
        for segredo in ("senha-da-tela", "sk-or-v1-chave-da-tela", "api-key-da-tela"):
            assert segredo not in pagina.text, segredo
        assert "OPENROUTER_API_KEY" in pagina.text, "a variavel aparece; o valor e que nao"

    async def test_banco_fora_nao_derruba_a_pagina(
        self, client_sem_metricas: AsyncClient, stats: StatsDuble
    ) -> None:
        stats.erro = RuntimeError("connection refused")

        pagina = await client_sem_metricas.get("/system")

        assert pagina.status_code == 200
        assert "inacessível" in pagina.text

    async def test_a_pagina_e_linkada_na_navegacao(self, client_sem_metricas: AsyncClient) -> None:
        pagina = await client_sem_metricas.get("/sobre-o-score")
        assert 'href="/system"' in pagina.text


class TestPainelDoMcp:
    """CA-023.2 e CA-023.8 — o painel diz se o `/mcp` está no ar."""

    async def test_no_ar_lista_as_tools_servidas(self, client_sem_metricas: AsyncClient) -> None:
        pagina = await client_sem_metricas.get("/system")

        assert pagina.status_code == 200
        assert "Servidor MCP" in pagina.text
        assert "geo_guide" in pagina.text
        assert "geo_simulate_visibility" not in pagina.text, "a tool paga fica fora por padrão"

    async def test_sem_chave_na_rede_explica_o_motivo(
        self,
        settings: Settings,
        jobs: InMemoryJobRepository,
        pages: InMemoryPageRepository,
        stats: StatsDuble,
        worker: Worker,
    ) -> None:
        """O motivo só existia no log da subida, que ninguém reabre depois."""
        exposto = settings_with(settings, APP_HOST="0.0.0.0")  # noqa: S104
        app = _app(exposto, jobs, pages, stats, worker)
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            pagina = await client.get("/system")

        assert "defina MCP_API_KEY" in pagina.text
        assert "geo_guide" not in pagina.text
