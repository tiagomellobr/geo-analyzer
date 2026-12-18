"""Dubles das portas, em memoria.

Existem para que os casos de uso sejam testados sem rede e sem banco, como
manda a regra de ouro das specs. Cada duble registra o que recebeu, para que o
teste verifique a orquestracao e nao so o resultado final.
"""

from __future__ import annotations

import dataclasses
import uuid
from collections.abc import Iterable, Mapping, Sequence
from datetime import UTC, datetime, timedelta
from typing import Any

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
from geo_analyzer.domain.ports.fetcher import DiscoveredUrls, FetchedPage
from geo_analyzer.domain.ports.llm import RubricScore
from geo_analyzer.domain.ports.webhooks import PostOutcome
from geo_analyzer.infrastructure.db.repositories import host_filter

_HELD_BY_WORKER = frozenset({JobStatus.DISCOVERING, JobStatus.CRAWLING, JobStatus.ANALYZING})
"""Status em que um worker detem o job, como em `HELD_BY_WORKER` do SQL."""


def _newest_first(jobs: Iterable[Job]) -> list[Job]:
    """`created_at DESC, id DESC`, a ordem que os repositorios SQL devolvem.

    Job sem `created_at` (nunca persistido) vai para o fim, em vez de derrubar
    a ordenacao comparando `None` com `datetime`.
    """
    return sorted(
        jobs,
        key=lambda job: (
            job.created_at.timestamp() if job.created_at else float("-inf"),
            job.id,
        ),
        reverse=True,
    )


