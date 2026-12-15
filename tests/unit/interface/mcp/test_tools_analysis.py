"""T-024.3 a T-024.6 — as tools de analise (CA-024.3 a CA-024.6).

Sem rede, sem banco e sem LLM: `use_llm="nunca"` nos casos em que o teste cobra
numero, porque os quatro criterios subjetivos sairiam de um gateway que nao
existe aqui.
"""

from __future__ import annotations

import dataclasses

import pytest

from geo_analyzer.application.use_cases.evaluate_page import EvaluatePageUseCase
from geo_analyzer.domain.entities.criterion import CriterionName
from geo_analyzer.domain.ports.fetcher import FetchedPage
from geo_analyzer.infrastructure.http.extractor import extract
from geo_analyzer.interface.mcp.context import McpContext
from geo_analyzer.interface.mcp.envelope import INVALID_REQUEST, McpToolError
from geo_analyzer.interface.mcp.tools.analysis import (
    build_analyze_text,
    build_analyze_url,
    build_compare_texts,
    build_recommendations_tool,
)
from tests.doubles import InMemoryPageRepository

RASCUNHO = (
    "# Retencao de leitores\n\n"
    'Segundo o [IBGE](https://ibge.gov.br/estudo), "70% dos leitores abandonam textos longos", '
    "disse a pesquisadora Ana Lima.\n\n"
    "## O que muda\n\n"
    "A taxa de retencao cresceu 2x apos a reescrita, de 18% para 36%.\n\n"
    "- Paragrafos curtos ajudam\n"
    "- Subtitulos orientam a leitura\n"
)

TEXTO_SIMPLES = "Um paragrafo sem titulo, sem link e sem numero nenhum para medir."


async def test_analyze_text_pontua_um_rascunho(mcp_ctx: McpContext) -> None:
    envelope = await build_analyze_text(mcp_ctx)(text=RASCUNHO, use_llm="nunca")
    assert envelope.error is None
    assert envelope.data is not None
    assert 0.0 <= envelope.data.geo_score <= 100.0
    assert envelope.summary


async def test_analyze_text_nao_grava_nada(
    mcp_ctx: McpContext, pages: InMemoryPageRepository
) -> None:
    """A analise de rascunho nao vira job nem pagina (restricao da SPEC-023)."""
    await build_analyze_text(mcp_ctx)(text=RASCUNHO, use_llm="nunca")
    assert pages.pages == {}
    assert mcp_ctx.jobs.jobs == {}  # type: ignore[attr-defined]


async def test_texto_vazio_e_recusado_com_proximo_passo(mcp_ctx: McpContext) -> None:
    with pytest.raises(McpToolError) as erro:
        await build_analyze_text(mcp_ctx)(text="   ", use_llm="nunca")
    assert erro.value.code == INVALID_REQUEST
    assert erro.value.next_step


async def test_texto_puro_declara_o_que_nao_da_para_medir(mcp_ctx: McpContext) -> None:
    """Texto sem HTML nao tem metadados; pontuar zero seria inventar reprovacao."""
    envelope = await build_analyze_text(mcp_ctx)(
        text=TEXTO_SIMPLES, format="plain", use_llm="nunca"
    )
    assert envelope.data is not None
    nao_medidos = {item.name for item in envelope.data.not_measurable}
    assert CriterionName.METADATA_QUALITY.value in nao_medidos
    assert CriterionName.SCHEMA_MARKUP.value in nao_medidos
    for item in envelope.data.not_measurable:
        assert item.reason, item.name


async def test_criterio_nao_medido_fica_fora_dos_pesos(mcp_ctx: McpContext) -> None:
    """Ele nao pode derrubar o score de um texto que nao tinha como atende-lo."""
    envelope = await build_analyze_text(mcp_ctx)(
        text=TEXTO_SIMPLES, format="plain", use_llm="nunca"
    )
    assert envelope.data is not None
    medidos = {criterio.name for criterio in envelope.data.criteria if criterio.in_score}
    nao_medidos = {item.name for item in envelope.data.not_measurable}
    assert not (medidos & nao_medidos)


