"""T-024.8/T-024.9 — historico, benchmark e simulacao (CA-024.8, CA-024.9)."""

from __future__ import annotations

import dataclasses
from datetime import UTC, datetime

import pytest

from geo_analyzer.domain.entities.job import Job, JobStatus
from geo_analyzer.domain.entities.page import Badge, Page
from geo_analyzer.interface.mcp.context import McpContext
from geo_analyzer.interface.mcp.envelope import (
    INVALID_REQUEST,
    SIMULATION_UNAVAILABLE,
    McpToolError,
)
from geo_analyzer.interface.mcp.tools.insights import build_benchmark_tool, build_history_tool
from geo_analyzer.interface.mcp.tools.simulation import build_simulate_visibility
from tests.doubles import (
    InMemoryJobRepository,
    InMemoryPageRepository,
    InMemorySimulationRepository,
)
from tests.unit.interface.mcp.conftest import RecordingQueue, StubLlm

SITE = "https://exemplo.com.br/"


async def _run(
    jobs: InMemoryJobRepository,
    pages: InMemoryPageRepository,
    identifier: str,
    *,
    profile: str = "geral",
    score: float = 70.0,
) -> Job:
    job = await jobs.add(
        Job(
            id=identifier,
            url=SITE,
            status=JobStatus.COMPLETED,
            weight_profile=profile,
            auto_select=True,
            total_pages=2,
            processed_pages=2,
            created_at=datetime.now(UTC),
            finished_at=datetime.now(UTC),
        )
    )
    await pages.add(
        Page(
            id=f"{identifier}-page",
            job_id=job.id,
            url=f"{SITE}pagina",
            title="Pagina",
            word_count=400,
            geo_score=score,
            badge=Badge.from_score(score),
        )
    )
    return job


async def test_historico_vazio_diz_o_que_fazer(mcp_ctx: McpContext) -> None:
    envelope = await build_history_tool(mcp_ctx)(site="exemplo.com.br")
    assert envelope.data is not None
    assert envelope.data.total_runs == 0
    assert any("geo_start_site_analysis" in aviso for aviso in envelope.warnings)


async def test_historico_lista_as_execucoes_do_dominio(
    mcp_ctx: McpContext, jobs: InMemoryJobRepository, pages: InMemoryPageRepository
) -> None:
    await _run(jobs, pages, "job-a")
    await _run(jobs, pages, "job-b")
    envelope = await build_history_tool(mcp_ctx)(site=SITE)
    assert envelope.data is not None
    assert envelope.data.site == "exemplo.com.br"
    assert envelope.data.total_runs == 2
    assert len(envelope.data.runs) == 2


async def test_historico_avisa_quando_mistura_perfis(
    mcp_ctx: McpContext, jobs: InMemoryJobRepository, pages: InMemoryPageRepository
) -> None:
    """Score de perfis diferentes nao se compara; silenciar viraria tendencia falsa."""
    await _run(jobs, pages, "job-a", profile="geral")
    await _run(jobs, pages, "job-b", profile="factual")
    envelope = await build_history_tool(mcp_ctx)(site=SITE)
    assert envelope.data is not None
    assert envelope.data.mixed_profiles is True
    assert any("perfis" in aviso for aviso in envelope.warnings)


async def test_historico_exige_um_dominio(mcp_ctx: McpContext) -> None:
    with pytest.raises(McpToolError) as erro:
        await build_history_tool(mcp_ctx)(site="   ")
    assert erro.value.code == INVALID_REQUEST


async def test_benchmark_cria_e_enfileira(mcp_ctx: McpContext, jobs: InMemoryJobRepository) -> None:
    envelope = await build_benchmark_tool(mcp_ctx)(
        url=SITE, competitors=["https://concorrente.com.br/"]
    )
    assert envelope.data is not None
    assert envelope.data.competitors
    assert envelope.data.enqueued_jobs
    assert envelope.data.next_tool == "geo_get_job"
    assert jobs.jobs


