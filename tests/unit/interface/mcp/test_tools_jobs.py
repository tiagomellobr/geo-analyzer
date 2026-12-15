"""T-024.7 — enfileirar, acompanhar e ler o resultado (CA-024.7)."""

from __future__ import annotations

import dataclasses
from datetime import UTC, datetime

import pytest

from geo_analyzer.domain.entities.job import Job, JobStatus
from geo_analyzer.domain.entities.page import Badge, Page
from geo_analyzer.interface.mcp.context import NO_WORKER_WARNING, McpContext
from geo_analyzer.interface.mcp.envelope import (
    INVALID_REQUEST,
    JOB_NOT_COMPLETED,
    NOT_FOUND,
    McpToolError,
)
from geo_analyzer.interface.mcp.tools.jobs import (
    build_get_job,
    build_get_job_results,
    build_start_site_analysis,
)
from tests.builders import results
from tests.doubles import InMemoryJobRepository, InMemoryPageRepository, InMemoryWorkerHeartbeats

SITE = "https://exemplo.com.br/"


async def _completed(
    jobs: InMemoryJobRepository, pages: InMemoryPageRepository, *, how_many: int = 3
) -> Job:
    job = await jobs.add(
        Job(
            id="job-1",
            url=SITE,
            status=JobStatus.COMPLETED,
            weight_profile="geral",
            auto_select=True,
            total_pages=how_many,
            processed_pages=how_many,
            created_at=datetime.now(UTC),
            finished_at=datetime.now(UTC),
        )
    )
    for indice in range(how_many):
        await pages.add(
            Page(
                id=f"page-{indice}",
                job_id=job.id,
                url=f"{SITE}pagina-{indice}",
                title=f"Pagina {indice}",
                word_count=500,
                geo_score=40.0 + indice * 20.0,
                badge=Badge.from_score(40.0 + indice * 20.0),
            ),
            list(
                results(
                    quotation_addition=min(100.0, 30.0 + indice * 15), cite_sources=90.0
                ).values()
            ),
        )
    return job


async def test_enfileira_job_pendente_e_acorda_o_worker(
    mcp_ctx: McpContext, jobs: InMemoryJobRepository, queue: object
) -> None:
    envelope = await build_start_site_analysis(mcp_ctx)(url=SITE)
    assert envelope.error is None
    assert envelope.data is not None
    assert envelope.data.job.status == JobStatus.PENDING.value
    assert envelope.data.next_tool == "geo_get_job"
    assert len(jobs.jobs) == 1
    assert queue.calls == 1  # type: ignore[attr-defined]


async def test_registra_a_origem_mcp_no_log_de_atividade(
    mcp_ctx: McpContext, activity: object
) -> None:
    """CA-010.4: a tela mostra quem pediu a analise; "mcp" e um pedido de agente."""
    await build_start_site_analysis(mcp_ctx)(url=SITE)
    entradas = activity.entries  # type: ignore[attr-defined]
    assert entradas
    assert entradas[-1].details["origin"] == "mcp"


async def test_url_invalida_nao_cria_job(mcp_ctx: McpContext, jobs: InMemoryJobRepository) -> None:
    with pytest.raises(McpToolError) as erro:
        await build_start_site_analysis(mcp_ctx)(url="ftp://exemplo.com")
    assert erro.value.code == INVALID_REQUEST
    assert jobs.jobs == {}


async def test_sem_worker_vivo_a_resposta_avisa(mcp_ctx: McpContext) -> None:
    """No stdio o cliente pode ser o unico processo vivo do produto."""
    sem_batida = dataclasses.replace(mcp_ctx, heartbeats=InMemoryWorkerHeartbeats())
    envelope = await build_start_site_analysis(sem_batida)(url=SITE)
    assert NO_WORKER_WARNING in envelope.warnings


async def test_job_desconhecido_e_not_found(mcp_ctx: McpContext) -> None:
    with pytest.raises(McpToolError) as erro:
        await build_get_job(mcp_ctx)(job_id="nao-existe")
    assert erro.value.code == NOT_FOUND
    assert erro.value.next_step


async def test_andamento_aponta_a_proxima_tool(
    mcp_ctx: McpContext, jobs: InMemoryJobRepository, pages: InMemoryPageRepository
) -> None:
    await _completed(jobs, pages)
    envelope = await build_get_job(mcp_ctx)(job_id="job-1")
    assert envelope.data is not None
    assert envelope.data.next_tool == "geo_get_job_results"


async def test_job_em_andamento_manda_chamar_de_novo(
    mcp_ctx: McpContext, jobs: InMemoryJobRepository
) -> None:
    await jobs.add(
        Job(
            id="job-2",
            url=SITE,
            status=JobStatus.ANALYZING,
            weight_profile="geral",
            auto_select=True,
            created_at=datetime.now(UTC),
        )
    )
    envelope = await build_get_job(mcp_ctx)(job_id="job-2")
    assert envelope.data is not None
    assert envelope.data.next_tool == "geo_get_job"


async def test_resultado_de_job_nao_concluido_e_recusado(
    mcp_ctx: McpContext, jobs: InMemoryJobRepository
) -> None:
    """Resultado parcial faria o agente decidir sobre metade das paginas."""
    await jobs.add(
        Job(
            id="job-3",
            url=SITE,
            status=JobStatus.ANALYZING,
            weight_profile="geral",
            auto_select=True,
            created_at=datetime.now(UTC),
        )
    )
    with pytest.raises(McpToolError) as erro:
        await build_get_job_results(mcp_ctx)(job_id="job-3")
    assert erro.value.code == JOB_NOT_COMPLETED
    assert "geo_get_job" in (erro.value.next_step or "")


async def test_resultado_vem_em_janela_e_declara_o_que_ficou_de_fora(
    mcp_ctx: McpContext, jobs: InMemoryJobRepository, pages: InMemoryPageRepository
) -> None:
    await _completed(jobs, pages, how_many=5)
    envelope = await build_get_job_results(mcp_ctx)(job_id="job-1", limit=2)
    assert envelope.data is not None
    assert envelope.data.returned_pages == 2
    assert envelope.data.total_pages == 5
    assert envelope.data.omitted_pages == 3
    assert envelope.warnings


async def test_max_score_filtra_as_paginas_fracas(
    mcp_ctx: McpContext, jobs: InMemoryJobRepository, pages: InMemoryPageRepository
) -> None:
    await _completed(jobs, pages, how_many=3)  # scores 40, 60, 80
    envelope = await build_get_job_results(mcp_ctx)(job_id="job-1", max_score=60.0)
    assert envelope.data is not None
    assert {pagina.geo_score for pagina in envelope.data.pages} == {40.0, 60.0}


async def test_with_criteria_false_encolhe_a_resposta(
    mcp_ctx: McpContext, jobs: InMemoryJobRepository, pages: InMemoryPageRepository
) -> None:
    await _completed(jobs, pages, how_many=1)
    envelope = await build_get_job_results(mcp_ctx)(job_id="job-1", with_criteria=False)
    assert envelope.data is not None
    assert envelope.data.pages[0].criteria == []
    assert envelope.data.pages[0].failed_criteria is not None
