"""Fixtures compartilhadas.

Regra de ouro das specs: testes de dominio e de caso de uso nao tocam rede nem
banco. Quem precisa de PostgreSQL leva a marca `@pytest.mark.db` e e pulado
automaticamente quando o banco nao esta acessivel.
"""

from __future__ import annotations

import os
from collections.abc import AsyncIterator, Iterator

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from geo_analyzer.infrastructure.db.engine import create_engine
from geo_analyzer.main import create_app
from geo_analyzer.settings import Settings

TEST_DATABASE_URL = os.getenv(
    "TEST_DATABASE_URL",
    "postgresql+asyncpg://geo:geo@127.0.0.1:5433/geo_analyzer_test",
)


@pytest.fixture
def settings() -> Settings:
    """Settings de teste, sem ler o .env do desenvolvedor."""
    return Settings(
        DATABASE_URL=TEST_DATABASE_URL,
        _env_file=None,  # type: ignore[call-arg]
    )


@pytest.fixture
def app(settings: Settings) -> FastAPI:
    return create_app(settings)


@pytest.fixture
async def client(app: FastAPI) -> AsyncIterator[AsyncClient]:
    """Cliente HTTP contra o app, com o lifespan executado (sem dependencia extra)."""
    async with app.router.lifespan_context(app):
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as http_client:
            yield http_client


@pytest.fixture
async def db_engine(settings: Settings) -> AsyncIterator[AsyncEngine]:
    """Engine contra o banco de teste; pula o teste se nao houver banco."""
    engine = create_engine(settings)
    try:
        async with engine.connect() as conn:
            await conn.execute(text("SELECT 1"))
    except Exception as exc:  # noqa: BLE001
        await engine.dispose()
        pytest.skip(
            f"PostgreSQL de teste inacessivel ({exc.__class__.__name__}); rode 'make db-up'"
        )
    yield engine
    await engine.dispose()


@pytest.fixture
def anyio_backend() -> Iterator[str]:
    yield "asyncio"
