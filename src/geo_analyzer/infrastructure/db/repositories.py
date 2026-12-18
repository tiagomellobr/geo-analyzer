"""Repositorios SQLAlchemy: implementacao das portas de persistencia.

Cada metodo abre a propria sessao pela `session_factory`. Isso mantem o
repositorio utilizavel tanto pela borda HTTP quanto pelo worker, sem que
nenhum dos dois gerencie transacao.
"""

from __future__ import annotations

import logging
import re
import time
import uuid
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime, timedelta
from typing import Any, cast

from sqlalchemy import CursorResult, and_, delete, func, or_, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from geo_analyzer.domain.entities.activity import ActivityAction, ActivityEntity, ActivityEntry
from geo_analyzer.domain.entities.annotation import PageNote, RecommendationStatus, RecStatus
from geo_analyzer.domain.entities.benchmark import Benchmark, BenchmarkCompetitor
from geo_analyzer.domain.entities.criterion import CriterionName, CriterionResult
from geo_analyzer.domain.entities.job import (
    JOB_LEASE_SECS,
    AnalyzedSite,
    Job,
    JobPage,
    JobStatus,
)
from geo_analyzer.domain.entities.page import Page
from geo_analyzer.domain.entities.rewrite import RewriteSuggestion
from geo_analyzer.domain.entities.schedule import ScheduledAnalysis
from geo_analyzer.domain.entities.simulation import (
    SIMULATION_LEASE_SECS,
    Simulation,
    SimulationRun,
    SimulationScore,
    SimulationSource,
    SimulationStatus,
)
from geo_analyzer.domain.entities.skipped_url import SkippedUrl
from geo_analyzer.domain.entities.webhook import (
    Webhook,
    WebhookDelivery,
    WebhookEvent,
    WebhookStatus,
)
from geo_analyzer.domain.errors import CompetitorAlreadyExists, ScheduleAlreadyExists
from geo_analyzer.domain.metrics.comparison import VariantLabel
from geo_analyzer.domain.ports.stats import WorkerBeat
from geo_analyzer.infrastructure.db import mappers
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
    SimulationRow,
    SimulationRunRow,
    SimulationScoreRow,
    SimulationSourceRow,
    WebhookDeliveryRow,
    WebhookRow,
    WorkerHeartbeatRow,
)

logger = logging.getLogger(__name__)

HELD_BY_WORKER = (
    JobStatus.DISCOVERING.value,
    JobStatus.CRAWLING.value,
    JobStatus.ANALYZING.value,
)
"""Os status em que um worker esta, agora, com o job nas maos.

`queued_domain_limit` fica de fora de proposito: ele e espera por slot de
dominio (SPEC-012), nao processamento, e nao tem worker para morrer.
"""


_TERMINAL_STATUS = tuple(status.value for status in JobStatus if status.is_terminal)
"""Os status que encerram um job, para filtros SQL de "ainda ativo" (CA-014.1).

Derivado do dominio, nao escrito a mao: um status terminal novo precisa sair da
deduplicacao sozinho.
"""


def _ready_for_claim() -> Any:
    """A consulta da fila dos prontos (CA-011.2), uma linha por vez.

    Dois estados prontos desde a SPEC-006 — `pending` e `selecting` com
    `pages_list` — e, nos dois, nenhum lease em vigor: um job com `locked_until`
    no futuro esta nas maos de um worker vivo e nao e da fila. O vencimento e
    comparado com `now()` do banco, a mesma fonte que grava o lease.

    A SPEC-012 acrescentou o terceiro: `queued_domain_limit`, o job que esperou
    por slot de crawl. Nele `locked_until` nao e lease, e sim "nao tente antes
    disto" — a mesma coluna, lida pela mesma comparacao, de modo que a espera
    pelo dominio nao precisou de uma segunda agenda no schema nem de um segundo
    laco para devolver o job a fila.
    """
    return (
        select(JobRow)
        .where(*_ready_conditions())
        .order_by(JobRow.created_at, JobRow.id)
        .limit(1)
        .with_for_update(skip_locked=True)
    )


def _ready_conditions() -> tuple[Any, ...]:
    """A condicao de "pronto para a fila", sem ordem nem limite.

    Separada do `_ready_for_claim()` para que contar a fila (CA-018.3) e
    assumir o proximo job usem **a mesma** definicao: o claim leva um `LIMIT 1`
    que nao faz sentido em uma contagem, e reescrever o `where` no contador
    criaria duas verdades sobre o que esta na fila.
    """
    return (
        or_(
            JobRow.status == JobStatus.PENDING.value,
            JobRow.status == JobStatus.QUEUED_DOMAIN_LIMIT.value,
            and_(
                JobRow.status == JobStatus.SELECTING.value,
                JobRow.pages_list.is_not(None),
            ),
        ),
        or_(JobRow.locked_until.is_(None), JobRow.locked_until < func.now()),
    )


def _in_seconds(secs: float) -> Any:
    """`now() + secs`, calculado pelo banco."""
    return func.now() + func.make_interval(0, 0, 0, 0, 0, 0, float(secs))


def _ago(secs: float) -> Any:
    """`now() - secs`, calculado pelo banco."""
    return func.now() - func.make_interval(0, 0, 0, 0, 0, 0, float(secs))


def _host_of(column: Any) -> Any:
    """O host da URL gravada, em SQL: `https://Exemplo.com:8080/a` -> `exemplo.com`.

    O filtro `site` da CA-015.4 chega como `exemplo.com`, e o job guarda a URL
    normalizada inteira. Comparar com `LIKE 'https://exemplo.com%'` casaria
    tambem `exemplo.com.br`, que e outro site; extrair o host torna a
    comparacao exata.
    """
    sem_esquema = func.split_part(column, "//", 2)
    sem_caminho = func.split_part(sem_esquema, "/", 1)
    return func.lower(func.split_part(sem_caminho, ":", 1))


