"""T-001.10/T-001.11 — repositorios em PostgreSQL.

Requer banco: `make db-up`. Sem banco, a fixture `db_engine` pula os testes.
O que se verifica aqui e o que nenhum dublê cobre: round-trip real, ordenacao
no SQL e o CASCADE da exclusao (CA-016.3).
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from typing import cast

import pytest
from sqlalchemy import delete, func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from geo_analyzer.domain.entities.activity import ActivityAction, ActivityEntity
from geo_analyzer.domain.entities.annotation import PageNote, RecStatus
from geo_analyzer.domain.entities.benchmark import Benchmark, BenchmarkCompetitor
from geo_analyzer.domain.entities.criterion import CriterionName, CriterionResult
from geo_analyzer.domain.entities.job import Job, JobStatus
from geo_analyzer.domain.entities.page import Badge, Page
from geo_analyzer.domain.entities.regression import RegressionNote
from geo_analyzer.domain.entities.rewrite import RewriteSuggestion
from geo_analyzer.domain.entities.schedule import Frequency, ScheduledAnalysis
from geo_analyzer.domain.entities.skipped_url import SkippedUrl, SkipReason
from geo_analyzer.domain.errors import CompetitorAlreadyExists, ScheduleAlreadyExists
from geo_analyzer.infrastructure.db.engine import create_session_factory
from geo_analyzer.infrastructure.db.models import (
    ActivityLogRow,
    BenchmarkCompetitorRow,
    BenchmarkRow,
    CriterionResultRow,
    DomainLockRow,
    IdempotencyKeyRow,
    JobDiscoveredUrlRow,
    JobRow,
    JobSkippedUrlRow,
    PageNoteRow,
    PageRow,
    RecommendationStatusRow,
    RewriteSuggestionRow,
    ScheduledAnalysisRow,
)
from geo_analyzer.infrastructure.db.repositories import (
    SqlActivityLog,
    SqlBenchmarkRepository,
    SqlDomainLocks,
    SqlIdempotencyKeys,
    SqlJobRepository,
    SqlPageNoteRepository,
    SqlPageRepository,
    SqlRecommendationStatusRepository,
    SqlRewriteSuggestionRepository,
    SqlScheduleRepository,
)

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
            JobDiscoveredUrlRow.__table__,
            ScheduledAnalysisRow.__table__,
            RewriteSuggestionRow.__table__,
            BenchmarkRow.__table__,
            BenchmarkCompetitorRow.__table__,
            PageNoteRow.__table__,
            RecommendationStatusRow.__table__,
            ActivityLogRow.__table__,
            DomainLockRow.__table__,
            IdempotencyKeyRow.__table__,
        ):
            await conn.run_sync(table.create, checkfirst=True)

    factory = create_session_factory(db_engine)
    yield factory

    async with factory() as session:
        await session.execute(delete(JobRow).where(JobRow.url.like("https://repo-test%")))
        await session.execute(
            delete(ScheduledAnalysisRow).where(
                ScheduledAnalysisRow.site_url.like("https://repo-test%")
            )
        )
        await session.execute(
            delete(BenchmarkRow).where(BenchmarkRow.reference_url.like("https://repo-test%"))
        )
        # `activity_log` nao tem FK de proposito (CA-010.4): nada o limpa em
        # cascata, entao o teste apaga as proprias linhas pelo prefixo do id.
        await session.execute(delete(ActivityLogRow).where(ActivityLogRow.entity_id.like("act-%")))
        # Mesmo motivo do log: `domain_locks` e `idempotency_keys` nao tem FK
        # para `jobs`, entao o teste limpa as proprias linhas.
        await session.execute(delete(DomainLockRow).where(DomainLockRow.domain.like("repo-test%")))
        await session.execute(
            delete(IdempotencyKeyRow).where(IdempotencyKeyRow.key.like("repo-test%"))
        )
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


async def test_page_delete_apaga_em_cascata_o_que_pende_da_pagina(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """CA-001.11: a pagina removida leva resultados, notas, reescritas e status."""
    jobs = SqlJobRepository(session_factory)
    pages = SqlPageRepository(session_factory)
    notes = SqlPageNoteRepository(session_factory)
    rewrites = SqlRewriteSuggestionRepository(session_factory)
    rec_status = SqlRecommendationStatusRepository(session_factory)

    await jobs.add(_job("rt-pgdel"))
    await pages.add(
        _page("pg-del", "rt-pgdel", score=70.0),
        [CriterionResult(name=CriterionName.CITE_SOURCES, score=70.0, passed=True, details="ok")],
    )
    await notes.add(PageNote(id="nt-del", page_id="pg-del", body="anotacao"))
    await rewrites.add(
        RewriteSuggestion(
            id="rw-del",
            page_id="pg-del",
            target=CriterionName.CITE_SOURCES,
            before="antes",
            after="depois",
        )
    )
    await rec_status.set_status("pg-del", CriterionName.CITE_SOURCES, RecStatus.DONE)

    assert await pages.delete("rt-pgdel", "pg-del") is True

    async with session_factory() as session:
        restantes = {
            "paginas": (await session.execute(select(PageRow).where(PageRow.id == "pg-del")))
            .scalars()
            .all(),
            "criterios": (
                await session.execute(
                    select(CriterionResultRow).where(CriterionResultRow.page_id == "pg-del")
                )
            )
            .scalars()
            .all(),
            "notas": (
                await session.execute(select(PageNoteRow).where(PageNoteRow.page_id == "pg-del"))
            )
            .scalars()
            .all(),
            "reescritas": (
                await session.execute(
                    select(RewriteSuggestionRow).where(RewriteSuggestionRow.page_id == "pg-del")
                )
            )
            .scalars()
            .all(),
            "status": (
                await session.execute(
                    select(RecommendationStatusRow).where(
                        RecommendationStatusRow.page_id == "pg-del"
                    )
                )
            )
            .scalars()
            .all(),
        }

    assert restantes == {
        "paginas": [],
        "criterios": [],
        "notas": [],
        "reescritas": [],
        "status": [],
    }


async def test_page_delete_nao_alcanca_pagina_de_outro_job(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """O `job_id` faz parte da condicao: id de outro job nao apaga nada."""
    jobs = SqlJobRepository(session_factory)
    pages = SqlPageRepository(session_factory)
    await jobs.add(_job("rt-pgdel-a"))
    await jobs.add(_job("rt-pgdel-b"))
    await pages.add(_page("pg-alheia", "rt-pgdel-b", score=60.0))

    assert await pages.delete("rt-pgdel-a", "pg-alheia") is False
    assert await pages.get("pg-alheia") is not None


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


# ------------------------------------------------------------ descobertas


async def test_descobertas_round_trip_na_ordem(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """CA-006.2: a ordem de descoberta volta do banco, nao a alfabetica.

    `discovered_at` nao serviria: as URLs de um sitemap entram em um unico
    INSERT e empatam no mesmo instante. Quem ordena e `position`.
    """
    jobs = SqlJobRepository(session_factory)
    await jobs.add(_job("dsc1"))
    urls = [f"{SITE}z-ultima", f"{SITE}a-primeira", f"{SITE}m-meio"]

    await jobs.add_discovered("dsc1", urls)

    assert list(await jobs.list_discovered("dsc1")) == urls


async def test_descoberta_ilimitada_persiste_quinhentas_urls(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """CA-006.2: o limite vale para o que se analisa, nao para o que se descobre."""
    jobs = SqlJobRepository(session_factory)
    await jobs.add(_job("dsc2"))
    urls = [f"{SITE}p{n:03d}" for n in range(500)]

    await jobs.add_discovered("dsc2", urls)

    guardadas = await jobs.list_discovered("dsc2")
    assert len(guardadas) == 500
    assert list(guardadas) == urls


async def test_descobertas_nao_duplicam_quando_o_job_e_reassumido(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """CA-014.3: ON CONFLICT DO NOTHING em (job_id, url), ordem preservada."""
    jobs = SqlJobRepository(session_factory)
    await jobs.add(_job("dsc3"))
    await jobs.add_discovered("dsc3", [f"{SITE}b", f"{SITE}a"])

    await jobs.add_discovered("dsc3", [f"{SITE}b", f"{SITE}a", f"{SITE}c"])

    assert list(await jobs.list_discovered("dsc3")) == [f"{SITE}b", f"{SITE}a", f"{SITE}c"]


async def test_descobertas_vazias_nao_tocam_o_banco(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    jobs = SqlJobRepository(session_factory)
    await jobs.add(_job("dsc4"))

    await jobs.add_discovered("dsc4", [])

    assert list(await jobs.list_discovered("dsc4")) == []


async def test_excluir_job_leva_as_descobertas_em_cascata(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    jobs = SqlJobRepository(session_factory)
    await jobs.add(_job("dsc5"))
    await jobs.add_discovered("dsc5", [f"{SITE}a"])

    assert await jobs.delete("dsc5")

    async with session_factory() as session:
        restantes = (
            (
                await session.execute(
                    select(JobDiscoveredUrlRow).where(JobDiscoveredUrlRow.job_id == "dsc5")
                )
            )
            .scalars()
            .all()
        )
    assert restantes == []


async def test_selecao_de_paginas_persiste_como_jsonb(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """CA-006.3: `jobs.pages_list` volta como tupla, na ordem gravada."""
    jobs = SqlJobRepository(session_factory)
    await jobs.add(_job("sel1", status=JobStatus.SELECTING))
    escolhidas = [f"{SITE}z", f"{SITE}a"]

    await jobs.save(
        (await jobs.get("sel1") or _job("sel1")).with_selection(escolhidas, limit=100, now=AGORA)
    )

    guardado = await jobs.get("sel1")
    assert guardado is not None
    assert guardado.pages_list == tuple(escolhidas)
    assert guardado.total_pages == 2
    assert guardado.ready_for_analysis is True


async def test_job_sem_selecao_volta_com_pages_list_none(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """NULL no banco e `None` na entidade — nao `()`, que diria "nenhuma pagina"."""
    jobs = SqlJobRepository(session_factory)
    await jobs.add(_job("sel2", status=JobStatus.SELECTING))

    guardado = await jobs.get("sel2")
    assert guardado is not None
    assert guardado.pages_list is None
    assert guardado.awaiting_selection is True


async def test_auto_select_persiste(session_factory: async_sessionmaker[AsyncSession]) -> None:
    """CA-006.4: a rota grava a escolha; o worker, em outro processo, a le."""
    jobs = SqlJobRepository(session_factory)
    await jobs.add(_job("sel3", auto_select=True))

    guardado = await jobs.get("sel3")
    assert guardado is not None
    assert guardado.auto_select is True


async def test_todo_status_do_dominio_cabe_na_coluna(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """T-006.2: `discovering`, `selecting` e `queued_domain_limit` no banco.

    `jobs.status` e `varchar(32)`, nao um ENUM do PostgreSQL: nenhum status novo
    exige DDL, mas um valor maior que 32 caracteres (ou um que o mapper nao
    soubesse ler de volta) quebraria em producao e nao nos testes de dominio.
    """
    jobs = SqlJobRepository(session_factory)

    for n, status in enumerate(JobStatus):
        job_id = f"st{n}"
        await jobs.add(_job(job_id, status=status))
        guardado = await jobs.get(job_id)
        assert guardado is not None, status
        assert guardado.status is status


# ------------------------------------------------------------------ historico (CA-007.1)


async def test_average_scores_de_varios_jobs_em_uma_consulta(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    jobs = SqlJobRepository(session_factory)
    pages = SqlPageRepository(session_factory)
    await jobs.add(_job("avg-1"))
    await jobs.add(_job("avg-2"))
    await pages.add(_page("avg-1-a", "avg-1", score=60.0))
    await pages.add(_page("avg-1-b", "avg-1", score=80.0))
    await pages.add(_page("avg-2-a", "avg-2", score=30.0))

    medias = await pages.average_scores(["avg-1", "avg-2"])

    assert medias["avg-1"] == pytest.approx(70.0)
    assert medias["avg-2"] == pytest.approx(30.0)


async def test_average_scores_ignora_pagina_com_erro_de_download(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """Mesmo criterio de `Page.analyzed`: falha de rede nao abaixa a media."""
    jobs = SqlJobRepository(session_factory)
    pages = SqlPageRepository(session_factory)
    await jobs.add(_job("avg-3"))
    await pages.add(_page("avg-3-a", "avg-3", score=90.0))
    await pages.add(replace(_page("avg-3-b", "avg-3", score=10.0), fetch_error="HTTP 500"))

    assert (await pages.average_scores(["avg-3"]))["avg-3"] == pytest.approx(90.0)


async def test_average_scores_omite_job_sem_pagina_analisada(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """Media inexistente nao e zero: o job fica fora do dicionario."""
    jobs = SqlJobRepository(session_factory)
    pages = SqlPageRepository(session_factory)
    await jobs.add(_job("avg-4"))
    await pages.add(replace(_page("avg-4-a", "avg-4"), fetch_error="timeout"))

    assert await pages.average_scores(["avg-4"]) == {}


async def test_average_scores_sem_ids_nao_consulta(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    assert await SqlPageRepository(session_factory).average_scores([]) == {}


# ------------------------------------------------------------------ regressao (CA-007.3)


async def test_regression_note_persiste_como_jsonb(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    jobs = SqlJobRepository(session_factory)
    await jobs.add(_job("reg-1"))
    nota = RegressionNote(
        previous_job_id="reg-0",
        previous_score=81.5,
        current_score=60.25,
        detected_at=AGORA,
    )

    guardado = await jobs.save((await jobs.get("reg-1") or _job("reg-1")).with_regression(nota))

    assert guardado.regression_note == nota
    relido = await jobs.get("reg-1")
    assert relido is not None
    assert relido.regression_note is not None
    assert relido.regression_note.drop == pytest.approx(21.25)


async def test_job_sem_regressao_volta_com_nota_none(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """`none_as_null=True`: NULL de verdade, nao o JSON `'null'`."""
    jobs = SqlJobRepository(session_factory)
    await jobs.add(_job("reg-2"))

    recuperado = await jobs.get("reg-2")
    assert recuperado is not None
    assert recuperado.regression_note is None

    async with session_factory() as session:
        linha = (
            await session.execute(select(JobRow.regression_note).where(JobRow.id == "reg-2"))
        ).scalar_one()
    assert linha is None


# ------------------------------------------------------------------ agendamentos (CA-007.4)


def _schedule(
    schedule_id: str,
    *,
    site: str = SITE,
    frequency: Frequency = Frequency.DAILY,
    next_run_at: datetime = AGORA,
    active: bool = True,
) -> ScheduledAnalysis:
    return ScheduledAnalysis(
        id=schedule_id,
        site_url=site,
        frequency=frequency,
        next_run_at=next_run_at,
        active=active,
        created_at=AGORA,
    )


async def test_agendamento_round_trip(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    repo = SqlScheduleRepository(session_factory)

    await repo.add(_schedule("sch-1", frequency=Frequency.MONTHLY))
    recuperado = await repo.get("sch-1")

    assert recuperado is not None
    assert recuperado.site_url == SITE
    assert recuperado.frequency is Frequency.MONTHLY
    assert recuperado.next_run_at == AGORA
    assert recuperado.active is True
    assert recuperado.auto_select is True
    assert recuperado.last_run_at is None


async def test_dois_agendamentos_do_mesmo_site_sao_rejeitados_pelo_banco(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """A chave unica e quem decide: entre um SELECT e o INSERT cabe uma corrida."""
    repo = SqlScheduleRepository(session_factory)
    await repo.add(_schedule("sch-2"))

    with pytest.raises(ScheduleAlreadyExists):
        await repo.add(_schedule("sch-3"))


async def test_list_all_poe_os_ativos_primeiro_e_pelo_proximo_horario(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    repo = SqlScheduleRepository(session_factory)
    await repo.add(_schedule("sch-tarde", site=f"{SITE}c", next_run_at=AGORA + timedelta(days=2)))
    await repo.add(_schedule("sch-cedo", site=f"{SITE}a", next_run_at=AGORA))
    await repo.add(_schedule("sch-pausado", site=f"{SITE}b", next_run_at=AGORA, active=False))

    ordem = [item.id for item in await repo.list_all()]

    assert ordem.index("sch-cedo") < ordem.index("sch-tarde")
    assert ordem[-1] == "sch-pausado"


async def test_delete_devolve_false_para_agendamento_inexistente(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    assert await SqlScheduleRepository(session_factory).delete("nao-existe") is False


async def test_claim_due_devolve_o_vencido_e_reagenda_no_mesmo_commit(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    repo = SqlScheduleRepository(session_factory)
    await repo.add(_schedule("sch-4", next_run_at=AGORA - timedelta(days=3)))

    assumidos = await repo.claim_due(now=AGORA)

    assert [item.id for item in assumidos] == ["sch-4"]
    depois = await repo.get("sch-4")
    assert depois is not None
    assert depois.next_run_at == AGORA + timedelta(days=1)
    assert depois.last_run_at == AGORA


async def test_claim_due_nao_devolve_o_mesmo_agendamento_duas_vezes(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """CA-007.4: horarios perdidos nao acumulam execucoes."""
    repo = SqlScheduleRepository(session_factory)
    await repo.add(_schedule("sch-5", next_run_at=AGORA - timedelta(days=3)))

    primeira = await repo.claim_due(now=AGORA)
    segunda = await repo.claim_due(now=AGORA)

    assert len(primeira) == 1
    assert segunda == []


async def test_claim_due_ignora_futuro_e_pausado(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    repo = SqlScheduleRepository(session_factory)
    await repo.add(_schedule("sch-6", site=f"{SITE}f", next_run_at=AGORA + timedelta(days=1)))
    await repo.add(_schedule("sch-7", site=f"{SITE}p", active=False))

    assert await repo.claim_due(now=AGORA) == []


async def test_save_persiste_pausa(session_factory: async_sessionmaker[AsyncSession]) -> None:
    repo = SqlScheduleRepository(session_factory)
    await repo.add(_schedule("sch-8"))
    agendado = await repo.get("sch-8")
    assert agendado is not None

    await repo.save(agendado.toggled(now=AGORA))

    depois = await repo.get("sch-8")
    assert depois is not None
    assert depois.active is False


async def test_toda_frequencia_do_dominio_cabe_na_coluna(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """`frequency` e `varchar(16)`: uma periodicidade nova nao exige DDL, mas um
    valor longo (ou ilegivel na volta) quebraria em producao, nao nos testes."""
    repo = SqlScheduleRepository(session_factory)

    for n, frequency in enumerate(Frequency):
        await repo.add(_schedule(f"sf{n}", site=f"{SITE}f{n}", frequency=frequency))
        guardado = await repo.get(f"sf{n}")
        assert guardado is not None, frequency
        assert guardado.frequency is frequency


# --------------------------------------------- previous_completed (CA-007.2)


def _completo(
    job_id: str,
    created_at: datetime,
    *,
    url: str = SITE,
    status: JobStatus = JobStatus.COMPLETED,
) -> Job:
    """Job com data propria: `_job` fixa `created_at` em AGORA, e aqui a ordem
    temporal e o objeto do teste."""
    return Job(id=job_id, url=url, status=status, created_at=created_at)


async def test_previous_completed_pega_o_vizinho_concluido_anterior(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    repo = SqlJobRepository(session_factory)
    await repo.add(_completo("pc-1", AGORA - timedelta(days=3)))
    await repo.add(_completo("pc-2", AGORA - timedelta(days=2)))
    await repo.add(_completo("pc-3", AGORA))

    anterior = await repo.previous_completed(SITE, before=AGORA)

    assert anterior is not None
    assert anterior.id == "pc-2"


async def test_previous_completed_ignora_job_nao_concluido(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """Comparar com um job interrompido mostraria uma queda que nao houve."""
    repo = SqlJobRepository(session_factory)
    await repo.add(_completo("pc-4", AGORA - timedelta(days=2)))
    await repo.add(_completo("pc-5", AGORA - timedelta(days=1), status=JobStatus.FAILED))

    anterior = await repo.previous_completed(SITE, before=AGORA)

    assert anterior is not None
    assert anterior.id == "pc-4"


async def test_previous_completed_ignora_outro_dominio(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    repo = SqlJobRepository(session_factory)
    await repo.add(_completo("pc-6", AGORA - timedelta(days=1), url="https://repo-test.outro/"))
    assert await repo.previous_completed(SITE, before=AGORA) is None


async def test_previous_completed_acha_vizinho_fora_das_execucoes_recentes(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """A consulta e dirigida, nao um recorte das N mais recentes.

    Com agendamento diario um site passa de 100 execucoes em pouco mais de tres
    meses; o vizinho de um job antigo nao esta entre as mais novas.
    """
    repo = SqlJobRepository(session_factory)
    for indice in range(120):
        await repo.add(_completo(f"pc-serie-{indice:03d}", AGORA - timedelta(days=200 - indice)))

    alvo = await repo.get("pc-serie-005")
    assert alvo is not None and alvo.created_at is not None
    anterior = await repo.previous_completed(SITE, before=alvo.created_at)

    assert anterior is not None
    assert anterior.id == "pc-serie-004"


async def test_previous_completed_sem_execucao_anterior_devolve_none(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    repo = SqlJobRepository(session_factory)
    await repo.add(_completo("pc-7", AGORA))
    assert await repo.previous_completed(SITE, before=AGORA - timedelta(days=1)) is None


async def test_erro_de_integridade_que_nao_e_duplicidade_nao_vira_site_ja_agendado(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """`ScheduleAlreadyExists` so para a chave unica de `site_url`.

    Qualquer `IntegrityError` traduzido em "ja existe agendamento" mostraria ao
    usuario uma mensagem falsa e esconderia o bug real — aqui, um NOT NULL.
    """
    repo = SqlScheduleRepository(session_factory)
    invalido = replace(_schedule("sch-nulo"), site_url=cast(str, None))

    with pytest.raises(IntegrityError):
        await repo.add(invalido)


# ------------------------------------------- plano de acao (SPEC-008)


def _suggestion(
    suggestion_id: str,
    page_id: str,
    *,
    target: CriterionName = CriterionName.CITE_SOURCES,
    has_placeholder: bool = False,
) -> RewriteSuggestion:
    return RewriteSuggestion(
        id=suggestion_id,
        page_id=page_id,
        target=target,
        before="Trecho original da pagina.",
        after="Trecho reescrito [INSERIR FONTE].",
        has_placeholder=has_placeholder,
    )


async def test_set_rank_grava_e_apaga(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """CA-008.4 — `pages.current_rank` guarda 1-5 e volta a NULL."""
    await SqlJobRepository(session_factory).add(_job("rank-1"))
    pages = SqlPageRepository(session_factory)
    await pages.add(_page("rank-p1", "rank-1", score=50.0))

    gravado = await pages.set_rank("rank-p1", 2)
    assert gravado is not None
    assert gravado.current_rank == 2

    lido = await pages.get("rank-p1")
    assert lido is not None and lido.current_rank == 2

    apagado = await pages.set_rank("rank-p1", None)
    assert apagado is not None and apagado.current_rank is None


async def test_set_rank_de_pagina_inexistente_devolve_none(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    assert await SqlPageRepository(session_factory).set_rank("nao-existe", 1) is None


async def test_rewrite_round_trip_e_ordem(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """CA-008.2 — da mais recente para a mais antiga, como a tela mostra."""
    await SqlJobRepository(session_factory).add(_job("rw-1"))
    await SqlPageRepository(session_factory).add(_page("rw-p1", "rw-1", score=40.0))
    repo = SqlRewriteSuggestionRepository(session_factory)

    await repo.add(_suggestion("rw-s1", "rw-p1", has_placeholder=True))
    await repo.add(_suggestion("rw-s2", "rw-p1", target=CriterionName.STATISTICS_ADDITION))

    guardadas = await repo.list_for_page("rw-p1")
    assert {item.id for item in guardadas} == {"rw-s1", "rw-s2"}
    por_id = {item.id: item for item in guardadas}
    assert por_id["rw-s1"].target is CriterionName.CITE_SOURCES
    assert por_id["rw-s1"].has_placeholder
    assert por_id["rw-s2"].has_placeholder is False


async def test_replace_for_page_troca_a_rodada_inteira(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    await SqlJobRepository(session_factory).add(_job("rw-2"))
    await SqlPageRepository(session_factory).add(_page("rw-p2", "rw-2", score=40.0))
    repo = SqlRewriteSuggestionRepository(session_factory)
    await repo.add(_suggestion("rw-velha", "rw-p2"))

    novas = await repo.replace_for_page(
        "rw-p2", [_suggestion("rw-nova", "rw-p2", target=CriterionName.QUOTATION_ADDITION)]
    )

    assert [item.id for item in novas] == ["rw-nova"]
    guardadas = await repo.list_for_page("rw-p2")
    assert [item.id for item in guardadas] == ["rw-nova"]


async def test_replace_for_page_vazio_limpa(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """Geracao em que tudo foi recusado nao deixa a rodada anterior na tela."""
    await SqlJobRepository(session_factory).add(_job("rw-3"))
    await SqlPageRepository(session_factory).add(_page("rw-p3", "rw-3", score=40.0))
    repo = SqlRewriteSuggestionRepository(session_factory)
    await repo.add(_suggestion("rw-s3", "rw-p3"))

    await repo.replace_for_page("rw-p3", [])

    assert await repo.list_for_page("rw-p3") == []


async def test_excluir_job_leva_as_sugestoes(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """CASCADE: sugestao sem a pagina que a originou nao tem leitura possivel."""
    jobs = SqlJobRepository(session_factory)
    await jobs.add(_job("rw-4"))
    await SqlPageRepository(session_factory).add(_page("rw-p4", "rw-4", score=40.0))
    repo = SqlRewriteSuggestionRepository(session_factory)
    await repo.add(_suggestion("rw-s4", "rw-p4"))

    assert await jobs.delete("rw-4")

    async with session_factory() as session:
        restantes = (
            (
                await session.execute(
                    select(RewriteSuggestionRow).where(RewriteSuggestionRow.page_id == "rw-p4")
                )
            )
            .scalars()
            .all()
        )
    assert restantes == []


# ------------------------------------------------------------------ benchmarks (SPEC-009)


async def _benchmark_com_analise(
    session_factory: async_sessionmaker[AsyncSession],
    *,
    job_id: str = "bench-j1",
    reference_url: str = SITE,
) -> Benchmark:
    """Um job concluido e um benchmark que aponta para ele."""
    await SqlJobRepository(session_factory).add(
        _job(job_id, url=reference_url, status=JobStatus.COMPLETED)
    )
    return await SqlBenchmarkRepository(session_factory).add(
        Benchmark(
            id=f"b-{job_id}",
            name="Benchmark de teste",
            reference_url=reference_url,
            reference_job_id=job_id,
            created_at=AGORA,
        )
    )


async def test_benchmark_round_trip(session_factory: async_sessionmaker[AsyncSession]) -> None:
    repo = SqlBenchmarkRepository(session_factory)

    criado = await _benchmark_com_analise(session_factory)
    recuperado = await repo.get(criado.id)

    assert recuperado is not None
    assert recuperado.name == "Benchmark de teste"
    assert recuperado.reference_url == SITE
    assert recuperado.reference_job_id == "bench-j1"


async def test_list_all_mais_recente_primeiro(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    repo = SqlBenchmarkRepository(session_factory)
    await repo.add(Benchmark(id="b-velho", name="velho", reference_url=SITE, created_at=AGORA))
    await repo.add(
        Benchmark(
            id="b-novo",
            name="novo",
            reference_url=SITE,
            created_at=AGORA + timedelta(hours=1),
        )
    )

    listados = [item.id for item in await repo.list_all()]

    assert listados.index("b-novo") < listados.index("b-velho")


async def test_concorrente_duplicado_e_recusado(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """A unicidade e `(benchmark_id, url)`, nao a URL global."""
    repo = SqlBenchmarkRepository(session_factory)
    benchmark = await _benchmark_com_analise(session_factory)
    await repo.add_competitor(
        BenchmarkCompetitor(
            id="c1", benchmark_id=benchmark.id, url=f"{SITE}rival", created_at=AGORA
        )
    )

    with pytest.raises(CompetitorAlreadyExists):
        await repo.add_competitor(
            BenchmarkCompetitor(
                id="c2", benchmark_id=benchmark.id, url=f"{SITE}rival", created_at=AGORA
            )
        )


async def test_delete_competitor_exige_o_benchmark_certo(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """Id errado de benchmark nao apaga o concorrente de outro."""
    repo = SqlBenchmarkRepository(session_factory)
    benchmark = await _benchmark_com_analise(session_factory)
    await repo.add_competitor(
        BenchmarkCompetitor(
            id="c1", benchmark_id=benchmark.id, url=f"{SITE}rival", created_at=AGORA
        )
    )

    assert await repo.delete_competitor("outro-benchmark", "c1") is False
    assert await repo.delete_competitor(benchmark.id, "c1") is True
    assert await repo.list_competitors(benchmark.id) == []


async def test_excluir_benchmark_leva_os_concorrentes(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """CASCADE da FK: concorrente sem benchmark nao tem leitura possivel."""
    repo = SqlBenchmarkRepository(session_factory)
    benchmark = await _benchmark_com_analise(session_factory)
    await repo.add_competitor(
        BenchmarkCompetitor(
            id="c1", benchmark_id=benchmark.id, url=f"{SITE}rival", created_at=AGORA
        )
    )

    assert await repo.delete(benchmark.id) is True

    async with session_factory() as session:
        sobrou = (
            (
                await session.execute(
                    select(BenchmarkCompetitorRow).where(BenchmarkCompetitorRow.id == "c1")
                )
            )
            .scalars()
            .all()
        )
    assert sobrou == []


async def test_excluir_job_nao_apaga_o_benchmark(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """`SET NULL`: excluir a analise (CA-001.10) nao apaga a comparacao."""
    repo = SqlBenchmarkRepository(session_factory)
    benchmark = await _benchmark_com_analise(session_factory)

    assert await SqlJobRepository(session_factory).delete("bench-j1") is True
    recuperado = await repo.get(benchmark.id)

    assert recuperado is not None
    assert recuperado.reference_job_id is None


async def test_count_competitors_em_uma_consulta(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    repo = SqlBenchmarkRepository(session_factory)
    com = await _benchmark_com_analise(session_factory)
    sem = await repo.add(Benchmark(id="b-sem", name="sem", reference_url=SITE, created_at=AGORA))
    for indice in range(2):
        await repo.add_competitor(
            BenchmarkCompetitor(
                id=f"c{indice}",
                benchmark_id=com.id,
                url=f"{SITE}rival{indice}",
                created_at=AGORA,
            )
        )

    counts = await repo.count_competitors([com.id, sem.id])

    assert counts == {com.id: 2}


async def test_criterion_averages_ignora_pagina_com_erro(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """CA-009.2 — criterio de conclusao da T-009.3.

    Duas paginas analisadas (30 e 70) e uma que nao baixou, com o criterio
    gravado em zero: a media tem de ser 50, nao 33,3.
    """
    jobs = SqlJobRepository(session_factory)
    pages = SqlPageRepository(session_factory)
    await jobs.add(_job("avg-j1", status=JobStatus.COMPLETED))

    for page_id, score in (("avg-p1", 30.0), ("avg-p2", 70.0)):
        await pages.add(
            _page(page_id, "avg-j1", score=score),
            [
                CriterionResult(
                    name=CriterionName.CITE_SOURCES,
                    score=score,
                    passed=score >= 50,
                    details="ok",
                )
            ],
        )
    await pages.add(
        replace(_page("avg-p3", "avg-j1"), fetch_error="HTTP 500"),
        [
            CriterionResult(
                name=CriterionName.CITE_SOURCES,
                score=0.0,
                passed=False,
                details="nao baixou",
            )
        ],
    )

    medias = await pages.get_job_criterion_averages("avg-j1")

    assert medias[CriterionName.CITE_SOURCES] == pytest.approx(50.0)


async def test_criterion_averages_de_job_sem_pagina_e_vazio(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """Criterio que nenhuma pagina tem fica fora do mapa, nao vem com zero."""
    jobs = SqlJobRepository(session_factory)
    await jobs.add(_job("avg-j2", status=JobStatus.COMPLETED))

    medias = await SqlPageRepository(session_factory).get_job_criterion_averages("avg-j2")

    assert medias == {}


async def test_list_analyzed_sites_agrupa_por_url(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """CA-009.1: a tela de benchmark oferece *sites*, nao execucoes."""
    repo = SqlJobRepository(session_factory)
    for indice, momento in enumerate((AGORA, AGORA - timedelta(days=2))):
        await repo.add(
            replace(
                _job(f"sites-j{indice}", status=JobStatus.COMPLETED),
                created_at=momento,
                finished_at=momento,
            )
        )
    await repo.add(
        replace(
            _job("sites-outro", url=f"{SITE}rival", status=JobStatus.COMPLETED),
            created_at=AGORA - timedelta(days=1),
            finished_at=AGORA - timedelta(days=1),
        )
    )
    await repo.add(_job("sites-andando", url=f"{SITE}andando", status=JobStatus.CRAWLING))

    sites = [
        site
        for site in await repo.list_analyzed_sites()
        if site.url.startswith("https://repo-test")
    ]

    assert [site.url for site in sites] == [SITE, f"{SITE}rival"]
    assert sites[0].runs == 2
    assert all(f"{SITE}andando" != site.url for site in sites)


async def test_set_competitor_job_exige_o_benchmark_certo(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """Mesma regra do delete: id errado de benchmark nao toca o concorrente de outro."""
    repo = SqlBenchmarkRepository(session_factory)
    benchmark = await _benchmark_com_analise(session_factory)
    await repo.add_competitor(
        BenchmarkCompetitor(
            id="c1", benchmark_id=benchmark.id, url=f"{SITE}rival", created_at=AGORA
        )
    )

    assert await repo.set_competitor_job("outro-benchmark", "c1", "bench-j1") is None

    atualizado = await repo.set_competitor_job(benchmark.id, "c1", "bench-j1")
    assert atualizado is not None
    assert atualizado.job_id == "bench-j1"
    assert (await repo.list_competitors(benchmark.id))[0].job_id == "bench-j1"


# ------------------------------------------------- anotacoes e status (SPEC-010)


async def test_notas_em_ordem_cronologica(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """CA-010.1: da mais antiga para a mais nova, com `created_at` crescente."""
    await SqlJobRepository(session_factory).add(_job("nt-1"))
    await SqlPageRepository(session_factory).add(_page("nt-p1", "nt-1", score=50.0))
    repo = SqlPageNoteRepository(session_factory)

    await repo.add(PageNote(id="n-1", page_id="nt-p1", body="primeira", created_at=AGORA))
    await repo.add(
        PageNote(
            id="n-2",
            page_id="nt-p1",
            body="segunda",
            created_at=AGORA + timedelta(minutes=5),
        )
    )

    notas = list(await repo.list_for_page("nt-p1"))
    assert [nota.body for nota in notas] == ["primeira", "segunda"]


async def test_excluir_job_leva_as_notas(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """CA-010.1: as notas sao removidas em CASCADE junto com a pagina.

    E a resposta explicita da CA ("Notas sobrevivem a exclusao do job? Nao") e o
    criterio da T-010.2.
    """
    jobs = SqlJobRepository(session_factory)
    await jobs.add(_job("nt-2"))
    await SqlPageRepository(session_factory).add(_page("nt-p2", "nt-2", score=50.0))
    repo = SqlPageNoteRepository(session_factory)
    await repo.add(PageNote(id="n-3", page_id="nt-p2", body="some junto", created_at=AGORA))

    assert await jobs.delete("nt-2")

    async with session_factory() as session:
        restantes = (
            (await session.execute(select(PageNoteRow).where(PageNoteRow.page_id == "nt-p2")))
            .scalars()
            .all()
        )
    assert restantes == []


async def test_delete_nota_exige_a_pagina_certa(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """O `page_id` protege a rota aninhada de apagar a nota de outra pagina."""
    await SqlJobRepository(session_factory).add(_job("nt-3"))
    pages = SqlPageRepository(session_factory)
    await pages.add(_page("nt-p3", "nt-3", score=50.0))
    await pages.add(_page("nt-p4", "nt-3", score=50.0))
    repo = SqlPageNoteRepository(session_factory)
    await repo.add(PageNote(id="n-4", page_id="nt-p3", body="da p3", created_at=AGORA))

    assert await repo.delete("nt-p4", "n-4") is False
    assert len(await repo.list_for_page("nt-p3")) == 1
    assert await repo.delete("nt-p3", "n-4") is True
    assert await repo.list_for_page("nt-p3") == []


async def test_notas_do_job_em_uma_consulta(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """CA-010.3: o relatorio pede as notas do job inteiro; pagina sem nota fica fora."""
    await SqlJobRepository(session_factory).add(_job("nt-4"))
    pages = SqlPageRepository(session_factory)
    await pages.add(_page("nt-p5", "nt-4", score=50.0))
    await pages.add(_page("nt-p6", "nt-4", score=60.0))
    repo = SqlPageNoteRepository(session_factory)
    await repo.add(PageNote(id="n-5", page_id="nt-p5", body="so a p5", created_at=AGORA))

    por_pagina = await repo.list_for_job("nt-4")

    assert set(por_pagina) == {"nt-p5"}
    assert [nota.body for nota in por_pagina["nt-p5"]] == ["so a p5"]


async def test_status_upsert_nao_duplica_o_par(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """CA-010.2: o status e por `(page_id, criterion)` e persiste ao reler."""
    await SqlJobRepository(session_factory).add(_job("st-1"))
    await SqlPageRepository(session_factory).add(_page("st-p1", "st-1", score=50.0))
    repo = SqlRecommendationStatusRepository(session_factory)

    await repo.set_status("st-p1", CriterionName.CITE_SOURCES, RecStatus.IN_PROGRESS)
    await repo.set_status("st-p1", CriterionName.CITE_SOURCES, RecStatus.DONE)

    gravados = await repo.for_page("st-p1")
    assert list(gravados) == [CriterionName.CITE_SOURCES]
    assert gravados[CriterionName.CITE_SOURCES].status is RecStatus.DONE


async def test_contagem_por_status_do_job(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """CA-010.2: `GROUP BY status` sobre as paginas do job; status sem marca fica fora."""
    await SqlJobRepository(session_factory).add(_job("st-2"))
    pages = SqlPageRepository(session_factory)
    await pages.add(_page("st-p2", "st-2", score=50.0))
    await pages.add(_page("st-p3", "st-2", score=50.0))
    repo = SqlRecommendationStatusRepository(session_factory)

    await repo.set_status("st-p2", CriterionName.CITE_SOURCES, RecStatus.DONE)
    await repo.set_status("st-p2", CriterionName.UNIQUE_WORDS, RecStatus.DONE)
    await repo.set_status("st-p3", CriterionName.CITE_SOURCES, RecStatus.IN_PROGRESS)

    assert await repo.counts_for_job("st-2") == {
        RecStatus.DONE: 2,
        RecStatus.IN_PROGRESS: 1,
    }


async def test_excluir_job_leva_os_status(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """CASCADE: status de um criterio de uma pagina que nao existe mais nao se le."""
    jobs = SqlJobRepository(session_factory)
    await jobs.add(_job("st-3"))
    await SqlPageRepository(session_factory).add(_page("st-p4", "st-3", score=50.0))
    repo = SqlRecommendationStatusRepository(session_factory)
    await repo.set_status("st-p4", CriterionName.CITE_SOURCES, RecStatus.DONE)

    assert await jobs.delete("st-3")

    async with session_factory() as session:
        restantes = (
            (
                await session.execute(
                    select(RecommendationStatusRow).where(
                        RecommendationStatusRow.page_id == "st-p4"
                    )
                )
            )
            .scalars()
            .all()
        )
    assert restantes == []


# ------------------------------------------------------- log de atividades (CA-010.4)


async def test_log_lista_do_mais_recente_para_o_mais_antigo(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    repo = SqlActivityLog(session_factory)

    await repo.record(
        ActivityAction.JOB_CREATED, ActivityEntity.JOB, "act-1", details={"url": SITE}
    )
    await repo.record(ActivityAction.JOB_DELETED, ActivityEntity.JOB, "act-2")

    registros = [
        item for item in await repo.list_recent(limit=200) if item.entity_id.startswith("act-")
    ]
    assert [item.entity_id for item in registros] == ["act-2", "act-1"]
    assert registros[1].details == {"url": SITE}


async def test_log_sobrevive_a_exclusao_do_job(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """CA-010.4: `activity_log` nao tem FK, e e isso que faz o registro valer.

    Um "análise excluída" que caisse junto com o job seria justamente a linha
    que o log existe para guardar.
    """
    jobs = SqlJobRepository(session_factory)
    await jobs.add(_job("act-job"))
    repo = SqlActivityLog(session_factory)
    await repo.record(ActivityAction.JOB_DELETED, ActivityEntity.JOB, "act-job")

    assert await jobs.delete("act-job")

    registros = [item for item in await repo.list_recent() if item.entity_id == "act-job"]
    assert len(registros) == 1


async def test_results_for_job_em_uma_consulta(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """Base dos documentos do job inteiro (CA-004.2, CA-010.3).

    Pagina sem resultado fica **fora** do mapa, como o JOIN: quem monta o
    documento ja trata ausencia como "pagina sem analise".
    """
    await SqlJobRepository(session_factory).add(_job("rj-1"))
    pages = SqlPageRepository(session_factory)
    await pages.add(
        _page("rj-p1", "rj-1", score=70.0),
        [
            CriterionResult(
                name=CriterionName.CITE_SOURCES, score=70.0, passed=True, details="duas fontes"
            )
        ],
    )
    await pages.add(_page("rj-p2", "rj-1"), [])

    por_pagina = await pages.results_for_job("rj-1")

    assert set(por_pagina) == {"rj-p1"}
    assert por_pagina["rj-p1"][CriterionName.CITE_SOURCES].details == "duas fontes"


async def test_results_for_job_nao_mistura_jobs(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    jobs = SqlJobRepository(session_factory)
    await jobs.add(_job("rj-2"))
    await jobs.add(_job("rj-3"))
    pages = SqlPageRepository(session_factory)
    await pages.add(
        _page("rj-p3", "rj-2", score=50.0),
        [CriterionResult(name=CriterionName.UNIQUE_WORDS, score=50.0, passed=True, details="ok")],
    )
    await pages.add(
        _page("rj-p4", "rj-3", score=50.0),
        [CriterionResult(name=CriterionName.UNIQUE_WORDS, score=90.0, passed=True, details="ok")],
    )

    assert set(await pages.results_for_job("rj-2")) == {"rj-p3"}


# --------------------------------------------------- SPEC-012: domain_locks

DOMINIO = "repo-test.exemplo"


async def test_dois_workers_no_mesmo_dominio_so_um_adquire(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """CA-012.1 — o `ON CONFLICT ... WHERE` e quem decide, nao o processo."""
    locks = SqlDomainLocks(session_factory)

    assert await locks.acquire(DOMINIO, job_id="a", slots=1, ttl_secs=300) is True
    assert await locks.acquire(DOMINIO, job_id="b", slots=1, ttl_secs=300) is False
    assert list(await locks.holders(DOMINIO)) == ["a"]


async def test_slot_vencido_e_tomado_automaticamente(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """CA-012.3 — lock expirado nao trava o dominio: o proximo job o toma."""
    locks = SqlDomainLocks(session_factory)
    assert await locks.acquire(DOMINIO, job_id="morto", slots=1, ttl_secs=-1) is True

    assert list(await locks.holders(DOMINIO)) == []
    assert await locks.acquire(DOMINIO, job_id="vivo", slots=1, ttl_secs=300) is True
    assert list(await locks.holders(DOMINIO)) == ["vivo"]


async def test_o_mesmo_job_retoma_o_proprio_slot(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """CA-006.3 x CA-012.1: a segunda passada do job nao espera por si mesma."""
    locks = SqlDomainLocks(session_factory)
    await locks.acquire(DOMINIO, job_id="a", slots=1, ttl_secs=300)

    assert await locks.acquire(DOMINIO, job_id="a", slots=1, ttl_secs=300) is True
    assert list(await locks.holders(DOMINIO)) == ["a"]


async def test_limite_de_dois_aceita_dois_jobs_e_recusa_o_terceiro(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """CA-012.1 — `MAX_CONCURRENT_CRAWLS_PER_DOMAIN` acima de 1 e respeitado."""
    locks = SqlDomainLocks(session_factory)

    assert await locks.acquire(DOMINIO, job_id="a", slots=2, ttl_secs=300) is True
    assert await locks.acquire(DOMINIO, job_id="b", slots=2, ttl_secs=300) is True
    assert await locks.acquire(DOMINIO, job_id="c", slots=2, ttl_secs=300) is False
    assert sorted(await locks.holders(DOMINIO)) == ["a", "b"]


async def test_release_so_apaga_o_slot_do_proprio_job(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    locks = SqlDomainLocks(session_factory)
    await locks.acquire(DOMINIO, job_id="a", slots=1, ttl_secs=300)

    assert await locks.release(DOMINIO, job_id="b") is False
    assert list(await locks.holders(DOMINIO)) == ["a"]
    assert await locks.release(DOMINIO, job_id="a") is True
    assert list(await locks.holders(DOMINIO)) == []


async def test_renew_empurra_o_vencimento_do_slot(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """CA-012.3 — crawl mais longo que o prazo continua dono do slot."""
    locks = SqlDomainLocks(session_factory)
    await locks.acquire(DOMINIO, job_id="a", slots=1, ttl_secs=-1)

    assert await locks.renew(DOMINIO, job_id="a", ttl_secs=300) is True
    assert list(await locks.holders(DOMINIO)) == ["a"]
    assert await locks.renew(DOMINIO, job_id="fantasma", ttl_secs=300) is False


async def test_dominios_diferentes_tem_slots_independentes(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    locks = SqlDomainLocks(session_factory)
    await locks.acquire(DOMINIO, job_id="a", slots=1, ttl_secs=300)

    assert await locks.acquire("repo-test-outro.exemplo", job_id="b", slots=1, ttl_secs=300)


# --------------------------------------------- SPEC-012: espera na fila


async def _expire_wait(session_factory: async_sessionmaker[AsyncSession], job_id: str) -> None:
    """Vence agora a espera por slot, sem esperar os 30s reais do worker."""
    async with session_factory() as session, session.begin():
        await session.execute(
            update(JobRow).where(JobRow.id == job_id).values(locked_until=func.now())
        )


async def test_job_sem_slot_espera_e_volta_para_a_fila_no_prazo(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """CA-012.1 — `queued_domain_limit` e o terceiro estado pronto da fila."""
    jobs = SqlJobRepository(session_factory)
    await jobs.add(_job("repo-dom-1"))
    await jobs.claim_next_ready()

    assert await jobs.wait_for_domain_slot("repo-dom-1", retry_after_secs=300) is True

    esperando = await jobs.get("repo-dom-1")
    assert esperando is not None
    assert esperando.status is JobStatus.QUEUED_DOMAIN_LIMIT
    assert esperando.lock_token is None
    assert esperando.attempts == 0  # a espera nao gastou a tentativa do claim
    # Enquanto o prazo nao vence, a fila nao o oferece a ninguem.
    assert await jobs.claim_next_ready() is None

    await _expire_wait(session_factory, "repo-dom-1")
    retomado = await jobs.claim_next_ready()
    assert retomado is not None
    assert retomado.id == "repo-dom-1"
    assert retomado.status is JobStatus.DISCOVERING


async def test_job_com_selecao_volta_da_espera_para_a_analise(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """CA-006.3 x CA-012.1: a escolha do usuario sobrevive a espera por slot."""
    jobs = SqlJobRepository(session_factory)
    await jobs.add(
        _job(
            "repo-dom-2",
            status=JobStatus.SELECTING,
            pages_list=(f"{SITE}a", f"{SITE}b"),
            total_pages=2,
        )
    )
    await jobs.claim_next_ready()
    await jobs.wait_for_domain_slot("repo-dom-2", retry_after_secs=300)
    await _expire_wait(session_factory, "repo-dom-2")

    retomado = await jobs.claim_next_ready()

    assert retomado is not None
    assert retomado.status is JobStatus.CRAWLING
    assert retomado.pages_list == (f"{SITE}a", f"{SITE}b")


async def test_job_cancelado_nao_volta_para_a_espera(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """CA-013.1 x CA-012.1: cancelado enquanto o worker buscava o slot."""
    jobs = SqlJobRepository(session_factory)
    await jobs.add(_job("repo-dom-3", status=JobStatus.CANCELLED))

    assert await jobs.wait_for_domain_slot("repo-dom-3", retry_after_secs=30) is False

    parado = await jobs.get("repo-dom-3")
    assert parado is not None
    assert parado.status is JobStatus.CANCELLED


# ------------------------------------- SPEC-014: deduplicacao e idempotencia


def _recem_criado(job_id: str, **kwargs: object) -> Job:
    """Job com `created_at` de agora: a janela da CA-014.1 e relativa ao relogio."""
    return replace(_job(job_id, **kwargs), created_at=datetime.now(UTC))


async def test_active_for_url_acha_o_job_ativo_da_janela(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """CA-014.1 — o segundo POST encontra o job que ja esta rodando."""
    jobs = SqlJobRepository(session_factory)
    await jobs.add(_recem_criado("repo-dedup-1", status=JobStatus.CRAWLING))

    encontrado = await jobs.active_for_url(SITE, within_secs=300)

    assert encontrado is not None
    assert encontrado.id == "repo-dedup-1"


@pytest.mark.parametrize("status", [JobStatus.COMPLETED, JobStatus.FAILED, JobStatus.CANCELLED])
async def test_active_for_url_ignora_job_terminado(
    session_factory: async_sessionmaker[AsyncSession], status: JobStatus
) -> None:
    """CA-014.1 — reanalisar um site logo depois de terminar continua valendo."""
    jobs = SqlJobRepository(session_factory)
    await jobs.add(_recem_criado(f"repo-dedup-{status.value}", status=status))

    assert await jobs.active_for_url(SITE, within_secs=300) is None


async def test_active_for_url_respeita_a_janela(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """CA-014.1 — job ativo criado antes da janela nao deduplica nada."""
    jobs = SqlJobRepository(session_factory)
    await jobs.add(_job("repo-dedup-velho", status=JobStatus.CRAWLING))  # created_at = AGORA

    assert await jobs.active_for_url(SITE, within_secs=300) is None


async def test_mesma_chave_dez_vezes_guarda_um_job_so(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """CA-014.2 — quem perde a corrida do INSERT recebe o job de quem ganhou."""
    keys = SqlIdempotencyKeys(session_factory)

    vencedores = [await keys.remember("repo-test-chave", job_id=f"job-{n}") for n in range(10)]

    assert vencedores == ["job-0"] * 10
    assert await keys.job_for("repo-test-chave", within_secs=3600) == "job-0"


async def test_chave_fora_da_janela_nao_e_replay(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """CA-014.2 — passadas 24h a chave volta a ser uma chave livre."""
    keys = SqlIdempotencyKeys(session_factory)
    await keys.remember("repo-test-antiga", job_id="job-1")

    assert await keys.job_for("repo-test-antiga", within_secs=-1) is None


async def test_forget_libera_a_chave(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    keys = SqlIdempotencyKeys(session_factory)
    await keys.remember("repo-test-solta", job_id="job-1")

    assert await keys.forget("repo-test-solta") is True
    assert await keys.job_for("repo-test-solta", within_secs=3600) is None
    assert await keys.forget("repo-test-solta") is False
    assert await keys.remember("repo-test-solta", job_id="job-2") == "job-2"


async def test_pagina_repetida_no_mesmo_job_e_recusada_pelo_schema(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """CA-014.3 — a unicidade de `(job_id, url)` e a rede de seguranca do schema."""
    jobs = SqlJobRepository(session_factory)
    pages = SqlPageRepository(session_factory)
    await jobs.add(_job("repo-dup-1"))
    await pages.add(_page("p1", "repo-dup-1", url=f"{SITE}a"), [])

    with pytest.raises(IntegrityError):
        await pages.add(_page("p2", "repo-dup-1", url=f"{SITE}a"), [])

    assert await pages.exists("repo-dup-1", f"{SITE}a") is True


async def test_a_mesma_url_em_jobs_diferentes_continua_valendo(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """A unicidade e por job: reanalisar o site amanha nao conflita com hoje."""
    jobs = SqlJobRepository(session_factory)
    pages = SqlPageRepository(session_factory)
    await jobs.add(_job("repo-dup-2"))
    await jobs.add(_job("repo-dup-3"))

    await pages.add(_page("p3", "repo-dup-2", url=f"{SITE}a"), [])
    await pages.add(_page("p4", "repo-dup-3", url=f"{SITE}a"), [])

    assert await pages.exists("repo-dup-3", f"{SITE}a") is True
