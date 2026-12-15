"""T-023.3/T-023.4 — o que o servidor publica no `initialize` e no `tools/list`.

Este e o teste de contrato: ele le o servidor pelo SDK, como um cliente leria.
Um schema que deixasse de ser publicado — ou uma tool que perdesse a anotacao de
escrita — passaria despercebido em qualquer teste que chamasse a funcao direto.
"""

from __future__ import annotations

import anyio
import pytest

from geo_analyzer.domain.criteria.score import PROXY_LABEL
from geo_analyzer.interface.mcp.catalog import BY_NAME, CATALOG
from geo_analyzer.interface.mcp.context import McpContext
from geo_analyzer.interface.mcp.server import (
    INSTRUCTIONS,
    SERVER_NAME,
    build_server,
    to_tool_annotations,
)

MAX_INSTRUCTION_LINES = 15


@pytest.fixture
def published(mcp_ctx: McpContext) -> dict[str, object]:
    server = build_server(mcp_ctx)
    tools = anyio.run(server.list_tools)
    return {tool.name: tool for tool in tools}


def test_instrucoes_cabem_no_contexto_de_toda_conversa() -> None:
    assert len(INSTRUCTIONS.splitlines()) <= MAX_INSTRUCTION_LINES


def test_instrucoes_dizem_que_o_score_e_proxy() -> None:
    """CA-023.3: a ressalva nao pode depender de o agente chamar `geo_guide`."""
    assert PROXY_LABEL in INSTRUCTIONS
    assert "geo_guide" in INSTRUCTIONS


def test_nome_do_servidor_e_estavel() -> None:
    """E o que o usuario escreve no `claude_desktop_config.json`."""
    assert SERVER_NAME == "geo-analyzer"


def test_publica_todas_as_tools_do_catalogo(published: dict[str, object]) -> None:
    assert set(published) == {spec.name for spec in CATALOG}


def test_cada_tool_publica_schema_de_entrada_e_de_saida(
    published: dict[str, object],
) -> None:
    for spec in CATALOG:
        tool = published[spec.name]
        assert tool.description == spec.description  # type: ignore[attr-defined]
        assert tool.title == spec.title  # type: ignore[attr-defined]
        entrada = tool.input_schema  # type: ignore[attr-defined]
        assert entrada["type"] == "object"
        saida = tool.output_schema  # type: ignore[attr-defined]
        assert saida is not None, spec.name
        # O envelope e o mesmo para todas: resumo, dados, erro e proximo passo.
        assert "summary" in saida["properties"], spec.name
        assert "next_step" in saida["properties"], spec.name


def test_adaptador_preserva_a_assinatura_da_tool(published: dict[str, object]) -> None:
    """Sem isso o `inputSchema` publicado seria `(*args, **kwargs)`."""
    resultados = published["geo_get_job_results"]
    propriedades = resultados.input_schema["properties"]  # type: ignore[attr-defined]
    assert {"job_id", "offset", "limit", "max_score"} <= set(propriedades)
    assert resultados.input_schema["required"] == ["job_id"]  # type: ignore[attr-defined]


def test_anotacoes_chegam_ao_protocolo(published: dict[str, object]) -> None:
    escrita = published["geo_start_site_analysis"].annotations  # type: ignore[attr-defined]
    assert escrita.read_only_hint is False
    assert escrita.open_world_hint is True
    assert escrita.destructive_hint is False
    leitura = published["geo_guide"].annotations  # type: ignore[attr-defined]
    assert leitura.read_only_hint is True
    assert leitura.idempotent_hint is True


def test_titulo_vai_junto_na_anotacao() -> None:
    spec = BY_NAME["geo_analyze_text"]
    assert to_tool_annotations(spec.annotations, title=spec.title).title == spec.title


def test_servidor_pode_subir_com_um_subconjunto(mcp_ctx: McpContext) -> None:
    server = build_server(mcp_ctx, (BY_NAME["geo_guide"],))
    assert [tool.name for tool in anyio.run(server.list_tools)] == ["geo_guide"]
