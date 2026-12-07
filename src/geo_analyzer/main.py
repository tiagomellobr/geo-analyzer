"""Entrypoint web do GEO Analyzer.

Monta o app, os recursos de longa duracao (engine do banco e gateway de LLM) e
as rotas da Fase 1. O /healthz completo (versao, worker) e a Fase 5 (T-005.6).

Na Fase 1 o job roda no proprio processo, via `BackgroundTasks`: a fila com
worker dedicado e a Fase 11 (SPEC-011).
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

from geo_analyzer.infrastructure.db.engine import create_engine, create_session_factory
from geo_analyzer.infrastructure.db.repositories import SqlJobRepository, SqlPageRepository
from geo_analyzer.infrastructure.http.resolver import SystemHostResolver
from geo_analyzer.infrastructure.llm.availability import ModelCheck, check_model
from geo_analyzer.infrastructure.llm.factory import build_llm_gateway
from geo_analyzer.infrastructure.llm.openrouter import OpenRouterGateway
from geo_analyzer.infrastructure.pdf.cache import PdfCache
from geo_analyzer.interface.api import routes as api_routes
from geo_analyzer.interface.runner import AnalysisRunner
from geo_analyzer.interface.web import routes as web_routes
from geo_analyzer.settings import Settings, get_settings

logger = logging.getLogger(__name__)

DB_PING_TIMEOUT_SECS = 2.0
MODEL_CHECK_TIMEOUT_SECS = 10.0


def _app_version() -> str:
    try:
        return version("geo-analyzer")
    except PackageNotFoundError:  # rodando do fonte, sem instalar
        return "0.0.0-dev"


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    """Sobe recursos de longa duracao e os derruba no shutdown."""
    settings: Settings = app.state.settings
    engine = create_engine(settings)
    app.state.engine = engine
    session_factory = create_session_factory(engine)
    app.state.session_factory = session_factory

    http_gateway, llm_gateway = build_llm_gateway(settings, session_factory=session_factory)
    app.state.llm_gateway = llm_gateway
    model_check = await _check_model(http_gateway)
    app.state.model_check = model_check

    jobs = SqlJobRepository(session_factory)
    pages = SqlPageRepository(session_factory)
    app.state.job_repository = jobs
    app.state.page_repository = pages
    # CA-002.3: modelo inutilizavel significa modo heuristico de verdade. Deixar
    # o gateway ligado custaria 4 chamadas fadadas ao erro por pagina analisada.
    app.state.analysis_runner = AnalysisRunner(
        settings=settings,
        jobs=jobs,
        pages=pages,
        llm=llm_gateway,
        llm_disabled_warning=_llm_disabled_warning(model_check),
    )
    app.state.host_resolver = SystemHostResolver()

    try:
        yield
    finally:
        await http_gateway.aclose()
        await engine.dispose()


def _llm_disabled_warning(check: ModelCheck) -> str | None:
    """Motivo para desligar a IA, ou None quando vale tentar usa-la.

    Chave ausente nao entra aqui: nesse caso o proprio gateway se declara
    desabilitado e o aviso padrao da CA-002.2 ja e o correto.
    """
    if check.checked and check.available is False:
        return f"Análise de IA desabilitada: {check.detail}"
    return None


async def _check_model(http_gateway: OpenRouterGateway) -> ModelCheck:
    """Verificacao do modelo na subida (CA-002.3). Nunca aborta o boot."""
    try:
        return await asyncio.wait_for(check_model(http_gateway), timeout=MODEL_CHECK_TIMEOUT_SECS)
    except Exception as exc:  # noqa: BLE001 - boot nao falha por verificacao de modelo
        detail = f"verificacao do modelo nao concluiu: {exc.__class__.__name__}"
        logger.warning("%s; o app segue no ar em modo heuristico se as chamadas falharem", detail)
        return ModelCheck(model=http_gateway.model, checked=True, available=None, detail=detail)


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

    @app.get("/healthz", include_in_schema=False)
    async def healthz() -> JSONResponse:
        """Liveness. 503 se o banco estiver inacessivel (CA-005.7)."""
        payload: dict[str, Any] = {
            "status": "ok",
            "version": _app_version(),
            "db": "ok",
        }
        try:
            await asyncio.wait_for(_ping_db(app), timeout=DB_PING_TIMEOUT_SECS)
        except Exception:
            payload["status"] = "error"
            payload["db"] = "error"
            return JSONResponse(payload, status_code=503)
        return JSONResponse(payload, status_code=200)

    app.include_router(api_routes.router)
    app.include_router(web_routes.router)

    return app


async def _ping_db(app: FastAPI) -> None:
    factory = app.state.session_factory
    async with factory() as session:
        await session.execute(text("SELECT 1"))


app = create_app()
