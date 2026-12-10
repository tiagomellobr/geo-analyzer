"""T-007.4 — `CompareJobsUseCase`: achar *qual* e a execucao anterior.

Sem banco: o repositorio e dublê em memoria. O que se verifica e a escolha do
vizinho — a funcao pura `build_comparison` tem teste proprio.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from geo_analyzer.application.errors import JobNotFound
from geo_analyzer.application.use_cases.compare_jobs import CompareJobsUseCase, is_comparable
from geo_analyzer.domain.entities.job import Job, JobStatus
from geo_analyzer.domain.entities.page import Badge, Page
from tests.doubles import InMemoryJobRepository, InMemoryPageRepository

SITE = "https://site.com/"
OUTRO = "https://outro.com/"
BASE = datetime(2026, 12, 1, 9, 0, tzinfo=UTC)


@pytest.fixture
def jobs() -> InMemoryJobRepository:
    return InMemoryJobRepository()


@pytest.fixture
def pages() -> InMemoryPageRepository:
    return InMemoryPageRepository()


@pytest.fixture
def use_case(jobs: InMemoryJobRepository, pages: InMemoryPageRepository) -> CompareJobsUseCase:
    return CompareJobsUseCase(jobs=jobs, pages=pages)


async def _job(
    jobs: InMemoryJobRepository,
    indice: int,
    *,
    url: str = SITE,
    status: JobStatus = JobStatus.COMPLETED,
) -> Job:
    return await jobs.add(
        Job(
            id=f"j{indice}",
            url=url,
            status=status,
            created_at=BASE + timedelta(days=indice),
        )
    )


async def _page(pages: InMemoryPageRepository, job_id: str, caminho: str, score: float) -> None:
    await pages.add(
        Page(
            id=f"{job_id}-{caminho}",
            job_id=job_id,
            url=f"{SITE}{caminho}",
            geo_score=score,
            badge=Badge.from_score(score),
        )
    )


class TestEscolhaDoAnterior:
    async def test_pega_o_completed_imediatamente_anterior(
        self, jobs: InMemoryJobRepository, use_case: CompareJobsUseCase
    ) -> None:
        await _job(jobs, 1)
        await _job(jobs, 2)
        atual = await _job(jobs, 3)
        anterior = await use_case.previous_of(atual)
        assert anterior is not None
        assert anterior.id == "j2"

    async def test_ignora_execucao_posterior(
        self, jobs: InMemoryJobRepository, use_case: CompareJobsUseCase
    ) -> None:
        atual = await _job(jobs, 1)
        await _job(jobs, 5)
        assert await use_case.previous_of(atual) is None

    async def test_ignora_job_que_nao_concluiu(
        self, jobs: InMemoryJobRepository, use_case: CompareJobsUseCase
    ) -> None:
        """Comparar com um job que falhou mostraria uma queda que nao houve."""
        await _job(jobs, 1, status=JobStatus.FAILED)
        atual = await _job(jobs, 2)
        assert await use_case.previous_of(atual) is None

    async def test_ignora_outro_dominio(
        self, jobs: InMemoryJobRepository, use_case: CompareJobsUseCase
    ) -> None:
        await _job(jobs, 1, url=OUTRO)
        atual = await _job(jobs, 2)
        assert await use_case.previous_of(atual) is None

    async def test_nao_compara_o_job_consigo_mesmo(
        self, jobs: InMemoryJobRepository, use_case: CompareJobsUseCase
    ) -> None:
        atual = await _job(jobs, 1)
        assert await use_case.previous_of(atual) is None


class TestExecute:
    async def test_job_inexistente_levanta(self, use_case: CompareJobsUseCase) -> None:
        with pytest.raises(JobNotFound):
            await use_case.execute("fantasma")

    async def test_sem_anterior_devolve_none_em_vez_de_levantar(
        self, jobs: InMemoryJobRepository, use_case: CompareJobsUseCase
    ) -> None:
        """ "Nao existe" e "nao tem anterior" sao respostas HTTP diferentes."""
        await _job(jobs, 1)
        assert await use_case.execute("j1") is None

    async def test_monta_a_comparacao_com_as_paginas_dos_dois_jobs(
        self,
        jobs: InMemoryJobRepository,
        pages: InMemoryPageRepository,
        use_case: CompareJobsUseCase,
    ) -> None:
        await _job(jobs, 1)
        await _job(jobs, 2)
        await _page(pages, "j1", "a", 50.0)
        await _page(pages, "j2", "a", 80.0)

        view = await use_case.execute("j2")

        assert view is not None
        assert view.previous.id == "j1"
        assert view.current.id == "j2"
        assert view.improved[0].delta == pytest.approx(30.0)


class TestJobComparavel:
    """Job em andamento ainda nao gravou as paginas dele: comparar nesse estado
    apresentaria o site anterior inteiro como "removido"."""

    async def test_job_em_andamento_nao_compara(
        self,
        jobs: InMemoryJobRepository,
        pages: InMemoryPageRepository,
        use_case: CompareJobsUseCase,
    ) -> None:
        await _job(jobs, 1)
        await _page(pages, "j1", "a", 50.0)
        await _job(jobs, 2, status=JobStatus.CRAWLING)

        assert is_comparable(await jobs.get("j2")) is False  # type: ignore[arg-type]
        assert await use_case.execute("j2") is None

    async def test_job_que_falhou_nao_compara(
        self, jobs: InMemoryJobRepository, use_case: CompareJobsUseCase
    ) -> None:
        await _job(jobs, 1)
        await _job(jobs, 2, status=JobStatus.FAILED)
        assert await use_case.execute("j2") is None

    async def test_job_concluido_compara(
        self, jobs: InMemoryJobRepository, use_case: CompareJobsUseCase
    ) -> None:
        await _job(jobs, 1)
        await _job(jobs, 2)
        assert is_comparable(await jobs.get("j2")) is True  # type: ignore[arg-type]
        assert await use_case.execute("j2") is not None


class TestAnteriorForaDaPaginaDeHistorico:
    async def test_acha_o_vizinho_de_um_job_antigo(
        self, jobs: InMemoryJobRepository, use_case: CompareJobsUseCase
    ) -> None:
        """A busca e consulta dirigida, nao recorte das N mais recentes: um site
        com agendamento diario passa de 100 execucoes em tres meses, e o
        vizinho de um job antigo nao esta entre as mais novas."""
        for indice in range(1, 151):
            await _job(jobs, indice)

        antigo = await jobs.get("j5")
        assert antigo is not None
        anterior = await use_case.previous_of(antigo)
        assert anterior is not None
        assert anterior.id == "j4"
