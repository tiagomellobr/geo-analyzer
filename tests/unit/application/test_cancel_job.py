"""T-013.2 — cancelamento manual de um job (CA-013.1).

Sem banco: o repositorio e o duble em memoria. O que se verifica aqui e a regra
— quais status aceitam cancelamento e o que o cancelamento grava —, nao a borda
HTTP, que tem teste proprio em `tests/integration/test_web_routes.py`.
"""

from __future__ import annotations

from datetime import UTC, datetime

import pytest

from geo_analyzer.application.errors import JobAlreadyFinished, JobNotFound
from geo_analyzer.application.use_cases.cancel_job import CancelJobUseCase
from geo_analyzer.domain.entities.job import Job, JobStatus
from tests.doubles import InMemoryJobRepository

SITE = "https://exemplo.com/"

ATIVOS = (
    JobStatus.PENDING,
    JobStatus.DISCOVERING,
    JobStatus.SELECTING,
    JobStatus.QUEUED_DOMAIN_LIMIT,
    JobStatus.CRAWLING,
    JobStatus.ANALYZING,
)
"""Exatamente a lista da CA-013.1."""


async def _repo(status: JobStatus, **campos: object) -> InMemoryJobRepository:
    jobs = InMemoryJobRepository()
    await jobs.add(
        Job(
            id="j1",
            url=SITE,
            status=status,
            created_at=datetime(2026, 12, 14, tzinfo=UTC),
            **campos,
        )  # type: ignore[arg-type]
    )
    return jobs


@pytest.mark.parametrize("status", ATIVOS)
async def test_cancela_em_todo_status_ativo(status: JobStatus) -> None:
    """CA-013.1 — a lista de status cancelaveis, um por um."""
    jobs = await _repo(status)

    job = await CancelJobUseCase(jobs=jobs).execute("j1")

    assert job.status is JobStatus.CANCELLED
    assert jobs.jobs["j1"].status is JobStatus.CANCELLED


async def test_cancelamento_registra_a_hora_e_encerra_o_job() -> None:
    """CA-013.2 — `cancelled_at` e o sinal que o worker le entre as paginas."""
    jobs = await _repo(JobStatus.CRAWLING)

    job = await CancelJobUseCase(jobs=jobs).execute("j1")

    assert job.cancelled_at is not None
    assert job.finished_at == job.cancelled_at
    assert job.status.is_terminal


async def test_cancelamento_solta_o_lease_do_job() -> None:
    """Como todo terminal: o job cancelado nao esta mais nas maos de ninguem.

    Isso nao o devolve para a fila — nenhum estado terminal e candidato ao
    claim —, mas tira do banco um dono que nao existe mais.
    """
    jobs = await _repo(
        JobStatus.CRAWLING,
        lock_token="11111111-1111-1111-1111-111111111111",
        locked_until=datetime(2026, 12, 14, 12, tzinfo=UTC),
    )

    job = await CancelJobUseCase(jobs=jobs).execute("j1")

    assert job.lock_token is None
    assert job.locked_until is None


@pytest.mark.parametrize("status", [JobStatus.COMPLETED, JobStatus.FAILED, JobStatus.CANCELLED])
async def test_job_terminal_recusa_o_cancelamento(status: JobStatus) -> None:
    """CA-013.1 — `400` para job que ja terminou, inclusive o ja cancelado."""
    jobs = await _repo(status)

    with pytest.raises(JobAlreadyFinished):
        await CancelJobUseCase(jobs=jobs).execute("j1")

    assert jobs.jobs["j1"].status is status


async def test_segundo_cancelamento_nao_reescreve_a_hora() -> None:
    """Cancelar duas vezes apagaria a hora em que o usuario de fato cancelou."""
    jobs = await _repo(JobStatus.ANALYZING)
    primeiro = await CancelJobUseCase(jobs=jobs).execute("j1")

    with pytest.raises(JobAlreadyFinished):
        await CancelJobUseCase(jobs=jobs).execute("j1")

    assert jobs.jobs["j1"].cancelled_at == primeiro.cancelled_at


async def test_job_inexistente() -> None:
    with pytest.raises(JobNotFound):
        await CancelJobUseCase(jobs=InMemoryJobRepository()).execute("fantasma")
