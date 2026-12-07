"""Repositorios SQLAlchemy: implementacao das portas de persistencia.

Cada metodo abre a propria sessao pela `session_factory`. Isso mantem o
repositorio utilizavel tanto pela borda HTTP quanto pelo worker, sem que
nenhum dos dois gerencie transacao.
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from typing import Any, cast

from sqlalchemy import CursorResult, delete, func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from geo_analyzer.domain.entities.criterion import CriterionName, CriterionResult
from geo_analyzer.domain.entities.job import Job, JobStatus
from geo_analyzer.domain.entities.page import Page
from geo_analyzer.domain.entities.skipped_url import SkippedUrl
from geo_analyzer.infrastructure.db import mappers
from geo_analyzer.infrastructure.db.models import (
    CriterionResultRow,
    JobRow,
    JobSkippedUrlRow,
    PageRow,
)


class SqlJobRepository:
    """Jobs em PostgreSQL."""

    def __init__(self, session_factory: async_sessionmaker[AsyncSession]) -> None:
        self._session_factory = session_factory

    async def add(self, job: Job) -> Job:
        async with self._session_factory() as session, session.begin():
            row = mappers.job_to_row(job)
            session.add(row)
            await session.flush()
            return mappers.job_to_entity(row)

    async def get(self, job_id: str) -> Job | None:
        async with self._session_factory() as session:
            row = await session.get(JobRow, job_id)
            return mappers.job_to_entity(row) if row else None

    async def save(self, job: Job) -> Job:
        async with self._session_factory() as session, session.begin():
            row = await session.get(JobRow, job.id)
            if row is None:
                row = mappers.job_to_row(job)
                session.add(row)
            else:
                mappers.apply_job_to_row(job, row)
            await session.flush()
            return mappers.job_to_entity(row)

    async def list_recent(self, *, limit: int = 20) -> Sequence[Job]:
        async with self._session_factory() as session:
            stmt = select(JobRow).order_by(JobRow.created_at.desc()).limit(limit)
            rows = (await session.execute(stmt)).scalars().all()
            return [mappers.job_to_entity(row) for row in rows]

    async def list_by_site(
        self,
        site_url: str,
        *,
        status: JobStatus | None = None,
        limit: int = 100,
        offset: int = 0,
    ) -> Sequence[Job]:
        async with self._session_factory() as session:
            stmt = select(JobRow).where(JobRow.url == site_url)
            if status is not None:
                stmt = stmt.where(JobRow.status == status.value)
            stmt = stmt.order_by(JobRow.created_at.desc()).limit(limit).offset(offset)
            rows = (await session.execute(stmt)).scalars().all()
            return [mappers.job_to_entity(row) for row in rows]

    async def delete(self, job_id: str) -> bool:
        """Remove o job; `pages`, `criterion_results` e `job_skipped_urls` caem por CASCADE."""
        async with self._session_factory() as session, session.begin():
            result = cast(
                "CursorResult[Any]",
                await session.execute(delete(JobRow).where(JobRow.id == job_id)),
            )
            return bool(result.rowcount)

    async def add_skipped(self, job_id: str, skipped: Sequence[SkippedUrl]) -> None:
        """INSERT ... ON CONFLICT DO NOTHING: job reassumido nao duplica (CA-014.3)."""
        if not skipped:
            return
        values = [
            {
                "id": str(uuid.uuid4()),
                "job_id": job_id,
                "url": item.url,
                "reason": item.reason.value,
                "position": position,
            }
            for position, item in enumerate(skipped)
        ]
        stmt = (
            insert(JobSkippedUrlRow)
            .values(values)
            .on_conflict_do_nothing(constraint="uq_job_skipped_urls_job_url")
        )
        async with self._session_factory() as session, session.begin():
            await session.execute(stmt)

    async def list_skipped(self, job_id: str) -> Sequence[SkippedUrl]:
        async with self._session_factory() as session:
            stmt = (
                select(JobSkippedUrlRow)
                .where(JobSkippedUrlRow.job_id == job_id)
                .order_by(JobSkippedUrlRow.created_at, JobSkippedUrlRow.position)
            )
            rows = (await session.execute(stmt)).scalars().all()
            return [mappers.skipped_to_entity(row) for row in rows]

    async def count_pages(self, job_id: str) -> int:
        async with self._session_factory() as session:
            stmt = select(func.count()).select_from(PageRow).where(PageRow.job_id == job_id)
            return int((await session.execute(stmt)).scalar_one())


class SqlPageRepository:
    """Paginas e resultados por criterio em PostgreSQL."""

    def __init__(self, session_factory: async_sessionmaker[AsyncSession]) -> None:
        self._session_factory = session_factory

    async def add(
        self,
        page: Page,
        results: Sequence[CriterionResult] = (),
    ) -> Page:
        async with self._session_factory() as session, session.begin():
            row = mappers.page_to_row(page)
            session.add(row)
            await session.flush()
            for result in results:
                session.add(mappers.criterion_to_row(row.id, result))
            await session.flush()
            return mappers.page_to_entity(row)

    async def get(self, page_id: str) -> Page | None:
        async with self._session_factory() as session:
            row = await session.get(PageRow, page_id)
            return mappers.page_to_entity(row) if row else None

    async def list_for_job(self, job_id: str) -> Sequence[Page]:
        async with self._session_factory() as session:
            stmt = (
                select(PageRow)
                .where(PageRow.job_id == job_id)
                .order_by(PageRow.geo_score.desc().nullslast(), PageRow.url)
            )
            rows = (await session.execute(stmt)).scalars().all()
            return [mappers.page_to_entity(row) for row in rows]

    async def results_for_page(self, page_id: str) -> dict[CriterionName, CriterionResult]:
        async with self._session_factory() as session:
            stmt = select(CriterionResultRow).where(CriterionResultRow.page_id == page_id)
            rows = (await session.execute(stmt)).scalars().all()
            return {CriterionName(row.criterion): mappers.criterion_to_entity(row) for row in rows}

    async def exists(self, job_id: str, url: str) -> bool:
        """Evita reanalisar pagina ja processada quando um job e reassumido (CA-014.3)."""
        async with self._session_factory() as session:
            stmt = select(PageRow.id).where(PageRow.job_id == job_id, PageRow.url == url).limit(1)
            return (await session.execute(stmt)).scalar_one_or_none() is not None