async def test_benchmark_sem_concorrente_e_recusado(mcp_ctx: McpContext) -> None:
    with pytest.raises(McpToolError) as erro:
        await build_benchmark_tool(mcp_ctx)(url=SITE, competitors=[])
    assert erro.value.code == INVALID_REQUEST


async def test_benchmark_recusa_o_proprio_site_como_concorrente(mcp_ctx: McpContext) -> None:
    with pytest.raises(McpToolError) as erro:
        await build_benchmark_tool(mcp_ctx)(url=SITE, competitors=[SITE])
    assert erro.value.code == INVALID_REQUEST
    assert erro.value.next_step


async def test_simulacao_sem_chave_de_ia_nao_tem_fallback(mcp_ctx: McpContext) -> None:
    """Unica funcionalidade sem heuristica: nao adianta o agente repetir."""
    with pytest.raises(McpToolError) as erro:
        await build_simulate_visibility(mcp_ctx)(query="como medir retencao", target_url=SITE)
    assert erro.value.code == SIMULATION_UNAVAILABLE
    assert "nao adianta repetir" in (erro.value.next_step or "")


def _with_llm(ctx: McpContext) -> McpContext:
    return dataclasses.replace(ctx, llm=StubLlm())


async def test_sem_confirm_devolve_orcamento_e_nao_cria_nada(mcp_ctx: McpContext) -> None:
    """O orcamento precisa ser lido antes de ser aceito: duas chamadas."""
    ctx = _with_llm(mcp_ctx)
    envelope = await build_simulate_visibility(ctx)(
        query="como medir retencao", target_url=SITE, competitors=["https://outro.com.br/"]
    )
    assert envelope.data is not None
    assert envelope.data.total_calls > 0
    assert envelope.data.confirm_hint
    assert isinstance(ctx.simulations, InMemorySimulationRepository)
    assert not ctx.simulations.simulations
    assert ctx.queue is not None
    assert isinstance(ctx.queue, RecordingQueue)
    assert ctx.queue.calls == 0


async def test_confirm_cria_e_enfileira_a_simulacao(mcp_ctx: McpContext) -> None:
    ctx = _with_llm(mcp_ctx)
    envelope = await build_simulate_visibility(ctx)(
        query="como medir retencao", target_url=SITE, confirm=True
    )
    assert envelope.data is not None
    assert isinstance(ctx.simulations, InMemorySimulationRepository)
    assert ctx.simulations.simulations
    assert isinstance(ctx.queue, RecordingQueue)
    assert ctx.queue.calls == 1


async def test_simulacao_diz_que_nao_e_o_perplexity(mcp_ctx: McpContext) -> None:
    """CA-022.7: a engine e o modelo do servidor, nao o buscador real."""
    envelope = await build_simulate_visibility(_with_llm(mcp_ctx))(
        query="como medir retencao", target_url=SITE
    )
    assert envelope.data is not None
    assert envelope.data.engine_label


async def test_simulacao_recusa_mais_de_quatro_concorrentes(mcp_ctx: McpContext) -> None:
    with pytest.raises(McpToolError) as erro:
        await build_simulate_visibility(_with_llm(mcp_ctx))(
            query="como medir retencao",
            target_url=SITE,
            competitors=[f"https://c{i}.com.br/" for i in range(5)],
        )
    assert erro.value.code == INVALID_REQUEST


async def test_benchmark_enfileira_um_job_por_fonte(
    mcp_ctx: McpContext, jobs: InMemoryJobRepository
) -> None:
    """CA-024.8: referencia mais quatro concorrentes = cinco analises."""
    envelope = await build_benchmark_tool(mcp_ctx)(
        url=SITE,
        competitors=[f"https://concorrente-{i}.com.br/" for i in range(4)],
    )
    assert envelope.data is not None
    assert len(envelope.data.competitors) == 4
    assert len(envelope.data.enqueued_jobs) == 5
    assert len(jobs.jobs) == 5
