"""Rotas de dados: progresso por SSE (T-001.13) e export CSV/JSON/PDF (T-001.17, T-004.5)."""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from typing import Annotated, Any

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import Response
from sse_starlette.sse import EventSourceResponse

from geo_analyzer.application.queries.export import build_csv, build_json
from geo_analyzer.application.queries.report import build_report
from geo_analyzer.domain.entities.activity import ActivityAction, ActivityEntity
from geo_analyzer.domain.entities.job import Job
from geo_analyzer.domain.entities.simulation import Simulation
from geo_analyzer.infrastructure.pdf import report as pdf_report
from geo_analyzer.interface.deps import (
    ActivityLogDep,
    JobRepositoryDep,
    PageRepositoryDep,
    PdfCacheDep,
    SimulationRepositoryDep,
)

router = APIRouter(include_in_schema=False)

POLL_INTERVAL_SECS = 0.5
RETRY_MS = 3000
"""`retry: 3000` da CA-001.6. Nesta versao do sse-starlette o retry e por evento,
nao do response: vai em todo evento emitido."""
REDIRECT_EVENT = "redirect"
"""Evento da CA-006.5: o job parou para a selecao e o cliente deve navegar."""


@router.get("/jobs/{job_id}/status")
async def job_status(request: Request, job_id: str, jobs: JobRepositoryDep) -> EventSourceResponse:
    """Stream SSE do progresso.

    Encerra em estado terminal e tambem quando o job para para a selecao de
    paginas (CA-006.5): ali ele nao avanca mais sozinho, e manter o stream
    aberto so gastaria uma consulta a cada meio segundo.

    A espera por slot de crawl (`queued_domain_limit`, CA-012.2) **nao** encerra
    o stream: dali o job sai sozinho, assim que outro worker liberar o dominio, e
    e justamente enquanto ele espera que a tela precisa dizer por que nada
    acontece.
    """
    job = await jobs.get(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="job nao encontrado")

    async def events() -> AsyncIterator[dict[str, object]]:
        last: str | None = None
        while True:
            current = await jobs.get(job_id)
            if current is None:
                yield {
                    "event": "error",
                    "data": json.dumps({"error": "job removido"}),
                    "retry": RETRY_MS,
                }
                return

            payload = json.dumps(_snapshot(current))
            if payload != last:
                last = payload
                yield {"data": payload, "retry": RETRY_MS}

            if current.awaiting_selection:
                # CA-006.5: o cliente navega para a tela de selecao. O estado
                # ja foi emitido acima, entao a tela de progresso tambem fica
                # correta se o navegador ignorar o evento.
                yield {
                    "event": REDIRECT_EVENT,
                    "data": json.dumps({"url": f"/jobs/{job_id}/select-pages"}),
                    "retry": RETRY_MS,
                }
                return

            if current.status.is_terminal:
                return
            if await request.is_disconnected():
                return
            await asyncio.sleep(POLL_INTERVAL_SECS)

    return EventSourceResponse(events())


@router.get("/simulations/{simulation_id}/status")
async def simulation_status(
    request: Request, simulation_id: str, simulations: SimulationRepositoryDep
) -> EventSourceResponse:
    """Stream SSE do progresso da simulacao (T-022.6).

    Mesmo desenho do stream de job: o cliente reconecta sozinho, o servidor
    encerra em estado terminal e o payload so e emitido quando muda. Nao ha
    estado de espera intermediario — a simulacao confirmada entra na fila e
    roda ate o fim, ou falha.
    """
    simulation = await simulations.get(simulation_id)
    if simulation is None:
        raise HTTPException(status_code=404, detail="simulacao nao encontrada")

    async def events() -> AsyncIterator[dict[str, object]]:
        last: str | None = None
        while True:
            current = await simulations.get(simulation_id)
            if current is None:
                yield {
                    "event": "error",
                    "data": json.dumps({"error": "simulacao removida"}),
                    "retry": RETRY_MS,
                }
                return

            payload = json.dumps(_simulation_snapshot(current))
            if payload != last:
                last = payload
                yield {"data": payload, "retry": RETRY_MS}

            if current.status.is_terminal:
                return
            if await request.is_disconnected():
                return
            await asyncio.sleep(POLL_INTERVAL_SECS)

    return EventSourceResponse(events())