class InMemoryJobRepository:
    """`JobRepository` em dicionario, com historico de status para checar o fluxo."""

    def __init__(self) -> None:
        self.jobs: dict[str, Job] = {}
        self.status_history: list[JobStatus] = []
        self.persisted: list[Job] = []
        """Todo estado que chegou a ficar visivel para quem le o repositorio.

        Diferente de `status_history`, guarda o job inteiro: e o que permite
        afirmar que nenhum instante intermediario expos uma combinacao
        invalida, como `selecting` sem `pages_list` em um job automatico
        (CA-006.4/CA-006.5).
        """
        self.saves = 0
        self.renewals: list[str] = []
        """Cada renovacao de lease aceita, na ordem (CA-011.3)."""
        self.skipped: dict[str, list[SkippedUrl]] = {}
        self.discovered: dict[str, list[str]] = {}

    async def add(self, job: Job) -> Job:
        self.jobs[job.id] = job
        self.status_history.append(job.status)
        self.persisted.append(job)
        return job

    async def get(self, job_id: str) -> Job | None:
        return self.jobs.get(job_id)

    async def save(self, job: Job) -> Job:
        previous = self.jobs.get(job.id)
        self.jobs[job.id] = job
        self.saves += 1
        self.persisted.append(job)
        if previous is None or previous.status is not job.status:
            self.status_history.append(job.status)
        return job

    async def list_recent(self, *, limit: int = 20) -> Sequence[Job]:
        """Mais recente primeiro, como o SQL (`created_at DESC`)."""
        return _newest_first(self.jobs.values())[:limit]

    async def list_by_site(
        self,
        site_url: str,
        *,
        status: JobStatus | None = None,
        limit: int = 100,
        offset: int = 0,
    ) -> Sequence[Job]:
        """Mais recente primeiro, como o SQL.

        A ordem nao e detalhe de implementacao: `limit` recorta as execucoes
        **mais recentes**, e um dublê que devolvesse ordem de insercao faria
        passar um teste de consulta que o PostgreSQL responde diferente.
        """
        found = _newest_first(
            job
            for job in self.jobs.values()
            if job.url == site_url and (status is None or job.status is status)
        )
        return found[offset : offset + limit]

    async def search(
        self,
        *,
        site: str | None = None,
        status: JobStatus | None = None,
        limit: int = 100,
        offset: int = 0,
    ) -> JobPage:
        """Mesma semantica do SQL: filtro por host da URL, total do filtro inteiro."""
        alvo = host_filter(site) if site else None
        found = _newest_first(
            job
            for job in self.jobs.values()
            if (alvo is None or host_filter(job.url) == alvo)
            and (status is None or job.status is status)
        )
        return JobPage(total=len(found), items=tuple(found[offset : offset + limit]))

    async def list_analyzed_sites(self, *, limit: int = 50) -> Sequence[AnalyzedSite]:
        """Um registro por URL concluida, mais recente primeiro, como o SQL."""
        por_url: dict[str, list[Job]] = {}
        for job in self.jobs.values():
            if job.status is JobStatus.COMPLETED:
                por_url.setdefault(job.url, []).append(job)

        sites = [
            AnalyzedSite(
                url=url,
                last_analyzed_at=max(
                    (job.finished_at or job.created_at for job in found),
                    key=lambda moment: moment.timestamp() if moment else float("-inf"),
                ),
                runs=len(found),
            )
            for url, found in por_url.items()
        ]
        sites.sort(
            key=lambda site: (
                site.last_analyzed_at.timestamp() if site.last_analyzed_at else float("-inf"),
                site.url,
            ),
            reverse=True,
        )
        return sites[:limit]

    async def previous_completed(self, site_url: str, *, before: datetime) -> Job | None:
        anteriores = _newest_first(
            job
            for job in self.jobs.values()
            if job.url == site_url
            and job.status is JobStatus.COMPLETED
            and job.created_at is not None
            and job.created_at < before
        )
        return anteriores[0] if anteriores else None

    async def delete(self, job_id: str) -> bool:
        self.skipped.pop(job_id, None)
        self.discovered.pop(job_id, None)
        return self.jobs.pop(job_id, None) is not None

    async def add_skipped(self, job_id: str, skipped: Sequence[SkippedUrl]) -> None:
        current = self.skipped.setdefault(job_id, [])
        known = {item.url for item in current}
        for item in skipped:
            if item.url not in known:
                known.add(item.url)
                current.append(item)

    async def list_skipped(self, job_id: str) -> Sequence[SkippedUrl]:
        return list(self.skipped.get(job_id, []))

    async def add_discovered(self, job_id: str, urls: Sequence[str]) -> None:
        """Preserva a ordem da primeira descoberta e nao duplica (CA-006.2)."""
        current = self.discovered.setdefault(job_id, [])
        known = set(current)
        for url in urls:
            if url not in known:
                known.add(url)
                current.append(url)

    async def list_discovered(self, job_id: str) -> Sequence[str]:
        return list(self.discovered.get(job_id, []))

    async def claim_next_ready(self, *, max_attempts: int | None = None) -> Job | None:
        """Mais antigo primeiro (ordem de insercao quando `created_at` falta).

        Reproduz as tres regras do SQL que mudam o resultado: job com lease em
        vigor nao esta na fila, job que esperava slot de dominio volta a ser
        candidato quando o prazo vence (SPEC-012) e job que esgotou as
        tentativas e reprovado em vez de assumido, seguindo a fila para o
        proximo (CA-011.5).
        """
        while True:
            now = datetime.now(UTC)
            ready = [
                job
                for job in self.jobs.values()
                if (
                    job.status is JobStatus.PENDING
                    or job.status is JobStatus.QUEUED_DOMAIN_LIMIT
                    or job.ready_for_analysis
                )
                and (job.locked_until is None or job.lease_expired(now=now))
            ]
            if not ready:
                return None
            oldest = min(ready, key=lambda job: job.created_at or datetime.min.replace(tzinfo=UTC))
            if max_attempts is not None and oldest.attempts_exhausted(max_attempts):
                await self.save(
                    oldest.exhausted(max_attempts=max_attempts, now=now).lease_released()
                )
                continue
            if oldest.status is JobStatus.QUEUED_DOMAIN_LIMIT:
                oldest = oldest.returned_to_queue(now=now)
            claimed = (
                oldest.claimed_for_analysis(now=now)
                if oldest.ready_for_analysis
                else oldest.claimed(now=now)
            )
            return await self.save(
                claimed.leased(
                    token=str(uuid.uuid4()), until=now + timedelta(seconds=JOB_LEASE_SECS)
                )
            )

    async def renew_lease(self, job_id: str, *, token: str) -> bool:
        job = self.jobs.get(job_id)
        if job is None or job.lock_token != token:
            return False
        await self.save(
            job.leased(token=token, until=datetime.now(UTC) + timedelta(seconds=JOB_LEASE_SECS))
        )
        self.renewals.append(job_id)
        return True

    async def release_lease(self, job_id: str, *, token: str) -> bool:
        job = self.jobs.get(job_id)
        if job is None or job.lock_token != token:
            return False
        await self.save(job.lease_released())
        return True

    async def requeue_expired(self) -> int:
        now = datetime.now(UTC)
        vencidos = [
            job
            for job in self.jobs.values()
            if job.status in _HELD_BY_WORKER and job.lease_expired(now=now)
        ]
        for job in vencidos:
            await self.save(job.returned_to_queue(now=now))
        return len(vencidos)

    async def return_to_queue(self, job_id: str) -> bool:
        job = self.jobs.get(job_id)
        if job is None or job.status.is_terminal:
            return False
        await self.save(job.returned_to_queue(now=datetime.now(UTC)))
        return True

    async def wait_for_domain_slot(self, job_id: str, *, retry_after_secs: float) -> bool:
        job = self.jobs.get(job_id)
        if job is None or job.status.is_terminal:
            return False
        now = datetime.now(UTC)
        await self.save(
            job.waiting_for_domain_slot(until=now + timedelta(seconds=retry_after_secs), now=now)
        )
        return True

    async def active_for_url(self, url: str, *, within_secs: float) -> Job | None:
        """Mais recente primeiro, como o SQL; so job ativo dentro da janela."""
        limite = datetime.now(UTC) - timedelta(seconds=within_secs)
        candidatos = _newest_first(
            job
            for job in self.jobs.values()
            if job.url == url
            and job.status.is_active
            and job.created_at is not None
            and job.created_at >= limite
        )
        return candidatos[0] if candidatos else None


