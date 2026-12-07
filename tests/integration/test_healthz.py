"""T-005.6 — `GET /healthz` (CA-005.7)."""

from __future__ import annotations

from collections.abc import AsyncIterator

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from geo_analyzer.main import create_app
from geo_analyzer.settings import Settings
from tests.builders import settings_with as _with

UNREACHABLE_DB = "postgresql+asyncpg://geo:geo@127.0.0.1:1/geo_analyzer"
"""Porta 1: conexao recusada na hora, sem esperar timeout."""


@pytest.fixture
async def clean_heartbeats(db_engine: AsyncEngine) -> AsyncIterator[None]:
    async with db_engine.begin() as conn:
        await conn.execute(text("DELETE FROM worker_heartbeats"))
    yield
    async with db_engine.begin() as conn:
        await conn.execute(text("DELETE FROM worker_heartbeats"))


async def _get_healthz(app: FastAPI) -> tuple[int, dict[str, str]]:
    async with app.router.lifespan_context(app):
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            response = await client.get("/healthz")
    return response.status_code, response.json()


async def test_banco_inacessivel_da_503() -> None:
    """CA-005.7: com o Postgres fora, 503 e `db: error` — sem depender de LLM."""
    app = create_app(
        Settings(
            DATABASE_URL=UNREACHABLE_DB,
            RUN_EMBEDDED_WORKER=False,
            _env_file=None,  # type: ignore[call-arg]
        )
    )

    status, body = await _get_healthz(app)

    assert status == 503
    assert body["status"] == "error"
    assert body["db"] == "error"
    assert body["worker"] == "unknown"
    assert set(body) == {"status", "version", "db", "worker"}


@pytest.mark.db
@pytest.mark.usefixtures("clean_heartbeats")
async def test_sem_worker_reporta_absent(settings: Settings) -> None:
    status, body = await _get_healthz(create_app(settings))

    assert status == 200
    assert body["status"] == "ok"
    assert body["db"] == "ok"
    assert body["worker"] == "absent"
    assert body["version"]


@pytest.mark.db
@pytest.mark.usefixtures("clean_heartbeats")
async def test_worker_embutido_reporta_ok(settings: Settings) -> None:
    """O worker embutido da sinal de vida ao subir (CA-005.3)."""
    embutido = _with(settings, RUN_EMBEDDED_WORKER=True)

    status, body = await _get_healthz(create_app(embutido))

    assert status == 200
    assert body["worker"] == "ok"


@pytest.mark.db
@pytest.mark.usefixtures("clean_heartbeats")
async def test_heartbeat_velho_reporta_stale(settings: Settings, db_engine: AsyncEngine) -> None:
    async with db_engine.begin() as conn:
        await conn.execute(
            text(
                "INSERT INTO worker_heartbeats (worker_id, last_seen_at) "
                "VALUES ('morto:1:abc', now() - interval '61 seconds')"
            )
        )

    status, body = await _get_healthz(create_app(settings))

    assert status == 200
    assert body["worker"] == "stale"


@pytest.mark.db
@pytest.mark.usefixtures("clean_heartbeats")
async def test_healthz_e_publico_sem_api_key(settings: Settings) -> None:
    """Rota publica: `API_KEY` definida nao a protege (a API e que exige)."""
    com_chave = _with(settings, API_KEY="segredo")

    status, _ = await _get_healthz(create_app(com_chave))

    assert status == 200
