"""T-004.4 — DTO do relatorio PDF (CA-004.2). Funcao pura, sem banco."""

from __future__ import annotations

from datetime import UTC, datetime

from geo_analyzer.application.queries.report import build_report
from geo_analyzer.domain.criteria.score import PROXY_LABEL
from geo_analyzer.domain.entities.criterion import CriterionName, CriterionResult
from geo_analyzer.domain.entities.job import Job, JobStatus
from geo_analyzer.domain.entities.page import Badge, Page

AGORA = datetime(2026, 12, 7, 12, 0, tzinfo=UTC)
JOB = Job(
    id="j1",
    url="https://site.com/",
    status=JobStatus.COMPLETED,
    created_at=datetime(2026, 12, 7, 9, 0, tzinfo=UTC),
    finished_at=datetime(2026, 12, 7, 9, 5, tzinfo=UTC),
)
PAGINAS = (
    Page(id="p1", job_id="j1", url="https://site.com/a", geo_score=40.0, badge=Badge.RED),
    Page(id="p2", job_id="j1", url="https://site.com/b", fetch_error="HTTP 500"),
    Page(
        id="p3",
        job_id="j1",
        url="https://site.com/c",
        title="C",
        geo_score=90.0,
        badge=Badge.GREEN,
        llm_summary="Resumo.",
    ),
)


def _resultado(name: CriterionName, score: float) -> CriterionResult:
    return CriterionResult(name=name, score=score, passed=score >= 50, details=f"d {name.value}")


RESULTADOS = {
    "p3": {
        CriterionName.CONTENT_DEPTH: _resultado(CriterionName.CONTENT_DEPTH, 30),
        CriterionName.CITE_SOURCES: _resultado(CriterionName.CITE_SOURCES, 80),
        CriterionName.KEYWORD_STUFFING: _resultado(CriterionName.KEYWORD_STUFFING, 100),
    }
}


def test_capa_tem_url_data_media_e_badge() -> None:
    report = build_report(JOB, PAGINAS, RESULTADOS, detail=False, generated_at=AGORA)

    assert report.site_url == "https://site.com/"
    assert report.analyzed_at == JOB.finished_at
    assert report.average_score == 65.0  # (40 + 90) / 2, falha fora da media
    assert report.average_badge is Badge.YELLOW
    assert (report.total_pages, report.analyzed_count, report.error_count) == (3, 2, 1)
    assert report.proxy_label == PROXY_LABEL


def test_paginas_por_score_decrescente_com_falha_no_fim() -> None:
    report = build_report(JOB, PAGINAS, RESULTADOS, detail=False, generated_at=AGORA)

    assert [page.url for page in report.pages] == [
        "https://site.com/c",
        "https://site.com/a",
        "https://site.com/b",
    ]
    assert report.pages[0].llm_summary == "Resumo."


def test_sem_detail_nao_carrega_criterios() -> None:
    report = build_report(JOB, PAGINAS, RESULTADOS, detail=False, generated_at=AGORA)

    assert all(page.criteria == () for page in report.pages)


def test_com_detail_criterios_vem_agrupados_como_na_ui() -> None:
    report = build_report(JOB, PAGINAS, RESULTADOS, detail=True, generated_at=AGORA)
    grupos = [criterion.group for criterion in report.pages[0].criteria]

    assert grupos == [
        "Critérios do estudo GEO",
        "Anti-padrão",
        "SEO clássico (fora do GEO Score)",
    ]
    assert report.pages[0].criteria[0].details == "d cite_sources"


def test_job_sem_paginas_nao_tem_media() -> None:
    report = build_report(JOB, (), {}, detail=True, generated_at=AGORA)

    assert report.average_score is None
    assert report.average_badge is None
    assert report.pages == ()
    assert report.analyzed_at == JOB.finished_at