def host_filter(site: str) -> str:
    """Normaliza o `site` recebido na API para comparar com `_host_of`.

    Aceita tanto `exemplo.com` quanto `https://exemplo.com/algo`: so o host
    importa, e exigir um dos dois formatos seria uma pegadinha para quem monta
    a chamada a partir da URL que ja tem na mao.
    """
    bruto = site.strip().lower()
    if "//" in bruto:
        bruto = bruto.split("//", 1)[1]
    bruto = bruto.split("/", 1)[0]
    return bruto.split(":", 1)[0]


SIMULATION_ATTEMPTS_EXHAUSTED = (
    "Simulação esgotou as {max_attempts} tentativas (MAX_JOB_ATTEMPTS) sem concluir. "
    "Nenhum worker vai assumi-la de novo."
)
"""Razao escrita da simulacao reprovada por esgotamento, espelhando a CA-011.5."""


def _like_pattern(text: str) -> str:
    """`%texto%` para ILIKE, com os curingas do usuario escapados.

    O filtro do historico casa por trecho; um `%` digitado na busca nao pode
    virar curinga por acidente, ou "100%" casaria com qualquer coisa.
    """
    escapado = text.strip().replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{escapado}%"


def _lease_deadline() -> Any:
    """`now() + JOB_LEASE_SECS` calculado pelo banco, para o UPDATE do heartbeat."""
    return _in_seconds(JOB_LEASE_SECS)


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
        """Grava o estado do job. O lease so e tocado quando o job termina.

        `apply_job_to_row` nao copia o lease de proposito (veja o mapper); aqui
        o job terminal e a unica excecao: ele nao esta mais nas maos de ninguem,
        e deixar o lease gravado faria o `/healthz` e a fila lerem um dono que
        nao existe mais.
        """
        async with self._session_factory() as session, session.begin():
            row = await session.get(JobRow, job.id)
            if row is None:
                row = mappers.job_to_row(job)
                session.add(row)
            else:
                mappers.apply_job_to_row(job, row)
            if job.status.is_terminal:
                mappers.apply_lease_to_row(job.lease_released(), row)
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

    async def search(
        self,
        *,
        site: str | None = None,
        status: JobStatus | None = None,
        limit: int = 100,
        offset: int = 0,
    ) -> JobPage:
        """Total + pagina do filtro (CA-015.4), em uma transacao so.

        As duas consultas rodam na mesma sessao para que o total descreva
        exatamente o conjunto de onde a pagina saiu.
        """
        filtros = []
        if site:
            filtros.append(_host_of(JobRow.url) == host_filter(site))
        if status is not None:
            filtros.append(JobRow.status == status.value)

        async with self._session_factory() as session:
            total = int(
                (
                    await session.execute(select(func.count()).select_from(JobRow).where(*filtros))
                ).scalar_one()
            )
            stmt = (
                select(JobRow)
                .where(*filtros)
                .order_by(JobRow.created_at.desc(), JobRow.id.desc())
                .limit(limit)
                .offset(offset)
            )
            rows = (await session.execute(stmt)).scalars().all()
        return JobPage(total=total, items=tuple(mappers.job_to_entity(row) for row in rows))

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

    async def claim_next_ready(self, *, max_attempts: int | None = None) -> Job | None:
        """`SELECT ... FOR UPDATE SKIP LOCKED`: o job pronto mais antigo, que
        nenhuma outra transacao esta assumindo, muda de status e ganha o lease
        no mesmo commit (CA-011.2).

        Pronto = `pending` (a descobrir) ou `selecting` com `pages_list` gravado
        (a analisar, CA-006.3), em ambos os casos sem lease em vigor. Um
        `selecting` sem selecao espera o usuario e nao aparece aqui.

        `max_attempts` reprova, em vez de assumir, o job que ja gastou as
        tentativas (CA-011.5) e segue para o proximo da fila: parar no primeiro
        esgotado deixaria o worker dormindo 2s com jobs bons esperando atras
        dele. `None` desliga o limite.
        """
        async with self._session_factory() as session, session.begin():
            while True:
                row = (await session.execute(_ready_for_claim())).scalar_one_or_none()
                if row is None:
                    return None
                job = mappers.job_to_entity(row)
                now = (await session.execute(select(func.now()))).scalar_one()
                if max_attempts is not None and job.attempts_exhausted(max_attempts):
                    # Reprovado e flushado aqui mesmo: o proximo SELECT desta
                    # transacao enxerga a propria escrita e nao o devolve de novo.
                    mappers.apply_job_to_row(job.exhausted(max_attempts=max_attempts, now=now), row)
                    mappers.apply_lease_to_row(job.lease_released(), row)
                    await session.flush()
                    logger.warning(
                        "job %s reprovado: esgotou %s tentativa(s) de processamento",
                        job.id,
                        max_attempts,
                    )
                    continue
                if job.status is JobStatus.QUEUED_DOMAIN_LIMIT:
                    # Esperou slot de crawl e o prazo venceu: volta a ser o job
                    # da fila que era antes da espera (`pending`, ou `selecting`
                    # se a selecao ja estava gravada) e segue pelo caminho
                    # normal de assuncao. Sem este passo, o claim teria de saber
                    # sozinho qual das duas metades do job retomar.
                    job = job.returned_to_queue(now=now)
                claimed = (
                    job.claimed_for_analysis(now=now)
                    if job.ready_for_analysis
                    else job.claimed(now=now)
                )
                lease = claimed.leased(
                    token=str(uuid.uuid4()), until=now + timedelta(seconds=JOB_LEASE_SECS)
                )
                mappers.apply_job_to_row(lease, row)
                mappers.apply_lease_to_row(lease, row)
                await session.flush()
                return mappers.job_to_entity(row)

    async def renew_lease(self, job_id: str, *, token: str) -> bool:
        """Estende o lease do job por mais `JOB_LEASE_SECS` (CA-011.3).

        False quando o token nao corresponde: ou o job ja foi reassumido por
        outro worker, ou ja terminou e soltou o lease. Nos dois casos quem
        chamou perdeu o job e tem de abortar o processamento.

        O vencimento e calculado pelo relogio do banco (`now()`), a mesma fonte
        que a fila consulta para decidir se um lease venceu — relogio de worker
        adiantado nao compra tempo de lease, nem atrasado o perde.
        """
        async with self._session_factory() as session, session.begin():
            stmt = (
                update(JobRow)
                .where(JobRow.id == job_id, JobRow.lock_token == token)
                .values(locked_until=_lease_deadline())
            )
            result = cast(CursorResult[Any], await session.execute(stmt))
            return result.rowcount == 1

    async def release_lease(self, job_id: str, *, token: str) -> bool:
        """Zera `locked_until`/`lock_token` se o lease ainda for de `token`."""
        async with self._session_factory() as session, session.begin():
            stmt = (
                update(JobRow)
                .where(JobRow.id == job_id, JobRow.lock_token == token)
                .values(locked_until=None, lock_token=None)
            )
            result = cast(CursorResult[Any], await session.execute(stmt))
            return result.rowcount == 1

    async def requeue_expired(self) -> int:
        """Devolve para a fila os jobs cujo worker parou de dar sinal (CA-011.3).

        Worker morto para de renovar o lease; vencido o prazo, o job volta para
        `pending` (ou `selecting`, se a selecao ja estava gravada) e o proximo
        worker o retoma de onde parou, sem baixar de novo as paginas ja gravadas
        (CA-014.3). `FOR UPDATE SKIP LOCKED` mantem a garantia de nunca haver
        dois processamentos simultaneos: a linha que outra transacao esta
        mexendo e pulada, e a tentativa seguinte a pega.

        Devolve quantos jobs voltaram para a fila.
        """
        async with self._session_factory() as session, session.begin():
            stmt = (
                select(JobRow)
                .where(
                    JobRow.status.in_(HELD_BY_WORKER),
                    JobRow.locked_until.is_not(None),
                    JobRow.locked_until < func.now(),
                )
                .order_by(JobRow.created_at, JobRow.id)
                .with_for_update(skip_locked=True)
            )
            rows = (await session.execute(stmt)).scalars().all()
            now = datetime.now(UTC)
            for row in rows:
                job = mappers.job_to_entity(row)
                mappers.apply_job_to_row(job.returned_to_queue(now=now), row)
                mappers.apply_lease_to_row(job.lease_released(), row)
                logger.warning(
                    "job %s: lease vencido em %s, devolvido para a fila", job.id, job.locked_until
                )
            return len(rows)

    async def return_to_queue(self, job_id: str) -> bool:
        async with self._session_factory() as session, session.begin():
            stmt = select(JobRow).where(JobRow.id == job_id).with_for_update()
            row = (await session.execute(stmt)).scalar_one_or_none()
            if row is None:
                return False
            job = mappers.job_to_entity(row)
            if job.status.is_terminal:
                return False
            devolvido = job.returned_to_queue(now=datetime.now(UTC))
            mappers.apply_job_to_row(devolvido, row)
            mappers.apply_lease_to_row(devolvido, row)
            return True

    async def wait_for_domain_slot(self, job_id: str, *, retry_after_secs: float) -> bool:
        """Para o job em `queued_domain_limit` ate `now() + retry_after_secs` (CA-012.1).

        O prazo sai do relogio do banco, nao do worker: e o mesmo relogio com
        que a fila decide se a espera acabou, e um worker adiantado nao devolve
        o job a fila antes da hora.
        """
        async with self._session_factory() as session, session.begin():
            stmt = select(JobRow).where(JobRow.id == job_id).with_for_update()
            row = (await session.execute(stmt)).scalar_one_or_none()
            if row is None:
                return False
            job = mappers.job_to_entity(row)
            if job.status.is_terminal:
                # Cancelado (ou reprovado) enquanto o worker buscava o slot: nao
                # se poe de volta na espera o que ja terminou.
                return False
            now = (await session.execute(select(func.now()))).scalar_one()
            esperando = job.waiting_for_domain_slot(
                until=now + timedelta(seconds=retry_after_secs), now=now
            )
            mappers.apply_job_to_row(esperando, row)
            mappers.apply_lease_to_row(esperando, row)
            return True

    async def active_for_url(self, url: str, *, within_secs: float) -> Job | None:
        """O job ativo mais recente criado para `url` na janela (CA-014.1).

        Apoiada no indice `(url, created_at)`, o mesmo do historico. O corte de
        tempo e do banco (`now() - interval`), para que a janela de 5 min nao
        dependa do relogio do processo web.
        """
        limite = func.now() - func.make_interval(0, 0, 0, 0, 0, 0, float(within_secs))
        async with self._session_factory() as session:
            stmt = (
                select(JobRow)
                .where(
                    JobRow.url == url,
                    JobRow.status.notin_(_TERMINAL_STATUS),
                    JobRow.created_at >= limite,
                )
                .order_by(JobRow.created_at.desc(), JobRow.id.desc())
                .limit(1)
            )
            row = (await session.execute(stmt)).scalar_one_or_none()
            return mappers.job_to_entity(row) if row else None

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

    async def delete(self, job_id: str, page_id: str) -> bool:
        """DELETE escopado ao job; resultados, notas, reescritas e status de
        recomendacao caem por CASCADE (CA-001.11)."""
        async with self._session_factory() as session, session.begin():
            result = cast(
                "CursorResult[Any]",
                await session.execute(
                    delete(PageRow).where(PageRow.id == page_id, PageRow.job_id == job_id)
                ),
            )
            return bool(result.rowcount)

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


