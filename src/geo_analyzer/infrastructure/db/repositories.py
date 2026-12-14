"""Repositorios SQLAlchemy: implementacao das portas de persistencia.

Cada metodo abre a propria sessao pela `session_factory`. Isso mantem o
repositorio utilizavel tanto pela borda HTTP quanto pelo worker, sem que
nenhum dos dois gerencie transacao.
"""

from __future__ import annotations

import uuid
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from typing import Any, cast

from sqlalchemy import CursorResult, and_, delete, func, or_, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from geo_analyzer.domain.entities.activity import ActivityAction, ActivityEntity, ActivityEntry
from geo_analyzer.domain.entities.annotation import PageNote, RecommendationStatus, RecStatus
from geo_analyzer.domain.entities.benchmark import Benchmark, BenchmarkCompetitor
from geo_analyzer.domain.entities.criterion import CriterionName, CriterionResult
from geo_analyzer.domain.entities.job import AnalyzedSite, Job, JobStatus
from geo_analyzer.domain.entities.page import Page
from geo_analyzer.domain.entities.rewrite import RewriteSuggestion
from geo_analyzer.domain.entities.schedule import ScheduledAnalysis
from geo_analyzer.domain.entities.skipped_url import SkippedUrl
from geo_analyzer.domain.errors import CompetitorAlreadyExists, ScheduleAlreadyExists
from geo_analyzer.infrastructure.db import mappers
from geo_analyzer.infrastructure.db.models import (
    ActivityLogRow,
    BenchmarkCompetitorRow,
    BenchmarkRow,
    CriterionResultRow,
    JobDiscoveredUrlRow,
    JobRow,
    JobSkippedUrlRow,
    PageNoteRow,
    PageRow,
    RecommendationStatusRow,
    RewriteSuggestionRow,
    ScheduledAnalysisRow,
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

    async def list_analyzed_sites(self, *, limit: int = 50) -> Sequence[AnalyzedSite]:
        """Um registro por URL com job `completed`, do mais recente para o mais antigo.

        `MAX(finished_at)` ordena, com `MAX(created_at)` de reserva: job antigo
        pode nao ter `finished_at` gravado, e ordenar por NULL jogaria o site
        para o fim da lista como se nunca tivesse sido analisado.
        """
        recencia = func.coalesce(func.max(JobRow.finished_at), func.max(JobRow.created_at))
        stmt = (
            select(JobRow.url, recencia.label("recencia"), func.count().label("runs"))
            .where(JobRow.status == JobStatus.COMPLETED.value)
            .group_by(JobRow.url)
            .order_by(recencia.desc())
            .limit(limit)
        )
        async with self._session_factory() as session:
            rows = (await session.execute(stmt)).all()
        return [
            AnalyzedSite(url=url, last_analyzed_at=recente, runs=int(runs))
            for url, recente, runs in rows
        ]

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

    async def previous_completed(self, site_url: str, *, before: datetime) -> Job | None:
        """`ORDER BY created_at DESC LIMIT 1` sobre o indice `(url, created_at)`.

        O banco escolhe o vizinho; trazer N execucoes e filtrar em memoria
        perderia o anterior de qualquer job fora das N mais recentes.
        """
        async with self._session_factory() as session:
            stmt = (
                select(JobRow)
                .where(
                    JobRow.url == site_url,
                    JobRow.status == JobStatus.COMPLETED.value,
                    JobRow.created_at < before,
                )
                .order_by(JobRow.created_at.desc(), JobRow.id.desc())
                .limit(1)
            )
            row = (await session.execute(stmt)).scalar_one_or_none()
            return mappers.job_to_entity(row) if row else None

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

    async def results_for_job(
        self, job_id: str
    ) -> Mapping[str, Mapping[CriterionName, CriterionResult]]:
        """Um `JOIN` com `pages` para o job inteiro, em lugar de uma consulta por pagina."""
        stmt = (
            select(CriterionResultRow)
            .join(PageRow, PageRow.id == CriterionResultRow.page_id)
            .where(PageRow.job_id == job_id)
        )
        async with self._session_factory() as session:
            rows = (await session.execute(stmt)).scalars().all()
        por_pagina: dict[str, dict[CriterionName, CriterionResult]] = {}
        for row in rows:
            por_pagina.setdefault(row.page_id, {})[CriterionName(row.criterion)] = (
                mappers.criterion_to_entity(row)
            )
        return por_pagina

    async def exists(self, job_id: str, url: str) -> bool:
        """Evita reanalisar pagina ja processada quando um job e reassumido (CA-014.3)."""
        async with self._session_factory() as session:
            stmt = select(PageRow.id).where(PageRow.job_id == job_id, PageRow.url == url).limit(1)
            return (await session.execute(stmt)).scalar_one_or_none() is not None

    async def set_rank(self, page_id: str, rank: int | None) -> Page | None:
        """Grava `pages.current_rank` (CA-008.4). None apaga a informacao."""
        async with self._session_factory() as session, session.begin():
            row = await session.get(PageRow, page_id)
            if row is None:
                return None
            row.current_rank = rank
            await session.flush()
            return mappers.page_to_entity(row)

    async def average_scores(self, job_ids: Sequence[str]) -> dict[str, float]:
        """Um `GROUP BY` para todos os jobs do historico (CA-007.1).

        O filtro e o mesmo de `Page.analyzed`: pagina sem score ou com erro de
        download nao entra na media. Job sem nenhuma pagina analisada nao
        aparece no resultado — a media dele nao e zero, e inexistente.
        """
        if not job_ids:
            return {}
        stmt = (
            select(PageRow.job_id, func.avg(PageRow.geo_score))
            .where(
                PageRow.job_id.in_(list(job_ids)),
                PageRow.geo_score.is_not(None),
                PageRow.fetch_error.is_(None),
            )
            .group_by(PageRow.job_id)
        )
        async with self._session_factory() as session:
            rows = (await session.execute(stmt)).all()
            return {job_id: float(average) for job_id, average in rows if average is not None}

    async def get_job_criterion_averages(self, job_id: str) -> Mapping[CriterionName, float]:
        """Media por criterio nas paginas analisadas do job (CA-009.2).

        Um `GROUP BY criterion` no banco, nao uma leitura de todos os
        resultados para somar em Python: a tabela comparativa do benchmark
        consulta um job por participante, e um site de 100 paginas traria 1300
        linhas por coluna da tabela.

        O `fetch_error IS NULL` e a regra que a CA pede explicitamente: pagina
        que nao baixou nao tem criterio avaliado.
        """
        stmt = (
            select(CriterionResultRow.criterion, func.avg(CriterionResultRow.score))
            .join(PageRow, PageRow.id == CriterionResultRow.page_id)
            .where(PageRow.job_id == job_id, PageRow.fetch_error.is_(None))
            .group_by(CriterionResultRow.criterion)
        )
        async with self._session_factory() as session:
            rows = (await session.execute(stmt)).all()
        return {
            CriterionName(name): float(average) for name, average in rows if average is not None
        }


class SqlRewriteSuggestionRepository:
    """Sugestoes de reescrita em PostgreSQL (CA-008.2)."""

    def __init__(self, session_factory: async_sessionmaker[AsyncSession]) -> None:
        self._session_factory = session_factory

    async def add(self, suggestion: RewriteSuggestion) -> RewriteSuggestion:
        async with self._session_factory() as session, session.begin():
            row = mappers.rewrite_to_row(suggestion)
            session.add(row)
            await session.flush()
            return mappers.rewrite_to_entity(row)

    async def list_for_page(self, page_id: str) -> Sequence[RewriteSuggestion]:
        async with self._session_factory() as session:
            stmt = (
                select(RewriteSuggestionRow)
                .where(RewriteSuggestionRow.page_id == page_id)
                .order_by(RewriteSuggestionRow.created_at.desc(), RewriteSuggestionRow.target)
            )
            rows = (await session.execute(stmt)).scalars().all()
            return [mappers.rewrite_to_entity(row) for row in rows]

    async def replace_for_page(
        self, page_id: str, suggestions: Sequence[RewriteSuggestion]
    ) -> Sequence[RewriteSuggestion]:
        """Apaga e grava na mesma transacao: a tela nunca mostra as duas rodadas.

        Uma geracao que nao produziu nada (tudo recusado pela guarda) tambem
        limpa: as sugestoes antigas descreviam um texto que o usuario ja pode
        ter mudado, e mante-las ao lado do aviso de recusa seria enganoso.
        """
        async with self._session_factory() as session, session.begin():
            await session.execute(
                delete(RewriteSuggestionRow).where(RewriteSuggestionRow.page_id == page_id)
            )
            rows = [mappers.rewrite_to_row(item) for item in suggestions]
            session.add_all(rows)
            await session.flush()
            return [mappers.rewrite_to_entity(row) for row in rows]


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


SITE_URL_UNIQUE = "uq_scheduled_analyses_site_url"
"""Nome da constraint que o `add` traduz em `ScheduleAlreadyExists`."""


def _violates(error: IntegrityError, constraint: str) -> bool:
    """A falha de integridade e desta constraint?

    Checar o nome importa: um `IntegrityError` tambem aparece por NOT NULL ou
    chave estrangeira, e tratar qualquer um deles como "site ja agendado"
    mostraria ao usuario uma mensagem falsa e esconderia o bug real.
    """
    name = getattr(getattr(error, "orig", None), "constraint_name", None)
    return name == constraint if name else constraint in str(error.orig or error)


class SqlScheduleRepository:
    """Reanalises agendadas em PostgreSQL (CA-007.4)."""

    def __init__(self, session_factory: async_sessionmaker[AsyncSession]) -> None:
        self._session_factory = session_factory

    async def add(self, schedule: ScheduledAnalysis) -> ScheduledAnalysis:
        """Levanta `ScheduleAlreadyExists` quando o site ja tem agendamento.

        A checagem e a propria chave unica, nao um `SELECT` antes do `INSERT`:
        entre a consulta e a gravacao outro processo pode inserir o mesmo site,
        e o banco e o unico que sabe decidir isso sem corrida.
        """
        try:
            async with self._session_factory() as session, session.begin():
                row = mappers.schedule_to_row(schedule)
                session.add(row)
                await session.flush()
                return mappers.schedule_to_entity(row)
        except IntegrityError as exc:
            if not _violates(exc, SITE_URL_UNIQUE):
                raise
            raise ScheduleAlreadyExists(
                f"ja existe um agendamento para {schedule.site_url}"
            ) from exc

    async def get(self, schedule_id: str) -> ScheduledAnalysis | None:
        async with self._session_factory() as session:
            row = await session.get(ScheduledAnalysisRow, schedule_id)
            return mappers.schedule_to_entity(row) if row else None

    async def save(self, schedule: ScheduledAnalysis) -> ScheduledAnalysis:
        async with self._session_factory() as session, session.begin():
            row = await session.get(ScheduledAnalysisRow, schedule.id)
            if row is None:
                row = mappers.schedule_to_row(schedule)
                session.add(row)
            else:
                mappers.apply_schedule_to_row(schedule, row)
            await session.flush()
            return mappers.schedule_to_entity(row)

    async def list_all(self) -> Sequence[ScheduledAnalysis]:
        """Do proximo a rodar para o mais distante; pausados no fim."""
        async with self._session_factory() as session:
            stmt = select(ScheduledAnalysisRow).order_by(
                ScheduledAnalysisRow.active.desc(),
                ScheduledAnalysisRow.next_run_at,
                ScheduledAnalysisRow.site_url,
            )
            rows = (await session.execute(stmt)).scalars().all()
            return [mappers.schedule_to_entity(row) for row in rows]

    async def delete(self, schedule_id: str) -> bool:
        async with self._session_factory() as session, session.begin():
            result = cast(
                "CursorResult[Any]",
                await session.execute(
                    delete(ScheduledAnalysisRow).where(ScheduledAnalysisRow.id == schedule_id)
                ),
            )
            return bool(result.rowcount)

    async def claim_due(self, *, now: datetime) -> Sequence[ScheduledAnalysis]:
        """`FOR UPDATE SKIP LOCKED` nos vencidos; reagenda no mesmo commit.

        Dois workers rodando o laco ao mesmo tempo nao podem enfileirar a mesma
        reanalise. Como o `next_run_at` avanca na transacao que seleciona a
        linha, o segundo worker simplesmente nao a ve mais.

        Devolve o estado **anterior** ao avanco: e ele que descreve a execucao
        a disparar, e o chamador nao precisa saber que a linha ja mudou.
        """
        async with self._session_factory() as session, session.begin():
            stmt = (
                select(ScheduledAnalysisRow)
                .where(
                    ScheduledAnalysisRow.active.is_(True),
                    ScheduledAnalysisRow.next_run_at <= now,
                )
                .order_by(ScheduledAnalysisRow.next_run_at)
                .with_for_update(skip_locked=True)
            )
            rows = (await session.execute(stmt)).scalars().all()
            claimed: list[ScheduledAnalysis] = []
            for row in rows:
                schedule = mappers.schedule_to_entity(row)
                claimed.append(schedule)
                mappers.apply_schedule_to_row(schedule.after_run(now), row)
            await session.flush()
            return claimed


COMPETITOR_URL_UNIQUE = "uq_benchmark_competitors_url"
"""Nome da constraint que o `add_competitor` traduz em `CompetitorAlreadyExists`."""


class SqlBenchmarkRepository:
    """Benchmarks competitivos em PostgreSQL (CA-009.1)."""

    def __init__(self, session_factory: async_sessionmaker[AsyncSession]) -> None:
        self._session_factory = session_factory

    async def add(self, benchmark: Benchmark) -> Benchmark:
        async with self._session_factory() as session, session.begin():
            row = mappers.benchmark_to_row(benchmark)
            session.add(row)
            await session.flush()
            return mappers.benchmark_to_entity(row)

    async def get(self, benchmark_id: str) -> Benchmark | None:
        async with self._session_factory() as session:
            row = await session.get(BenchmarkRow, benchmark_id)
            return mappers.benchmark_to_entity(row) if row else None

    async def list_all(self) -> Sequence[Benchmark]:
        """Mais recente primeiro, com o `id` desempatando dentro do mesmo instante."""
        async with self._session_factory() as session:
            stmt = select(BenchmarkRow).order_by(
                BenchmarkRow.created_at.desc(), BenchmarkRow.id.desc()
            )
            rows = (await session.execute(stmt)).scalars().all()
            return [mappers.benchmark_to_entity(row) for row in rows]

    async def delete(self, benchmark_id: str) -> bool:
        async with self._session_factory() as session, session.begin():
            result = cast(
                "CursorResult[Any]",
                await session.execute(delete(BenchmarkRow).where(BenchmarkRow.id == benchmark_id)),
            )
            return bool(result.rowcount)

    async def add_competitor(self, competitor: BenchmarkCompetitor) -> BenchmarkCompetitor:
        """A unicidade e a propria constraint, como no `add` dos agendamentos.

        Um `SELECT` antes do `INSERT` deixaria a janela em que dois cliques
        seguidos no mesmo formulario inserem a mesma URL duas vezes.
        """
        try:
            async with self._session_factory() as session, session.begin():
                row = mappers.competitor_to_row(competitor)
                session.add(row)
                await session.flush()
                return mappers.competitor_to_entity(row)
        except IntegrityError as exc:
            if not _violates(exc, COMPETITOR_URL_UNIQUE):
                raise
            raise CompetitorAlreadyExists(f"{competitor.url} ja esta neste benchmark") from exc

    async def set_competitor_job(
        self, benchmark_id: str, competitor_id: str, job_id: str
    ) -> BenchmarkCompetitor | None:
        """Grava o job do concorrente **daquele** benchmark, como o delete."""
        async with self._session_factory() as session, session.begin():
            row = await session.get(BenchmarkCompetitorRow, competitor_id)
            if row is None or row.benchmark_id != benchmark_id:
                return None
            row.job_id = job_id
            await session.flush()
            return mappers.competitor_to_entity(row)

    async def list_competitors(self, benchmark_id: str) -> Sequence[BenchmarkCompetitor]:
        async with self._session_factory() as session:
            stmt = (
                select(BenchmarkCompetitorRow)
                .where(BenchmarkCompetitorRow.benchmark_id == benchmark_id)
                .order_by(BenchmarkCompetitorRow.created_at, BenchmarkCompetitorRow.id)
            )
            rows = (await session.execute(stmt)).scalars().all()
            return [mappers.competitor_to_entity(row) for row in rows]

    async def delete_competitor(self, benchmark_id: str, competitor_id: str) -> bool:
        async with self._session_factory() as session, session.begin():
            result = cast(
                "CursorResult[Any]",
                await session.execute(
                    delete(BenchmarkCompetitorRow).where(
                        BenchmarkCompetitorRow.id == competitor_id,
                        BenchmarkCompetitorRow.benchmark_id == benchmark_id,
                    )
                ),
            )
            return bool(result.rowcount)

    async def count_competitors(self, benchmark_ids: Sequence[str]) -> Mapping[str, int]:
        if not benchmark_ids:
            return {}
        stmt = (
            select(BenchmarkCompetitorRow.benchmark_id, func.count())
            .where(BenchmarkCompetitorRow.benchmark_id.in_(list(benchmark_ids)))
            .group_by(BenchmarkCompetitorRow.benchmark_id)
        )
        async with self._session_factory() as session:
            rows = (await session.execute(stmt)).all()
            return {benchmark_id: int(total) for benchmark_id, total in rows}


class SqlPageNoteRepository:
    """Anotacoes por pagina em PostgreSQL (CA-010.1)."""

    def __init__(self, session_factory: async_sessionmaker[AsyncSession]) -> None:
        self._session_factory = session_factory

    async def add(self, note: PageNote) -> PageNote:
        async with self._session_factory() as session, session.begin():
            row = mappers.note_to_row(note)
            session.add(row)
            await session.flush()
            return mappers.note_to_entity(row)

    async def list_for_page(self, page_id: str) -> Sequence[PageNote]:
        """Ordem cronologica (`created_at, id`), como pede a CA-010.1.

        O `id` desempata: duas notas gravadas no mesmo instante sairiam em
        ordem arbitraria, e a lista mudaria de ordem a cada recarregamento.
        """
        async with self._session_factory() as session:
            stmt = (
                select(PageNoteRow)
                .where(PageNoteRow.page_id == page_id)
                .order_by(PageNoteRow.created_at, PageNoteRow.id)
            )
            rows = (await session.execute(stmt)).scalars().all()
            return [mappers.note_to_entity(row) for row in rows]

    async def list_for_job(self, job_id: str) -> Mapping[str, Sequence[PageNote]]:
        """Um `JOIN` com `pages` para o job inteiro (CA-010.3).

        Pagina sem nota nao aparece no mapa: quem monta o relatorio ja trata
        ausencia como "sem anotacoes", e uma lista vazia por pagina nao
        acrescentaria nada.
        """
        stmt = (
            select(PageNoteRow)
            .join(PageRow, PageRow.id == PageNoteRow.page_id)
            .where(PageRow.job_id == job_id)
            .order_by(PageNoteRow.created_at, PageNoteRow.id)
        )
        async with self._session_factory() as session:
            rows = (await session.execute(stmt)).scalars().all()
        por_pagina: dict[str, list[PageNote]] = {}
        for row in rows:
            por_pagina.setdefault(row.page_id, []).append(mappers.note_to_entity(row))
        return por_pagina

    async def delete(self, page_id: str, note_id: str) -> bool:
        """Apaga a nota **daquela** pagina, como o `delete_competitor`."""
        async with self._session_factory() as session, session.begin():
            result = cast(
                "CursorResult[Any]",
                await session.execute(
                    delete(PageNoteRow).where(
                        PageNoteRow.id == note_id, PageNoteRow.page_id == page_id
                    )
                ),
            )
            return bool(result.rowcount)


class SqlRecommendationStatusRepository:
    """Status das recomendacoes em PostgreSQL (CA-010.2)."""

    def __init__(self, session_factory: async_sessionmaker[AsyncSession]) -> None:
        self._session_factory = session_factory

    async def set_status(
        self, page_id: str, criterion: CriterionName, status: RecStatus
    ) -> RecommendationStatus:
        """`INSERT ... ON CONFLICT DO UPDATE` sobre `(page_id, criterion)`.

        Upsert no banco, nao `SELECT` e depois `INSERT`: dois cliques seguidos
        no mesmo `select` violariam a chave primaria na janela entre as duas
        operacoes, e o usuario veria um 500 por ter escolhido duas vezes.
        """
        stmt = (
            insert(RecommendationStatusRow)
            .values(
                page_id=page_id,
                criterion=criterion.value,
                status=status.value,
                updated_at=func.now(),
            )
            .on_conflict_do_update(
                index_elements=[
                    RecommendationStatusRow.page_id,
                    RecommendationStatusRow.criterion,
                ],
                set_={"status": status.value, "updated_at": func.now()},
            )
            .returning(RecommendationStatusRow.updated_at)
        )
        async with self._session_factory() as session, session.begin():
            updated_at = (await session.execute(stmt)).scalar_one()
        return RecommendationStatus(
            page_id=page_id,
            criterion=criterion,
            status=status,
            updated_at=updated_at,
        )

    async def for_page(self, page_id: str) -> Mapping[CriterionName, RecommendationStatus]:
        async with self._session_factory() as session:
            stmt = select(RecommendationStatusRow).where(RecommendationStatusRow.page_id == page_id)
            rows = (await session.execute(stmt)).scalars().all()
        return {CriterionName(row.criterion): mappers.rec_status_to_entity(row) for row in rows}

    async def for_job(
        self, job_id: str
    ) -> Mapping[str, Mapping[CriterionName, RecommendationStatus]]:
        """Um `JOIN` com `pages` para o job inteiro (CA-010.3)."""
        stmt = (
            select(RecommendationStatusRow)
            .join(PageRow, PageRow.id == RecommendationStatusRow.page_id)
            .where(PageRow.job_id == job_id)
        )
        async with self._session_factory() as session:
            rows = (await session.execute(stmt)).scalars().all()
        por_pagina: dict[str, dict[CriterionName, RecommendationStatus]] = {}
        for row in rows:
            entry = mappers.rec_status_to_entity(row)
            por_pagina.setdefault(row.page_id, {})[entry.criterion] = entry
        return por_pagina

    async def counts_for_job(self, job_id: str) -> Mapping[RecStatus, int]:
        """`GROUP BY status` no banco (CA-010.2).

        Contar em memoria exigiria trazer um registro por par
        `(pagina, criterio)` marcado so para somar tres numeros que o dashboard
        mostra em toda carga.
        """
        stmt = (
            select(RecommendationStatusRow.status, func.count())
            .join(PageRow, PageRow.id == RecommendationStatusRow.page_id)
            .where(PageRow.job_id == job_id)
            .group_by(RecommendationStatusRow.status)
        )
        async with self._session_factory() as session:
            rows = (await session.execute(stmt)).all()
        return {RecStatus(status): int(total) for status, total in rows}


class SqlActivityLog:
    """Log de atividades em PostgreSQL (CA-010.4)."""

    def __init__(self, session_factory: async_sessionmaker[AsyncSession]) -> None:
        self._session_factory = session_factory

    async def record(
        self,
        action: ActivityAction,
        entity: ActivityEntity,
        entity_id: str,
        *,
        details: Mapping[str, Any] | None = None,
    ) -> ActivityEntry:
        entry = ActivityEntry(
            id=str(uuid.uuid4()),
            action=action,
            entity=entity,
            entity_id=entity_id,
            details=dict(details or {}),
        )
        async with self._session_factory() as session, session.begin():
            row = mappers.activity_to_row(entry)
            session.add(row)
            await session.flush()
            return mappers.activity_to_entity(row)

    async def list_recent(self, *, limit: int = 200) -> Sequence[ActivityEntry]:
        """`created_at DESC, id DESC`: o mais recente no topo (CA-010.4)."""
        async with self._session_factory() as session:
            stmt = (
                select(ActivityLogRow)
                .order_by(ActivityLogRow.created_at.desc(), ActivityLogRow.id.desc())
                .limit(limit)
            )
            rows = (await session.execute(stmt)).scalars().all()
            return [mappers.activity_to_entity(row) for row in rows]
