"""Repositorios SQLAlchemy: implementacao das portas de persistencia.

Cada metodo abre a propria sessao pela `session_factory`. Isso mantem o
repositorio utilizavel tanto pela borda HTTP quanto pelo worker, sem que
nenhum dos dois gerencie transacao.
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from datetime import UTC, datetime
from typing import Any, cast

from sqlalchemy import CursorResult, and_, delete, func, or_, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from geo_analyzer.domain.entities.criterion import CriterionName, CriterionResult
from geo_analyzer.domain.entities.job import Job, JobStatus
from geo_analyzer.domain.entities.page import Page
from geo_analyzer.domain.entities.skipped_url import SkippedUrl
from geo_analyzer.infrastructure.db import mappers
from geo_analyzer.infrastructure.db.models import (
    CriterionResultRow,
    JobDiscoveredUrlRow,
    JobRow,
    JobSkippedUrlRow,
    PageRow,
    WorkerHeartbeatRow,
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

    async def add_discovered(self, job_id: str, urls: Sequence[str]) -> None:
        """INSERT ... ON CONFLICT DO NOTHING: job reassumido nao duplica (CA-014.3).

        A `position` do INSERT nao sobrescreve a de uma URL que ja estava la: a
        primeira descoberta define a ordem, e e ela que a CA-006.4 usa.
        """
        if not urls:
            return
        values = [
            {"id": str(uuid.uuid4()), "job_id": job_id, "url": url, "position": position}
            for position, url in enumerate(urls)
        ]
        stmt = (
            insert(JobDiscoveredUrlRow)
            .values(values)
            .on_conflict_do_nothing(constraint="uq_job_discovered_urls_job_url")
        )
        async with self._session_factory() as session, session.begin():
            await session.execute(stmt)

    async def list_discovered(self, job_id: str) -> Sequence[str]:
        async with self._session_factory() as session:
            stmt = (
                select(JobDiscoveredUrlRow.url)
                .where(JobDiscoveredUrlRow.job_id == job_id)
                .order_by(JobDiscoveredUrlRow.position, JobDiscoveredUrlRow.url)
            )
            return list((await session.execute(stmt)).scalars().all())

    async def claim_next_ready(self) -> Job | None:
        """`SELECT ... FOR UPDATE SKIP LOCKED`: o job pronto mais antigo, que
        nenhuma outra transacao esta assumindo, muda de status no mesmo commit.

        Pronto = `pending` (a descobrir) ou `selecting` com `pages_list` gravado
        (a analisar, CA-006.3). Um `selecting` sem selecao espera o usuario e
        nao aparece aqui.
        """
        async with self._session_factory() as session, session.begin():
            stmt = (
                select(JobRow)
                .where(
                    or_(
                        JobRow.status == JobStatus.PENDING.value,
                        and_(
                            JobRow.status == JobStatus.SELECTING.value,
                            JobRow.pages_list.is_not(None),
                        ),
                    )
                )
                .order_by(JobRow.created_at, JobRow.id)
                .limit(1)
                .with_for_update(skip_locked=True)
            )
            row = (await session.execute(stmt)).scalar_one_or_none()
            if row is None:
                return None
            job = mappers.job_to_entity(row)
            now = datetime.now(UTC)
            claimed = (
                job.claimed_for_analysis(now=now)
                if job.ready_for_analysis
                else job.claimed(now=now)
            )
            mappers.apply_job_to_row(claimed, row)
            await session.flush()
            return mappers.job_to_entity(row)

    async def return_to_queue(self, job_id: str) -> bool:
        async with self._session_factory() as session, session.begin():
            stmt = select(JobRow).where(JobRow.id == job_id).with_for_update()
            row = (await session.execute(stmt)).scalar_one_or_none()
            if row is None:
                return False
            job = mappers.job_to_entity(row)
            if job.status.is_terminal:
                return False
            mappers.apply_job_to_row(job.returned_to_queue(now=datetime.now(UTC)), row)
            return True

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


class SqlWorkerHeartbeats:
    """Heartbeats em `worker_heartbeats`, sempre com o relogio do banco."""

    def __init__(self, session_factory: async_sessionmaker[AsyncSession]) -> None:
        self._session_factory = session_factory

    async def beat(self, worker_id: str) -> None:
        stmt = insert(WorkerHeartbeatRow).values(worker_id=worker_id, last_seen_at=func.now())
        stmt = stmt.on_conflict_do_update(
            index_elements=[WorkerHeartbeatRow.worker_id],
            set_={"last_seen_at": func.now()},
        )
        async with self._session_factory() as session, session.begin():
            await session.execute(stmt)

    async def remove(self, worker_id: str) -> None:
        async with self._session_factory() as session, session.begin():
            await session.execute(
                delete(WorkerHeartbeatRow).where(WorkerHeartbeatRow.worker_id == worker_id)
            )

    async def seconds_since_last_beat(self) -> float | None:
        stmt = select(func.extract("epoch", func.now() - func.max(WorkerHeartbeatRow.last_seen_at)))
        async with self._session_factory() as session:
            age = (await session.execute(stmt)).scalar_one()
            return None if age is None else max(0.0, float(age))

    async def prune(self, *, older_than_secs: float) -> int:
        async with self._session_factory() as session, session.begin():
            result = cast(
                "CursorResult[Any]",
                await session.execute(
                    delete(WorkerHeartbeatRow).where(
                        WorkerHeartbeatRow.last_seen_at
                        < func.now() - func.make_interval(0, 0, 0, 0, 0, 0, older_than_secs)
                    )
                ),
            )
            return int(result.rowcount or 0)
