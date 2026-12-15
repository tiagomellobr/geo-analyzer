"""T-024.10 — a borda continua honesta sem depender de revisao (CA-024.10).

Dois contratos: o numero da tool e o numero da tela (nenhum criterio foi
reimplementado aqui), e toda saida com score carrega o rotulo de proxy.
"""

from __future__ import annotations

import pytest

from geo_analyzer.application.use_cases.evaluate_page import EvaluatePageUseCase
from geo_analyzer.domain.criteria.catalog import CATALOG as CRITERIA
from geo_analyzer.domain.criteria.score import PROXY_LABEL, SCORE_TYPE
from geo_analyzer.infrastructure.http.extractor import extract
from geo_analyzer.interface.mcp.catalog import CATALOG
from geo_analyzer.interface.mcp.context import McpContext
from geo_analyzer.interface.mcp.tools.analysis import build_analyze_text, build_compare_texts
from geo_analyzer.interface.mcp.tools.instructions import build_list_criteria

HTML = (
    "<html><head><title>Retencao</title>"
    '<meta name="description" content="Como medir retencao de leitores no blog de conteudo">'
    "</head><body><h1>Retencao</h1>"
    "<p>Segundo o IBGE, 70% dos leitores abandonam textos longos.</p>"
    "<h2>Como medir</h2><p>A taxa subiu 2x depois da reescrita, de 18% para 36%.</p>"
    '<p><a href="https://ibge.gov.br/estudo">estudo</a></p></body></html>'
)

SCORE_CARRIERS = ("AnalysisData", "CompareData", "JobResultsData", "HistoryData")
"""Modelos que publicam score e por isso precisam do rotulo (CA-001.5b)."""


async def test_tool_e_tela_dao_o_mesmo_numero(mcp_ctx: McpContext) -> None:
    """O pior bug possivel aqui seria o agente ver um score diferente do seu."""
    content = extract(HTML, url="https://exemplo.com.br/post")
    esperado = await EvaluatePageUseCase(None, profile="geral").execute(content, profile="geral")

    envelope = await build_analyze_text(mcp_ctx)(
        text=HTML, format="html", url="https://exemplo.com.br/post", use_llm="nunca"
    )
    assert envelope.data is not None
    assert envelope.data.geo_score == pytest.approx(esperado.score.value, abs=0.05)


@pytest.mark.parametrize("model_name", SCORE_CARRIERS)
def test_todo_payload_com_score_declara_o_proxy(model_name: str) -> None:
    from geo_analyzer.interface.mcp import schemas

    campos = getattr(schemas, model_name).model_fields
    assert campos["score_type"].default == SCORE_TYPE
    assert campos["score_disclaimer"].default == PROXY_LABEL


async def test_analise_carrega_o_disclaimer_na_resposta(mcp_ctx: McpContext) -> None:
    envelope = await build_analyze_text(mcp_ctx)(text=HTML, format="html", use_llm="nunca")
    assert envelope.data is not None
    assert envelope.data.score_disclaimer == PROXY_LABEL
    assert envelope.data.score_type == SCORE_TYPE


async def test_comparacao_tambem_carrega(mcp_ctx: McpContext) -> None:
    envelope = await build_compare_texts(mcp_ctx)(
        before="Um texto curto.", after="Outro texto curto.", format="plain", use_llm="nunca"
    )
    assert envelope.data is not None
    assert envelope.data.score_disclaimer == PROXY_LABEL


async def test_informativos_ficam_fora_do_score(mcp_ctx: McpContext) -> None:
    """CA-001.4: heuristica de SEO informa, nao pontua."""
    envelope = await build_analyze_text(mcp_ctx)(text=HTML, format="html", use_llm="nunca")
    assert envelope.data is not None
    assert envelope.data.informative
    for item in envelope.data.informative:
        assert item.in_score is False
        assert item.weight is None


async def test_list_criteria_marca_os_informativos(mcp_ctx: McpContext) -> None:
    envelope = await build_list_criteria(mcp_ctx)(weight_profile="geral")
    assert envelope.data is not None
    pontuaveis = [item for item in envelope.data.criteria if item.in_score]
    informativos = [item for item in envelope.data.criteria if item.kind == "informativo"]
    assert len(pontuaveis) == 8
    assert len(informativos) == 4
    assert all(item.weight is None for item in informativos)
    assert all(item.weight is not None for item in pontuaveis)
    assert len(envelope.data.criteria) == len(CRITERIA)


async def test_list_criteria_traz_os_cinco_perfis(mcp_ctx: McpContext) -> None:
    envelope = await build_list_criteria(mcp_ctx)()
    assert envelope.data is not None
    assert len(envelope.data.profiles) == 5


def test_toda_tool_do_catalogo_esta_no_guia() -> None:
    """Tool fora do guia e tool que o agente usa sem saber o que ela custa."""
    from geo_analyzer.interface.mcp.guide import TOOL_COSTS

    assert {spec.name for spec in CATALOG} == set(dict(TOOL_COSTS))
