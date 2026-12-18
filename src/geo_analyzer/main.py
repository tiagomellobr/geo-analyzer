"""Entrypoint web do GEO Analyzer.

Monta o app, os recursos de longa duracao (`bootstrap.open_runtime`) e, com
`RUN_EMBEDDED_WORKER=true`, o worker embutido como task asyncio (CA-005.3).
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import AsyncIterator
from contextlib import AsyncExitStack, asynccontextmanager
from typing import Any

from fastapi import FastAPI, HTTPException
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from sqlalchemy import text
from starlette.requests import Request
from starlette.responses import Response
from starlette.routing import Route

from geo_analyzer.application.queries.worker_health import WorkerHealth, classify_worker
from geo_analyzer.application.use_cases.schedules import RunDueSchedulesUseCase
from geo_analyzer.bootstrap import configure_logging, log_config, open_runtime, warn_if_exposed
from geo_analyzer.domain.ports.repositories import WorkerHeartbeats
from geo_analyzer.infrastructure.http.resolver import SystemHostResolver
from geo_analyzer.infrastructure.http.robots import RobotsGate
from geo_analyzer.infrastructure.maintenance.cleanup import MaintenanceScheduler
from geo_analyzer.infrastructure.pdf.cache import PdfCache
from geo_analyzer.interface.api import routes as api_routes
from geo_analyzer.interface.api import v1 as api_v1
from geo_analyzer.interface.api.errors import (
    API_PREFIX,
    API_VERSION,
    API_VERSION_HEADER,
    ApiError,
    handle_api_error,
    handle_http_exception,
    handle_unexpected_error,
    handle_validation_error,
)
from geo_analyzer.interface.api.ratelimit import SlidingWindowLimiter
from geo_analyzer.interface.deadline import within
from geo_analyzer.interface.mcp import asgi as mcp_asgi
from geo_analyzer.interface.mcp.catalog import select_tools
from geo_analyzer.interface.mcp.runtime import open_context as open_mcp_context
from geo_analyzer.interface.observability import http_metrics_middleware
from geo_analyzer.interface.observability import router as metrics_router
from geo_analyzer.interface.secret_reveal import OneShotSecrets
from geo_analyzer.interface.web import routes as web_routes
from geo_analyzer.observability import tracing
from geo_analyzer.settings import MCP_SDK_MISSING, ConfigError, Settings, get_settings
from geo_analyzer.version import app_version as _app_version
from geo_analyzer.worker import Worker

logger = logging.getLogger(__name__)

DB_PING_TIMEOUT_SECS = 2.0


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    """Sobe recursos de longa duracao e os derruba no shutdown."""
    settings: Settings = app.state.settings
    configure_logging(settings)
    log_config(settings, process="web")
    warn_if_exposed(settings)

    async with AsyncExitStack() as stack:
        runtime = await stack.enter_async_context(open_runtime(settings))
        # Depois do runtime: o tracing instrumenta o app e o engine, e os dois
        # precisam existir. Sem `OTLP_ENDPOINT` a chamada nao faz nada (CA-019.2).
        tracing.configure_tracing(settings, app=app, engine=runtime.engine)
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
        app.state.webhook_repository = runtime.webhooks
        app.state.webhook_dispatcher = runtime.dispatcher
        app.state.analysis_runner = runtime.runner
        app.state.system_stats = runtime.stats
        app.state.simulation_repository = runtime.simulations
        app.state.host_resolver = SystemHostResolver()
        # CA-006.6: a pagina incluida a mao passa pelo mesmo `robots.txt` que a
        # descoberta aplica. O gate tem cliente proprio e e fechado no shutdown.
        robots = RobotsGate(settings)
        stack.push_async_callback(robots.aclose)
        app.state.robots_policy = robots

        # CA-023.1: o transporte HTTP do MCP vive dentro da web. Sobe depois do
        # runtime porque as tools usam os mesmos repositorios, e so sobe quando a
        # configuracao permite (chave definida, ou host de loopback).
        if settings.mcp_http_enabled:
            await stack.enter_async_context(_open_mcp(app, settings, runtime))
        elif settings.MCP_ENABLED:
            logger.warning("MCP HTTP nao montado: %s", settings.mcp_disabled_reason)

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
                dispatcher=runtime.dispatcher,
                maintenance=MaintenanceScheduler(runtime.session_factory, settings=settings),
                simulations=runtime.simulations,
                simulation_runner=runtime.simulation_runner,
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
    # CA-015.9: a janela deslizante vive no app, e nao em modulo, para que dois
    # apps na mesma execucao de teste nao dividam o mesmo contador.
    app.state.api_rate_limiter = SlidingWindowLimiter(limit=settings.API_RATE_LIMIT)
    # CA-016.1: o segredo de um webhook novo e exibido uma unica vez, na tela
    # seguinte ao POST. O deposito fica no app porque nao ha sessao.
    app.state.webhook_secret_reveal = OneShotSecrets()
    # Fora do lifespan de proposito: nao abre recurso nenhum, so aponta para o
    # diretorio, e assim as rotas de export funcionam tambem nos testes sem lifespan.
    app.state.pdf_cache = PdfCache.from_settings(settings)
    app.state.worker = None
    app.state.engine = None
    app.state.system_stats = None
    app.state.worker_heartbeats = None
    app.state.idempotency_keys = None
    app.state.schedule_repository = None
    app.state.rewrite_repository = None
    app.state.benchmark_repository = None
    app.state.note_repository = None
    app.state.rec_status_repository = None
    app.state.activity_log = None
    app.state.llm_gateway = None
    app.state.webhook_repository = None
    app.state.webhook_dispatcher = None
    app.state.simulation_repository = None
    app.state.mcp_manager = None
    app.state.mcp_rate_limiter = None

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

    # CA-015.7: os handlers agem so sobre `/api/v1` (eles mesmos conferem o
    # caminho); as rotas HTML seguem com o tratamento default do FastAPI.
    app.add_exception_handler(ApiError, handle_api_error)
    app.add_exception_handler(HTTPException, handle_http_exception)
    app.add_exception_handler(RequestValidationError, handle_validation_error)
    app.add_exception_handler(Exception, handle_unexpected_error)

    @app.middleware("http")
    async def _api_version_header(request: Request, call_next: Any) -> Response:
        """CA-015.8: toda resposta de `/api/v1` carimba `X-API-Version: 1`.

        Em middleware, e nao em cada rota: o carimbo vale tambem para as
        respostas que o FastAPI gera sozinho (erro de validacao, 405) e para as
        futuras rotas da v1, sem que ninguem precise lembrar dele.
        """
        response: Response = await call_next(request)
        if request.url.path.startswith(API_PREFIX):
            response.headers[API_VERSION_HEADER] = API_VERSION
        return response

    app.middleware("http")(http_metrics_middleware)

    if settings.mcp_http_enabled:
        # CA-023.1/CA-023.2: `Route` exato e nao `mount`, porque um mount
        # redireciona `/mcp` para `/mcp/` com 307 e clientes de MCP nao
        # reenviam o corpo do POST depois do redirecionamento. A rota so existe
        # quando a configuracao permite: sem chave, o caminho responde 404, que
        # e a resposta honesta de um transporte que nao esta no ar.
        app.state.mcp_rate_limiter = SlidingWindowLimiter(limit=settings.MCP_RATE_LIMIT)
        app.router.routes.append(
            Route(
                mcp_asgi.MCP_PATH,
                endpoint=mcp_asgi.McpEndpoint(
                    manager=lambda: app.state.mcp_manager,
                    settings=settings,
                    limiter=app.state.mcp_rate_limiter,
                ),
                methods=mcp_asgi.MCP_METHODS,
                name="mcp",
            )
        )

    app.include_router(metrics_router)
    app.include_router(api_v1.router)
    app.include_router(api_routes.router)
    app.include_router(web_routes.router)

    return app


class _StateQueue:
    """Acorda o worker embutido, se houver um, olhando `app.state` na hora.

    Lido a cada chamada, e nao capturado na subida: o MCP monta antes de o
    worker existir (e continua montado quando ele nao existe), e guardar `None`
    deixaria toda analise iniciada pelo agente esperando o proximo poll.
    """

    def __init__(self, app: FastAPI) -> None:
        self._app = app

    def notify(self) -> None:
        worker = getattr(self._app.state, "worker", None)
        if worker is not None:
            worker.notify()


@asynccontextmanager
async def _open_mcp(app: FastAPI, settings: Settings, runtime: Any) -> AsyncIterator[None]:
    """Sobe o servidor MCP e o gerenciador de sessao do transporte HTTP.

    `manager.run()` precisa estar ativo enquanto o processo atende: e ele quem
    mantem as sessoes e as tasks de leitura de cada stream. Fora do lifespan o
    primeiro `POST /mcp` falharia com "Task group is not initialized".
    """
    # Import tardio: `server.py` e o unico modulo que toca o SDK do MCP, que e
    # um extra. Importado no topo, quem instalou so o basico nao subiria nem a
    # tela (CA-023.1).
    try:
        from geo_analyzer.interface.mcp.server import build_server as build_mcp_server
    except ModuleNotFoundError as exc:  # pragma: no cover - depende do ambiente
        raise ConfigError(MCP_SDK_MISSING) from exc

    async with open_mcp_context(runtime, queue=_StateQueue(app)) as ctx:
        specs = select_tools(
            settings.mcp_tool_names,
            allow_simulation=settings.MCP_ALLOW_SIMULATION,
        )
        manager = mcp_asgi.build_manager(build_mcp_server(ctx, specs))
        async with manager.run():
            app.state.mcp_manager = manager
            logger.info(
                "MCP HTTP montado em %s com %d tools: %s",
                mcp_asgi.MCP_PATH,
                len(specs),
                ", ".join(spec.name for spec in specs),
            )
            try:
                yield
            finally:
                app.state.mcp_manager = None


async def _probe(app: FastAPI) -> WorkerHealth:
    """`SELECT 1` no banco e idade do heartbeat mais recente."""
    factory = app.state.session_factory
    async with factory() as session:
        await session.execute(text("SELECT 1"))
    heartbeats: WorkerHeartbeats = app.state.worker_heartbeats
    return classify_worker(await heartbeats.seconds_since_last_beat())


app = create_app()
