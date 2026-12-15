"""T-023.2 — o transporte stdio serve o mesmo catálogo que o HTTP (CA-023.1).

Sobe o processo de verdade (`python -m geo_analyzer.mcp_server`) e conversa por
stdin/stdout. É a única forma de provar a paridade entre os transportes: montar
o servidor em memória testaria a função, não o entrypoint que o cliente de
desktop lança.

Precisa de banco porque o entrypoint abre o runtime inteiro; as mensagens
trocadas aqui não tocam o banco.
"""

from __future__ import annotations

import asyncio
import json
import sys
from typing import Any

import pytest
from sqlalchemy.ext.asyncio import AsyncEngine

from geo_analyzer.interface.mcp.catalog import default_tools
from geo_analyzer.interface.mcp.server import SERVER_NAME
from tests.conftest import TEST_DATABASE_URL

pytestmark = pytest.mark.db

TIMEOUT_SECS = 60.0

MESSAGES = (
    {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "initialize",
        "params": {
            "protocolVersion": "2025-06-18",
            "capabilities": {},
            "clientInfo": {"name": "teste", "version": "1"},
        },
    },
    {"jsonrpc": "2.0", "method": "notifications/initialized"},
    {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
)


async def _talk(messages: tuple[dict[str, Any], ...]) -> list[dict[str, Any]]:
    """Manda as mensagens, fecha o stdin e devolve as respostas."""
    process = await asyncio.create_subprocess_exec(
        sys.executable,
        "-m",
        "geo_analyzer.mcp_server",
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
        env={
            "PATH": "/usr/bin:/bin",
            "DATABASE_URL": TEST_DATABASE_URL,
            "LOG_LEVEL": "warning",
        },
    )
    entrada = "".join(f"{json.dumps(message)}\n" for message in messages).encode()
    stdout, stderr = await asyncio.wait_for(process.communicate(entrada), timeout=TIMEOUT_SECS)
    assert process.returncode == 0, stderr.decode()
    return [json.loads(line) for line in stdout.decode().splitlines() if line.strip()]


async def test_stdio_responde_o_handshake_e_o_catalogo(db_engine: AsyncEngine) -> None:
    respostas = await _talk(MESSAGES)
    por_id = {resposta.get("id"): resposta for resposta in respostas}

    handshake = por_id[1]["result"]
    assert handshake["serverInfo"]["name"] == SERVER_NAME
    assert "proxy" in handshake["instructions"]

    nomes = [tool["name"] for tool in por_id[2]["result"]["tools"]]
    assert nomes == [spec.name for spec in default_tools(allow_simulation=False)]


async def test_stdio_nao_escreve_log_no_stdout(db_engine: AsyncEngine) -> None:
    """O stdout é o canal JSON-RPC: uma linha de log ali corrompe a sessão."""
    respostas = await _talk(MESSAGES)
    assert all("jsonrpc" in resposta for resposta in respostas)