class SqlDomainLocks:
    """Slots de crawl por dominio em `domain_locks` (SPEC-012).

    Tomar um slot e **uma** instrucao: `INSERT ... ON CONFLICT (domain, slot) DO
    UPDATE ... WHERE` o slot esta vencido ou ja e deste job. O `RETURNING` diz
    se a linha e nossa: sem ele, um `rowcount` de zero nao distinguiria "slot
    ocupado" de "nada mudou". Todos os prazos saem do `now()` do banco, a mesma
    fonte que o `WHERE` compara.
    """

    def __init__(self, session_factory: async_sessionmaker[AsyncSession]) -> None:
        self._session_factory = session_factory

    async def acquire(self, domain: str, *, job_id: str, slots: int, ttl_secs: float) -> bool:
        """Toma o primeiro slot livre do dominio; False se todos estao ocupados.

        Os slots sao tentados em ordem (`0..slots-1`) e nao em paralelo: com o
        default 1 e uma instrucao so, e com N o primeiro livre e quase sempre o
        primeiro tentado. Reatribuir o slot que ja e deste job e o que permite
        que a segunda passada de worker do mesmo job (CA-006.3) nao espere por
        si mesma.
        """
        for slot in range(max(1, slots)):
            if await self._take(domain, slot=slot, job_id=job_id, ttl_secs=ttl_secs):
                return True
        return False

    async def _take(self, domain: str, *, slot: int, job_id: str, ttl_secs: float) -> bool:
        expires = _in_seconds(ttl_secs)
        stmt = (
            insert(DomainLockRow)
            .values(
                domain=domain,
                slot=slot,
                job_id=job_id,
                acquired_at=func.now(),
                expires_at=expires,
            )
            .on_conflict_do_update(
                index_elements=[DomainLockRow.domain, DomainLockRow.slot],
                set_={"job_id": job_id, "acquired_at": func.now(), "expires_at": expires},
                where=or_(
                    DomainLockRow.expires_at < func.now(),
                    DomainLockRow.job_id == job_id,
                ),
            )
            .returning(DomainLockRow.slot)
        )
        async with self._session_factory() as session, session.begin():
            return (await session.execute(stmt)).scalar_one_or_none() is not None

    async def renew(self, domain: str, *, job_id: str, ttl_secs: float) -> bool:
        """Empurra o vencimento do slot deste job (CA-012.3).

        Renovado junto com o lease do job: um crawl mais longo que o prazo do
        slot continua sendo o dono dele, e um worker que morre no meio para de
        renovar os dois ao mesmo tempo.
        """
        stmt = (
            update(DomainLockRow)
            .where(DomainLockRow.domain == domain, DomainLockRow.job_id == job_id)
            .values(expires_at=_in_seconds(ttl_secs))
        )
        async with self._session_factory() as session, session.begin():
            result = cast("CursorResult[Any]", await session.execute(stmt))
            return bool(result.rowcount)

    async def release(self, domain: str, *, job_id: str) -> bool:
        """Apaga o slot deste job. Nunca mexe no slot de outro job."""
        stmt = delete(DomainLockRow).where(
            DomainLockRow.domain == domain, DomainLockRow.job_id == job_id
        )
        async with self._session_factory() as session, session.begin():
            result = cast("CursorResult[Any]", await session.execute(stmt))
            return bool(result.rowcount)

    async def holders(self, domain: str) -> Sequence[str]:
        """Jobs com slot vigente do dominio, do mais antigo para o mais novo."""
        stmt = (
            select(DomainLockRow.job_id)
            .where(DomainLockRow.domain == domain, DomainLockRow.expires_at > func.now())
            .order_by(DomainLockRow.slot)
        )
        async with self._session_factory() as session:
            return list((await session.execute(stmt)).scalars().all())