class InMemoryDomainLocks:
    """`DomainLocks` em dicionario, com relogio real e vencimento por slot."""

    def __init__(self) -> None:
        self.slots: dict[tuple[str, int], tuple[str, datetime]] = {}
        self.acquisitions: list[tuple[str, str]] = []
        """Cada `(dominio, job_id)` que conseguiu slot, na ordem."""
        self.releases: list[tuple[str, str]] = []

    async def acquire(self, domain: str, *, job_id: str, slots: int, ttl_secs: float) -> bool:
        now = datetime.now(UTC)
        until = now + timedelta(seconds=ttl_secs)
        for slot in range(max(1, slots)):
            dono = self.slots.get((domain, slot))
            livre = dono is None or dono[1] <= now or dono[0] == job_id
            if livre:
                self.slots[(domain, slot)] = (job_id, until)
                self.acquisitions.append((domain, job_id))
                return True
        return False

    async def renew(self, domain: str, *, job_id: str, ttl_secs: float) -> bool:
        until = datetime.now(UTC) + timedelta(seconds=ttl_secs)
        renovou = False
        for chave, (dono, _) in list(self.slots.items()):
            if chave[0] == domain and dono == job_id:
                self.slots[chave] = (job_id, until)
                renovou = True
        return renovou

    async def release(self, domain: str, *, job_id: str) -> bool:
        soltou = False
        for chave, (dono, _) in list(self.slots.items()):
            if chave[0] == domain and dono == job_id:
                del self.slots[chave]
                soltou = True
        if soltou:
            self.releases.append((domain, job_id))
        return soltou

    async def holders(self, domain: str) -> Sequence[str]:
        now = datetime.now(UTC)
        return [
            dono
            for chave, (dono, until) in sorted(self.slots.items())
            if chave[0] == domain and until > now
        ]

    def expire(self, domain: str) -> None:
        """Vence agora todos os slots do dominio, sem passar pelo relogio."""
        now = datetime.now(UTC)
        for chave, (dono, _) in list(self.slots.items()):
            if chave[0] == domain:
                self.slots[chave] = (dono, now - timedelta(seconds=1))


class InMemoryIdempotencyKeys:
    """`IdempotencyKeys` em dicionario, com a mesma semantica de "quem gravou primeiro"."""

    def __init__(self) -> None:
        self.keys: dict[str, tuple[str, datetime]] = {}

    async def remember(self, key: str, *, job_id: str) -> str:
        gravado = self.keys.get(key)
        if gravado is not None:
            return gravado[0]
        self.keys[key] = (job_id, datetime.now(UTC))
        return job_id

    async def job_for(self, key: str, *, within_secs: float) -> str | None:
        gravado = self.keys.get(key)
        if gravado is None:
            return None
        job_id, criado = gravado
        if criado < datetime.now(UTC) - timedelta(seconds=within_secs):
            return None
        return job_id

    async def forget(self, key: str) -> bool:
        return self.keys.pop(key, None) is not None


class InMemoryWorkerHeartbeats:
    """`WorkerHeartbeats` com relogio controlado pelo teste."""

    def __init__(self) -> None:
        self.now = 0.0
        self.seen: dict[str, float] = {}
        self.beats: list[str] = []

    async def beat(self, worker_id: str) -> None:
        self.seen[worker_id] = self.now
        self.beats.append(worker_id)

    async def remove(self, worker_id: str) -> None:
        self.seen.pop(worker_id, None)

    async def seconds_since_last_beat(self) -> float | None:
        if not self.seen:
            return None
        return self.now - max(self.seen.values())

    async def prune(self, *, older_than_secs: float) -> int:
        dead = [w for w, at in self.seen.items() if self.now - at > older_than_secs]
        for worker_id in dead:
            del self.seen[worker_id]
        return len(dead)


class InMemoryPageRepository:
    """`PageRepository` em dicionario."""

    def __init__(self) -> None:
        self.pages: dict[str, Page] = {}
        self.results: dict[str, dict[CriterionName, CriterionResult]] = {}

    async def add(self, page: Page, results: Sequence[CriterionResult] = ()) -> Page:
        self.pages[page.id] = page
        self.results[page.id] = {result.name: result for result in results}
        return page

    async def get(self, page_id: str) -> Page | None:
        return self.pages.get(page_id)

    async def list_for_job(self, job_id: str) -> Sequence[Page]:
        return [page for page in self.pages.values() if page.job_id == job_id]

    async def delete(self, job_id: str, page_id: str) -> bool:
        """Apaga a pagina **daquele** job; os resultados caem junto, como o CASCADE."""
        page = self.pages.get(page_id)
        if page is None or page.job_id != job_id:
            return False
        del self.pages[page_id]
        self.results.pop(page_id, None)
        return True

    async def results_for_page(self, page_id: str) -> dict[CriterionName, CriterionResult]:
        return dict(self.results.get(page_id, {}))

    async def results_for_job(
        self, job_id: str
    ) -> Mapping[str, Mapping[CriterionName, CriterionResult]]:
        """Pagina sem resultado fica fora do mapa, como o JOIN do SQL."""
        return {
            page.id: dict(self.results[page.id])
            for page in self.pages.values()
            if page.job_id == job_id and self.results.get(page.id)
        }

    async def exists(self, job_id: str, url: str) -> bool:
        return any(page.job_id == job_id and page.url == url for page in self.pages.values())

    async def set_rank(self, page_id: str, rank: int | None) -> Page | None:
        """Grava a posicao informada da pagina (CA-008.4)."""
        from dataclasses import replace

        page = self.pages.get(page_id)
        if page is None:
            return None
        updated = replace(page, current_rank=rank)
        self.pages[page_id] = updated
        return updated

    async def average_scores(self, job_ids: Sequence[str]) -> dict[str, float]:
        """Mesmo contrato do SQL: job sem pagina analisada fica fora (CA-007.1)."""
        wanted = set(job_ids)
        somas: dict[str, list[float]] = {}
        for page in self.pages.values():
            if page.job_id in wanted and page.analyzed and page.geo_score is not None:
                somas.setdefault(page.job_id, []).append(page.geo_score)
        return {job_id: sum(scores) / len(scores) for job_id, scores in somas.items()}

    async def get_job_criterion_averages(self, job_id: str) -> dict[CriterionName, float]:
        """Mesmo contrato do SQL: pagina com `fetch_error` fica de fora (CA-009.2)."""
        somas: dict[CriterionName, list[float]] = {}
        for page in self.pages.values():
            if page.job_id != job_id or not page.analyzed:
                continue
            for name, result in self.results.get(page.id, {}).items():
                somas.setdefault(name, []).append(result.score)
        return {name: sum(scores) / len(scores) for name, scores in somas.items()}


