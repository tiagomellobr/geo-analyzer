"""Conversao DBO <-> entidade (T-001.11). Sem banco: so os objetos.

O ponto do teste e o round-trip: o que entra na linha volta igual na entidade,
inclusive os enums.
"""

from __future__ import annotations

from datetime import UTC, datetime

from geo_analyzer.domain.entities.criterion import CriterionName, CriterionResult
from geo_analyzer.domain.entities.job import Job, JobStatus
from geo_analyzer.domain.entities.page import Badge, Page
from geo_analyzer.domain.entities.rewrite import RewriteSuggestion
from geo_analyzer.infrastructure.db import mappers

AGORA = datetime(2026, 1, 15, 12, 0, tzinfo=UTC)


def test_job_round_trip_preserva_estado() -> None:
    job = Job(
        id="j1",
        url="https://site.com",
        status=JobStatus.ANALYZING,
        weight_profile="factual",
        total_pages=10,
        processed_pages=4,
        attempts=1,
        created_at=AGORA,
        updated_at=AGORA,
        warning_message="aviso",
    )

    assert mappers.job_to_entity(mappers.job_to_row(job)) == job


def test_apply_job_to_row_atualiza_sem_trocar_o_id() -> None:
    job = Job(id="j1", url="https://site.com", created_at=AGORA)
    row = mappers.job_to_row(job)

    avancado = job.transition_to(JobStatus.DISCOVERING, now=AGORA)
    mappers.apply_job_to_row(avancado, row)

    assert row.id == "j1"
    assert row.status == "discovering"
    assert row.created_at == AGORA


def test_page_round_trip_traduz_badge() -> None:
    page = Page(
        id="p1",
        job_id="j1",
        url="https://site.com/a",
        title="Titulo",
        word_count=320,
        geo_score=81.5,
        badge=Badge.GREEN,
    )

    assert mappers.page_to_entity(mappers.page_to_row(page)) == page


def test_page_round_trip_preserva_resumo_de_ia() -> None:
    """CA-004.1: `llm_summary` vai e volta; sem IA, continua None."""
    com = Page(id="p1", job_id="j1", url="https://site.com/a", llm_summary="Resumo da IA.")
    sem = Page(id="p2", job_id="j1", url="https://site.com/b")

    assert mappers.page_to_row(com).llm_summary == "Resumo da IA."
    assert mappers.page_to_entity(mappers.page_to_row(com)) == com
    assert mappers.page_to_entity(mappers.page_to_row(sem)).llm_summary is None


def test_page_sem_badge_vira_none() -> None:
    page = Page(id="p1", job_id="j1", url="https://site.com/a", fetch_error="HTTP 500")
    row = mappers.page_to_row(page)

    assert row.badge is None
    assert mappers.page_to_entity(row).badge is None


def test_criterion_round_trip_preserva_evidencias() -> None:
    result = CriterionResult(
        name=CriterionName.CITE_SOURCES,
        score=72.0,
        passed=True,
        details="3 fontes externas",
        evidence=("https://a.org", "https://b.org"),
    )
    row = mappers.criterion_to_row("p1", result)

    assert row.page_id == "p1"
    assert row.criterion == "cite_sources"
    assert mappers.criterion_to_entity(row) == result


def test_criterion_sem_evidencia_usa_tupla_vazia() -> None:
    row = mappers.criterion_to_row(
        "p1",
        CriterionResult(
            name=CriterionName.STATISTICS_ADDITION, score=0.0, passed=False, details="sem dados"
        ),
    )
    row.evidence = []

    assert mappers.criterion_to_entity(row).evidence == ()


def test_page_round_trip_preserva_rank_informado() -> None:
    """CA-008.4 — `current_rank` atravessa os dois sentidos."""
    page = Page(id="p1", job_id="j1", url="https://site.com/a", current_rank=2)

    voltou = mappers.page_to_entity(mappers.page_to_row(page))

    assert voltou.current_rank == 2


def test_page_sem_rank_continua_desconhecida() -> None:
    page = Page(id="p1", job_id="j1", url="https://site.com/a")

    voltou = mappers.page_to_entity(mappers.page_to_row(page))

    assert voltou.current_rank is None


def test_rewrite_round_trip() -> None:
    """CA-008.2 — o criterio alvo volta como enum, nao como string."""
    suggestion = RewriteSuggestion(
        id="s1",
        page_id="p1",
        target=CriterionName.CITE_SOURCES,
        before="antes",
        after="depois [INSERIR FONTE]",
        has_placeholder=True,
    )

    row = mappers.rewrite_to_row(suggestion)
    voltou = mappers.rewrite_to_entity(row)

    assert row.target == "cite_sources"
    assert voltou.target is CriterionName.CITE_SOURCES
    assert voltou.has_placeholder
    assert (voltou.before, voltou.after) == ("antes", "depois [INSERIR FONTE]")