class SqlIdempotencyKeys:
    """Chaves `Idempotency-Key` em `idempotency_keys` (CA-014.2).

    `remember` e um `INSERT ... ON CONFLICT DO NOTHING` seguido de leitura
    dentro da mesma transacao: quem perde a corrida nao sobrescreve o job de
    quem ganhou, e recebe de volta o job que vale. Fosse `DO UPDATE`, dez
    requisicoes simultaneas com a mesma chave criariam dez jobs e a tabela
    guardaria so o ultimo — exatamente o que a CA proibe.
    """

    def __init__(self, session_factory: async_sessionmaker[AsyncSession]) -> None:
        self._session_factory = session_factory

    async def remember(self, key: str, *, job_id: str) -> str:
        stmt = (
            insert(IdempotencyKeyRow)
            .values(key=key, job_id=job_id, created_at=func.now())
            .on_conflict_do_nothing(index_elements=[IdempotencyKeyRow.key])
            .returning(IdempotencyKeyRow.job_id)
        )
        async with self._session_factory() as session, session.begin():
            gravado = (await session.execute(stmt)).scalar_one_or_none()
            if gravado is not None:
                return str(gravado)
            existente = (
                await session.execute(
                    select(IdempotencyKeyRow.job_id).where(IdempotencyKeyRow.key == key)
                )
            ).scalar_one_or_none()
            return str(existente) if existente is not None else job_id

    async def job_for(self, key: str, *, within_secs: float) -> str | None:
        stmt = select(IdempotencyKeyRow.job_id).where(
            IdempotencyKeyRow.key == key,
            IdempotencyKeyRow.created_at >= _ago(within_secs),
        )
        async with self._session_factory() as session:
            found = (await session.execute(stmt)).scalar_one_or_none()
            return str(found) if found is not None else None

    async def forget(self, key: str) -> bool:
        stmt = delete(IdempotencyKeyRow).where(IdempotencyKeyRow.key == key)
        async with self._session_factory() as session, session.begin():
            result = cast("CursorResult[Any]", await session.execute(stmt))
            return bool(result.rowcount)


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