@router.get("/jobs/{job_id}/export")
async def export_job(
    job_id: str,
    jobs: JobRepositoryDep,
    pages: PageRepositoryDep,
    activity: ActivityLogDep,
    pdf_cache: PdfCacheDep,
    format: Annotated[str, Query(pattern="^(csv|json|pdf)$")] = "csv",
    detail: Annotated[bool, Query()] = False,
) -> Response:
    """CA-001.9 e CA-004.2: CSV, JSON ou PDF, sempre como download.

    `detail` so vale para o PDF: acrescenta uma secao por pagina.

    Cada download gera **uma** linha no log de atividades (CA-010.4), com o
    formato pedido: o registro vem antes da geracao porque e o pedido do
    usuario que a CA manda registrar, e um PDF que falhou ao ser desenhado
    ainda foi uma exportacao tentada daquele job.
    """
    job = await jobs.get(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="job nao encontrado")

    await activity.record(
        ActivityAction.EXPORTED,
        ActivityEntity.JOB,
        job_id,
        details={"format": format, "detail": detail, "url": job.url},
    )

    if format == "pdf":
        return await _export_pdf(job, pages, jobs, pdf_cache, detail=detail)

    found = list(await pages.list_for_job(job_id))
    results = await pages.results_for_job(job_id)
    skipped = await jobs.list_skipped(job_id)

    if format == "json":
        body = build_json(job, found, results, skipped)
        media_type = "application/json"
        suffix = "json"
    else:
        body = build_csv(job, found, results, skipped)
        media_type = "text/csv; charset=utf-8"
        suffix = "csv"

    return Response(
        content=body,
        media_type=media_type,
        headers={"Content-Disposition": f'attachment; filename="geo-analyzer-{job_id}.{suffix}"'},
    )


async def _export_pdf(
    job: Job,
    pages: PageRepositoryDep,
    jobs: JobRepositoryDep,
    cache: PdfCacheDep,
    *,
    detail: bool,
) -> Response:
    """PDF do job (CA-004.2), com cache de 10 min por `job_id + detail`.

    So job terminado entra no cache: o PDF de um job em andamento congelaria um
    retrato parcial por 10 minutos enquanto a analise segue gravando paginas.
    Geracao e disco rodam em thread (`asyncio.to_thread`): o ReportLab e
    sincrono e nao pode travar o event loop, que tambem serve o SSE.
    """
    cacheable = job.status.is_terminal
    body = await asyncio.to_thread(cache.get, job.id, detail=detail) if cacheable else None

    if body is None:
        found = list(await pages.list_for_job(job.id))
        results = await pages.results_for_job(job.id)
        report = build_report(
            job,
            found,
            results,
            detail=detail,
            generated_at=datetime.now(UTC),
            skipped=await jobs.list_skipped(job.id),
        )
        body = await asyncio.to_thread(pdf_report.render_job_report, report)
        if cacheable:
            await asyncio.to_thread(cache.put, job.id, detail=detail, data=body)

    suffix = "-detalhado" if detail else ""
    return Response(
        content=body,
        media_type="application/pdf",
        headers={
            "Content-Disposition": f'attachment; filename="geo-analyzer-{job.id}{suffix}.pdf"'
        },
    )


def _snapshot(job: Job) -> dict[str, Any]:
    """Payload da CA-001.6, com a espera por slot de dominio da CA-012.2.

    `domain_wait_message` vem preenchida so enquanto o job esta em
    `queued_domain_limit`: e a frase "Aguardando slot de crawl para <dominio>..."
    que a CA-012.2 pede **no stream**, e nao apenas na tela. Fora dessa espera
    ela e `null`, e a tela apaga o aviso sozinha.
    """
    return {
        "status": job.status.value,
        "awaiting_selection": job.awaiting_selection,
        "domain_wait_message": job.domain_wait_message,
        "total_pages": job.total_pages,
        "processed_pages": job.processed_pages,
        "progress_percent": job.progress_percent,
        "warning_message": job.warning_message,
        "error_message": job.error_message,
    }


def _simulation_snapshot(simulation: Simulation) -> dict[str, Any]:
    """Payload de progresso da simulacao: respostas geradas de N (SPEC-022)."""
    return {
        "status": simulation.status.value,
        "variant": simulation.pending_variant.value,
        "total_answers": simulation.total_answers,
        "processed_answers": simulation.processed_answers,
        "progress_percent": simulation.progress_percent,
        "error_message": simulation.error_message,
    }
