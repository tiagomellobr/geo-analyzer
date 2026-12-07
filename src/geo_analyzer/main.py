"""Entrypoint web do GEO Analyzer.

Fase 0: apenas o esqueleto do app e o health check minimo. As rotas de analise
entram na Fase 1; o /healthz completo (versao, worker) na Fase 5 (T-005.6).
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from importlib.metadata import PackageNotFoundError, version
from typing import Any

from fastapi import FastAPI
from fastapi.responses import JSONResponse
from sqlalchemy import text

from geo_analyzer.infrastructure.db.engine import create_engine, create_session_factory
from geo_analyzer.settings import Settings, get_settings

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
    engine = create_engine(settings)
    app.state.engine = engine
    app.state.session_factory = create_session_factory(engine)
    try:
        yield
    finally:
        await engine.dispose()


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

    return app


async def _ping_db(app: FastAPI) -> None:
    factory = app.state.session_factory
    async with factory() as session:
        await session.execute(text("SELECT 1"))


app = create_app()