class InMemoryRewriteSuggestionRepository:
    """`RewriteSuggestionRepository` em memoria (CA-008.2).

    `list_for_page` devolve da mais recente para a mais antiga, como o SQL: a
    tela mostra nessa ordem, e um duble em ordem de insercao esconderia a
    diferenca.
    """

    def __init__(self) -> None:
        self.by_page: dict[str, list[RewriteSuggestion]] = {}
        self.replacements = 0

    async def add(self, suggestion: RewriteSuggestion) -> RewriteSuggestion:
        self.by_page.setdefault(suggestion.page_id, []).append(suggestion)
        return suggestion

    async def list_for_page(self, page_id: str) -> Sequence[RewriteSuggestion]:
        return list(reversed(self.by_page.get(page_id, [])))

    async def replace_for_page(
        self, page_id: str, suggestions: Sequence[RewriteSuggestion]
    ) -> Sequence[RewriteSuggestion]:
        self.replacements += 1
        self.by_page[page_id] = list(suggestions)
        return list(suggestions)


class InMemoryScheduleRepository:
    """`ScheduleRepository` em dicionario, com `claim_due` igual ao do SQL."""

    def __init__(self) -> None:
        self.schedules: dict[str, ScheduledAnalysis] = {}
        self.claims: list[datetime] = []

    async def add(self, schedule: ScheduledAnalysis) -> ScheduledAnalysis:
        if any(item.site_url == schedule.site_url for item in self.schedules.values()):
            raise ScheduleAlreadyExists(f"ja existe um agendamento para {schedule.site_url}")
        self.schedules[schedule.id] = schedule
        return schedule

    async def get(self, schedule_id: str) -> ScheduledAnalysis | None:
        return self.schedules.get(schedule_id)

    async def save(self, schedule: ScheduledAnalysis) -> ScheduledAnalysis:
        self.schedules[schedule.id] = schedule
        return schedule

    async def list_all(self) -> Sequence[ScheduledAnalysis]:
        return sorted(
            self.schedules.values(),
            key=lambda item: (not item.active, item.next_run_at, item.site_url),
        )

    async def delete(self, schedule_id: str) -> bool:
        return self.schedules.pop(schedule_id, None) is not None

    async def claim_due(self, *, now: datetime) -> Sequence[ScheduledAnalysis]:
        """Reagenda no mesmo passo e devolve o estado anterior ao avanco."""
        self.claims.append(now)
        due = sorted(
            (item for item in self.schedules.values() if item.is_due(now)),
            key=lambda item: item.next_run_at,
        )
        for schedule in due:
            self.schedules[schedule.id] = schedule.after_run(now)
        return due


class StubFetcher:
    """`HtmlFetcher` que devolve o que o teste mandar, por URL."""

    def __init__(self, pages: dict[str, FetchedPage]) -> None:
        self._pages = pages
        self.requested: list[str] = []

    async def fetch(self, url: str) -> FetchedPage:
        self.requested.append(url)
        return self._pages.get(url) or FetchedPage(url=url, content=None, error="nao configurado")

    async def fetch_many(self, urls: Sequence[str]) -> Sequence[FetchedPage]:
        return [await self.fetch(url) for url in urls]


class StubSitemap:
    """`SitemapSource` com resposta fixa, ou excecao para testar falha."""

    def __init__(self, result: DiscoveredUrls | Exception) -> None:
        self._result = result
        self.calls: list[str] = []

    async def discover(self, site_url: str) -> DiscoveredUrls:
        self.calls.append(site_url)
        if isinstance(self._result, Exception):
            raise self._result
        return self._result


class StubResolver:
    """`HostResolver` com mapa host -> IPs."""

    def __init__(
        self,
        ips: dict[str, tuple[str, ...]] | None = None,
        *,
        default: tuple[str, ...] = ("93.184.216.34",),
    ) -> None:
        self._ips = ips or {}
        self._default = default
        self.calls: list[str] = []

    async def resolve(self, host: str) -> tuple[str, ...]:
        self.calls.append(host)
        return self._ips.get(host, self._default)


class StubRobots:
    """`RobotsPolicy` com lista de URLs barradas; o resto passa."""

    def __init__(self, blocked: Sequence[str] = ()) -> None:
        self.blocked = {url.rstrip("/") for url in blocked}
        self.calls: list[str] = []

    async def allows(self, url: str) -> bool:
        self.calls.append(url)
        return url.rstrip("/") not in self.blocked


