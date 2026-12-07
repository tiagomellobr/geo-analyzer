"""DTO do relatorio PDF de um job (T-004.4, CA-004.2).

A restricao tecnica da SPEC-004 e que a montagem do PDF receba um DTO pronto e
nao consulte banco. Este modulo e esse DTO: funcao pura, entidades entram,
estrutura plana sai, com tudo ja decidido — ordem das paginas, score medio,
badge, rotulos dos criterios e o rotulo de proxy (CA-001.5b). O gerador em
`infrastructure/pdf/` so desenha.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime

from geo_analyzer.domain.criteria.catalog import (
    CATALOG,
    antipattern_names,
    informative_names,
    scored_names,
)
from geo_analyzer.domain.criteria.score import PROXY_LABEL
from geo_analyzer.domain.entities.criterion import CriterionName, CriterionResult
from geo_analyzer.domain.entities.job import Job
from geo_analyzer.domain.entities.page import Badge, Page
from geo_analyzer.domain.entities.skipped_url import SkippedUrl

ResultsByPage = Mapping[str, Mapping[CriterionName, CriterionResult]]

CRITERION_GROUPS: tuple[tuple[str, tuple[CriterionName, ...]], ...] = (
    ("Critérios do estudo GEO", scored_names()),
    ("Anti-padrão", antipattern_names()),
    ("SEO clássico (fora do GEO Score)", informative_names()),
)
"""Mesmos grupos e titulos do detalhe da pagina na UI."""


@dataclass(frozen=True, slots=True)
class ReportCriterion:
    group: str
    label: str
    score: float
    passed: bool
    details: str


@dataclass(frozen=True, slots=True)
class ReportPage:
    url: str
    title: str | None
    word_count: int
    geo_score: float | None
    badge: Badge | None
    fetch_error: str | None
    llm_summary: str | None
    criteria: tuple[ReportCriterion, ...] = field(default=())

    @property
    def heading(self) -> str:
        return self.title or self.url


@dataclass(frozen=True, slots=True)
class JobReport:
    """Tudo que o PDF mostra, sem nada a consultar."""

    job_id: str
    site_url: str
    status: str
    weight_profile: str
    analyzed_at: datetime | None
    """Fim do job (ou criacao, se ainda nao terminou): a "data" da capa."""

    generated_at: datetime
    average_score: float | None
    average_badge: Badge | None
    total_pages: int
    analyzed_count: int
    error_count: int
    skipped_count: int
    warning_message: str | None
    error_message: str | None
    pages: tuple[ReportPage, ...]
    detail: bool
    """Com `?detail=true`, uma secao por pagina depois da tabela."""

    proxy_label: str = PROXY_LABEL


def build_report(
    job: Job,
    pages: Sequence[Page],
    results: ResultsByPage,
    *,
    detail: bool,
    generated_at: datetime,
    skipped: Sequence[SkippedUrl] = (),
) -> JobReport:
    """Monta o DTO. Paginas por score decrescente; falhas de download no fim."""
    analyzed = [page for page in pages if page.analyzed]
    scores = [page.geo_score for page in analyzed if page.geo_score is not None]
    average = sum(scores) / len(scores) if scores else None

    ordered = sorted(
        pages,
        key=lambda page: (page.geo_score is None, -(page.geo_score or 0.0), page.url),
    )
    return JobReport(
        job_id=job.id,
        site_url=job.url,
        status=job.status.value,
        weight_profile=job.weight_profile,
        analyzed_at=job.finished_at or job.created_at,
        generated_at=generated_at,
        average_score=average,
        average_badge=Badge.from_score(average) if average is not None else None,
        total_pages=len(pages),
        analyzed_count=len(analyzed),
        error_count=sum(1 for page in pages if page.fetch_error),
        skipped_count=len(skipped),
        warning_message=job.warning_message,
        error_message=job.error_message,
        pages=tuple(
            _report_page(page, results.get(page.id, {}) if detail else {}) for page in ordered
        ),
        detail=detail,
    )


def _report_page(page: Page, results: Mapping[CriterionName, CriterionResult]) -> ReportPage:
    return ReportPage(
        url=page.url,
        title=page.title,
        word_count=page.word_count,
        geo_score=page.geo_score,
        badge=page.badge,
        fetch_error=page.fetch_error,
        llm_summary=page.llm_summary,
        criteria=tuple(
            ReportCriterion(
                group=group,
                label=CATALOG[name].label,
                score=results[name].score,
                passed=results[name].passed,
                details=results[name].details,
            )
            for group, names in CRITERION_GROUPS
            for name in names
            if name in results
        ),
    )
