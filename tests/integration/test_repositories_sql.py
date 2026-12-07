"""T-001.10/T-001.11 — repositorios em PostgreSQL.

Requer banco: `make db-up`. Sem banco, a fixture `db_engine` pula os testes.
O que se verifica aqui e o que nenhum dublê cobre: round-trip real, ordenacao
no SQL e o CASCADE da exclusao (CA-016.3).
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from dataclasses import replace
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from geo_analyzer.domain.entities.criterion import CriterionName, CriterionResult
from geo_analyzer.domain.entities.job import Job, JobStatus
from geo_analyzer.domain.entities.page import Badge, Page
from geo_analyzer.domain.entities.skipped_url import SkippedUrl, SkipReason
from geo_analyzer.infrastructure.db.engine import create_session_factory
from geo_analyzer.infrastructure.db.models import (
    CriterionResultRow,
    JobRow,
    JobSkippedUrlRow,
    PageRow,
)
from geo_analyzer.infrastructure.db.repositories import SqlJobRepository, SqlPageRepository

pytestmark = pytest.mark.db

SITE = "https://repo-test.exemplo/"
AGORA = datetime(2026, 2, 1, 10, 0, tzinfo=UTC)


@pytest.fixture
async def session_factory(
    db_engine: AsyncEngine,
) -> AsyncIterator[async_sessionmaker[AsyncSession]]:
    """Garante as tabelas e remove os jobs do teste no fim (CASCADE leva o resto)."""
    async with db_engine.begin() as conn:
        for table in (
            JobRow.__table__,
            PageRow.__table__,
            CriterionResultRow.__table__,
            JobSkippedUrlRow.__table__,
        ):
            await conn.run_sync(table.create, checkfirst=True)

    factory = create_session_factory(db_engine)
    yield factory

    async with factory() as session:
        await session.execute(delete(JobRow).where(JobRow.url.like("https://repo-test%")))
        await session.commit()


def _job(job_id: str, *, url: str = SITE, **kwargs: object) -> Job:
    return Job(id=job_id, url=url, created_at=AGORA, **kwargs)  # type: ignore[arg-type]


def _page(page_id: str, job_id: str, *, score: float | None = None, url: str | None = None) -> Page:
    return Page(
        id=page_id,
        job_id=job_id,
        url=url or f"{SITE}{page_id}",
        title=f"Pagina {page_id}",
        word_count=400,
        geo_score=score,
        badge=Badge.from_score(score) if score is not None else None,
    )


# ------------------------------------------------------------------ jobs


async def test_add_e_get_round_trip(session_factory: async_sessionmaker[AsyncSession]) -> None:
    repo = SqlJobRepository(session_factory)

    await repo.add(_job("rt-1", weight_profile="factual", total_pages=7))
    recuperado = await repo.get("rt-1")

    assert recuperado is not None
    assert recuperado.url == SITE
    assert recuperado.status is JobStatus.PENDING
    assert recuperado.weight_profile == "factual"
    assert recuperado.total_pages == 7


async def test_get_inexistente_devolve_none(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    assert await SqlJobRepository(session_factory).get("nao-existe") is None


async def test_save_persiste_transicao(session_factory: async_sessionmaker[AsyncSession]) -> None:
    repo = SqlJobRepository(session_factory)
    job = await repo.add(_job("rt-2"))

    avancado = job.transition_to(JobStatus.DISCOVERING, now=AGORA)
    await repo.save(avancado)

    recarregado = await repo.get("rt-2")
    assert recarregado is not None
    assert recarregado.status is JobStatus.DISCOVERING
    assert recarregado.updated_at is not None


async def test_save_de_job_inexistente_insere(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    repo = SqlJobRepository(session_factory)

    await repo.save(_job("rt-3", status=JobStatus.COMPLETED))

    recuperado = await repo.get("rt-3")
    assert recuperado is not None
    assert recuperado.status is JobStatus.COMPLETED


async def test_list_recent_ordena_do_mais_novo(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    repo = SqlJobRepository(session_factory)
    await repo.add(Job(id="rt-velho", url=SITE, created_at=AGORA - timedelta(days=2)))
    await repo.add(Job(id="rt-novo", url=SITE, created_at=AGORA))

    ids = [job.id for job in await repo.list_recent(limit=50)]

    assert ids.index("rt-novo") < ids.index("rt-velho")


async def test_list_by_site_filtra_url_e_status(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    repo = SqlJobRepository(session_factory)
    outro = "https://repo-test.outro/"
    await repo.add(_job("rt-4", status=JobStatus.COMPLETED))
    await repo.add(_job("rt-5", status=JobStatus.PENDING))
    await repo.add(_job("rt-6", url=outro, status=JobStatus.COMPLETED))

    todos = {job.id for job in await repo.list_by_site(SITE)}
    completos = {job.id for job in await repo.list_by_site(SITE, status=JobStatus.COMPLETED)}

    assert {"rt-4", "rt-5"} <= todos
    assert "rt-6" not in todos
    assert "rt-4" in completos
    assert "rt-5" not in completos


async def test_delete_devolve_false_quando_nao_existe(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    assert await SqlJobRepository(session_factory).delete("nao-existe") is False


async def test_delete_remove_paginas_e_resultados_em_cascata(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """CA-016.3: excluir o job nao deixa pagina nem criterio orfao."""
    jobs = SqlJobRepository(session_factory)
    pages = SqlPageRepository(session_factory)
    await jobs.add(_job("rt-casc"))
    await pages.add(
        _page("pg-casc", "rt-casc", score=80.0),
        [CriterionResult(name=CriterionName.CITE_SOURCES, score=80.0, passed=True, details="ok")],
    )

    assert await jobs.delete("rt-casc") is True

    async with session_factory() as session:
        paginas = (
            (await session.execute(select(PageRow).where(PageRow.job_id == "rt-casc")))
            .scalars()
            .all()
        )
        criterios = (
            (
                await session.execute(
                    select(CriterionResultRow).where(CriterionResultRow.page_id == "pg-casc")
                )
            )
            .scalars()
            .all()
        )

    assert paginas == []
    assert criterios == []


async def test_count_pages(session_factory: async_sessionmaker[AsyncSession]) -> None:
    jobs = SqlJobRepository(session_factory)
    pages = SqlPageRepository(session_factory)
    await jobs.add(_job("rt-count"))
    await pages.add(_page("pg-c1", "rt-count", score=50.0))
    await pages.add(_page("pg-c2", "rt-count", score=60.0))

    assert await jobs.count_pages("rt-count") == 2


# ----------------------------------------------------------------- paginas


async def test_page_add_grava_resultados(session_factory: async_sessionmaker[AsyncSession]) -> None:
    jobs = SqlJobRepository(session_factory)
    pages = SqlPageRepository(session_factory)
    await jobs.add(_job("rt-pg"))

    resultados = [
        CriterionResult(
            name=CriterionName.CITE_SOURCES,
            score=72.0,
            passed=True,
            details="3 fontes",
            evidence=("https://a.org", "https://b.org"),
        ),
        CriterionResult(
            name=CriterionName.KEYWORD_STUFFING,
            score=100.0,
            passed=True,
            details="sem repeticao suspeita",
        ),
    ]
    await pages.add(_page("pg-1", "rt-pg", score=76.5), resultados)

    guardada = await pages.get("pg-1")
    criterios = await pages.results_for_page("pg-1")

    assert guardada is not None
    assert guardada.badge is Badge.YELLOW
    assert guardada.geo_score == pytest.approx(76.5)
    assert set(criterios) == {CriterionName.CITE_SOURCES, CriterionName.KEYWORD_STUFFING}
    assert criterios[CriterionName.CITE_SOURCES].evidence == ("https://a.org", "https://b.org")


async def test_resumo_de_ia_persiste_no_postgres(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """CA-004.1: `pages.llm_summary` (migracao 0003) grava texto e NULL."""
    await SqlJobRepository(session_factory).add(_job("rt-resumo"))
    repo = SqlPageRepository(session_factory)
    await repo.add(
        replace(_page("pr-com", "rt-resumo", score=70.0), llm_summary="Resumo com acentuação.")
    )
    await repo.add(_page("pr-sem", "rt-resumo", score=40.0))

    com = await repo.get("pr-com")
    sem = await repo.get("pr-sem")

    assert com is not None and com.llm_summary == "Resumo com acentuação."
    assert sem is not None and sem.llm_summary is None
    listadas = {page.id: page.llm_summary for page in await repo.list_for_job("rt-resumo")}
    assert listadas == {"pr-com": "Resumo com acentuação.", "pr-sem": None}


async def test_list_for_job_ordena_por_score_desc_com_falha_no_fim(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    jobs = SqlJobRepository(session_factory)
    pages = SqlPageRepository(session_factory)
    await jobs.add(_job("rt-ord"))
    await pages.add(_page("pg-media", "rt-ord", score=55.0))
    await pages.add(_page("pg-alta", "rt-ord", score=91.0))
    await pages.add(Page(id="pg-erro", job_id="rt-ord", url=f"{SITE}erro", fetch_error="HTTP 500"))

    ids = [page.id for page in await pages.list_for_job("rt-ord")]

    assert ids == ["pg-alta", "pg-media", "pg-erro"]


async def test_exists_evita_reanalise(session_factory: async_sessionmaker[AsyncSession]) -> None:
    """CA-014.3: job reassumido nao reanalisa pagina ja gravada."""
    jobs = SqlJobRepository(session_factory)
    pages = SqlPageRepository(session_factory)
    await jobs.add(_job("rt-ex"))
    await pages.add(_page("pg-ex", "rt-ex", score=70.0, url=f"{SITE}artigo"))

    assert await pages.exists("rt-ex", f"{SITE}artigo") is True
    assert await pages.exists("rt-ex", f"{SITE}outra") is False
    assert await pages.exists("outro-job", f"{SITE}artigo") is False


async def test_results_for_page_sem_resultados(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    assert await SqlPageRepository(session_factory).results_for_page("nao-existe") == {}


# ------------------------------------------------------------ ignoradas


async def test_ignoradas_round_trip_na_ordem(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """CA-003.3: URL e motivo voltam do banco na ordem de descoberta."""
    jobs = SqlJobRepository(session_factory)
    await jobs.add(_job("sk1"))
    ignoradas = [
        SkippedUrl(url=f"{SITE}z-privado", reason=SkipReason.ROBOTS_DISALLOW),
        SkippedUrl(url="https://outro.exemplo/a", reason=SkipReason.OFF_SITE),
        SkippedUrl(url=f"{SITE}a-privado", reason=SkipReason.ROBOTS_DISALLOW),
    ]

    await jobs.add_skipped("sk1", ignoradas)

    assert list(await jobs.list_skipped("sk1")) == ignoradas


async def test_ignoradas_nao_duplicam_quando_o_job_e_reassumido(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """CA-014.3: ON CONFLICT DO NOTHING em (job_id, url)."""
    jobs = SqlJobRepository(session_factory)
    await jobs.add(_job("sk2"))
    item = SkippedUrl(url=f"{SITE}privado", reason=SkipReason.ROBOTS_DISALLOW)

    await jobs.add_skipped("sk2", [item])
    await jobs.add_skipped("sk2", [item])

    assert list(await jobs.list_skipped("sk2")) == [item]


async def test_ignoradas_vazias_nao_tocam_o_banco(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    jobs = SqlJobRepository(session_factory)
    await jobs.add(_job("sk3"))

    await jobs.add_skipped("sk3", [])

    assert list(await jobs.list_skipped("sk3")) == []


async def test_excluir_job_leva_as_ignoradas_em_cascata(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    jobs = SqlJobRepository(session_factory)
    await jobs.add(_job("sk4"))
    await jobs.add_skipped(
        "sk4", [SkippedUrl(url=f"{SITE}privado", reason=SkipReason.ROBOTS_DISALLOW)]
    )

    assert await jobs.delete("sk4")

    async with session_factory() as session:
        restantes = (
            (
                await session.execute(
                    select(JobSkippedUrlRow).where(JobSkippedUrlRow.job_id == "sk4")
                )
            )
            .scalars()
            .all()
        )
    assert restantes == []
