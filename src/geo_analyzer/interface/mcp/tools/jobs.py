"""Tools de site: enfileirar uma analise e ler o resultado (CA-024.7).

Sao as bordas finas da SPEC-015 no protocolo do agente: criar o job e o mesmo
caso de uso da tela e da API — `geo_start_site_analysis` e `POST /api/v1/jobs`
criam o mesmo job —, e o que muda e a forma de **pedir**: `max_score` e
`only_failed_criteria` existem porque, sem eles, "corrija o pior do meu site"
obrigaria a despejar 100 paginas no contexto para descartar 90.
"""

from __future__ import annotations

import uuid
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime

from geo_analyzer.domain.criteria.score import effective_weights
from geo_analyzer.domain.entities.activity import ActivityAction, ActivityEntity
from geo_analyzer.domain.entities.job import Job, JobStatus
from geo_analyzer.domain.errors import UrlPolicyError
from geo_analyzer.interface.mcp import budget, views
from geo_analyzer.interface.mcp.context import McpContext
from geo_analyzer.interface.mcp.envelope import (
    INVALID_REQUEST,
    JOB_NOT_COMPLETED,
    NOT_FOUND,
    Envelope,
    McpToolError,
)
from geo_analyzer.interface.mcp.schemas import (
    JobCreatedData,
    JobData,
    JobResultsData,
)
from geo_analyzer.interface.url_check import validate_crawl_url

START_DESCRIPTION = (
    "Enfileira a analise de um site inteiro: o servidor descobre as paginas pelo sitemap e um "
    "worker as analisa em segundo plano. Devolve job_id na hora; o resultado sai por "
    "geo_get_job (andamento) e geo_get_job_results (paginas). Cria um job igual ao da tela e ao "
    "da API REST. Para medir uma pagina so, sem esperar fila, use geo_analyze_url."
)

GET_JOB_DESCRIPTION = (
    "Andamento de um job: status, paginas processadas, avisos, erro e alerta de regressao. "
    "Chame ate status=completed antes de pedir os resultados."
)

RESULTS_DESCRIPTION = (
    "Paginas de um job concluido, com score e criterios. Pensado para caber no contexto: use "
    "max_score=70 para ver so as paginas que ficaram abaixo de 70, only_failed_criteria para ver "
    "so as que reprovaram "
    "em algo, e with_criteria=false para receber apenas score e quais criterios falharam. A "
    "resposta sempre diz o total e quantas paginas ficaram de fora."
)

ACTIVE_HINT = "chame geo_get_job ate status=completed e so entao peca os resultados"


def build_start_site_analysis(
    ctx: McpContext,
) -> Callable[..., Awaitable[Envelope[JobCreatedData]]]:
    """`geo_start_site_analysis` (CA-024.7)."""

    async def geo_start_site_analysis(
        url: str,
        auto_select: bool = True,
        weight_profile: str | None = None,
    ) -> Envelope[JobCreatedData]:
        try:
            normalized = await validate_crawl_url(
                url,
                resolver=ctx.resolver,
                allow_private_hosts=ctx.settings.ALLOW_PRIVATE_HOSTS,
            )
        except UrlPolicyError as exc:
            raise McpToolError(
                INVALID_REQUEST, str(exc), next_step="corrija a URL e chame de novo"
            ) from exc

        job = await ctx.jobs.add(
            Job(
                id=str(uuid.uuid4()),
                url=normalized,
                status=JobStatus.PENDING,
                weight_profile=ctx.profile_or_default(weight_profile),
                auto_select=auto_select,
                created_at=datetime.now(UTC),
            )
        )
        await ctx.activity.record(
            ActivityAction.JOB_CREATED,
            ActivityEntity.JOB,
            job.id,
            details={"url": job.url, "weight_profile": job.weight_profile, "origin": "mcp"},
        )
        if ctx.queue is not None:
            ctx.queue.notify()

        aviso = await ctx.worker_warning()
        return Envelope[JobCreatedData](
            summary=(
                f"Analise de {job.url} enfileirada (job {job.id}). "
                "Acompanhe com geo_get_job; o resultado so existe quando ela conclui."
            ),
            data=JobCreatedData(job=views.job_view(job), next_tool="geo_get_job"),
            warnings=[aviso] if aviso else [],
        )

    return geo_start_site_analysis


def build_get_job(ctx: McpContext) -> Callable[..., Awaitable[Envelope[JobData]]]:
    """`geo_get_job` (CA-024.7)."""

    async def geo_get_job(job_id: str) -> Envelope[JobData]:
        job = await _require_job(ctx, job_id)
        pronto = job.status is JobStatus.COMPLETED
        proxima = "geo_get_job_results" if pronto else ("geo_get_job" if _active(job) else None)
        return Envelope[JobData](
            summary=_job_summary(job),
            data=JobData(job=views.job_view(job), next_tool=proxima),
        )

    return geo_get_job


