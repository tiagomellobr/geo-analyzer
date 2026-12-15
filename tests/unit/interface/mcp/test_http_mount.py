"""T-023.1/T-023.2 — a rota `/mcp` antes de qualquer sessao (CA-023.1, CA-023.2).

Sem lifespan de proposito: estes testes cobrem o que acontece **antes** de o
gerenciador de sessao existir — montar ou nao montar, autenticar e limitar. O
protocolo em si tem teste de integracao, com banco.
"""

from __future__ import annotations

import pytest
from httpx import ASGITransport, AsyncClient

from geo_analyzer.main import create_app
from geo_analyzer.settings import Settings

INITIALIZE = {
    "jsonrpc": "2.0",
    "id": 1,
    "method": "initialize",
    "params": {
        "protocolVersion": "2025-06-18",
        "capabilities": {},
        "clientInfo": {"name": "teste", "version": "1"},
    },
}
ACCEPT = "application/json, text/event-stream"


def _settings(**overrides: object) -> Settings:
    base: dict[str, object] = {
        "DATABASE_URL": "postgresql+asyncpg://geo:geo@127.0.0.1:5433/geo_analyzer_test",
        "RUN_EMBEDDED_WORKER": False,
        "_env_file": None,
    }
    return Settings(**{**base, **overrides})  # type: ignore[arg-type]


async def _client(settings: Settings) -> AsyncClient:
    app = create_app(settings)
    return AsyncClient(transport=ASGITransport(app=app), base_url="http://test")


async def test_sem_chave_e_fora_do_loopback_a_rota_nao_existe() -> None:
    """CA-023.2: nao subir e melhor do que subir aberto na rede."""
    async with await _client(_settings(APP_HOST="0.0.0.0")) as client:  # noqa: S104
        resposta = await client.post("/mcp", json=INITIALIZE)
    assert resposta.status_code == 404


async def test_mcp_enabled_false_nao_monta() -> None:
    async with await _client(_settings(MCP_ENABLED=False, MCP_API_KEY="k")) as client:
        resposta = await client.post("/mcp", json=INITIALIZE)
    assert resposta.status_code == 404


async def test_sem_chave_o_401_diz_qual_header_mandar() -> None:
    async with await _client(_settings(MCP_API_KEY="segredo")) as client:
        resposta = await client.post("/mcp", json=INITIALIZE, headers={"Accept": ACCEPT})
    assert resposta.status_code == 401
    corpo = resposta.json()
    assert corpo["error"] == "unauthorized"
    assert "Bearer" in corpo["message"]


async def test_chave_errada_tambem_e_401() -> None:
    async with await _client(_settings(MCP_API_KEY="segredo")) as client:
        resposta = await client.post(
            "/mcp", json=INITIALIZE, headers={"Authorization": "Bearer errada", "Accept": ACCEPT}
        )
    assert resposta.status_code == 401


async def test_origem_estrangeira_e_403_mesmo_com_a_chave() -> None:
    async with await _client(_settings(MCP_API_KEY="segredo")) as client:
        resposta = await client.post(
            "/mcp",
            json=INITIALIZE,
            headers={
                "Authorization": "Bearer segredo",
                "Origin": "https://site-qualquer.invalido",
                "Accept": ACCEPT,
            },
        )
    assert resposta.status_code == 403


async def test_limite_por_minuto_responde_429_com_retry_after() -> None:
    """CA-015.9 no MCP: um agente em laco nao derruba a fila do usuario."""
    async with await _client(_settings(MCP_API_KEY="segredo", MCP_RATE_LIMIT=2)) as client:
        cabecalhos = {"Authorization": "Bearer segredo", "Accept": ACCEPT}
        vistos = [
            (await client.post("/mcp", json=INITIALIZE, headers=cabecalhos)).status_code
            for _ in range(3)
        ]
    assert vistos[-1] == 429


@pytest.mark.parametrize("method", ["PUT", "PATCH"])
async def test_metodos_fora_do_transporte_sao_recusados(method: str) -> None:
    async with await _client(_settings(MCP_API_KEY="segredo")) as client:
        resposta = await client.request(method, "/mcp")
    assert resposta.status_code == 405


async def test_antes_do_lifespan_a_rota_diz_que_ainda_nao_subiu() -> None:
    """503 e a verdade: a rota existe, o gerenciador de sessao ainda nao."""
    async with await _client(_settings(MCP_API_KEY="segredo")) as client:
        resposta = await client.post(
            "/mcp", json=INITIALIZE, headers={"Authorization": "Bearer segredo", "Accept": ACCEPT}
        )
    assert resposta.status_code == 503
    assert resposta.json()["error"] == "internal_error"
