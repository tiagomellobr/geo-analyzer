"""T-005.7 e T-005.8 — subida do app: worker embutido, worker separado e avisos.

CA-005.3: com `RUN_EMBEDDED_WORKER=true` um job criado pela UI e processado sem
processo extra; com `false` ele espera na fila, a UI avisa que nao ha worker e
o worker separado (`serve`, o que `make worker` roda) o processa.

CA-005.8: bind em `0.0.0.0` sem `API_KEY` gera o `warning` literal na subida.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import AsyncIterator, Callable

import httpx
import pytest
import respx
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy import delete
from sqlalchemy.ext.asyncio import AsyncEngine

from geo_analyzer.bootstrap import EXPOSED_WITHOUT_API_KEY_WARNING
from geo_analyzer.domain.entities.job import Job, JobStatus
from geo_analyzer.infrastructure.db.engine import create_session_factory
from geo_analyzer.infrastructure.db.models import JobRow, WorkerHeartbeatRow
from geo_analyzer.infrastructure.db.repositories import SqlJobRepository
from geo_analyzer.infrastructure.http import resolver as resolver_module
from geo_analyzer.interface.deps import get_host_resolver
from geo_analyzer.main import create_app
from geo_analyzer.settings import Settings
from geo_analyzer.worker import Worker, serve
from tests.builders import settings_with as _with
from tests.doubles import StubResolver

SITE = "https://embutido.exemplo/"
PAGINA = (
    "<!doctype html><html><head><title>Guia</title></head><body><main>"
    "<h1>Guia</h1><p>Segundo o estudo, 40% das fontes ganham posicao com dados claros.</p>"
    "</main></body></html>"
)
TIMEOUT = 10.0


async def _resolved(self: object, host: str) -> tuple[str, ...]:
    return ("93.184.216.34",)


def _mock_site() -> None:
    sitemap = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">'
        f"<url><loc>{SITE}guia</loc></url></urlset>"
    )
    respx.get(f"{SITE}robots.txt").mock(
        return_value=httpx.Response(200, text="User-agent: *\nAllow: /\n")
    )
    respx.get(f"{SITE}sitemap.xml").mock(return_value=httpx.Response(200, text=sitemap))
    respx.get(f"{SITE}guia").mock(return_value=httpx.Response(200, html=PAGINA))


@pytest.fixture
async def clean_db(db_engine: AsyncEngine) -> AsyncIterator[SqlJobRepository]:
    factory = create_session_factory(db_engine)

    async def limpar() -> None:
        async with factory() as session, session.begin():
            await session.execute(delete(JobRow))
            await session.execute(delete(WorkerHeartbeatRow))

    await limpar()
    yield SqlJobRepository(factory)
    await limpar()


@pytest.fixture(autouse=True)
def _sem_dns(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(resolver_module.SystemHostResolver, "resolve", _resolved)


def _app(settings: Settings, **overrides: object) -> FastAPI:
    app = create_app(_with(settings, **overrides))
    app.dependency_overrides[get_host_resolver] = lambda: StubResolver()
    return app


async def _until(check: Callable[[], object]) -> None:
    async def wait() -> None:
        while not await check():  # type: ignore[misc]
            await asyncio.sleep(0.05)

    await asyncio.wait_for(wait(), timeout=TIMEOUT)


async def _status(repo: SqlJobRepository, job_id: str) -> JobStatus:
    job = await repo.get(job_id)
    assert job is not None
    return job.status


# ------------------------------------------------------------ embutido


@pytest.mark.db
@respx.mock
async def test_worker_embutido_processa_job_criado_pela_ui(
    settings: Settings, clean_db: SqlJobRepository
) -> None:
    """CA-005.3 / T-005.8: `true` -> o proprio processo web conclui o job."""
    _mock_site()
    app = _app(settings, RUN_EMBEDDED_WORKER=True)

    async with app.router.lifespan_context(app):
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            criar = await client.post("/analyze", data={"url": SITE, "auto_select": "true"})
            assert criar.status_code == 303
            job_id = criar.headers["location"].split("/")[2]

            async def concluido() -> bool:
                return (await _status(clean_db, job_id)).is_terminal

            await _until(concluido)
            home = await client.get("/")

    job = await clean_db.get(job_id)
    assert job is not None
    assert job.status is JobStatus.COMPLETED
    assert job.attempts == 1
    assert job.processed_pages == 1
    assert 'id="worker-missing"' not in home.text


@pytest.mark.db
async def test_shutdown_devolve_job_em_andamento_para_a_fila(
    settings: Settings, clean_db: SqlJobRepository, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Desligar o app no meio de um job nao o deixa preso em `crawling`."""
    from geo_analyzer import worker as worker_module
    from geo_analyzer.interface.runner import AnalysisRunner

    monkeypatch.setattr(worker_module, "SHUTDOWN_GRACE_SECS", 0.1)
    iniciou = asyncio.Event()

    async def travado(self: AnalysisRunner, job_id: str) -> None:
        iniciou.set()
        await asyncio.sleep(3600)

    monkeypatch.setattr(AnalysisRunner, "run", travado)
    await clean_db.add(Job(id="em-andamento", url=SITE))
    app = _app(settings, RUN_EMBEDDED_WORKER=True)

    async with app.router.lifespan_context(app):
        await asyncio.wait_for(iniciou.wait(), timeout=TIMEOUT)
        assert await _status(clean_db, "em-andamento") is JobStatus.DISCOVERING

    assert await _status(clean_db, "em-andamento") is JobStatus.PENDING


