"""T-023.1 — o transporte HTTP do MCP ponta a ponta (CA-023.1 a CA-023.5).

Fala o protocolo de verdade: `initialize`, `notifications/initialized`,
`tools/list` e `tools/call` contra o app montado, com o lifespan de pe. E o
unico lugar que prova que as tools chegam ao cliente — os testes de unidade
chamam as funcoes, e uma funcao certa atras de um transporte quebrado nao serve
para nada.

Precisa de banco porque o lifespan abre o runtime inteiro; as tools exercitadas
aqui (`geo_guide`, `geo_analyze_text`) nao tocam o banco.
"""

from __future__ import annotations

import json
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncEngine

from geo_analyzer.main import create_app
from geo_analyzer.settings import Settings
from tests.conftest import TEST_DATABASE_URL

pytestmark = pytest.mark.db

KEY = "chave-de-teste"
HEADERS = {
    "Authorization": f"Bearer {KEY}",
    "Accept": "application/json, text/event-stream",
    "Content-Type": "application/json",
}
PROTOCOL = "2025-06-18"

RASCUNHO = (
    "# Retencao\n\nSegundo o IBGE, 70% dos leitores abandonam textos longos, "
    'disse a pesquisadora Ana Lima: "a estrutura importa".\n\n'
    "## Como medir\n\nA taxa subiu 2x depois da reescrita.\n"
)


def _payload(method: str, request_id: int | None = None, **params: Any) -> dict[str, Any]:
    body: dict[str, Any] = {"jsonrpc": "2.0", "method": method}
    if request_id is not None:
        body["id"] = request_id
    if params:
        body["params"] = params
    return body


def _decode(text: str) -> dict[str, Any]:
    """A resposta vem como JSON puro ou como um evento SSE (`data: {...}`)."""
    for line in text.splitlines():
        if line.startswith("data:"):
            return dict(json.loads(line[len("data:") :].strip()))
    return dict(json.loads(text))


class McpClient:
    """Cliente minimo do streamable HTTP, so com o que estes testes usam."""

    def __init__(self, http: AsyncClient) -> None:
        self._http = http
        self._session: str | None = None
        self.handshake: dict[str, Any] = {}

    @property
    def headers(self) -> dict[str, str]:
        if self._session is None:
            return dict(HEADERS)
        return {**HEADERS, "mcp-session-id": self._session}

    async def initialize(self) -> dict[str, Any]:
        resposta = await self._http.post(
            "/mcp",
            headers=HEADERS,
            json=_payload(
                "initialize",
                1,
                protocolVersion=PROTOCOL,
                capabilities={},
                clientInfo={"name": "teste", "version": "1"},
            ),
        )
        assert resposta.status_code == 200, resposta.text
        self._session = resposta.headers.get("mcp-session-id")
        await self._http.post(
            "/mcp", headers=self.headers, json=_payload("notifications/initialized")
        )
        self.handshake = _decode(resposta.text)
        return self.handshake

    async def call(self, method: str, request_id: int, **params: Any) -> dict[str, Any]:
        resposta = await self._http.post(
            "/mcp", headers=self.headers, json=_payload(method, request_id, **params)
        )
        assert resposta.status_code == 200, resposta.text
        return _decode(resposta.text)


@asynccontextmanager
async def session(engine: AsyncEngine) -> AsyncIterator[McpClient]:
    """Um app com lifespan de pe e uma sessao MCP ja inicializada.

    Context manager e nao fixture: o `manager.run()` do SDK abre um task group,
    e o anyio exige que ele feche na mesma task em que abriu. Em fixture de
    generator o teardown roda em outra task e o proprio anyio aborta com
    "Attempted to exit cancel scope in a different task".
    """
    settings = Settings(
        DATABASE_URL=TEST_DATABASE_URL,
        RUN_EMBEDDED_WORKER=False,
        MCP_API_KEY=KEY,
        _env_file=None,  # type: ignore[call-arg]
    )
    app = create_app(settings)
    async with app.router.lifespan_context(app):
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as http:
            client = McpClient(http)
            await client.initialize()
            yield client


async def test_initialize_entrega_nome_e_instrucoes(db_engine: AsyncEngine) -> None:
    async with session(db_engine) as mcp:
        resultado = mcp.handshake["result"]
    assert resultado["serverInfo"]["name"] == "geo-analyzer"
    assert "proxy" in resultado["instructions"]


async def test_tools_list_publica_o_catalogo(db_engine: AsyncEngine) -> None:
    async with session(db_engine) as mcp:
        tools = (await mcp.call("tools/list", 2))["result"]["tools"]
    nomes = {tool["name"] for tool in tools}
    assert "geo_guide" in nomes
    assert "geo_analyze_text" in nomes
    # Default do servidor: a tool paga fica de fora (CA-023.7).
    assert "geo_simulate_visibility" not in nomes
    guia = next(tool for tool in tools if tool["name"] == "geo_guide")
    assert guia["annotations"]["readOnlyHint"] is True
    assert guia["outputSchema"]["properties"]["summary"]


async def test_tools_call_devolve_resumo_antes_do_json(db_engine: AsyncEngine) -> None:
    """CA-023.5: o resumo e o primeiro bloco de texto da resposta."""
    async with session(db_engine) as mcp:
        resultado = (
            await mcp.call("tools/call", 3, name="geo_guide", arguments={"topic": "fluxo"})
        )["result"]
    assert resultado["content"][0]["type"] == "text"
    assert resultado["structuredContent"]["summary"] == resultado["content"][0]["text"]
    assert not resultado.get("isError")


async def test_analise_de_rascunho_vem_com_score_e_ressalva(db_engine: AsyncEngine) -> None:
    async with session(db_engine) as mcp:
        resultado = (
            await mcp.call(
                "tools/call",
                4,
                name="geo_analyze_text",
                arguments={"text": RASCUNHO, "use_llm": "nunca"},
            )
        )["result"]
    dados = resultado["structuredContent"]["data"]
    assert 0.0 <= dados["geo_score"] <= 100.0
    assert dados["score_disclaimer"]
    assert dados["criteria"]


async def test_erro_de_uso_chega_como_is_error(db_engine: AsyncEngine) -> None:
    """Recusa marcada no protocolo, com codigo e proxima acao no payload."""
    async with session(db_engine) as mcp:
        resultado = (
            await mcp.call("tools/call", 5, name="geo_get_job", arguments={"job_id": "nao-existe"})
        )["result"]
    assert resultado["isError"] is True
    assert resultado["structuredContent"]["error"] == "not_found"
    assert resultado["structuredContent"]["next_step"]


async def test_entrada_invalida_nao_derruba_a_sessao(db_engine: AsyncEngine) -> None:
    async with session(db_engine) as mcp:
        resposta = await mcp.call("tools/call", 6, name="geo_analyze_text", arguments={"text": 42})
        # A sessao continua utilizavel depois do erro.
        seguinte = await mcp.call("tools/call", 7, name="geo_guide", arguments={})
    assert "error" in resposta or resposta["result"]["isError"] is True
    assert not seguinte["result"].get("isError")
