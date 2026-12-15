"""Tools de analise de texto e de pagina (CA-024.3 a CA-024.6).

As quatro respondem as perguntas que o agente faz enquanto escreve: *este texto
esta otimizado?*, *o que falta, por ordem de impacto?*, *como esta a pagina que
ja publiquei?* e *a minha reescrita melhorou ou piorou?*.

Nenhuma delas grava nada. Um rascunho que o agente mede oito vezes seguidas
enquanto edita nao e um job — job carrega URL, descoberta, selecao e historico
de dominio —, e enfileira-lo encheria o dashboard e o historico de ruido que o
usuario nao pediu. O cache de inferencia (CA-002.5) continua valendo, que e onde
a repeticao realmente custa.

**Nao ha tool de reescrita**, de proposito: quem chama ja e um modelo de texto, e
devolver prosa gerada pelo `OPENROUTER_MODEL` do servidor pagaria tokens do
usuario duas vezes para entregar uma redacao pior. O produto devolve
diagnostico; a reescrita volta medida em `geo_compare_texts`, que e onde a
guarda anti-fabricacao da CA-008.5 passa a valer sobre o texto do agente.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Sequence

from geo_analyzer.application.queries.action_plan import NON_ADDITIVE_NOTICE
from geo_analyzer.domain.entities.criterion import CriterionName, CriterionResult
from geo_analyzer.domain.entities.page import Badge, Page, PageContent
from geo_analyzer.domain.errors import UrlPolicyError
from geo_analyzer.domain.fabrication import UI_NOTICE, validate_no_fabrication
from geo_analyzer.domain.rank_advice import MAX_RANK, MIN_RANK, advise
from geo_analyzer.domain.recommendations import (
    Recommendation,
    build_recommendations,
    estimate_potential_score,
)
from geo_analyzer.interface.mcp import analysis, budget
from geo_analyzer.interface.mcp.context import McpContext
from geo_analyzer.interface.mcp.envelope import (
    INVALID_REQUEST,
    NOT_FOUND,
    Envelope,
    McpToolError,
)
from geo_analyzer.interface.mcp.schemas import (
    AddedFact,
    AnalysisData,
    CompareData,
    CriterionDelta,
    InputFormat,
    RecommendationsData,
    RecommendationView,
    UseLlm,
)
from geo_analyzer.interface.url_check import validate_crawl_url

ANALYZE_TEXT_DESCRIPTION = (
    "Mede um texto pelos criterios GEO e devolve o GEO Score, os criterios reprovados com "
    "evidencias do proprio texto e o que o formato da entrada nao permite medir. Aceita "
    "markdown (default), html ou plain. Nao grava nada e nao cria job: use durante a escrita, "
    "quantas vezes precisar. use_llm='nunca' forca o caminho heuristico, deterministico e sem "
    "custo de token."
)

ANALYZE_URL_DESCRIPTION = (
    "Baixa UMA pagina publicada e a mede pelos mesmos criterios, com os informativos de SEO "
    "preenchidos (metadados, JSON-LD, estrutura). Respeita robots.txt e a politica de SSRF do "
    "servidor. Nao descobre sitemap, nao segue link e nao cria job: para o site inteiro use "
    "geo_start_site_analysis."
)

RECOMMENDATIONS_DESCRIPTION = (
    "O que fazer para o texto ser mais citavel, ordenado pelo impacto em pontos de GEO Score, "
    "com esforco, evidencia e o delta medido no paper. Traz o score potencial recalculado "
    "(estimativa, nunca soma de ganhos) e o aviso de posicao no ranking. Aceita text, url ou "
    "job_id+page_url. NAO devolve texto reescrito: a reescrita e sua, e nenhum dado pode ser "
    "inventado — quando falta o dado, a recomendacao traz um placeholder marcado."
)

COMPARE_DESCRIPTION = (
    "Compara duas versoes do mesmo texto: score antes e depois, variacao por criterio com as "
    "regressoes explicitas, e unverified_additions — percentual, ano, trecho entre aspas ou URL "
    "que aparece so na versao nova e nao estava na antiga. Se essa lista nao estiver vazia, o "
    "veredito comeca por verificar antes de publicar, por mais que o score tenha subido."
)

RANK_HINT = "Informe current_rank (1 a 5) para receber o aviso certo de posicao no ranking."


def build_analyze_text(ctx: McpContext) -> Callable[..., Awaitable[Envelope[AnalysisData]]]:
    """`geo_analyze_text` (CA-024.3)."""

    async def geo_analyze_text(
        text: str,
        format: InputFormat = "markdown",  # noqa: A002 - nome publicado no inputSchema
        title: str | None = None,
        url: str | None = None,
        weight_profile: str | None = None,
        use_llm: UseLlm = "auto",
    ) -> Envelope[AnalysisData]:
        data, warnings = await _analyze_raw_text(
            ctx,
            text=text,
            text_format=format,
            title=title,
            url=url,
            weight_profile=weight_profile,
            use_llm=use_llm,
        )
        return Envelope[AnalysisData](
            summary=analysis.analysis_summary(data), data=data, warnings=warnings
        )

    return geo_analyze_text


def build_analyze_url(ctx: McpContext) -> Callable[..., Awaitable[Envelope[AnalysisData]]]:
    """`geo_analyze_url` (CA-024.4)."""

    async def geo_analyze_url(
        url: str,
        weight_profile: str | None = None,
        use_llm: UseLlm = "auto",
    ) -> Envelope[AnalysisData]:
        content = await _fetch_content(ctx, url)
        profile = ctx.profile_or_default(weight_profile)
        evaluation = await analysis.evaluate(ctx, content, profile=profile, use_llm=use_llm)
        data = analysis.build_analysis(evaluation, content, profile=profile, text_format="html")
        return Envelope[AnalysisData](
            summary=analysis.analysis_summary(data),
            data=data,
            warnings=analysis.analysis_warnings(evaluation, data),
        )

    return geo_analyze_url


def build_recommendations_tool(
    ctx: McpContext,
) -> Callable[..., Awaitable[Envelope[RecommendationsData]]]:
    """`geo_recommendations` (CA-024.5).

    Usa as mesmas funcoes puras que `build_action_plan` usa na tela
    (`build_recommendations`, `estimate_potential_score`, `advise`) em vez da
    view pronta: a view recebe uma `Page`, e um rascunho que nunca foi
    publicado nao tem uma. O que a tela mostra e o que sai aqui — ordenacao por
    impacto, ressalvas do paper, trade-off do par tensionado e o aviso de rank.
    """

    async def geo_recommendations(
        text: str | None = None,
        format: InputFormat = "markdown",  # noqa: A002 - nome publicado no inputSchema
        url: str | None = None,
        job_id: str | None = None,
        page_url: str | None = None,
        current_rank: int | None = None,
        weight_profile: str | None = None,
        use_llm: UseLlm = "auto",
    ) -> Envelope[RecommendationsData]:
        profile = ctx.profile_or_default(weight_profile)
        if text is not None and text.strip():
            data, warnings = await _analyze_raw_text(
                ctx,
                text=text,
                text_format=format,
                title=None,
                url=url,
                weight_profile=weight_profile,
                use_llm=use_llm,
            )
            results = _results_from_text(ctx, data)
        elif url:
            content = await _fetch_content(ctx, url)
            evaluation = await analysis.evaluate(ctx, content, profile=profile, use_llm=use_llm)
            data = analysis.build_analysis(evaluation, content, profile=profile, text_format="html")
            warnings = analysis.analysis_warnings(evaluation, data)
            results = dict(evaluation.results)
        elif job_id:
            data, warnings, results, current_rank = await _from_job(
                ctx, job_id=job_id, page_url=page_url, profile=profile, rank=current_rank
            )
        else:
            raise McpToolError(
                INVALID_REQUEST,
                "informe text (um rascunho), url (uma pagina publicada) ou job_id+page_url "
                "(uma pagina ja analisada)",
                next_step="chame de novo com um dos tres",
            )

        ignored = frozenset(
            CriterionName(item.name) for item in data.not_measurable if item.in_score
        )
        plano = build_recommendations(results, profile=profile, ignored=ignored)
        potencial = estimate_potential_score(results, plano, profile=profile, ignored=ignored)
        aviso = advise(_valid_rank(current_rank))

        payload = RecommendationsData(
            analysis=data,
            recommendations=[_recommendation_view(item) for item in plano],
            estimated_score=round(potencial.value, 1),
            estimate_notice=NON_ADDITIVE_NOTICE,
            rank_warning=f"{aviso.headline} {aviso.message}".strip(),
            current_rank=_valid_rank(current_rank),
            no_fabrication_notice=UI_NOTICE,
        )
        if _valid_rank(current_rank) is None:
            warnings = [*warnings, RANK_HINT]
        return Envelope[RecommendationsData](
            summary=_plan_summary(payload), data=payload, warnings=warnings
        )

    return geo_recommendations


def build_compare_texts(ctx: McpContext) -> Callable[..., Awaitable[Envelope[CompareData]]]:
    """`geo_compare_texts` (CA-024.6)."""

    async def geo_compare_texts(
        before: str,
        after: str,
        format: InputFormat = "markdown",  # noqa: A002 - nome publicado no inputSchema
        weight_profile: str | None = None,
        use_llm: UseLlm = "auto",
    ) -> Envelope[CompareData]:
        if not before.strip() or not after.strip():
            raise McpToolError(
                INVALID_REQUEST,
                "as duas versoes precisam de texto: before e a versao atual, after e a reescrita",
                next_step="mande os dois textos",
            )
        profile = ctx.profile_or_default(weight_profile)
        antes, antes_warn = await _analyze_raw_text(
            ctx,
            text=before,
            text_format=format,
            title=None,
            url=None,
            weight_profile=weight_profile,
            use_llm=use_llm,
        )
        depois, depois_warn = await _analyze_raw_text(
            ctx,
            text=after,
            text_format=format,
            title=None,
            url=None,
            weight_profile=weight_profile,
            use_llm=use_llm,
        )

        deltas = _deltas(antes, depois)
        check = validate_no_fabrication(before, after)
        adicionados = [
            AddedFact(kind=item.kind.value, value=item.value) for item in check.fabrications
        ]
        payload = CompareData(
            verdict=_verdict(antes, depois, adicionados),
            before_score=antes.geo_score,
            after_score=depois.geo_score,
            delta=round(depois.geo_score - antes.geo_score, 1),
            weight_profile=profile,
            by_criterion=deltas,
            regressions=[item.criterion for item in deltas if item.regression],
            unverified_additions=adicionados,
            before_truncated=antes.truncated,
            after_truncated=depois.truncated,
        )
        return Envelope[CompareData](
            summary=payload.verdict,
            data=payload,
            warnings=[*antes_warn, *depois_warn],
        )

    return geo_compare_texts


# ----------------------------------------------------------------- internals


async def _analyze_raw_text(
    ctx: McpContext,
    *,
    text: str,
    text_format: InputFormat,
    title: str | None,
    url: str | None,
    weight_profile: str | None,
    use_llm: UseLlm,
) -> tuple[AnalysisData, list[str]]:
    """Avalia um texto cru; recusa texto vazio antes de gastar qualquer coisa."""
    if not text or not text.strip():
        raise McpToolError(
            INVALID_REQUEST,
            "texto vazio: mande o conteudo a medir em text",
            next_step="chame de novo com o texto",
        )
    profile = ctx.profile_or_default(weight_profile)
    content, clamped = analysis.build_content(
        text=text,
        text_format=text_format,
        url=url,
        title=title,
        max_chars=ctx.settings.MCP_MAX_TEXT_CHARS,
    )
    evaluation = await analysis.evaluate(ctx, content, profile=profile, use_llm=use_llm)
    data = analysis.build_analysis(
        evaluation,
        content,
        profile=profile,
        text_format=text_format,
        clamped=clamped,
        include_url=url is not None,
    )
    return data, analysis.analysis_warnings(evaluation, data)


async def _fetch_content(ctx: McpContext, url: str) -> PageContent:
    """Baixa uma pagina pela politica compartilhada da CA-001.2.

    A validacao e `interface/url_check.validate_crawl_url`, a mesma do
    formulario e da API: uma terceira copia nasceria mais fraca, e esta e a
    borda que um agente aponta para onde quiser. O `robots.txt` e consultado
    antes do download, como na descoberta por sitemap.
    """
    try:
        normalized = await validate_crawl_url(
            url,
            resolver=ctx.resolver,
            allow_private_hosts=ctx.settings.ALLOW_PRIVATE_HOSTS,
        )
    except UrlPolicyError as exc:
        raise McpToolError(
            INVALID_REQUEST,
            str(exc),
            next_step="corrija a URL ou analise o texto direto com geo_analyze_text",
        ) from exc

    if ctx.robots is not None and not await ctx.robots.allows(normalized):
        # CA-003.4: a diretiva vale tambem para a pagina avulsa. Sem isto, a
        # tool baixaria justamente o caminho que o site pediu para nao baixar.
        raise McpToolError(
            INVALID_REQUEST,
            f"o robots.txt do site bloqueia {normalized} para este user-agent",
            next_step=(
                "analise o texto com geo_analyze_text, ou use RESPECT_ROBOTS_TXT=false "
                "se o site e seu"
            ),
        )

    fetched = await ctx.fetcher.fetch(normalized)
    if fetched.content is None:
        raise McpToolError(
            INVALID_REQUEST,
            f"nao foi possivel ler {normalized}: {fetched.error or 'sem conteudo'}",
            next_step="confira se a pagina responde HTML, ou mande o texto com geo_analyze_text",
        )
    return fetched.content


def _results_from_text(ctx: McpContext, data: AnalysisData) -> dict[CriterionName, CriterionResult]:
    """Reconstroi os resultados a partir da view, para as funcoes de dominio.

    A view ja passou pelo corte de evidencias; as recomendacoes precisam de
    score, `details` e evidencia, e e isso que volta. Avaliar o texto de novo
    so para ter o objeto de dominio custaria outra rodada de LLM.
    """
    return {
        CriterionName(item.name): CriterionResult(
            name=CriterionName(item.name),
            score=item.score,
            passed=item.passed,
            details=item.details,
            evidence=tuple(item.evidence),
        )
        for item in (*data.criteria, *data.informative)
    }


async def _from_job(
    ctx: McpContext,
    *,
    job_id: str,
    page_url: str | None,
    profile: str,
    rank: int | None,
) -> tuple[AnalysisData, list[str], dict[CriterionName, CriterionResult], int | None]:
    """Plano de uma pagina ja analisada (CA-024.5)."""
    job = await ctx.jobs.get(job_id)
    if job is None:
        raise McpToolError(NOT_FOUND, f"nenhum job com o id '{job_id}'")
    pages = list(await ctx.pages.list_for_job(job_id))
    page = _pick_page(pages, page_url)
    if page is None:
        raise McpToolError(
            NOT_FOUND,
            f"o job '{job_id}' nao tem pagina analisada com a URL informada",
            next_step="chame geo_get_job_results para ver as paginas deste job",
        )
    if not page.analyzed:
        raise McpToolError(
            INVALID_REQUEST,
            f"a pagina {page.url} nao foi analisada (o download falhou): nao ha plano de acao",
            next_step="reanalise o site com geo_start_site_analysis",
        )
    results = dict(await ctx.pages.results_for_page(page.id))
    data = analysis.build_stored_analysis(
        results, profile=profile, url=page.url, word_count=page.word_count
    )
    return data, [], results, rank if rank is not None else page.current_rank


def _pick_page(pages: Sequence[Page], page_url: str | None) -> Page | None:
    if page_url:
        alvo = page_url.strip().rstrip("/")
        for page in pages:
            if page.url.rstrip("/") == alvo:
                return page
        return None
    analisadas = [page for page in pages if page.analyzed]
    if not analisadas:
        return None
    # Sem URL, a pagina de pior score: e a que mais tem a ganhar, e e o que um
    # agente quer dizer com "corrija o pior do meu site".
    return min(analisadas, key=lambda page: page.geo_score if page.geo_score is not None else 0.0)


def _recommendation_view(item: Recommendation) -> RecommendationView:
    evidence, total = budget.clamp_evidence(item.evidence)
    return RecommendationView(
        criterion=item.name.value,
        label=item.label,
        action=item.kind.value,
        impact_points=round(item.impact, 2),
        score=round(item.score, 1),
        effort=item.effort,
        paper_delta=item.paper_delta,
        paper_note=item.paper_note,
        low_return=item.low_return,
        how_to=item.details,
        evidence=list(evidence),
        evidence_total=total,
        alternative=item.alternative.trade_off if item.alternative else None,
    )


def _valid_rank(rank: int | None) -> int | None:
    """Rank fora de 1-5 e o mesmo que nao informado (restricao da SPEC-008)."""
    if rank is None or not MIN_RANK <= rank <= MAX_RANK:
        return None
    return rank


def _plan_summary(payload: RecommendationsData) -> str:
    if not payload.recommendations:
        return (
            f"Nenhuma recomendacao: os criterios medidos ja estao no alvo "
            f"(score {payload.analysis.geo_score:.1f})."
        )
    top = payload.recommendations[0]
    return (
        f"{len(payload.recommendations)} recomendacoes; comece por {top.criterion} "
        f"(+{top.impact_points:.1f} pontos, esforco {top.effort}). Estimado "
        f"{payload.estimated_score:.1f} de {payload.analysis.geo_score:.1f} — estimativa, "
        "nao previsao de visibilidade."
    )


def _deltas(before: AnalysisData, after: AnalysisData) -> list[CriterionDelta]:
    antes = {item.name: item for item in before.criteria}
    depois = {item.name: item for item in after.criteria}
    saida: list[CriterionDelta] = []
    for name in sorted(set(antes) | set(depois)):
        a = antes.get(name)
        b = depois.get(name)
        if a is None or b is None:
            continue
        delta = round(b.score - a.score, 1)
        saida.append(
            CriterionDelta(
                criterion=name,
                label=b.label,
                before=a.score,
                after=b.score,
                delta=delta,
                regression=delta < 0,
            )
        )
    return sorted(saida, key=lambda item: item.delta)


def _verdict(before: AnalysisData, after: AnalysisData, added: Sequence[AddedFact]) -> str:
    """Uma linha. O dado nao verificado vem **antes** do numero, de proposito.

    Um ganho de 18 pontos acompanhado de tres estatisticas que apareceram do
    nada nao e um bom resultado, e o numero e o que o agente reportaria sozinho
    ao usuario.
    """
    delta = after.geo_score - before.geo_score
    movimento = (
        f"score {before.geo_score:.1f} -> {after.geo_score:.1f} ({delta:+.1f})"
        if abs(delta) >= 0.05
        else f"score praticamente igual ({after.geo_score:.1f})"
    )
    if added:
        quais = ", ".join(f"{item.kind}: {item.value}" for item in added[:3])
        return (
            f"Verificar antes de publicar: {len(added)} dado(s) sem origem no texto anterior "
            f"({quais}). Depois disso, {movimento}."
        )
    badge = Badge.from_score(after.geo_score).value
    return f"Sem dado inventado; {movimento}, badge {badge}. Variacao do proxy heuristico."
