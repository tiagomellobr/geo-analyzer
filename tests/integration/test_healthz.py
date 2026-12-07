"""T-000.7 — smoke test: o app sobe e responde."""

from __future__ import annotations

import pytest
from httpx import AsyncClient


async def test_healthz_responde(client: AsyncClient) -> None:
    """Sem banco acessivel o healthz retorna 503; com banco, 200 (CA-005.7)."""
    response = await client.get("/healthz")

    assert response.status_code in (200, 503)
    body = response.json()
    assert set(body) == {"status", "version", "db"}
    assert body["version"]
    if response.status_code == 200:
        assert body == {"status": "ok", "version": body["version"], "db": "ok"}
    else:
        assert body["status"] == "error"
        assert body["db"] == "error"


@pytest.mark.db
async def test_healthz_ok_com_banco(client: AsyncClient, db_engine: object) -> None:
    """Com PostgreSQL acessivel, o healthz precisa responder 200."""
    response = await client.get("/healthz")

    assert response.status_code == 200
    assert response.json()["db"] == "ok"
