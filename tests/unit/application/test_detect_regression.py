"""T-007.5 — `DetectRegressionUseCase` (CA-007.3). Sem banco, sem rede.

A regra do limite esta em `detect_regression` e tem teste de dominio. Aqui o
que importa e o que o caso de uso faz com o historico: com quem compara, e que
nenhuma falha dele reprova o job.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import UTC, datetime, timedelta

import pytest

from geo_analyzer.application.use_cases.detect_regression import DetectRegressionUseCase
from geo_analyzer.domain.entities.job import Job, JobStatus
from geo_analyzer.domain.entities.page import Badge, Page
from tests.doubles import InMemoryJobRepository, InMemoryPageRepository

SITE = "https://site.com/"
BASE = datetime(2026, 12, 1, 9, 0, tzinfo=UTC)


@pytest.fixture
def jobs() -> InMemoryJobRepository:
    return InMemoryJobRepository()


@pytest.fixture
def pages() -> InMemoryPageRepository:
    return InMemoryPageRepository()


def _use_case(
    jobs: InMemoryJobRepository, pages: InMemoryPageRepository, *, limite: float = 5.0
) -> DetectRegressionUseCase:
    return DetectRegressionUseCase(jobs=jobs, pages=pages, threshold=limite)


async def _execucao(
    jobs: InMemoryJobRepository,
    pages: InMemoryPageRepository,
    indice: int,
    scores: Sequence[float],
    *,
    url: str = SITE,
    status: JobStatus = JobStatus.COMPLETED,
    weight_profile: str = "geral",
) -> Job:
    job = await jobs.add(
        Job(
            id=f"j{indice}",
            url=url,
            status=status,
            weight_profile=weight_profile,
            created_at=BASE + timedelta(days=indice),
        )
    )
    for posicao, score in enumerate(scores):
        await pages.add(
            Page(
                id=f"j{indice}-p{posicao}",
                job_id=job.id,
                url=f"{url}p{posicao}",
                geo_score=score,
                badge=Badge.from_score(score),
            )
        )
    return job


class TestDeteccao:
    async def test_queda_no_limite_grava_a_nota(
        self, jobs: InMemoryJobRepository, pages: InMemoryPageRepository
    ) -> None:
        await _execucao(jobs, pages, 1, [80.0])
        atual = await _execucao(jobs, pages, 2, [75.0])

        nota = await _use_case(jobs, pages).execute(atual)

        assert nota is not None
        assert nota.previous_job_id == "j1"
        assert nota.drop == pytest.approx(5.0)

    async def test_queda_pequena_nao_gera_nota(
        self, jobs: InMemoryJobRepository, pages: InMemoryPageRepository
    ) -> None:
        await _execucao(jobs, pages, 1, [80.0])
        atual = await _execucao(jobs, pages, 2, [78.0])
        assert await _use_case(jobs, pages).execute(atual) is None

    async def test_compara_medias_e_nao_paginas_individuais(
        self, jobs: InMemoryJobRepository, pages: InMemoryPageRepository
    ) -> None:
        """CA-007.3 fala do GEO Score **medio** do job."""
        await _execucao(jobs, pages, 1, [90.0, 90.0])
        atual = await _execucao(jobs, pages, 2, [90.0, 50.0])
        nota = await _use_case(jobs, pages).execute(atual)
        assert nota is not None
        assert nota.previous_score == pytest.approx(90.0)
        assert nota.current_score == pytest.approx(70.0)

    async def test_primeira_execucao_do_site_nao_tem_alerta(
        self, jobs: InMemoryJobRepository, pages: InMemoryPageRepository
    ) -> None:
        atual = await _execucao(jobs, pages, 1, [10.0])
        assert await _use_case(jobs, pages).execute(atual) is None

    async def test_job_sem_pagina_analisada_nao_alerta(
        self, jobs: InMemoryJobRepository, pages: InMemoryPageRepository
    ) -> None:
        await _execucao(jobs, pages, 1, [90.0])
        atual = await _execucao(jobs, pages, 2, [])
        assert await _use_case(jobs, pages).execute(atual) is None


class TestLimiteDesligado:
    async def test_limite_zero_nao_consulta_nem_alerta(
        self, jobs: InMemoryJobRepository, pages: InMemoryPageRepository
    ) -> None:
        await _execucao(jobs, pages, 1, [90.0])
        atual = await _execucao(jobs, pages, 2, [10.0])
        use_case = _use_case(jobs, pages, limite=0)
        assert use_case.enabled is False
        assert await use_case.execute(atual) is None


class TestPerfilDePeso:
    """Trocar o perfil muda a regua: a queda nao e do site."""

    async def test_perfil_diferente_nao_gera_alerta(
        self, jobs: InMemoryJobRepository, pages: InMemoryPageRepository
    ) -> None:
        await _execucao(jobs, pages, 1, [90.0], weight_profile="geral")
        atual = await _execucao(jobs, pages, 2, [10.0], weight_profile="factual")
        assert await _use_case(jobs, pages).execute(atual) is None

    async def test_mesmo_perfil_continua_alertando(
        self, jobs: InMemoryJobRepository, pages: InMemoryPageRepository
    ) -> None:
        await _execucao(jobs, pages, 1, [90.0], weight_profile="factual")
        atual = await _execucao(jobs, pages, 2, [10.0], weight_profile="factual")
        nota = await _use_case(jobs, pages).execute(atual)
        assert nota is not None
        assert nota.drop == pytest.approx(80.0)


class TestResiliencia:
    async def test_falha_ao_consultar_o_historico_nao_reprova_o_job(
        self, pages: InMemoryPageRepository
    ) -> None:
        """CA-007.3 e um alerta: pior caso aceitavel e job sem aviso."""

        class JobsQueFalham(InMemoryJobRepository):
            async def previous_completed(self, site_url: str, **kwargs: object) -> Job | None:
                raise RuntimeError("banco fora")

        jobs = JobsQueFalham()
        await _execucao(jobs, pages, 1, [90.0])
        atual = await _execucao(jobs, pages, 2, [10.0])
        assert await _use_case(jobs, pages).execute(atual) is None