class InMemoryBenchmarkRepository:
    """`BenchmarkRepository` em dicionario, com as mesmas ordens do SQL."""

    def __init__(self) -> None:
        self.benchmarks: dict[str, Benchmark] = {}
        self.competitors: dict[str, BenchmarkCompetitor] = {}

    async def add(self, benchmark: Benchmark) -> Benchmark:
        self.benchmarks[benchmark.id] = benchmark
        return benchmark

    async def get(self, benchmark_id: str) -> Benchmark | None:
        return self.benchmarks.get(benchmark_id)

    async def list_all(self) -> Sequence[Benchmark]:
        """Mais recente primeiro, como o SQL (`created_at DESC, id DESC`)."""
        return sorted(
            self.benchmarks.values(),
            key=lambda item: (
                item.created_at.timestamp() if item.created_at else float("-inf"),
                item.id,
            ),
            reverse=True,
        )

    async def delete(self, benchmark_id: str) -> bool:
        """Apaga tambem os concorrentes: e o CASCADE da FK no banco."""
        for competitor_id in [
            key for key, item in self.competitors.items() if item.benchmark_id == benchmark_id
        ]:
            del self.competitors[competitor_id]
        return self.benchmarks.pop(benchmark_id, None) is not None

    async def add_competitor(self, competitor: BenchmarkCompetitor) -> BenchmarkCompetitor:
        if any(
            item.benchmark_id == competitor.benchmark_id and item.url == competitor.url
            for item in self.competitors.values()
        ):
            raise CompetitorAlreadyExists(f"{competitor.url} ja esta neste benchmark")
        self.competitors[competitor.id] = competitor
        return competitor

    async def set_competitor_job(
        self, benchmark_id: str, competitor_id: str, job_id: str
    ) -> BenchmarkCompetitor | None:
        from dataclasses import replace

        found = self.competitors.get(competitor_id)
        if found is None or found.benchmark_id != benchmark_id:
            return None
        updated = replace(found, job_id=job_id)
        self.competitors[competitor_id] = updated
        return updated

    async def list_competitors(self, benchmark_id: str) -> Sequence[BenchmarkCompetitor]:
        """Na ordem de cadastro, como o SQL (`created_at, id`)."""
        return sorted(
            (item for item in self.competitors.values() if item.benchmark_id == benchmark_id),
            key=lambda item: (
                item.created_at.timestamp() if item.created_at else float("-inf"),
                item.id,
            ),
        )

    async def delete_competitor(self, benchmark_id: str, competitor_id: str) -> bool:
        found = self.competitors.get(competitor_id)
        if found is None or found.benchmark_id != benchmark_id:
            return False
        del self.competitors[competitor_id]
        return True

    async def count_competitors(self, benchmark_ids: Sequence[str]) -> dict[str, int]:
        """Benchmark sem concorrente fica fora do mapa, como o `GROUP BY`."""
        wanted = set(benchmark_ids)
        counts: dict[str, int] = {}
        for item in self.competitors.values():
            if item.benchmark_id in wanted:
                counts[item.benchmark_id] = counts.get(item.benchmark_id, 0) + 1
        return counts


class InMemoryPageNoteRepository:
    """`PageNoteRepository` em memoria (CA-010.1).

    Guarda a ordem de insercao, que e a ordem cronologica que o SQL devolve
    (`created_at, id`): um duble que ordenasse de outro jeito esconderia a
    regra que a CA-010.1 pede.
    """

    def __init__(self, pages: InMemoryPageRepository | None = None) -> None:
        self.by_page: dict[str, list[PageNote]] = {}
        self._pages = pages
        """Usado so pelo `list_for_job`, que no SQL e um JOIN com `pages`."""

    async def add(self, note: PageNote) -> PageNote:
        stored = note if note.created_at else dataclasses_replace(note)
        self.by_page.setdefault(note.page_id, []).append(stored)
        return stored

    async def list_for_page(self, page_id: str) -> Sequence[PageNote]:
        return list(self.by_page.get(page_id, []))

    async def list_for_job(self, job_id: str) -> Mapping[str, Sequence[PageNote]]:
        """Pagina sem nota fica fora do mapa, como o SQL."""
        paginas = {
            page_id
            for page_id in self.by_page
            if self._pages is None or _is_of_job(self._pages, page_id, job_id)
        }
        return {
            page_id: list(self.by_page[page_id]) for page_id in paginas if self.by_page[page_id]
        }

    async def delete(self, page_id: str, note_id: str) -> bool:
        current = self.by_page.get(page_id, [])
        remaining = [item for item in current if item.id != note_id]
        if len(remaining) == len(current):
            return False
        self.by_page[page_id] = remaining
        return True


class InMemoryRecommendationStatusRepository:
    """`RecommendationStatusRepository` em dicionario (CA-010.2)."""

    def __init__(self, pages: InMemoryPageRepository | None = None) -> None:
        self.by_page: dict[str, dict[CriterionName, RecommendationStatus]] = {}
        self._pages = pages

    async def set_status(
        self, page_id: str, criterion: CriterionName, status: RecStatus
    ) -> RecommendationStatus:
        """Upsert, como o `ON CONFLICT DO UPDATE`: nunca duplica o par."""
        entry = RecommendationStatus(
            page_id=page_id,
            criterion=criterion,
            status=status,
            updated_at=datetime.now(UTC),
        )
        self.by_page.setdefault(page_id, {})[criterion] = entry
        return entry

    async def for_page(self, page_id: str) -> Mapping[CriterionName, RecommendationStatus]:
        return dict(self.by_page.get(page_id, {}))

    async def for_job(
        self, job_id: str
    ) -> Mapping[str, Mapping[CriterionName, RecommendationStatus]]:
        return {
            page_id: dict(statuses)
            for page_id, statuses in self.by_page.items()
            if statuses and (self._pages is None or _is_of_job(self._pages, page_id, job_id))
        }

    async def counts_for_job(self, job_id: str) -> Mapping[RecStatus, int]:
        """Status sem nenhuma marca fica fora do mapa, como o `GROUP BY`."""
        counts: dict[RecStatus, int] = {}
        for statuses in (await self.for_job(job_id)).values():
            for entry in statuses.values():
                counts[entry.status] = counts.get(entry.status, 0) + 1
        return counts


