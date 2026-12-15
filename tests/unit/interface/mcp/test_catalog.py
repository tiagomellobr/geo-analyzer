"""T-023.7 — o catalogo e a selecao por `MCP_TOOLS` (CA-023.4, CA-023.7)."""

from __future__ import annotations

import pytest

from geo_analyzer.interface.mcp.catalog import (
    BY_NAME,
    CATALOG,
    ToolClass,
    default_tools,
    select_tools,
)
from geo_analyzer.interface.mcp.guide import TOOL_COSTS
from geo_analyzer.settings import ConfigError

EXPECTED = (
    "geo_guide",
    "geo_list_criteria",
    "geo_analyze_text",
    "geo_analyze_url",
    "geo_recommendations",
    "geo_compare_texts",
    "geo_start_site_analysis",
    "geo_get_job",
    "geo_get_job_results",
    "geo_history",
    "geo_benchmark",
    "geo_simulate_visibility",
)


def test_catalogo_tem_as_doze_tools_da_v1() -> None:
    assert tuple(spec.name for spec in CATALOG) == EXPECTED


def test_toda_tool_tem_titulo_e_descricao() -> None:
    for spec in CATALOG:
        assert spec.title.strip(), spec.name
        assert len(spec.description.strip()) > 40, spec.name


def test_toda_tool_aparece_no_custo_do_guia() -> None:
    """O guia promete o custo de cada tool; uma tool nova sem custo e omissao.

    E a unica forma de o agente saber, antes de chamar, se aquilo gasta dinheiro
    ou so le o banco.
    """
    assert set(dict(TOOL_COSTS)) == set(BY_NAME)


def test_nenhuma_tool_e_destrutiva() -> None:
    """Apagar e da tela: um agente nao desfaz o que apagou."""
    assert not any(spec.annotations.destructive for spec in CATALOG)


def test_quem_grava_ou_sai_para_a_rede_nao_e_read_only() -> None:
    for spec in CATALOG:
        escreve = spec.tool_class in {ToolClass.WRITE, ToolClass.COSTLY}
        assert spec.annotations.read_only is not escreve, spec.name
    assert BY_NAME["geo_analyze_url"].annotations.open_world is True
    assert BY_NAME["geo_analyze_text"].annotations.open_world is False


def test_default_deixa_a_simulacao_de_fora() -> None:
    nomes = [spec.name for spec in default_tools(allow_simulation=False)]
    assert "geo_simulate_visibility" not in nomes
    assert len(nomes) == len(CATALOG) - 1


def test_allow_simulation_traz_a_tool_paga() -> None:
    nomes = [spec.name for spec in default_tools(allow_simulation=True)]
    assert nomes == list(EXPECTED)


def test_mcp_tools_escolhe_e_mantem_a_ordem_do_catalogo() -> None:
    escolhidas = select_tools(("geo_get_job", "geo_guide"))
    assert [spec.name for spec in escolhidas] == ["geo_guide", "geo_get_job"]


def test_mcp_tools_nao_passa_por_cima_do_consentimento_da_simulacao() -> None:
    """Pedir a tool paga pelo nome nao substitui `MCP_ALLOW_SIMULATION`."""
    assert select_tools(("geo_simulate_visibility",), allow_simulation=False) == ()
    assert len(select_tools(("geo_simulate_visibility",), allow_simulation=True)) == 1


def test_nome_desconhecido_impede_a_subida() -> None:
    with pytest.raises(ConfigError) as erro:
        select_tools(("geo_guide", "geo_reescreve_tudo"))
    mensagem = str(erro.value)
    assert "geo_reescreve_tudo" in mensagem
    assert "geo_guide" in mensagem


def test_mcp_tools_vazio_e_o_default() -> None:
    assert select_tools(()) == default_tools(allow_simulation=False)