async def test_texto_acima_do_teto_volta_truncado_e_avisado(mcp_ctx: McpContext) -> None:
    apertado = dataclasses.replace(
        mcp_ctx, settings=mcp_ctx.settings.model_copy(update={"MCP_MAX_TEXT_CHARS": 200})
    )
    envelope = await build_analyze_text(apertado)(text=RASCUNHO * 20, use_llm="nunca")
    assert envelope.data is not None
    assert envelope.data.truncated is True
    assert any(
        "truncad" in aviso.lower() or "corte" in aviso.lower() for aviso in envelope.warnings
    )


async def test_analyze_url_usa_a_pagina_baixada(
    mcp_ctx: McpContext, fetched: dict[str, FetchedPage]
) -> None:
    html = (
        "<html><head><title>Retencao</title>"
        '<meta name="description" content="Como medir retencao de leitores no blog">'
        "</head><body><h1>Retencao</h1><p>Segundo o IBGE, 70% abandonam textos longos.</p>"
        '<p><a href="https://ibge.gov.br/estudo">estudo</a></p></body></html>'
    )
    fetched["https://exemplo.com.br/post"] = FetchedPage(
        url="https://exemplo.com.br/post",
        content=extract(html, url="https://exemplo.com.br/post"),
        error=None,
    )
    envelope = await build_analyze_url(mcp_ctx)(url="https://exemplo.com.br/post", use_llm="nunca")
    assert envelope.error is None
    assert envelope.data is not None
    assert envelope.data.url == "https://exemplo.com.br/post"


async def test_analyze_url_recusa_url_invalida(mcp_ctx: McpContext) -> None:
    with pytest.raises(McpToolError) as erro:
        await build_analyze_url(mcp_ctx)(url="nao-e-url")
    assert erro.value.code == INVALID_REQUEST


async def test_recommendations_ordena_por_impacto(mcp_ctx: McpContext) -> None:
    envelope = await build_recommendations_tool(mcp_ctx)(
        text=TEXTO_SIMPLES, format="plain", use_llm="nunca"
    )
    assert envelope.data is not None
    impactos = [item.impact_points for item in envelope.data.recommendations]
    assert impactos == sorted(impactos, reverse=True)


async def test_recommendations_sem_entrada_diz_o_que_mandar(mcp_ctx: McpContext) -> None:
    with pytest.raises(McpToolError) as erro:
        await build_recommendations_tool(mcp_ctx)()
    assert erro.value.code == INVALID_REQUEST
    assert "text" in erro.value.message


async def test_recommendations_avisa_quando_o_rank_ja_e_bom(mcp_ctx: McpContext) -> None:
    """Tabela 2 do paper: nas posicoes 1 e 2 otimizar pode custar visibilidade."""
    envelope = await build_recommendations_tool(mcp_ctx)(
        text=RASCUNHO, current_rank=1, use_llm="nunca"
    )
    assert envelope.data is not None
    assert envelope.data.rank_warning
    assert envelope.data.current_rank == 1


async def test_compare_mostra_delta_por_criterio(mcp_ctx: McpContext) -> None:
    envelope = await build_compare_texts(mcp_ctx)(
        before=TEXTO_SIMPLES, after=RASCUNHO, format="markdown", use_llm="nunca"
    )
    assert envelope.data is not None
    assert envelope.data.after_score >= envelope.data.before_score
    assert envelope.data.delta == pytest.approx(
        envelope.data.after_score - envelope.data.before_score, abs=0.05
    )
    assert envelope.data.by_criterion


async def test_compare_denuncia_fato_nao_verificavel(mcp_ctx: McpContext) -> None:
    """CA-008.5: numero que aparece do nada e sinalizado antes do score."""
    envelope = await build_compare_texts(mcp_ctx)(
        before="Nosso blog cresceu no ultimo ano.",
        after='Nosso blog cresceu 437% no ultimo ano, segundo a "Pesquisa Interna 2024".',
        format="plain",
        use_llm="nunca",
    )
    assert envelope.data is not None
    assert envelope.data.unverified_additions
    assert any("437" in fato.value for fato in envelope.data.unverified_additions)


