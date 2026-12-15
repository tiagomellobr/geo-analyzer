"""Tools de historico e benchmark competitivo (CA-024.8).

Leitura do que as fases 7 e 9 ja calculam: a serie por dominio sai de
`build_history` — a mesma funcao da tela, com a mesma regra de "so job
concluido pontua" — e o benchmark reaproveita os casos de uso da SPEC-009,
inclusive o reaproveitamento de analise ja existente.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable

from geo_analyzer.application.errors import BenchmarkNotFound
from geo_analyzer.application.queries.history import build_history
from geo_analyzer.application.use_cases.benchmarks import (
    AddCompetitorUseCase,
    CreateBenchmarkUseCase,
)
from geo_analyzer.domain.entities.job import Job
from geo_analyzer.domain.errors import CompetitorIsReference, UrlPolicyError
from geo_analyzer.interface.mcp import budget, views
from geo_analyzer.interface.mcp.context import McpContext
from geo_analyzer.interface.mcp.envelope import (
    INVALID_REQUEST,
    NOT_FOUND,
    Envelope,
    McpToolError,
)
from geo_analyzer.interface.mcp.schemas import (
    BenchmarkData,
    HistoryData,
    HistoryRun,
)
from geo_analyzer.interface.url_check import validate_crawl_url

HISTORY_DESCRIPTION = (
    "Historico de analises de um dominio: cada execucao com score medio, variacao em relacao a "
    "anterior concluida e alerta de regressao. Aceita o host (exemplo.com) ou a URL inteira. So "
    "job concluido pontua: execucao em andamento, falha ou cancelada aparece sem score e nao "
    "interrompe a serie."
)

BENCHMARK_DESCRIPTION = (
    "Cria um benchmark competitivo entre o seu site e ate quatro concorrentes. Reaproveita a "
    "analise concluida mais recente de cada site e enfileira uma so para quem ainda nao tem "
    "nenhuma — acompanhe esses jobs com geo_get_job. Devolve benchmark_id; o relatorio "
    "comparativo fica na tela /benchmarks/{id}."
)

MAX_COMPETITORS_IN_BENCHMARK = 4
"""Mesmo teto da simulacao do paper: uma referencia e quatro concorrentes."""


def build_history_tool(ctx: McpContext) -> Callable[..., Awaitable[Envelope[HistoryData]]]:
    """`geo_history` (CA-024.8)."""

    async def geo_history(site: str, limit: int = 0) -> Envelope[HistoryData]:
        host = views.host_of(site)
        if not host:
            raise McpToolError(
                INVALID_REQUEST,
                "informe o site: exemplo.com ou https://exemplo.com/",
                next_step="chame de novo com o dominio",
            )
        janela = budget.page_window(
            0, offset=0, limit=limit, maximum=ctx.settings.MCP_MAX_RESULT_PAGES
        )
        pagina = await ctx.jobs.search(site=host, limit=janela.limit, offset=0)
        if pagina.total == 0:
            return Envelope[HistoryData](
                summary=f"Nenhuma analise registrada para {host}.",
                data=HistoryData(site=host, runs=[], total_runs=0, omitted_runs=0),
                warnings=[
                    "sem historico: enfileire a primeira analise com geo_start_site_analysis"
                ],
            )

        jobs = list(pagina.items)
        medias = await ctx.pages.average_scores([job.id for job in jobs])
        historico = build_history(host, jobs, medias, limit=janela.limit)
        omitidas = max(0, pagina.total - len(jobs))

        data = HistoryData(
            site=host,
            runs=[_run(entry.job, entry.average_score, entry.delta) for entry in historico.entries],
            total_runs=pagina.total,
            omitted_runs=omitidas,
            latest_score=_rounded(historico.latest_score),
            best_score=_rounded(historico.best_score),
            worst_score=_rounded(historico.worst_score),
            mixed_profiles=historico.mixed_profiles,
        )
        avisos = []
        if omitidas:
            avisos.append(f"{omitidas} execucao(oes) mais antigas ficaram de fora desta resposta")
        if historico.mixed_profiles:
            avisos.append(
                "a serie tem perfis de peso diferentes: score de perfis distintos nao se compara"
            )
        return Envelope[HistoryData](summary=_history_summary(data), data=data, warnings=avisos)

    return geo_history


def build_benchmark_tool(ctx: McpContext) -> Callable[..., Awaitable[Envelope[BenchmarkData]]]:
    """`geo_benchmark` (CA-024.8)."""

    async def geo_benchmark(
        url: str,
        competitors: list[str],
        name: str | None = None,
        reanalyze: bool = False,
    ) -> Envelope[BenchmarkData]:
        if not competitors:
            raise McpToolError(
                INVALID_REQUEST,
                "informe ao menos um concorrente para comparar",
                next_step="chame de novo com competitors",
            )
        if len(competitors) > MAX_COMPETITORS_IN_BENCHMARK:
            raise McpToolError(
                INVALID_REQUEST,
                f"o benchmark aceita no maximo {MAX_COMPETITORS_IN_BENCHMARK} concorrentes",
                next_step="reduza a lista e chame de novo",
            )

        referencia = await _normalized(ctx, url)
        criado = CreateBenchmarkUseCase(
            benchmarks=ctx.benchmarks, jobs=ctx.jobs, weight_profile=ctx.settings.WEIGHT_PROFILE
        )
        benchmark, job = await criado.execute(
            (name or views.host_of(referencia)).strip(), referencia, reanalyze=reanalyze
        )
        enfileirados: list[Job] = [job] if job is not None else []

        adicionar = AddCompetitorUseCase(
            benchmarks=ctx.benchmarks, jobs=ctx.jobs, weight_profile=ctx.settings.WEIGHT_PROFILE
        )
        concorrentes: list[str] = []
        for bruto in competitors:
            alvo = await _normalized(ctx, bruto)
            try:
                _, competitor_job = await adicionar.execute(benchmark.id, alvo, reanalyze=reanalyze)
            except BenchmarkNotFound as exc:  # pragma: no cover - acabou de ser criado
                raise McpToolError(NOT_FOUND, str(exc)) from exc
            except CompetitorIsReference as exc:
                raise McpToolError(
                    INVALID_REQUEST,
                    str(exc),
                    next_step="tire o seu proprio site da lista de concorrentes",
                ) from exc
            concorrentes.append(alvo)
            if competitor_job is not None:
                enfileirados.append(competitor_job)

        for criado_job in enfileirados:
            await _log(ctx, criado_job)
        if enfileirados and ctx.queue is not None:
            ctx.queue.notify()

        aviso = await ctx.worker_warning() if enfileirados else None
        data = BenchmarkData(
            benchmark_id=benchmark.id,
            name=benchmark.name,
            reference_url=benchmark.reference_url,
            competitors=concorrentes,
            enqueued_jobs=[views.job_view(item) for item in enfileirados],
            next_tool="geo_get_job",
        )
        return Envelope[BenchmarkData](
            summary=(
                f"Benchmark '{benchmark.name}' criado com {len(concorrentes)} concorrente(s); "
                f"{len(enfileirados)} analise(s) enfileirada(s). O comparativo fica em "
                f"/benchmarks/{benchmark.id}."
            ),
            data=data,
            warnings=[aviso] if aviso else [],
        )

    return geo_benchmark


# ----------------------------------------------------------------- internals


async def _normalized(ctx: McpContext, url: str) -> str:
    try:
        return await validate_crawl_url(
            url, resolver=ctx.resolver, allow_private_hosts=ctx.settings.ALLOW_PRIVATE_HOSTS
        )
    except UrlPolicyError as exc:
        raise McpToolError(INVALID_REQUEST, str(exc), next_step="corrija a URL") from exc


async def _log(ctx: McpContext, job: Job) -> None:
    from geo_analyzer.domain.entities.activity import ActivityAction, ActivityEntity

    await ctx.activity.record(
        ActivityAction.JOB_CREATED,
        ActivityEntity.JOB,
        job.id,
        details={"url": job.url, "weight_profile": job.weight_profile, "origin": "mcp"},
    )


def _run(job: Job, average: float | None, delta: float | None) -> HistoryRun:
    view = views.job_view(job)
    return HistoryRun(
        job_id=job.id,
        status=view.status,
        average_score=_rounded(average),
        delta=_rounded(delta),
        weight_profile=job.weight_profile,
        created_at=view.created_at,
        regression_note=view.regression_note,
    )


def _rounded(value: float | None) -> float | None:
    return round(value, 1) if value is not None else None


def _history_summary(data: HistoryData) -> str:
    pontuadas = [run for run in data.runs if run.average_score is not None]
    if not pontuadas:
        return f"{data.total_runs} execucao(oes) de {data.site}, nenhuma concluida com score."
    ultima = pontuadas[0]
    variacao = f" ({ultima.delta:+.1f} vs. a anterior)" if ultima.delta is not None else ""
    return (
        f"{data.site}: ultimo score medio {ultima.average_score:.1f}{variacao}, "
        f"em {data.total_runs} execucao(oes). Proxy heuristico, nao medicao de citacao real."
    )
