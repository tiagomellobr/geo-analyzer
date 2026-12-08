"""T-006.5 — `SelectPagesUseCase`. Sem rede, sem banco.

Criterio da task: enviar 150 URLs com `MAX_PAGES_PER_JOB=100` persiste
exatamente 100 (CA-006.3). Os demais testes cobrem a selecao vazia, o job que
nao espera selecao e a recusa de URL que nao foi descoberta.
"""

from __future__ import annotations

import pytest

from geo_analyzer.application.errors import JobNotAwaitingSelection, JobNotFound
from geo_analyzer.application.use_cases.select_pages import SelectPagesUseCase
from geo_analyzer.domain.entities.job import Job, JobStatus
from geo_analyzer.domain.errors import EmptySelection
from geo_analyzer.settings import Settings
from tests.doubles import InMemoryJobRepository

SITE = "https://selecao.exemplo/"


def _settings(**kwargs: object) -> Settings:
    return Settings(
        DATABASE_URL="postgresql+asyncpg://geo:geo@127.0.0.1:5433/geo_test",
        _env_file=None,  # type: ignore[call-arg]
        **kwargs,  # type: ignore[arg-type]
    )


async def _awaiting(
    jobs: InMemoryJobRepository, *, discovered: int, status: JobStatus = JobStatus.SELECTING
) -> list[str]:
    """Job parado na selecao, com `discovered` URLs descobertas."""
    urls = [f"{SITE}p{n}" for n in range(discovered)]
    await jobs.add(Job(id="j1", url=SITE, status=status))
    await jobs.add_discovered("j1", urls)
    return urls


def _use_case(jobs: InMemoryJobRepository, *, limit: int = 100) -> SelectPagesUseCase:
    return SelectPagesUseCase(jobs=jobs, settings=_settings(MAX_PAGES_PER_JOB=limit))


async def test_cento_e_cinquenta_urls_com_limite_cem_persiste_cem() -> None:
    """CA-006.3: o back-end trunca, mesmo que o front-end nao tenha truncado."""
    jobs = InMemoryJobRepository()
    urls = await _awaiting(jobs, discovered=150)

    job = await _use_case(jobs, limit=100).execute("j1", urls)

    assert job.pages_list is not None
    assert len(job.pages_list) == 100
    assert job.total_pages == 100
    assert jobs.jobs["j1"].pages_list == job.pages_list, "a selecao foi persistida"


async def test_selecao_fica_na_ordem_de_descoberta() -> None:
    """A ordem vem do banco, nao do formulario: o corte e sempre o mesmo."""
    jobs = InMemoryJobRepository()
    urls = await _awaiting(jobs, discovered=5)

    job = await _use_case(jobs, limit=3).execute("j1", list(reversed(urls)))

    assert job.pages_list == (f"{SITE}p0", f"{SITE}p1", f"{SITE}p2")


async def test_job_continua_em_selecting_esperando_o_worker() -> None:
    """Quem analisa e o worker: a rota nao muda o status, so grava a selecao."""
    jobs = InMemoryJobRepository()
    urls = await _awaiting(jobs, discovered=2)

    job = await _use_case(jobs).execute("j1", urls)

    assert job.status is JobStatus.SELECTING
    assert job.ready_for_analysis is True
    assert job.awaiting_selection is False


async def test_url_que_nao_foi_descoberta_e_descartada() -> None:
    """Defesa contra formulario montado a mao: so URL descoberta entra.

    Aceitar uma URL arbitraria faria o crawler baixar o que o atacante quisesse,
    contornando a validacao de host (CA-001.2) e o robots.txt (CA-003.3).
    """
    jobs = InMemoryJobRepository()
    urls = await _awaiting(jobs, discovered=2)

    job = await _use_case(jobs).execute("j1", [*urls, "https://ataque.exemplo/interno"])

    assert job.pages_list == tuple(urls)


async def test_selecao_so_com_url_estranha_e_selecao_vazia() -> None:
    jobs = InMemoryJobRepository()
    await _awaiting(jobs, discovered=2)

    with pytest.raises(EmptySelection):
        await _use_case(jobs).execute("j1", ["https://ataque.exemplo/interno"])

    assert jobs.jobs["j1"].pages_list is None, "nada gravado, nada enfileirado"


async def test_selecao_vazia_nao_inicia_analise() -> None:
    """CA-006.3: erro, e o job continua esperando a escolha."""
    jobs = InMemoryJobRepository()
    await _awaiting(jobs, discovered=3)

    with pytest.raises(EmptySelection):
        await _use_case(jobs).execute("j1", [])

    job = jobs.jobs["j1"]
    assert job.pages_list is None
    assert job.awaiting_selection is True


@pytest.mark.parametrize(
    "status",
    [
        JobStatus.PENDING,
        JobStatus.DISCOVERING,
        JobStatus.CRAWLING,
        JobStatus.ANALYZING,
        JobStatus.COMPLETED,
        JobStatus.CANCELLED,
    ],
)
async def test_job_que_nao_espera_selecao_e_recusado(status: JobStatus) -> None:
    jobs = InMemoryJobRepository()
    await _awaiting(jobs, discovered=2, status=status)

    with pytest.raises(JobNotAwaitingSelection):
        await _use_case(jobs).execute("j1", [f"{SITE}p0"])


async def test_segunda_submissao_e_recusada() -> None:
    """A primeira gravou `pages_list`: o job nao espera mais selecao."""
    jobs = InMemoryJobRepository()
    urls = await _awaiting(jobs, discovered=2)
    use_case = _use_case(jobs)
    await use_case.execute("j1", urls)

    with pytest.raises(JobNotAwaitingSelection):
        await use_case.execute("j1", urls[:1])

    assert jobs.jobs["j1"].pages_list == tuple(urls), "a primeira selecao nao foi sobrescrita"


async def test_job_inexistente() -> None:
    with pytest.raises(JobNotFound):
        await _use_case(InMemoryJobRepository()).execute("fantasma", [f"{SITE}p0"])