async def test_compare_exige_as_duas_versoes(mcp_ctx: McpContext) -> None:
    with pytest.raises(McpToolError):
        await build_compare_texts(mcp_ctx)(before=RASCUNHO, after="  ")


class StubRobots:
    """`RobotsPolicy` com veredito fixo."""

    def __init__(self, *, allowed: bool) -> None:
        self._allowed = allowed
        self.asked: list[str] = []

    async def allows(self, url: str) -> bool:
        self.asked.append(url)
        return self._allowed


async def test_analyze_url_respeita_o_robots_txt(
    mcp_ctx: McpContext, fetched: dict[str, FetchedPage]
) -> None:
    """CA-003.4: a pagina avulsa nao e excecao a diretiva do site."""
    portao = StubRobots(allowed=False)
    ctx = dataclasses.replace(mcp_ctx, robots=portao)
    with pytest.raises(McpToolError) as erro:
        await build_analyze_url(ctx)(url="https://exemplo.com.br/post")
    assert erro.value.code == INVALID_REQUEST
    assert "robots.txt" in erro.value.message
    assert "geo_analyze_text" in (erro.value.next_step or "")
    assert portao.asked == ["https://exemplo.com.br/post"]
    assert not fetched  # nada foi baixado


async def test_robots_liberado_segue_para_o_download(
    mcp_ctx: McpContext, fetched: dict[str, FetchedPage]
) -> None:
    fetched["https://exemplo.com.br/post"] = FetchedPage(
        url="https://exemplo.com.br/post",
        content=extract(
            "<html><body><p>texto curto de exemplo</p></body></html>",
            url="https://exemplo.com.br/post",
        ),
        error=None,
    )
    ctx = dataclasses.replace(mcp_ctx, robots=StubRobots(allowed=True))
    envelope = await build_analyze_url(ctx)(url="https://exemplo.com.br/post", use_llm="nunca")
    assert envelope.error is None


async def test_dez_analises_nao_criam_uma_linha_sequer(
    mcp_ctx: McpContext, pages: InMemoryPageRepository
) -> None:
    """O agente mede o mesmo paragrafo varias vezes enquanto edita (CA-024.3)."""
    analisar = build_analyze_text(mcp_ctx)
    for _ in range(10):
        await analisar(text=RASCUNHO, use_llm="nunca")
    assert pages.pages == {}
    assert pages.results == {}
    assert mcp_ctx.jobs.jobs == {}  # type: ignore[attr-defined]


async def test_analyze_url_da_o_mesmo_score_do_caso_de_uso(
    mcp_ctx: McpContext, fetched: dict[str, FetchedPage]
) -> None:
    """CA-024.4: a pagina baixada pela tool pontua como a mesma pagina em um job."""
    html = (
        "<html><head><title>Retencao</title>"
        '<meta name="description" content="Como medir retencao de leitores no blog">'
        "</head><body><h1>Retencao</h1>"
        "<p>Segundo o IBGE, 70% abandonam textos longos.</p>"
        '<p><a href="https://ibge.gov.br/estudo">estudo</a></p></body></html>'
    )
    content = extract(html, url="https://exemplo.com.br/post")
    fetched["https://exemplo.com.br/post"] = FetchedPage(
        url="https://exemplo.com.br/post", content=content, error=None
    )
    esperado = await EvaluatePageUseCase(None, profile="geral").execute(content, profile="geral")

    envelope = await build_analyze_url(mcp_ctx)(url="https://exemplo.com.br/post", use_llm="nunca")
    assert envelope.data is not None
    assert envelope.data.geo_score == pytest.approx(esperado.score.value, abs=0.05)


async def test_log_da_analise_nao_carrega_o_texto_recebido(
    mcp_ctx: McpContext, caplog: pytest.LogCaptureFixture
) -> None:
    """CA-023.8/CA-017.4: o rascunho do usuario nao e registro de operacao."""
    marcador = "frase-exclusiva-do-rascunho-do-usuario"
    with caplog.at_level("DEBUG"):
        await build_analyze_text(mcp_ctx)(text=f"{RASCUNHO}\n\n{marcador}", use_llm="nunca")
    assert marcador not in caplog.text
