"""Conversao DBO <-> entidade de dominio (T-001.11).

Fica isolada para que o dominio nunca veja um objeto do SQLAlchemy e o banco
nunca veja uma entidade. Toda traducao de enum (`JobStatus`, `Badge`,
`CriterionName`) acontece aqui.
"""

from __future__ import annotations

from geo_analyzer.domain.entities.criterion import CriterionName, CriterionResult
from geo_analyzer.domain.entities.job import Job, JobStatus
from geo_analyzer.domain.entities.page import Badge, Page
from geo_analyzer.domain.entities.skipped_url import SkippedUrl, SkipReason
from geo_analyzer.infrastructure.db.models import (
    CriterionResultRow,
    JobRow,
    JobSkippedUrlRow,
    PageRow,
)


def job_to_entity(row: JobRow) -> Job:
    return Job(
        id=row.id,
        url=row.url,
        status=JobStatus(row.status),
        weight_profile=row.weight_profile,
        auto_select=row.auto_select,
        pages_list=tuple(row.pages_list) if row.pages_list is not None else None,
        total_pages=row.total_pages,
        processed_pages=row.processed_pages,
        attempts=row.attempts,
        created_at=row.created_at,
        updated_at=row.updated_at,
        finished_at=row.finished_at,
        cancelled_at=row.cancelled_at,
        warning_message=row.warning_message,
        error_message=row.error_message,
    )


def job_to_row(job: Job) -> JobRow:
    row = JobRow(id=job.id, url=job.url, status=job.status.value)
    apply_job_to_row(job, row)
    return row


def apply_job_to_row(job: Job, row: JobRow) -> JobRow:
    """Copia o estado da entidade para a linha, preservando `id` e `created_at`."""
    row.url = job.url
    row.status = job.status.value
    row.weight_profile = job.weight_profile
    row.auto_select = job.auto_select
    row.pages_list = list(job.pages_list) if job.pages_list is not None else None
    row.total_pages = job.total_pages
    row.processed_pages = job.processed_pages
    row.attempts = job.attempts
    row.updated_at = job.updated_at
    row.finished_at = job.finished_at
    row.cancelled_at = job.cancelled_at
    row.warning_message = job.warning_message
    row.error_message = job.error_message
    if job.created_at is not None:
        row.created_at = job.created_at
    return row


def page_to_entity(row: PageRow) -> Page:
    return Page(
        id=row.id,
        job_id=row.job_id,
        url=row.url,
        title=row.title,
        word_count=row.word_count,
        geo_score=row.geo_score,
        badge=Badge(row.badge) if row.badge else None,
        fetch_error=row.fetch_error,
        llm_summary=row.llm_summary,
    )


def page_to_row(page: Page) -> PageRow:
    return PageRow(
        id=page.id,
        job_id=page.job_id,
        url=page.url,
        title=page.title,
        word_count=page.word_count,
        geo_score=page.geo_score,
        badge=page.badge.value if page.badge else None,
        fetch_error=page.fetch_error,
        llm_summary=page.llm_summary,
    )


def criterion_to_entity(row: CriterionResultRow) -> CriterionResult:
    return CriterionResult(
        name=CriterionName(row.criterion),
        score=row.score,
        passed=row.passed,
        details=row.details,
        evidence=tuple(row.evidence or ()),
    )


def criterion_to_row(page_id: str, result: CriterionResult) -> CriterionResultRow:
    return CriterionResultRow(
        page_id=page_id,
        criterion=result.name.value,
        score=result.score,
        passed=result.passed,
        details=result.details,
        evidence=list(result.evidence),
    )


def skipped_to_entity(row: JobSkippedUrlRow) -> SkippedUrl:
    return SkippedUrl(url=row.url, reason=SkipReason(row.reason))