# ------------------------------------------------------------ separado


@pytest.mark.db
@respx.mock
async def test_sem_worker_embutido_job_espera_e_ui_avisa_ate_o_worker_separado(
    settings: Settings, clean_db: SqlJobRepository
) -> None:
    """CA-005.3: `false` -> web so enfileira; banner ate `make worker` rodar."""
    _mock_site()
    app = _app(settings, RUN_EMBEDDED_WORKER=False)

    async with app.router.lifespan_context(app):
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            criar = await client.post("/analyze", data={"url": SITE, "auto_select": "true"})
            job_id = criar.headers["location"].split("/")[2]
            await asyncio.sleep(0.5)
            assert await _status(clean_db, job_id) is JobStatus.PENDING

            for pagina in ("/", f"/jobs/{job_id}/progress"):
                corpo = (await client.get(pagina)).text
                assert 'id="worker-missing"' in corpo, pagina
                assert "Nenhum worker ativo: rode <code>make worker</code>" in corpo

            # o worker separado: o mesmo `serve` que `python -m geo_analyzer.worker` roda
            separado: list[Worker] = []
            task = asyncio.create_task(
                serve(settings, install_signals=separado.append)  # sem sinais no teste
            )

            async def concluido() -> bool:
                return (await _status(clean_db, job_id)).is_terminal

            await _until(concluido)
            com_worker = (await client.get("/")).text
            healthz = (await client.get("/healthz")).json()

            separado[0].stop()
            await asyncio.wait_for(task, timeout=TIMEOUT)
            depois = (await client.get("/healthz")).json()

    assert await _status(clean_db, job_id) is JobStatus.COMPLETED
    assert 'id="worker-missing"' not in com_worker
    assert healthz["worker"] == "ok"
    assert depois["worker"] == "absent", "encerramento limpo apaga o heartbeat"


# --------------------------------------------------------------- avisos


async def test_bind_em_todas_as_interfaces_sem_api_key_avisa(
    settings: Settings, caplog: pytest.LogCaptureFixture
) -> None:
    """CA-005.8 / T-005.7: o texto literal da spec, em `warning`, na subida."""
    caplog.set_level(logging.INFO)
    app = _app(settings, APP_HOST="0.0.0.0", RUN_EMBEDDED_WORKER=False)

    async with app.router.lifespan_context(app):
        pass

    avisos = [r for r in caplog.records if r.levelno == logging.WARNING]
    assert [r.getMessage() for r in avisos].count(EXPOSED_WITHOUT_API_KEY_WARNING) == 1
    assert EXPOSED_WITHOUT_API_KEY_WARNING == (
        "App exposto em todas as interfaces sem API_KEY — "
        "proteja o acesso por reverse proxy ou firewall"
    )


@pytest.mark.parametrize(("host", "api_key"), [("0.0.0.0", "chave-definida"), ("127.0.0.1", "")])
async def test_sem_exposicao_nao_ha_aviso(
    settings: Settings, caplog: pytest.LogCaptureFixture, host: str, api_key: str
) -> None:
    caplog.set_level(logging.INFO)
    app = _app(settings, APP_HOST=host, API_KEY=api_key, RUN_EMBEDDED_WORKER=False)

    async with app.router.lifespan_context(app):
        pass

    assert EXPOSED_WITHOUT_API_KEY_WARNING not in caplog.text


async def test_log_de_configuracao_mascara_segredos(
    settings: Settings, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.INFO)
    app = _app(
        settings,
        DATABASE_URL="postgresql+asyncpg://geo:senha-do-banco@127.0.0.1:1/geo",
        OPENROUTER_API_KEY="",
        API_KEY="chave-da-api",
        RUN_EMBEDDED_WORKER=False,
    )

    async with app.router.lifespan_context(app):
        pass

    config = [r.getMessage() for r in caplog.records if "configuracao" in r.getMessage()]
    assert len(config) == 1
    assert "API_KEY=***" in config[0]
    assert "geo:***@127.0.0.1:1" in config[0]
    assert "senha-do-banco" not in caplog.text
    assert "chave-da-api" not in caplog.text