class InMemoryActivityLog:
    """`ActivityLog` em lista (CA-010.4).

    `list_recent` devolve do mais recente para o mais antigo, como o SQL: a
    tela mostra nessa ordem, e um duble em ordem de insercao esconderia isso.
    """

    def __init__(self) -> None:
        self.entries: list[ActivityEntry] = []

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
            created_at=datetime.now(UTC),
        )
        self.entries.append(entry)
        return entry

    async def list_recent(self, *, limit: int = 200) -> Sequence[ActivityEntry]:
        return list(reversed(self.entries))[:limit]

    def actions(self) -> list[ActivityAction]:
        """Atalho dos testes: so as acoes, na ordem em que aconteceram."""
        return [entry.action for entry in self.entries]


def _is_of_job(pages: InMemoryPageRepository, page_id: str, job_id: str) -> bool:
    """O JOIN com `pages` que o SQL faz em `list_for_job`/`for_job`."""
    page = pages.pages.get(page_id)
    return page is not None and page.job_id == job_id


def dataclasses_replace(note: PageNote) -> PageNote:
    """Carimba `created_at` como o `server_default=now()` do banco faria."""
    from dataclasses import replace

    return replace(note, created_at=datetime.now(UTC))


class InMemoryWebhookRepository:
    """`WebhookRepository` em dicionario (SPEC-016).

    `claim_due` segue a regra do SQL: assumir uma entrega **tira** o horario de
    reenvio dela, de modo que duas varreduras seguidas nao enviem a mesma linha
    duas vezes. Um dublê que so lesse a lista esconderia exatamente o bug que o
    `FOR UPDATE SKIP LOCKED` existe para evitar.
    """

    def __init__(self) -> None:
        self.webhooks: dict[str, Webhook] = {}
        self.deliveries: dict[str, WebhookDelivery] = {}
        self.saves = 0

    async def add(self, webhook: Webhook) -> Webhook:
        self.webhooks[webhook.id] = webhook
        return webhook

    async def get(self, webhook_id: str) -> Webhook | None:
        return self.webhooks.get(webhook_id)

    async def save(self, webhook: Webhook) -> Webhook:
        self.webhooks[webhook.id] = webhook
        self.saves += 1
        return webhook

    async def list_all(self) -> Sequence[Webhook]:
        return sorted(
            self.webhooks.values(),
            key=lambda item: (
                item.created_at.timestamp() if item.created_at else float("-inf"),
                item.id,
            ),
            reverse=True,
        )

    async def delete(self, webhook_id: str) -> bool:
        if self.webhooks.pop(webhook_id, None) is None:
            return False
        # CASCADE do schema, reproduzido aqui.
        for delivery_id in [
            key for key, item in self.deliveries.items() if item.webhook_id == webhook_id
        ]:
            del self.deliveries[delivery_id]
        return True

    async def for_event(self, event: WebhookEvent) -> Sequence[Webhook]:
        return [
            webhook
            for webhook in await self.list_all()
            if webhook.receives_events and webhook.subscribes(event)
        ][::-1]

    async def enqueue(self, delivery: WebhookDelivery) -> WebhookDelivery:
        self.deliveries[delivery.id] = delivery
        return delivery

    async def claim_due(self, *, limit: int = 50) -> Sequence[WebhookDelivery]:
        agora = datetime.now(UTC)
        devidas = sorted(
            (
                item
                for item in self.deliveries.values()
                if item.next_retry_at is not None and item.next_retry_at <= agora
            ),
            key=lambda item: item.next_retry_at or agora,
        )[:limit]
        assumidas: list[WebhookDelivery] = []
        for delivery in devidas:
            claimed = dataclasses.replace(delivery, next_retry_at=None)
            self.deliveries[delivery.id] = claimed
            assumidas.append(claimed)
        return assumidas

    async def record_attempt(self, delivery: WebhookDelivery) -> WebhookDelivery:
        self.deliveries[delivery.id] = delivery
        return delivery

    async def list_deliveries(
        self, webhook_id: str, *, limit: int = 20
    ) -> Sequence[WebhookDelivery]:
        found = [item for item in self.deliveries.values() if item.webhook_id == webhook_id]
        found.sort(
            key=lambda item: (
                item.created_at.timestamp() if item.created_at else float("-inf"),
                item.id,
            ),
            reverse=True,
        )
        return found[:limit]

    def due_now(self) -> list[WebhookDelivery]:
        """Atalho dos testes: as entregas que ainda tem reenvio marcado."""
        return [item for item in self.deliveries.values() if item.pending]


class StubPoster:
    """`WebhookPoster` com respostas combinadas pelo teste.

    `outcomes` e consumida em ordem; esgotada, repete a ultima. E o que permite
    escrever "falha, falha, falha, sucesso" sem nenhum mock de httpx.
    """

    def __init__(self, *outcomes: PostOutcome) -> None:
        self.outcomes = list(outcomes) or [PostOutcome(status_code=200, response_ms=12)]
        self.calls: list[tuple[str, bytes, str]] = []

    async def post(self, url: str, *, body: bytes, signature: str) -> PostOutcome:
        self.calls.append((url, body, signature))
        if len(self.outcomes) > 1:
            return self.outcomes.pop(0)
        return self.outcomes[0]

    @property
    def bodies(self) -> list[bytes]:
        return [body for _, body, _ in self.calls]


