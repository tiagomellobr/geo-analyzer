"""Dependencias da borda HTTP.

As rotas nunca constroem repositorio nem caso de uso: pedem por `Depends`. Isso
mantem as rotas finas e permite que o teste de integracao troque o repositorio
por um duble em memoria, sem banco.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Annotated, Any, Protocol

from fastapi import Depends, Request

from geo_analyzer.domain.entities.webhook import Webhook, WebhookDelivery, WebhookEvent
from geo_analyzer.domain.ports.fetcher import HostResolver, RobotsPolicy
from geo_analyzer.domain.ports.llm import LlmGateway
from geo_analyzer.domain.ports.repositories import (
    ActivityLog,
    BenchmarkRepository,
    IdempotencyKeys,
    JobRepository,
    PageNoteRepository,
    PageRepository,
    RecommendationStatusRepository,
    RewriteSuggestionRepository,
    ScheduleRepository,
    SimulationRepository,
    WebhookRepository,
    WorkerHeartbeats,
)
from geo_analyzer.domain.ports.stats import SystemStats
from geo_analyzer.infrastructure.pdf.cache import PdfCache
from geo_analyzer.interface.api.ratelimit import SlidingWindowLimiter
from geo_analyzer.settings import Settings


def get_settings(request: Request) -> Settings:
    settings: Settings = request.app.state.settings
    return settings


def get_job_repository(request: Request) -> JobRepository:
    repository: JobRepository = request.app.state.job_repository
    return repository


def get_page_repository(request: Request) -> PageRepository:
    repository: PageRepository = request.app.state.page_repository
    return repository


def get_schedule_repository(request: Request) -> ScheduleRepository:
    """Agendamentos de reanalise (CA-007.4)."""
    repository: ScheduleRepository = request.app.state.schedule_repository
    return repository


def get_benchmark_repository(request: Request) -> BenchmarkRepository:
    """Benchmarks competitivos (CA-009.1)."""
    repository: BenchmarkRepository = request.app.state.benchmark_repository
    return repository


def get_note_repository(request: Request) -> PageNoteRepository:
    """Anotacoes por pagina (CA-010.1)."""
    repository: PageNoteRepository = request.app.state.note_repository
    return repository


def get_rec_status_repository(request: Request) -> RecommendationStatusRepository:
    """Status operacional das recomendacoes (CA-010.2)."""
    repository: RecommendationStatusRepository = request.app.state.rec_status_repository
    return repository


def get_activity_log(request: Request) -> ActivityLog:
    """Log local de atividades (CA-010.4)."""
    log: ActivityLog = request.app.state.activity_log
    return log


def get_rewrite_repository(request: Request) -> RewriteSuggestionRepository:
    """Sugestoes de reescrita (CA-008.2)."""
    repository: RewriteSuggestionRepository = request.app.state.rewrite_repository
    return repository


def get_llm_gateway(request: Request) -> LlmGateway | None:
    """Gateway de LLM montado no lifespan. None antes dele (ou sem IA)."""
    gateway: LlmGateway | None = request.app.state.llm_gateway
    return gateway


def get_host_resolver(request: Request) -> HostResolver:
    """Resolucao DNS usada pela checagem de SSRF da rota (CA-001.2)."""
    resolver: HostResolver = request.app.state.host_resolver
    return resolver


def get_robots_policy(request: Request) -> RobotsPolicy | None:
    """`robots.txt` do site consultado, para a inclusao manual de paginas (CA-006.6).

    None antes do lifespan montar o gate; a inclusao manual trata isso como
    "nao da para checar" e recusa a URL quando `RESPECT_ROBOTS_TXT` esta ligado.
    """
    policy: RobotsPolicy | None = getattr(request.app.state, "robots_policy", None)
    return policy


class WebhookDispatcherLike(Protocol):
    """O que a borda web precisa do dispatcher (`WebhookDispatcher`)."""

    async def send_now(
        self, webhook: Webhook, event: WebhookEvent, payload: Mapping[str, Any]
    ) -> WebhookDelivery: ...


class QueueNotifier(Protocol):
    def notify(self) -> None: ...


def get_queue_notifier(request: Request) -> QueueNotifier | None:
    """Worker embutido, quando ha um: acordado ao enfileirar, sem esperar o poll."""
    worker: QueueNotifier | None = request.app.state.worker
    return worker


def get_worker_heartbeats(request: Request) -> WorkerHeartbeats | None:
    """Heartbeats dos workers (CA-005.3). None antes do lifespan montar o banco."""
    heartbeats: WorkerHeartbeats | None = request.app.state.worker_heartbeats
    return heartbeats


def get_idempotency_keys(request: Request) -> IdempotencyKeys | None:
    """Chaves `Idempotency-Key` ja usadas (CA-014.2). None antes do lifespan."""
    keys: IdempotencyKeys | None = request.app.state.idempotency_keys
    return keys


def get_webhook_repository(request: Request) -> WebhookRepository:
    """Webhooks cadastrados (CA-016.1)."""
    repository: WebhookRepository = request.app.state.webhook_repository
    return repository


def get_webhook_dispatcher(request: Request) -> WebhookDispatcherLike | None:
    """Dispatcher montado no lifespan (CA-016.5). None antes dele.

    A borda web so precisa dele para o botao "testar": a entrega dos eventos de
    job acontece no worker, que tem o seu proprio.
    """
    dispatcher: WebhookDispatcherLike | None = request.app.state.webhook_dispatcher
    return dispatcher


def get_system_stats(request: Request) -> SystemStats | None:
    """Leituras agregadas do banco (SPEC-018, SPEC-020). None antes do lifespan."""
    stats: SystemStats | None = getattr(request.app.state, "system_stats", None)
    return stats


def get_simulation_repository(request: Request) -> SimulationRepository:
    """Simulacoes de visibilidade (SPEC-022)."""
    repository: SimulationRepository = request.app.state.simulation_repository
    return repository


def get_simulation_queue(request: Request) -> QueueNotifier | None:
    """Worker embutido, para acordar a fila de simulacoes ao confirmar uma.

    E o mesmo objeto do `get_queue_notifier`: o worker tem um laco por fila, mas
    um unico sinal de "ha trabalho novo" — um consumidor ocioso de simulacoes
    acordado por um job apenas reconsulta a propria fila e volta a dormir.
    """
    worker: QueueNotifier | None = request.app.state.worker
    return worker


def get_rate_limiter(request: Request) -> SlidingWindowLimiter:
    """Contador de requisicoes da API por IP (CA-015.9).

    Vive em `app.state` e nao em modulo: dois apps na mesma execucao de teste
    nao podem compartilhar a janela, ou um teste de limite estouraria o do
    seguinte.
    """
    limiter: SlidingWindowLimiter = request.app.state.api_rate_limiter
    return limiter


def get_pdf_cache(request: Request) -> PdfCache:
    """Cache em disco dos PDFs exportados (CA-004.2)."""
    cache: PdfCache = request.app.state.pdf_cache
    return cache


SettingsDep = Annotated[Settings, Depends(get_settings)]
JobRepositoryDep = Annotated[JobRepository, Depends(get_job_repository)]
PageRepositoryDep = Annotated[PageRepository, Depends(get_page_repository)]
ScheduleRepositoryDep = Annotated[ScheduleRepository, Depends(get_schedule_repository)]
QueueNotifierDep = Annotated[QueueNotifier | None, Depends(get_queue_notifier)]
WorkerHeartbeatsDep = Annotated[WorkerHeartbeats | None, Depends(get_worker_heartbeats)]
HostResolverDep = Annotated[HostResolver, Depends(get_host_resolver)]
RobotsPolicyDep = Annotated[RobotsPolicy | None, Depends(get_robots_policy)]
PdfCacheDep = Annotated[PdfCache, Depends(get_pdf_cache)]
RewriteRepositoryDep = Annotated[RewriteSuggestionRepository, Depends(get_rewrite_repository)]
BenchmarkRepositoryDep = Annotated[BenchmarkRepository, Depends(get_benchmark_repository)]
NoteRepositoryDep = Annotated[PageNoteRepository, Depends(get_note_repository)]
RecStatusRepositoryDep = Annotated[
    RecommendationStatusRepository, Depends(get_rec_status_repository)
]
ActivityLogDep = Annotated[ActivityLog, Depends(get_activity_log)]
IdempotencyKeysDep = Annotated[IdempotencyKeys | None, Depends(get_idempotency_keys)]
LlmGatewayDep = Annotated[LlmGateway | None, Depends(get_llm_gateway)]
WebhookRepositoryDep = Annotated[WebhookRepository, Depends(get_webhook_repository)]
WebhookDispatcherDep = Annotated[WebhookDispatcherLike | None, Depends(get_webhook_dispatcher)]
RateLimiterDep = Annotated[SlidingWindowLimiter, Depends(get_rate_limiter)]
SystemStatsDep = Annotated[SystemStats | None, Depends(get_system_stats)]
SimulationRepositoryDep = Annotated[SimulationRepository, Depends(get_simulation_repository)]
SimulationQueueDep = Annotated[QueueNotifier | None, Depends(get_simulation_queue)]