class SqlWebhookRepository:
    """Webhooks e entregas em PostgreSQL (SPEC-016).

    `claim_due` e o espelho do claim da fila de jobs: `FOR UPDATE SKIP LOCKED`
    com `next_retry_at = NULL` gravado no mesmo commit. E isso que impede que o
    worker embutido e o separado enviem a mesma entrega duas vezes — um evento
    duplicado chegaria ao receptor como se fossem dois jobs.
    """

    def __init__(self, session_factory: async_sessionmaker[AsyncSession]) -> None:
        self._session_factory = session_factory

    async def add(self, webhook: Webhook) -> Webhook:
        async with self._session_factory() as session, session.begin():
            row = mappers.webhook_to_row(webhook)
            session.add(row)
            await session.flush()
            return mappers.webhook_to_entity(row)

    async def get(self, webhook_id: str) -> Webhook | None:
        async with self._session_factory() as session:
            row = await session.get(WebhookRow, webhook_id)
            return mappers.webhook_to_entity(row) if row else None

    async def save(self, webhook: Webhook) -> Webhook:
        async with self._session_factory() as session, session.begin():
            row = await session.get(WebhookRow, webhook.id)
            if row is None:
                row = mappers.webhook_to_row(webhook)
                session.add(row)
            else:
                mappers.apply_webhook_to_row(webhook, row)
            await session.flush()
            return mappers.webhook_to_entity(row)

    async def list_all(self) -> Sequence[Webhook]:
        async with self._session_factory() as session:
            stmt = select(WebhookRow).order_by(WebhookRow.created_at.desc(), WebhookRow.id.desc())
            rows = (await session.execute(stmt)).scalars().all()
            return [mappers.webhook_to_entity(row) for row in rows]

    async def delete(self, webhook_id: str) -> bool:
        async with self._session_factory() as session, session.begin():
            result = cast(
                "CursorResult[Any]",
                await session.execute(delete(WebhookRow).where(WebhookRow.id == webhook_id)),
            )
            return bool(result.rowcount)

    async def for_event(self, event: WebhookEvent) -> Sequence[Webhook]:
        """Ativos, nao suspensos e assinantes do evento (CA-016.2).

        O teste de assinatura e feito no banco com o operador de contencao do
        JSONB (`events @> '["job.completed"]'`), e nao em Python: no fim de cada
        job esta consulta tem de descartar as linhas que nao interessam sem
        trazer a tabela toda.
        """
        assinado = WebhookRow.events.contains([event.value])
        stmt = (
            select(WebhookRow)
            .where(
                WebhookRow.active.is_(True),
                WebhookRow.status == WebhookStatus.ACTIVE.value,
                assinado,
            )
            .order_by(WebhookRow.created_at.asc())
        )
        async with self._session_factory() as session:
            rows = (await session.execute(stmt)).scalars().all()
            return [mappers.webhook_to_entity(row) for row in rows]

    async def enqueue(self, delivery: WebhookDelivery) -> WebhookDelivery:
        async with self._session_factory() as session, session.begin():
            row = mappers.delivery_to_row(delivery)
            session.add(row)
            await session.flush()
            return mappers.delivery_to_entity(row)

    async def claim_due(self, *, limit: int = 50) -> Sequence[WebhookDelivery]:
        """Assume as entregas vencidas, zerando `next_retry_at` no mesmo commit."""
        async with self._session_factory() as session, session.begin():
            candidatas = (
                select(WebhookDeliveryRow.id)
                .where(
                    WebhookDeliveryRow.next_retry_at.is_not(None),
                    WebhookDeliveryRow.next_retry_at <= func.now(),
                )
                .order_by(WebhookDeliveryRow.next_retry_at.asc())
                .limit(limit)
                .with_for_update(skip_locked=True)
            )
            ids = list((await session.execute(candidatas)).scalars().all())
            if not ids:
                return []
            await session.execute(
                update(WebhookDeliveryRow)
                .where(WebhookDeliveryRow.id.in_(ids))
                .values(next_retry_at=None)
            )
            rows = (
                (
                    await session.execute(
                        select(WebhookDeliveryRow).where(WebhookDeliveryRow.id.in_(ids))
                    )
                )
                .scalars()
                .all()
            )
            return [mappers.delivery_to_entity(row) for row in rows]

    async def record_attempt(self, delivery: WebhookDelivery) -> WebhookDelivery:
        async with self._session_factory() as session, session.begin():
            row = await session.get(WebhookDeliveryRow, delivery.id)
            if row is None:
                row = mappers.delivery_to_row(delivery)
                session.add(row)
            else:
                mappers.apply_delivery_to_row(delivery, row)
            await session.flush()
            return mappers.delivery_to_entity(row)

    async def list_deliveries(
        self, webhook_id: str, *, limit: int = 20
    ) -> Sequence[WebhookDelivery]:
        stmt = (
            select(WebhookDeliveryRow)
            .where(WebhookDeliveryRow.webhook_id == webhook_id)
            .order_by(WebhookDeliveryRow.created_at.desc(), WebhookDeliveryRow.id.desc())
            .limit(limit)
        )
        async with self._session_factory() as session:
            rows = (await session.execute(stmt)).scalars().all()
            return [mappers.delivery_to_entity(row) for row in rows]