def webhook_fixture(
    *,
    webhook_id: str = "w1",
    url: str = "https://receptor.exemplo.com/geo",
    events: Sequence[WebhookEvent] = (WebhookEvent.JOB_COMPLETED,),
    secret: str = "segredo-de-teste",
    active: bool = True,
    status: WebhookStatus = WebhookStatus.ACTIVE,
    failure_count: int = 0,
) -> Webhook:
    """Webhook pronto para os testes, com segredo conhecido e previsivel."""
    return Webhook(
        id=webhook_id,
        url=url,
        events=tuple(events),
        secret=secret,
        active=active,
        status=status,
        failure_count=failure_count,
        created_at=datetime.now(UTC),
    )


# ---------------------------------------------------------- simulacao (SPEC-022)


def simulation_fixture(
    *,
    simulation_id: str = "sim1",
    query: str = "qual o melhor plano de saude para MEI?",
    model: str = "engine/teste",
    judge_model: str = "juiz/teste",
    num_answers: int = 3,
    status: SimulationStatus = SimulationStatus.DRAFT,
    subjective_metrics: tuple = (),
) -> Simulation:
    """Simulacao pronta para os testes, em `draft` e sem fontes por padrao."""
    return Simulation(
        id=simulation_id,
        query=query,
        model=model,
        judge_model=judge_model,
        temperature=0.7,
        num_answers=num_answers,
        subjective_metrics=subjective_metrics,
        status=status,
        created_at=datetime.now(UTC),
    )


def source_fixture(
    simulation_id: str,
    idx: int,
    *,
    is_target: bool = False,
    variant: VariantLabel = VariantLabel.ORIGINAL,
    content: str = "",
    fetch_error: str | None = None,
) -> SimulationSource:
    """Fonte de simulacao pronta; `content` preenchido gera o hash junto."""
    from geo_analyzer.domain.entities.simulation import content_fingerprint

    return SimulationSource(
        id=f"{simulation_id}-s{idx}-{variant.value}",
        simulation_id=simulation_id,
        idx=idx,
        url=f"https://fonte{idx}.exemplo.com/pagina",
        content=content,
        content_hash=content_fingerprint(content) if content else "",
        is_target=is_target,
        variant_label=variant,
        fetch_error=fetch_error,
    )


