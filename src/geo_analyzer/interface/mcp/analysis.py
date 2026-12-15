"""Montagem da analise que as tools de texto e de URL devolvem (CA-024.3).

Esta e a peca que garante o que mais importa nesta fase: **o numero do agente e
o numero da tela**. A avaliacao vem do `EvaluatePageUseCase`, o score de
`calculate_geo_score` e os rotulos do `CATALOG` — nada e recalculado aqui.

O que esta camada decide, e que nao existia antes, e o que o **formato da
entrada** permite medir. `cite_sources` (peso alto, +27,7% no paper) e medido
por link externo: em texto puro sem URL escrita por extenso nao ha link, e
devolver zero faria o agente inserir fontes para fechar um gap que ninguem
mediu. Por isso o criterio sai em `not_measurable`, com o motivo, e **fora** do
score — o peso dele e redistribuido (`effective_weights`), como o bloco
informativo da CA-001.4 fica fora desde a Fase 1.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import replace

from geo_analyzer.application.use_cases.evaluate_page import (
    AI_DISABLED_WARNING,
    EvaluatePageUseCase,
    PageEvaluation,
)
from geo_analyzer.domain.criteria.catalog import CATALOG, informative_names
from geo_analyzer.domain.criteria.score import (
    STUFFING_PENALTY_FACTOR,
    calculate_geo_score,
    effective_weights,
)
from geo_analyzer.domain.entities.criterion import CriterionKind, CriterionName, CriterionResult
from geo_analyzer.domain.entities.page import PageContent
from geo_analyzer.infrastructure import metrics
from geo_analyzer.infrastructure.http import extractor, markdown_extractor
from geo_analyzer.interface.mcp import budget
from geo_analyzer.interface.mcp.context import McpContext
from geo_analyzer.interface.mcp.schemas import (
    AnalysisData,
    CriterionView,
    InputFormat,
    NotMeasurable,
    UseLlm,
)

KIND_LABELS: Mapping[CriterionKind, str] = {
    CriterionKind.SCORED: "pontuavel",
    CriterionKind.ANTIPATTERN: "antipadrao",
    CriterionKind.INFORMATIVE: "informativo",
}

NO_LINKS_REASON = (
    "texto puro nao tem link para medir: escreva as URLs das fontes por extenso, "
    "ou mande o conteudo em markdown/html, se quiser este criterio avaliado"
)
NO_METADATA_REASON = "este formato nao carrega title, meta description nem Open Graph"
NO_SCHEMA_REASON = "este formato nao carrega JSON-LD (schema.org)"
NO_HEADINGS_REASON = "texto puro nao declara hierarquia de titulos"

LLM_SOURCE = "llm"
HEURISTIC_SOURCE = "heuristica"


def build_content(
    *,
    text: str,
    text_format: InputFormat,
    url: str | None,
    title: str | None,
    max_chars: int,
) -> tuple[PageContent, budget.ClampedText]:
    """Converte a entrada em `PageContent`, ja truncada pelo orcamento.

    O truncamento vem **antes** da extracao de proposito: cortar depois faria o
    criterio ver links e titulos que nao cabem no texto medido, e o relatorio
    descreveria um documento que o score nao viu.
    """
    clamped = budget.clamp_text(text, max_chars=max_chars)
    page_url = url or markdown_extractor.PLAIN_URL
    if text_format == "html":
        content = extractor.extract(clamped.text, url=page_url)
        if title:
            content = _retitled(content, title)
        return content, clamped
    if text_format == "plain":
        return (
            markdown_extractor.extract_plain(clamped.text, url=page_url, title=title),
            clamped,
        )
    return markdown_extractor.extract(clamped.text, url=page_url, title=title), clamped


def unmeasurable(text_format: InputFormat, content: PageContent) -> dict[CriterionName, str]:
    """Criterios que o formato nao permite medir, com o motivo de cada um.

    HTML mede tudo: ausencia de metadado em uma pagina e um achado de verdade.
    Markdown nao tem `<meta>` nem JSON-LD, mas tem titulo, lista e link — logo
    so os dois criterios de marcacao saem. Texto puro nao tem estrutura
    nenhuma, e `cite_sources` so entra na lista quando nao ha **nenhuma** URL
    escrita por extenso: um texto que cita fontes por escrito pode ser medido.
    """
    if text_format == "html":
        return {}
    missing = {
        CriterionName.METADATA_QUALITY: NO_METADATA_REASON,
        CriterionName.SCHEMA_MARKUP: NO_SCHEMA_REASON,
    }
    if text_format == "plain":
        missing[CriterionName.CONTENT_STRUCTURE] = NO_HEADINGS_REASON
        if not content.links:
            missing[CriterionName.CITE_SOURCES] = NO_LINKS_REASON
    return missing


async def evaluate(
    ctx: McpContext,
    content: PageContent,
    *,
    profile: str,
    use_llm: UseLlm,
) -> PageEvaluation:
    """Roda o mesmo caso de uso da analise de pagina.

    `use_llm="nunca"` nao passa gateway nenhum: o caminho heuristico e
    deterministico e nao gasta token, e e o que um agente deve usar quando esta
    iterando sobre o mesmo paragrafo dez vezes.
    """
    gateway = ctx.llm if use_llm == "auto" else None
    use_case = EvaluatePageUseCase(
        gateway,
        profile=profile,
        disabled_warning=ctx.llm_disabled_warning or AI_DISABLED_WARNING,
        metrics=metrics.METRICS,
    )
    return await use_case.execute(content, profile=profile)


def build_analysis(
    evaluation: PageEvaluation,
    content: PageContent,
    *,
    profile: str,
    text_format: InputFormat,
    clamped: budget.ClampedText | None = None,
    include_url: bool = True,
) -> AnalysisData:
    """O payload de analise, com score, criterios e o que nao foi medido."""
    not_measured = unmeasurable(text_format, content)
    ignored = frozenset(name for name in not_measured if CATALOG[name].kind is CriterionKind.SCORED)
    score = (
        evaluation.score
        if not ignored
        else calculate_geo_score(evaluation.results, profile, ignored=ignored)
    )
    weights = effective_weights(profile, ignored=ignored)
    llm_used = [name.value for name in evaluation.llm_criteria]

    scored_views = [
        criterion_view(result, weight=weights.get(name), source=_source(name, evaluation))
        for name, result in evaluation.results.items()
        if CATALOG[name].kind is not CriterionKind.INFORMATIVE and name not in not_measured
    ]
    # Ordenados pelo impacto que fechar o gap devolveria em pontos de score — a
    # mesma conta da CA-008.1. Ordenar por score deixaria no topo o criterio
    # mais fraco, que nem sempre e o que mais rende: um `unique_words` em 10
    # (peso 0,03) vale menos que um `quotation_addition` em 60 (peso 0,23).
    scored_views.sort(key=lambda view: (-impact_of(view), view.name))

    informative_views = [
        criterion_view(evaluation.results[name], weight=None, source=HEURISTIC_SOURCE)
        for name in informative_names()
        if name in evaluation.results and name not in not_measured
    ]

    return AnalysisData(
        geo_score=round(score.value, 1),
        badge=score.badge.value,
        weight_profile=profile,
        url=content.url if include_url else None,
        title=content.title,
        word_count=len(content.words),
        criteria=scored_views,
        informative=informative_views,
        not_measurable=[
            NotMeasurable(
                name=name.value,
                reason=reason,
                in_score=CATALOG[name].kind is CriterionKind.SCORED,
            )
            for name, reason in not_measured.items()
        ],
        llm_used=llm_used,
        llm_disabled=evaluation.llm_disabled,
        truncated=bool(clamped and clamped.truncated),
        original_chars=clamped.original_chars if clamped and clamped.truncated else None,
    )


def analysis_warnings(evaluation: PageEvaluation, data: AnalysisData) -> list[str]:
    """Avisos da analise, ja no texto que o agente le (CA-024.10).

    Os avisos do caso de uso (IA indisponivel, criterio que caiu na heuristica)
    vem de la como estao; o corte de contexto e acrescentado aqui, porque e
    desta borda.
    """
    warnings = list(evaluation.warnings)
    if data.truncated and data.original_chars is not None:
        warnings.append(
            f"texto truncado: {data.original_chars} caracteres recebidos, "
            "analise feita sobre o inicio do texto"
        )
    for item in data.not_measurable:
        if item.in_score:
            warnings.append(f"criterio {item.name} fora do score: {item.reason}")
    return warnings


def analysis_summary(data: AnalysisData) -> str:
    """Uma linha com score, badge e o criterio de maior impacto."""
    pior = data.criteria[0] if data.criteria else None
    alvo = f"; maior ganho: {pior.name} (score {pior.score:.0f})" if pior is not None else ""
    return (
        f"GEO Score {data.geo_score:.1f}/100 ({data.badge}), perfil {data.weight_profile}"
        f"{alvo}. Proxy heuristico, nao medicao de citacao real."
    )


def outcome_of(data: AnalysisData) -> str:
    """`degradado` quando a IA nao respondeu onde deveria (CA-023.8)."""
    return "degradado" if data.llm_disabled or not data.llm_used else "ok"


def build_stored_analysis(
    results: Mapping[CriterionName, CriterionResult],
    *,
    profile: str,
    url: str | None,
    word_count: int,
) -> AnalysisData:
    """A analise de uma pagina **ja gravada**, sem reavaliar nada.

    Serve ao `geo_recommendations` com `job_id`: os criterios vieram do banco, e
    reavaliar o texto exigiria baixar a pagina de novo e pagar outra rodada de
    LLM para chegar ao mesmo lugar. O score e recalculado dos mesmos resultados
    (e nao lido de `pages.geo_score`) pela razao da CA-008.3: o potencial sai de
    recalculo, e comparar recalculado com gravado carregaria divergencia de
    perfil entre as duas origens.
    """
    score = calculate_geo_score(results, profile)
    scored = [
        criterion_view(result, weight=score.weights_used.get(name), source=HEURISTIC_SOURCE)
        for name, result in results.items()
        if CATALOG[name].kind is not CriterionKind.INFORMATIVE
    ]
    scored.sort(key=lambda view: (-impact_of(view), view.name))
    return AnalysisData(
        geo_score=round(score.value, 1),
        badge=score.badge.value,
        weight_profile=profile,
        url=url,
        word_count=word_count,
        criteria=scored,
        informative=[
            criterion_view(results[name], weight=None, source=HEURISTIC_SOURCE)
            for name in informative_names()
            if name in results
        ],
    )


# ----------------------------------------------------------------- internals


def impact_of(view: CriterionView) -> float:
    """Pontos que elevar (ou remover) este criterio devolveria ao score.

    O anti-padrao nao tem peso e mesmo assim custa pontos: o impacto dele e a
    penalidade que remove-lo desfaz, o que o coloca na mesma lista com unidade
    comparavel.
    """
    if view.weight is None:
        if view.kind != KIND_LABELS[CriterionKind.ANTIPATTERN]:
            return 0.0
        severity = (100.0 - view.score) / 100.0
        return STUFFING_PENALTY_FACTOR * severity * 100.0
    return view.weight * (100.0 - view.score)


def _source(name: CriterionName, evaluation: PageEvaluation) -> str:
    return LLM_SOURCE if name in evaluation.llm_criteria else HEURISTIC_SOURCE


def criterion_view(result: CriterionResult, *, weight: float | None, source: str) -> CriterionView:
    spec = CATALOG[result.name]
    evidence, total = budget.clamp_evidence(result.evidence)
    return CriterionView(
        name=result.name.value,
        label=spec.label,
        kind=KIND_LABELS[spec.kind],
        in_score=spec.kind is CriterionKind.SCORED,
        score=round(result.score, 1),
        passed=result.passed,
        weight=round(weight, 4) if weight is not None else None,
        paper_delta=spec.paper_delta,
        paper_note=spec.paper_note,
        details=result.details,
        evidence=list(evidence),
        evidence_total=total,
        source=source,
    )


def _retitled(content: PageContent, title: str) -> PageContent:
    """HTML sem `<title>` mas com titulo informado pelo agente."""
    return replace(content, title=title)