class SqlSystemStats:
    """Leituras agregadas para as metricas e o painel de saude (SPEC-018, SPEC-020).

    Uma consulta por numero, executada na hora em que alguem pergunta. E essa
    recontagem que a CA-018.4 pede: um contador mantido em memoria zeraria a
    cada restart e mentiria sobre jobs que o banco continua guardando.
    """

    def __init__(self, session_factory: async_sessionmaker[AsyncSession]) -> None:
        self._session_factory = session_factory

    async def db_latency_ms(self) -> float:
        """Ida e volta de um `SELECT 1`, medida no cliente (CA-020.1).

        Inclui o tempo de pegar a conexao do pool, e nao so o da consulta: o
        pool esgotado e exatamente o tipo de problema que o painel existe para
        mostrar.
        """
        inicio = time.perf_counter()
        async with self._session_factory() as session:
            await session.execute(select(1))
        return (time.perf_counter() - inicio) * 1000.0

    async def jobs_by_status(self, *, since: datetime | None = None) -> Mapping[str, int]:
        """Contagem por status, opcionalmente so dos criados depois de `since`.

        Status sem nenhum job nao aparece: quem precisa de zero explicito (as
        series Prometheus, CA-018.2) completa a partir do dominio.
        """
        stmt = select(JobRow.status, func.count()).group_by(JobRow.status)
        if since is not None:
            stmt = stmt.where(JobRow.created_at >= since)
        async with self._session_factory() as session:
            rows = (await session.execute(stmt)).all()
        return {str(status): int(total) for status, total in rows}

    async def count_ready(self) -> int:
        """Tamanho da fila: a mesma condicao que o `claim_next_ready` usa.

        Reusa `_ready_conditions()` de proposito. Uma segunda definicao de
        "pronto" escrita a mao aqui divergiria da fila de verdade no dia em que
        um status novo entrasse, e o painel passaria a mostrar uma fila que o
        worker nao enxerga.
        """
        stmt = select(func.count()).select_from(JobRow).where(*_ready_conditions())
        async with self._session_factory() as session:
            return int((await session.execute(stmt)).scalar_one())

    async def count_pages(self) -> int:
        async with self._session_factory() as session:
            total = (await session.execute(select(func.count()).select_from(PageRow))).scalar_one()
        return int(total)

    async def list_workers(self) -> Sequence[WorkerBeat]:
        stmt = select(
            WorkerHeartbeatRow.worker_id,
            WorkerHeartbeatRow.last_seen_at,
            func.extract("epoch", func.now() - WorkerHeartbeatRow.last_seen_at),
        ).order_by(WorkerHeartbeatRow.last_seen_at.desc())
        async with self._session_factory() as session:
            rows = (await session.execute(stmt)).all()
        return [
            WorkerBeat(worker_id=str(wid), last_seen_at=seen, age_secs=float(age))
            for wid, seen, age in rows
        ]

    async def list_stuck(self, *, older_than_secs: float) -> Sequence[Job]:
        """Jobs que um worker assumiu e nao mexe ha mais que isto (CA-020.3).

        `updated_at`, e nao `locked_until`: o job preso costuma ser justamente
        aquele cujo lease *continua* sendo renovado por um worker que nao sai
        de uma pagina. O lease vencido ja tem dono (o `requeue_expired`).
        """
        corte = func.now() - func.make_interval(0, 0, 0, 0, 0, 0, older_than_secs)
        stmt = (
            select(JobRow)
            .where(JobRow.status.in_(HELD_BY_WORKER), JobRow.updated_at < corte)
            .order_by(JobRow.updated_at)
        )
        async with self._session_factory() as session:
            rows = (await session.execute(stmt)).scalars().all()
            return [mappers.job_to_entity(row) for row in rows]

    async def list_failed(self, *, limit: int = 10) -> Sequence[Job]:
        stmt = (
            select(JobRow)
            .where(JobRow.status == JobStatus.FAILED.value)
            .order_by(JobRow.updated_at.desc(), JobRow.id.desc())
            .limit(limit)
        )
        async with self._session_factory() as session:
            rows = (await session.execute(stmt)).scalars().all()
            return [mappers.job_to_entity(row) for row in rows]

    async def postgres_version(self) -> str:
        """`16.4` e nao a string inteira do `version()`: o painel quer a versao."""
        async with self._session_factory() as session:
            raw = (await session.execute(select(func.version()))).scalar_one()
        match = re.search(r"\d+(?:\.\d+)*", str(raw))
        return match.group(0) if match else str(raw)