class InMemorySimulationRepository:
    """`SimulationRepository` em dicionario, com a mecanica de lease do SQL.

    As mesmas regras de sempre: mais recente primeiro no historico, cascata na
    exclusao e `claim` que so entrega simulacao pronta — um dublê que aceita o
    que o SQL recusa deixaria o teste passar com o banco quebrando.
    """

    def __init__(self) -> None:
        self.simulations: dict[str, Simulation] = {}
        self.sources: dict[str, SimulationSource] = {}
        self.runs: dict[str, SimulationRun] = {}
        self.scores: dict[str, list[SimulationScore]] = {}

    async def add(self, simulation: Simulation) -> Simulation:
        self.simulations[simulation.id] = simulation
        return simulation

    async def get(self, simulation_id: str) -> Simulation | None:
        return self.simulations.get(simulation_id)

    async def save(self, simulation: Simulation) -> Simulation:
        self.simulations[simulation.id] = simulation
        return simulation

    async def delete(self, simulation_id: str) -> bool:
        for key, source in list(self.sources.items()):
            if source.simulation_id == simulation_id:
                del self.sources[key]
        for key, run in list(self.runs.items()):
            if run.simulation_id == simulation_id:
                self.scores.pop(key, None)
                del self.runs[key]
        return self.simulations.pop(simulation_id, None) is not None

    async def list_recent(
        self,
        *,
        limit: int = 50,
        query: str | None = None,
        target_url: str | None = None,
    ) -> Sequence[Simulation]:
        encontradas = list(self.simulations.values())
        if query:
            encontradas = [s for s in encontradas if query.casefold() in s.query.casefold()]
        if target_url:
            alvos = {
                source.simulation_id
                for source in self.sources.values()
                if source.is_target and target_url in source.url
            }
            encontradas = [s for s in encontradas if s.id in alvos]
        ordenadas = sorted(
            encontradas,
            key=lambda s: (s.created_at.timestamp() if s.created_at else float("-inf"), s.id),
            reverse=True,
        )
        return ordenadas[:limit]

    async def targets_for(self, simulation_ids: Sequence[str]) -> Mapping[str, str]:
        pedidas = set(simulation_ids)
        return {
            source.simulation_id: source.url
            for source in self.sources.values()
            if source.is_target
            and source.variant_label is VariantLabel.ORIGINAL
            and source.simulation_id in pedidas
        }

    async def find_cached(self, cache_key: str) -> Simulation | None:
        prontas = [
            s
            for s in self.simulations.values()
            if s.cache_key == cache_key and s.status is SimulationStatus.COMPLETED
        ]
        if not prontas:
            return None
        return sorted(
            prontas,
            key=lambda s: (s.created_at.timestamp() if s.created_at else float("-inf"), s.id),
            reverse=True,
        )[0]

    async def set_sources(self, sources: Sequence[SimulationSource]) -> None:
        for source in sources:
            existente = next(
                (
                    key
                    for key, item in self.sources.items()
                    if item.simulation_id == source.simulation_id
                    and item.variant_label is source.variant_label
                    and item.idx == source.idx
                ),
                None,
            )
            if existente is not None:
                del self.sources[existente]
            self.sources[source.id] = source

    async def list_sources(
        self, simulation_id: str, *, variant: VariantLabel | None = None
    ) -> Sequence[SimulationSource]:
        variante = variant or VariantLabel.ORIGINAL
        encontradas = [
            source
            for source in self.sources.values()
            if source.simulation_id == simulation_id and source.variant_label is variante
        ]
        return sorted(encontradas, key=lambda source: source.idx)

    async def add_run(self, run: SimulationRun, scores: Sequence[SimulationScore]) -> SimulationRun:
        self.runs[run.id] = run
        self.scores[run.id] = [dataclasses.replace(score, run_id=run.id) for score in scores]
        return run

    async def list_runs(
        self, simulation_id: str, *, variant: VariantLabel | None = None
    ) -> Sequence[SimulationRun]:
        encontradas = [
            run
            for run in self.runs.values()
            if run.simulation_id == simulation_id
            and (variant is None or run.variant_label is variant)
        ]
        return sorted(encontradas, key=lambda run: (run.variant_label.value, run.answer_index))

    async def scores_for(self, simulation_id: str) -> Mapping[str, Sequence[SimulationScore]]:
        return {
            run_id: notas
            for run_id, notas in self.scores.items()
            if self.runs[run_id].simulation_id == simulation_id
        }

    async def claim_next_pending(self, *, max_attempts: int | None = None) -> Simulation | None:
        # Quem esgotou as tentativas e reprovada com a razao escrita, como no SQL.
        for simulacao in sorted(
            (s for s in self.simulations.values() if s.status is SimulationStatus.PENDING),
            key=lambda s: (s.created_at.timestamp() if s.created_at else float("inf"), s.id),
        ):
            if simulacao.attempts_exhausted(max_attempts or 0):
                self.simulations[simulacao.id] = simulacao.transition_to(
                    SimulationStatus.FAILED,
                    now=datetime.now(UTC),
                    error_message="esgotou as tentativas",
                )
                continue
            assumida = simulacao.claimed(now=datetime.now(UTC)).leased(
                token=str(uuid.uuid4()),
                until=datetime.now(UTC) + timedelta(seconds=SIMULATION_LEASE_SECS),
            )
            self.simulations[simulacao.id] = assumida
            return assumida
        return None

    async def renew_lease(self, simulation_id: str, *, token: str) -> bool:
        atual = self.simulations.get(simulation_id)
        if atual is None or atual.lock_token != token:
            return False
        self.simulations[simulation_id] = atual.leased(
            token=token, until=datetime.now(UTC) + timedelta(seconds=SIMULATION_LEASE_SECS)
        )
        return True

    async def release_lease(self, simulation_id: str, *, token: str) -> bool:
        atual = self.simulations.get(simulation_id)
        if atual is None or atual.lock_token != token:
            return False
        self.simulations[simulation_id] = atual.lease_released()
        return True

    async def requeue_expired(self) -> int:
        agora = datetime.now(UTC)
        vencidas = [
            s
            for s in self.simulations.values()
            if s.status is SimulationStatus.RUNNING
            and s.locked_until is not None
            and s.locked_until <= agora
        ]
        for simulacao in vencidas:
            self.simulations[simulacao.id] = dataclasses.replace(
                simulacao.lease_released(), status=SimulationStatus.PENDING, processed_answers=0
            )
        return len(vencidas)

    async def return_to_queue(self, simulation_id: str) -> bool:
        atual = self.simulations.get(simulation_id)
        if atual is None or atual.status.is_terminal:
            return False
        self.simulations[simulation_id] = dataclasses.replace(
            atual.lease_released(), status=SimulationStatus.PENDING, processed_answers=0
        )
        return True


class FakeSimulationEngine:
    """`SimulationEngine` de mentira: respostas e rubricas roteadas pelo teste.

    `answers` e consumida em ciclo; `rubric_scores` recebe a rubrica e devolve
    a nota. Falhas entram como excecao na lista — o laco do caso de uso e que
    decide o que fazer com ela, como com o gateway de verdade.
    """

    def __init__(
        self,
        answers: Sequence[str | Exception] = ("A resposta cita [1] e [2].",),
        *,
        enabled: bool = True,
        rubric_scores: Mapping[str, float | Exception] | None = None,
        engine_model: str = "engine/teste",
        judge_model: str = "juiz/teste",
    ) -> None:
        self._answers = list(answers)
        self._enabled = enabled
        self._rubric_scores = dict(rubric_scores or {})
        self._engine_model = engine_model
        self._judge_model = judge_model
        self.generate_calls: list[dict[str, Any]] = []
        self.judge_calls: list[dict[str, Any]] = []

    @property
    def enabled(self) -> bool:
        return self._enabled

    @property
    def engine_model(self) -> str:
        return self._engine_model

    @property
    def judge_model(self) -> str:
        return self._judge_model

    async def generate_answer(
        self,
        *,
        query: str,
        sources: Sequence[str],
        temperature: float,
    ) -> str:
        self.generate_calls.append(
            {"query": query, "sources": list(sources), "temperature": temperature}
        )
        resposta = self._answers[len(self.generate_calls) % len(self._answers) - 1]
        if isinstance(resposta, Exception):
            raise resposta
        return resposta

    async def judge_rubric(
        self,
        *,
        metric: str,
        query: str,
        answer: str,
        source_text: str,
        source_marker: str,
    ) -> RubricScore:
        self.judge_calls.append({"metric": metric, "source_marker": source_marker})
        nota = self._rubric_scores.get(metric, 4.0)
        if isinstance(nota, Exception):
            raise nota
        return RubricScore(value=nota, rationale="justificativa de teste")
