"""Rotas de dados: progresso por SSE (T-001.13) e export (T-001.17)."""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator
from typing import Annotated, Any

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import Response
from sse_starlette.sse import EventSourceResponse

from geo_analyzer.application.queries.export import build_csv, build_json
from geo_analyzer.domain.entities.job import Job
from geo_analyzer.interface.deps import JobRepositoryDep, PageRepositoryDep

router = APIRouter(include_in_schema=False)

POLL_INTERVAL_SECS = 0.5
RETRY_MS = 3000
"""`retry: 3000` da CA-001.6. Nesta versao do sse-starlette o retry e por evento,
nao do response: vai em todo evento emitido."""


@router.get("/jobs/{job_id}/status")
async def job_status(request: Request, job_id: str, jobs: JobRepositoryDep) -> EventSourceResponse:
    """Stream SSE do progresso; encerra quando o job atinge estado terminal."""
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
    format: Annotated[str, Query(pattern="^(csv|json)$")] = "csv",
) -> Response:
    """CA-001.9: CSV ou JSON, sempre como download."""
    job = await jobs.get(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="job nao encontrado")

    found = list(await pages.list_for_job(job_id))
    results = {page.id: await pages.results_for_page(page.id) for page in found}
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


def _snapshot(job: Job) -> dict[str, Any]:
    """Payload da CA-001.6."""
    return {
        "status": job.status.value,
        "total_pages": job.total_pages,
        "processed_pages": job.processed_pages,
        "progress_percent": job.progress_percent,
        "warning_message": job.warning_message,
        "error_message": job.error_message,
    }