class SqlSimulationRepository:
    """Simulacoes de visibilidade em PostgreSQL (SPEC-022).

    Fila propria, com a mesma mecanica de lease da fila de jobs: `FOR UPDATE
    SKIP LOCKED` para assumir, token para renovar e varredura por lease vencido
    para devolver. O que muda e so o prazo (`SIMULATION_LEASE_SECS`): uma
    simulacao sao dezenas de chamadas de LLM em serie, e um lease de 5 minutos a
    faria parecer abandonada no meio de uma engine lenta.
    """

    def __init__(self, session_factory: async_sessionmaker[AsyncSession]) -> None:
        self._session_factory = session_factory

    async def add(self, simulation: Simulation) -> Simulation:
        async with self._session_factory() as session, session.begin():
            row = mappers.simulation_to_row(simulation)
            session.add(row)
            await session.flush()
            return mappers.simulation_to_entity(row)

    async def get(self, simulation_id: str) -> Simulation | None:
        async with self._session_factory() as session:
            row = await session.get(SimulationRow, simulation_id)
            return mappers.simulation_to_entity(row) if row else None

    async def save(self, simulation: Simulation) -> Simulation:
        """Grava o estado. O lease so e tocado quando a simulacao termina."""
        async with self._session_factory() as session, session.begin():
            row = await session.get(SimulationRow, simulation.id)
            if row is None:
                row = mappers.simulation_to_row(simulation)
                session.add(row)
            else:
                mappers.apply_simulation_to_row(simulation, row)
            if simulation.status.is_terminal:
                row.locked_until = None
                row.lock_token = None
            await session.flush()
            return mappers.simulation_to_entity(row)

    async def delete(self, simulation_id: str) -> bool:
        async with self._session_factory() as session, session.begin():
            result = cast(
                "CursorResult[Any]",
                await session.execute(
                    delete(SimulationRow).where(SimulationRow.id == simulation_id)
                ),
            )
            return bool(result.rowcount)

    async def list_recent(
        self,
        *,
        limit: int = 50,
        query: str | None = None,
        target_url: str | None = None,
    ) -> Sequence[Simulation]:
        """Historico da CA-022.9, mais recente primeiro.

        Os dois filtros casam por **trecho**: quem procura "academia" quer achar
        a simulacao da pergunta "melhor academia da cidade", e exigir a pergunta
        inteira de memoria tornaria o filtro inutil. O filtro por URL alvo passa
        pelas fontes (`is_target`), e nao por uma coluna denormalizada em
        `simulations`: a fonte alvo da variante pode ser outra URL, e duplicar o
        dado deixaria as duas leituras divergirem.
        """
        async with self._session_factory() as session:
            stmt = select(SimulationRow)
            if query:
                stmt = stmt.where(SimulationRow.query.ilike(_like_pattern(query)))
            if target_url:
                alvos = select(SimulationSourceRow.simulation_id).where(
                    SimulationSourceRow.is_target.is_(True),
                    SimulationSourceRow.url.ilike(_like_pattern(target_url)),
                )
                stmt = stmt.where(SimulationRow.id.in_(alvos))
            stmt = stmt.order_by(SimulationRow.created_at.desc(), SimulationRow.id.desc())
            rows = (await session.execute(stmt.limit(limit))).scalars().all()
            return [mappers.simulation_to_entity(row) for row in rows]

    async def targets_for(self, simulation_ids: Sequence[str]) -> Mapping[str, str]:
        """URL alvo de cada simulacao, em uma consulta so.

        A rodada original e a referencia: a variante pode apontar para outra
        URL, e a lista descreve a simulacao, nao a ultima rodada dela.
        """
        if not simulation_ids:
            return {}
        async with self._session_factory() as session:
            stmt = select(SimulationSourceRow.simulation_id, SimulationSourceRow.url).where(
                SimulationSourceRow.simulation_id.in_(list(simulation_ids)),
                SimulationSourceRow.is_target.is_(True),
                SimulationSourceRow.variant_label == VariantLabel.ORIGINAL.value,
            )
            return {row.simulation_id: row.url for row in (await session.execute(stmt)).all()}

    async def find_cached(self, cache_key: str) -> Simulation | None:
        """Simulacao **concluida** com a mesma chave (CA-022.9).

        So concluida: reaproveitar uma que falhou devolveria um resultado que
        nao existe, e uma em andamento ainda nao tem numero nenhum.
        """
        if not cache_key:
            return None
        async with self._session_factory() as session:
            stmt = (
                select(SimulationRow)
                .where(
                    SimulationRow.cache_key == cache_key,
                    SimulationRow.status == SimulationStatus.COMPLETED.value,
                )
                .order_by(SimulationRow.created_at.desc())
                .limit(1)
            )
            row = (await session.execute(stmt)).scalar_one_or_none()
            return mappers.simulation_to_entity(row) if row else None

    async def set_sources(self, sources: Sequence[SimulationSource]) -> None:
        """Grava ou atualiza as fontes, uma por `(simulacao, rodada, idx)`.

        Atualizar em vez de inserir de novo e o que torna a execucao repetivel:
        uma simulacao reassumida por outro worker rebaixa as fontes e reescreve
        o mesmo slot, sem duplicar a lista nem violar a constraint.
        """
        if not sources:
            return
        async with self._session_factory() as session, session.begin():
            for source in sources:
                stmt = select(SimulationSourceRow).where(
                    SimulationSourceRow.simulation_id == source.simulation_id,
                    SimulationSourceRow.variant_label == source.variant_label.value,
                    SimulationSourceRow.idx == source.idx,
                )
                row = (await session.execute(stmt)).scalar_one_or_none()
                if row is None:
                    session.add(mappers.simulation_source_to_row(source))
                else:
                    mappers.apply_source_to_row(source, row)
            await session.flush()

    async def list_sources(
        self, simulation_id: str, *, variant: VariantLabel | None = None
    ) -> Sequence[SimulationSource]:
        async with self._session_factory() as session:
            stmt = select(SimulationSourceRow).where(
                SimulationSourceRow.simulation_id == simulation_id,
                SimulationSourceRow.variant_label == (variant or VariantLabel.ORIGINAL).value,
            )
            rows = (await session.execute(stmt.order_by(SimulationSourceRow.idx))).scalars().all()
            return [mappers.simulation_source_to_entity(row) for row in rows]

    async def add_run(self, run: SimulationRun, scores: Sequence[SimulationScore]) -> SimulationRun:
        """Grava a resposta e as notas dela no mesmo commit."""
        async with self._session_factory() as session, session.begin():
            row = mappers.simulation_run_to_row(run)
            session.add(row)
            await session.flush()
            for score in scores:
                session.add(
                    SimulationScoreRow(
                        simulation_run_id=row.id,
                        source_idx=score.source_idx,
                        metric=score.metric,
                        value=score.value,
                    )
                )
            await session.flush()
            return mappers.simulation_run_to_entity(row)

    async def list_runs(
        self, simulation_id: str, *, variant: VariantLabel | None = None
    ) -> Sequence[SimulationRun]:
        async with self._session_factory() as session:
            stmt = select(SimulationRunRow).where(SimulationRunRow.simulation_id == simulation_id)
            if variant is not None:
                stmt = stmt.where(SimulationRunRow.variant_label == variant.value)
            stmt = stmt.order_by(SimulationRunRow.variant_label, SimulationRunRow.answer_index)
            rows = (await session.execute(stmt)).scalars().all()
            return [mappers.simulation_run_to_entity(row) for row in rows]

    async def scores_for(self, simulation_id: str) -> Mapping[str, Sequence[SimulationScore]]:
        """Notas agrupadas por `run_id`, em uma consulta so."""
        async with self._session_factory() as session:
            stmt = (
                select(SimulationScoreRow)
                .join(SimulationRunRow, SimulationRunRow.id == SimulationScoreRow.simulation_run_id)
                .where(SimulationRunRow.simulation_id == simulation_id)
                .order_by(SimulationScoreRow.source_idx, SimulationScoreRow.metric)
            )
            rows = (await session.execute(stmt)).scalars().all()
            grouped: dict[str, list[SimulationScore]] = {}
            for row in rows:
                grouped.setdefault(row.simulation_run_id, []).append(
                    mappers.simulation_score_to_entity(row)
                )
            return grouped

    async def claim_next_pending(self, *, max_attempts: int | None = None) -> Simulation | None:
        """Assume a simulacao `pending` mais antiga sem lease em vigor.

        Mesmo desenho do `claim_next_ready` dos jobs: a que esgotou as
        tentativas e reprovada com a razao escrita e a varredura segue para a
        proxima, em vez de o worker dormir com fila cheia.
        """
        async with self._session_factory() as session, session.begin():
            while True:
                stmt = (
                    select(SimulationRow)
                    .where(
                        SimulationRow.status == SimulationStatus.PENDING.value,
                        or_(
                            SimulationRow.locked_until.is_(None),
                            SimulationRow.locked_until < func.now(),
                        ),
                    )
                    .order_by(SimulationRow.created_at, SimulationRow.id)
                    .limit(1)
                    .with_for_update(skip_locked=True)
                )
                row = (await session.execute(stmt)).scalar_one_or_none()
                if row is None:
                    return None
                simulation = mappers.simulation_to_entity(row)
                now = (await session.execute(select(func.now()))).scalar_one()
                if max_attempts is not None and simulation.attempts_exhausted(max_attempts):
                    exhausted = simulation.transition_to(
                        SimulationStatus.FAILED,
                        now=now,
                        error_message=SIMULATION_ATTEMPTS_EXHAUSTED.format(
                            max_attempts=max_attempts
                        ),
                    )
                    mappers.apply_simulation_to_row(exhausted, row)
                    row.locked_until = None
                    row.lock_token = None
                    await session.flush()
                    logger.warning(
                        "simulacao %s reprovada: esgotou %s tentativa(s)",
                        simulation.id,
                        max_attempts,
                    )
                    continue
                claimed = simulation.claimed(now=now).leased(
                    token=str(uuid.uuid4()),
                    until=now + timedelta(seconds=SIMULATION_LEASE_SECS),
                )
                mappers.apply_simulation_to_row(claimed, row)
                row.lock_token = claimed.lock_token
                row.locked_until = claimed.locked_until
                await session.flush()
                return mappers.simulation_to_entity(row)

    async def renew_lease(self, simulation_id: str, *, token: str) -> bool:
        async with self._session_factory() as session, session.begin():
            stmt = (
                update(SimulationRow)
                .where(SimulationRow.id == simulation_id, SimulationRow.lock_token == token)
                .values(locked_until=_in_seconds(SIMULATION_LEASE_SECS))
            )
            result = cast(CursorResult[Any], await session.execute(stmt))
            return result.rowcount == 1

    async def release_lease(self, simulation_id: str, *, token: str) -> bool:
        async with self._session_factory() as session, session.begin():
            stmt = (
                update(SimulationRow)
                .where(SimulationRow.id == simulation_id, SimulationRow.lock_token == token)
                .values(locked_until=None, lock_token=None)
            )
            result = cast(CursorResult[Any], await session.execute(stmt))
            return result.rowcount == 1

    async def requeue_expired(self) -> int:
        """Devolve para a fila as simulacoes de worker morto; quantas voltaram."""
        async with self._session_factory() as session, session.begin():
            stmt = (
                select(SimulationRow)
                .where(
                    SimulationRow.status == SimulationStatus.RUNNING.value,
                    SimulationRow.locked_until.is_not(None),
                    SimulationRow.locked_until < func.now(),
                )
                .order_by(SimulationRow.created_at, SimulationRow.id)
                .with_for_update(skip_locked=True)
            )
            rows = (await session.execute(stmt)).scalars().all()
            for row in rows:
                row.status = SimulationStatus.PENDING.value
                row.processed_answers = 0
                row.locked_until = None
                row.lock_token = None
                logger.warning(
                    "simulacao %s: lease vencido, devolvida para a fila",
                    row.id,
                )
            return len(rows)

    async def return_to_queue(self, simulation_id: str) -> bool:
        """Devolve a simulacao em andamento para `pending` (encerramento do worker).

        O progresso volta a zero: a rodada e indivisivel — as `N` respostas
        precisam sair da mesma entrada para que o desvio entre elas seja o ruido
        da engine (CA-022.2), e retomar pela metade misturaria duas passadas.
        """
        async with self._session_factory() as session, session.begin():
            stmt = select(SimulationRow).where(SimulationRow.id == simulation_id).with_for_update()
            row = (await session.execute(stmt)).scalar_one_or_none()
            if row is None or SimulationStatus(row.status).is_terminal:
                return False
            row.status = SimulationStatus.PENDING.value
            row.processed_answers = 0
            row.locked_until = None
            row.lock_token = None
            return True
