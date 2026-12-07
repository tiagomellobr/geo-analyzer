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

from geo_analyzer.infrastructure.db import models as _models  # noqa: F401 - registra as tabelas
from geo_analyzer.infrastructure.db.base import Base
from geo_analyzer.infrastructure.db.engine import create_engine
from geo_analyzer.main import create_app
from geo_analyzer.settings import Settings

TEST_DATABASE_URL = os.getenv(
    "TEST_DATABASE_URL",
    "postgresql+asyncpg://geo:geo@127.0.0.1:5433/geo_analyzer_test",
)


@pytest.fixture
def settings() -> Settings:
    """Settings de teste, sem ler o .env do desenvolvedor.

    Worker embutido desligado: um teste que sobe o lifespan nao deve ter uma
    task consumindo a fila do banco de teste por baixo dele. Os testes do
    worker embutido ligam explicitamente.
    """
    return Settings(
        DATABASE_URL=TEST_DATABASE_URL,
        RUN_EMBEDDED_WORKER=False,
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


_schema_ready = False
"""O schema do banco de teste e recriado uma vez por processo de pytest."""


@pytest.fixture
async def db_engine(settings: Settings) -> AsyncIterator[AsyncEngine]:
    """Engine contra o banco de teste; pula o teste se nao houver banco.

    Na primeira vez em cada execucao, apaga e recria as tabelas a partir dos
    modelos. `create(checkfirst=True)` nao basta: uma tabela que ja existe nao
    ganha a coluna nova de uma migracao (ex.: `pages.llm_summary`, Fase 4), e o
    teste quebraria por schema velho, nao por codigo errado. Os modelos sao a
    mesma fonte das migracoes (`alembic check` garante), e o banco `_test` e
    descartavel por definicao.
    """
    global _schema_ready
    engine = create_engine(settings)
    try:
        async with engine.connect() as conn:
            await conn.execute(text("SELECT 1"))
    except Exception as exc:  # noqa: BLE001
        await engine.dispose()
        pytest.skip(
            f"PostgreSQL de teste inacessivel ({exc.__class__.__name__}); rode 'make db-up'"
        )
    if not _schema_ready:
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.drop_all)
            await conn.run_sync(Base.metadata.create_all)
        _schema_ready = True
    yield engine
    await engine.dispose()


@pytest.fixture
def anyio_backend() -> Iterator[str]:
    yield "asyncio"