def build_get_job_results(ctx: McpContext) -> Callable[..., Awaitable[Envelope[JobResultsData]]]:
    """`geo_get_job_results` (CA-024.7)."""

    async def geo_get_job_results(
        job_id: str,
        offset: int = 0,
        limit: int = 0,
        max_score: float | None = None,
        only_failed_criteria: bool = False,
        with_criteria: bool = True,
    ) -> Envelope[JobResultsData]:
        job = await _require_job(ctx, job_id)
        if job.status is not JobStatus.COMPLETED:
            # `failed` e `cancelled` tambem nao entregam resultado (CA-015.5):
            # resultado parcial faria o agente decidir sobre metade das paginas
            # sem ter como perceber. O motivo esta em geo_get_job.
            raise McpToolError(
                JOB_NOT_COMPLETED,
                f"o job esta em '{job.status.value}'; o resultado so existe quando ele conclui",
                next_step=ACTIVE_HINT if _active(job) else "veja o motivo em geo_get_job",
            )

        pages = list(await ctx.pages.list_for_job(job_id))
        results = await ctx.pages.results_for_job(job_id)
        selecionadas = [
            page
            for page in pages
            if _keeps(page, dict(results.get(page.id, {})), max_score, only_failed_criteria)
        ]
        janela = budget.page_window(
            len(selecionadas),
            offset=offset,
            limit=limit,
            maximum=ctx.settings.MCP_MAX_RESULT_PAGES,
        )
        recorte = selecionadas[janela.offset : janela.offset + janela.limit]
        weights = effective_weights(job.weight_profile)

        data = JobResultsData(
            job=views.job_view(job),
            pages=[
                views.page_result_view(
                    page,
                    dict(results.get(page.id, {})),
                    with_criteria=with_criteria,
                    profile_weights=weights,
                )
                for page in recorte
            ],
            total_pages=janela.total,
            returned_pages=len(recorte),
            omitted_pages=janela.omitted,
            offset=janela.offset,
        )
        avisos = []
        if janela.omitted:
            avisos.append(
                f"{janela.omitted} pagina(s) do filtro ficaram de fora desta resposta: "
                f"peca com offset={janela.offset + janela.limit}, ou filtre por max_score"
            )
        return Envelope[JobResultsData](summary=_results_summary(data), data=data, warnings=avisos)

    return geo_get_job_results


# ----------------------------------------------------------------- internals


async def _require_job(ctx: McpContext, job_id: str) -> Job:
    job = await ctx.jobs.get(job_id)
    if job is None:
        raise McpToolError(
            NOT_FOUND,
            f"nenhum job com o id '{job_id}'",
            next_step="confira o job_id devolvido por geo_start_site_analysis",
        )
    return job


def _active(job: Job) -> bool:
    return job.status not in {JobStatus.COMPLETED, JobStatus.FAILED, JobStatus.CANCELLED}


def _keeps(
    page: object,
    results: dict,  # type: ignore[type-arg]
    max_score: float | None,
    only_failed: bool,
) -> bool:
    """Aplica os filtros de contexto da CA-024.7.

    `max_score` e um teto e nao um piso: o agente pede resultado para corrigir
    conteudo, entao o corte util e "me mostre as paginas abaixo de 70", nao as
    que ja estao bem.
    """
    score = getattr(page, "geo_score", None)
    if max_score is not None and (score is None or score > max_score):
        # Pagina sem score cai fora do filtro por score: ela nao chegou a ser
        # avaliada, e devolve-la como "fraca" seria afirmar o que nao se mediu.
        return False
    return not (only_failed and not views.failed_any(results))


def _job_summary(job: Job) -> str:
    if job.status is JobStatus.COMPLETED:
        return (
            f"Job {job.id} concluido: {job.processed_pages} de {job.total_pages} paginas. "
            "Peca as paginas com geo_get_job_results."
        )
    if job.status is JobStatus.FAILED:
        return f"Job {job.id} falhou: {job.error_message or 'sem detalhe'}."
    if job.status is JobStatus.CANCELLED:
        return f"Job {job.id} foi cancelado; as paginas ja analisadas continuam gravadas."
    return (
        f"Job {job.id} em '{job.status.value}': {job.processed_pages} de "
        f"{job.total_pages} paginas. Ainda nao ha resultado."
    )


def _results_summary(data: JobResultsData) -> str:
    fracas = [page for page in data.pages if (page.geo_score or 0) < 50]
    return (
        f"{data.returned_pages} de {data.total_pages} pagina(s) nesta resposta"
        f"{f', {data.omitted_pages} de fora' if data.omitted_pages else ''}; "
        f"{len(fracas)} com score abaixo de 50. Proxy heuristico, nao medicao de citacao real."
    )
