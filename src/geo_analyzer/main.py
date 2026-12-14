"""Entrypoint web do GEO Analyzer.

Monta o app, os recursos de longa duracao (`bootstrap.open_runtime`) e, com
`RUN_EMBEDDED_WORKER=true`, o worker embutido como task asyncio (CA-005.3).
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from importlib.metadata import PackageNotFoundError, version
from typing import Any

from fastapi import FastAPI
from fastapi.responses import JSONResponse
from sqlalchemy import text

from geo_analyzer.application.queries.worker_health import WorkerHealth, classify_worker
from geo_analyzer.application.use_cases.schedules import RunDueSchedulesUseCase
from geo_analyzer.bootstrap import configure_logging, log_config, open_runtime, warn_if_exposed
from geo_analyzer.domain.ports.repositories import WorkerHeartbeats
from geo_analyzer.infrastructure.http.resolver import SystemHostResolver
from geo_analyzer.infrastructure.pdf.cache import PdfCache
from geo_analyzer.interface.api import routes as api_routes
from geo_analyzer.interface.deadline import within
from geo_analyzer.interface.web import routes as web_routes
from geo_analyzer.settings import Settings, get_settings
from geo_analyzer.worker import Worker

logger = logging.getLogger(__name__)

DB_PING_TIMEOUT_SECS = 2.0


def _app_version() -> str:
    try:
        return version("geo-analyzer")
    except PackageNotFoundError:  # rodando do fonte, sem instalar
        return "0.0.0-dev"


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    """Sobe recursos de longa duracao e os derruba no shutdown."""
    settings: Settings = app.state.settings
    configure_logging(settings)
    log_config(settings, process="web")
    warn_if_exposed(settings)

    async with open_runtime(settings) as runtime:
        app.state.engine = runtime.engine
        app.state.session_factory = runtime.session_factory
        app.state.llm_gateway = runtime.llm_gateway
        app.state.model_check = runtime.model_check
        app.state.job_repository = runtime.jobs
        app.state.page_repository = runtime.pages
        app.state.schedule_repository = runtime.schedules
        app.state.rewrite_repository = runtime.rewrites
        app.state.benchmark_repository = runtime.benchmarks
        app.state.note_repository = runtime.notes
        app.state.rec_status_repository = runtime.rec_status
        app.state.activity_log = runtime.activity
        app.state.worker_heartbeats = runtime.heartbeats
        app.state.domain_locks = runtime.domain_locks
        app.state.idempotency_keys = runtime.idempotency
        app.state.analysis_runner = runtime.runner
        app.state.host_resolver = SystemHostResolver()

        worker_task: asyncio.Task[None] | None = None
        if settings.RUN_EMBEDDED_WORKER:
            worker = Worker(
                jobs=runtime.jobs,
                runner=runtime.runner,
                heartbeats=runtime.heartbeats,
                concurrency=settings.WORKER_CONCURRENCY,
                max_attempts=settings.MAX_JOB_ATTEMPTS,
                domain_locks=runtime.domain_locks,
                max_crawls_per_domain=settings.MAX_CONCURRENT_CRAWLS_PER_DOMAIN,
                scheduler=RunDueSchedulesUseCase(
                    schedules=runtime.schedules,
                    jobs=runtime.jobs,
                    weight_profile=settings.WEIGHT_PROFILE,
                    activity=runtime.activity,
                ),
            )
            app.state.worker = worker
            await worker.announce()
            worker_task = asyncio.create_task(worker.run(), name="embedded-worker")
        else:
            logger.info("RUN_EMBEDDED_WORKER=false: jobs ficam na fila ate um 'make worker' rodar")

        try:
            yield
        finally:
            if worker_task is not None:
                app.state.worker.stop()
                await asyncio.gather(worker_task, return_exceptions=True)
                app.state.worker = None


def create_app(settings: Settings | None = None) -> FastAPI:
    """Monta a aplicacao. Receber `settings` permite testar sem tocar o ambiente."""
    settings = settings or get_settings()

    app = FastAPI(
        title="GEO Analyzer",
        version=_app_version(),
        docs_url="/api/docs",
        openapi_url="/api/openapi.json",
        lifespan=lifespan,
    )
    app.state.settings = settings
    # Fora do lifespan de proposito: nao abre recurso nenhum, so aponta para o
    # diretorio, e assim as rotas de export funcionam tambem nos testes sem lifespan.
    app.state.pdf_cache = PdfCache.from_settings(settings)
    app.state.worker = None
    app.state.worker_heartbeats = None
    app.state.idempotency_keys = None
    app.state.schedule_repository = None
    app.state.rewrite_repository = None
    app.state.benchmark_repository = None
    app.state.note_repository = None
    app.state.rec_status_repository = None
    app.state.activity_log = None
    app.state.llm_gateway = None

    @app.get("/healthz", include_in_schema=False)
    async def healthz() -> JSONResponse:
        """Liveness (CA-005.7): 200 com o estado do worker; 503 sem banco.

        Publica e sem LLM. Banco e heartbeat dividem o mesmo prazo de 2s.
        """
        payload: dict[str, Any] = {
            "status": "ok",
            "version": _app_version(),
            "db": "ok",
            "worker": WorkerHealth.UNKNOWN.value,
        }
        try:
            health = await within(_probe(app), seconds=DB_PING_TIMEOUT_SECS)
        except Exception:
            payload["status"] = "error"
            payload["db"] = "error"
            return JSONResponse(payload, status_code=503)
        payload["worker"] = health.value
        return JSONResponse(payload, status_code=200)

    app.include_router(api_routes.router)
    app.include_router(web_routes.router)

    return app


async def _probe(app: FastAPI) -> WorkerHealth:
    """`SELECT 1` no banco e idade do heartbeat mais recente."""
    factory = app.state.session_factory
    async with factory() as session:
        await session.execute(text("SELECT 1"))
    heartbeats: WorkerHeartbeats = app.state.worker_heartbeats
    return classify_worker(await heartbeats.seconds_since_last_beat())


app = create_app()
