"""Montagem dos recursos de longa duracao, comum ao processo web e ao worker.

O processo web (lifespan do FastAPI) e o worker separado (`make worker`) sobem
exatamente as mesmas pecas: engine do banco, repositorios, gateway de LLM com a
verificacao de modelo (CA-002.3) e o `AnalysisRunner`. Montar em um lugar so
garante que um job processado pelo worker embutido e pelo separado e
processado do mesmo jeito.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass

from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from geo_analyzer.application.use_cases.notify_webhooks import NotifyJobWebhooksUseCase
from geo_analyzer.domain.ports.llm import LlmGateway
from geo_analyzer.infrastructure.db.engine import create_engine, create_session_factory
from geo_analyzer.infrastructure.db.repositories import (
    SqlActivityLog,
    SqlBenchmarkRepository,
    SqlDomainLocks,
    SqlIdempotencyKeys,
    SqlJobRepository,
    SqlPageNoteRepository,
    SqlPageRepository,
    SqlRecommendationStatusRepository,
    SqlRewriteSuggestionRepository,
    SqlScheduleRepository,
    SqlSimulationRepository,
    SqlSystemStats,
    SqlWebhookRepository,
    SqlWorkerHeartbeats,
)
from geo_analyzer.infrastructure.llm.availability import ModelCheck, check_model
from geo_analyzer.infrastructure.llm.factory import build_llm_gateway
from geo_analyzer.infrastructure.llm.openrouter import OpenRouterGateway
from geo_analyzer.infrastructure.webhooks.dispatcher import WebhookDispatcher
from geo_analyzer.infrastructure.webhooks.poster import HttpxWebhookPoster
from geo_analyzer.interface.runner import AnalysisRunner
from geo_analyzer.interface.simulation_runner import SimulationRunner
from geo_analyzer.observability import tracing
from geo_analyzer.observability.logging_setup import configure_logging as _configure_logging
from geo_analyzer.settings import Settings

logger = logging.getLogger(__name__)

MODEL_CHECK_TIMEOUT_SECS = 10.0

EXPOSED_WITHOUT_API_KEY_WARNING = (
    "App exposto em todas as interfaces sem API_KEY — "
    "proteja o acesso por reverse proxy ou firewall"
)
"""Texto literal da CA-005.8."""


@dataclass(slots=True)
class Runtime:
    """Tudo o que um processo precisa para atender requisicoes e rodar jobs."""

    settings: Settings
    engine: AsyncEngine
    session_factory: async_sessionmaker[AsyncSession]
    jobs: SqlJobRepository
    pages: SqlPageRepository
    schedules: SqlScheduleRepository
    rewrites: SqlRewriteSuggestionRepository
    benchmarks: SqlBenchmarkRepository
    notes: SqlPageNoteRepository
    rec_status: SqlRecommendationStatusRepository
    activity: SqlActivityLog
    heartbeats: SqlWorkerHeartbeats
    domain_locks: SqlDomainLocks
    """Slots de crawl simultaneo por dominio (SPEC-012)."""
    idempotency: SqlIdempotencyKeys
    """Chaves `Idempotency-Key` ja usadas (CA-014.2)."""
    webhooks: SqlWebhookRepository
    """Endpoints de notificacao e historico de entregas (SPEC-016)."""
    dispatcher: WebhookDispatcher
    """Quem enfileira e entrega os eventos dos webhooks (CA-016.2)."""
    stats: SqlSystemStats
    """Leituras agregadas para as metricas e o painel de saude (SPEC-018, SPEC-020)."""
    simulations: SqlSimulationRepository
    """Simulacoes de visibilidade e a fila delas (SPEC-022)."""
    llm_gateway: LlmGateway
    model_check: ModelCheck
    runner: AnalysisRunner
    simulation_runner: SimulationRunner
    """Executor da fila de simulacoes; usa o gateway HTTP, nunca o cache de
    inferencia — a resposta de uma engine a temperatura 0,7 nao se repete, e
    cachea-la por criterio nao faria sentido nenhum."""


@asynccontextmanager
async def open_runtime(settings: Settings) -> AsyncIterator[Runtime]:
    """Abre engine e gateway de LLM; fecha os dois na saida."""
    engine = create_engine(settings)
    session_factory = create_session_factory(engine)
    http_gateway, llm_gateway = build_llm_gateway(settings, session_factory=session_factory)
    poster = HttpxWebhookPoster()
    try:
        model_check = await check_model_on_boot(http_gateway)
        jobs = SqlJobRepository(session_factory)
        pages = SqlPageRepository(session_factory)
        simulations = SqlSimulationRepository(session_factory)
        webhooks = SqlWebhookRepository(session_factory)
        dispatcher = WebhookDispatcher(webhooks=webhooks, poster=poster)
        # CA-002.3: modelo inutilizavel significa modo heuristico de verdade.
        # Deixar o gateway ligado custaria 4 chamadas fadadas ao erro por pagina.
        runner = AnalysisRunner(
            settings=settings,
            jobs=jobs,
            pages=pages,
            llm=llm_gateway,
            llm_disabled_warning=llm_disabled_warning(model_check),
            notify=NotifyJobWebhooksUseCase(sink=dispatcher, pages=pages),
        )
        simulation_runner = SimulationRunner(
            settings=settings,
            simulations=simulations,
            engine=http_gateway,
        )
        yield Runtime(
            settings=settings,
            engine=engine,
            session_factory=session_factory,
            jobs=jobs,
            pages=pages,
            schedules=SqlScheduleRepository(session_factory),
            rewrites=SqlRewriteSuggestionRepository(session_factory),
            benchmarks=SqlBenchmarkRepository(session_factory),
            notes=SqlPageNoteRepository(session_factory),
            rec_status=SqlRecommendationStatusRepository(session_factory),
            activity=SqlActivityLog(session_factory),
            heartbeats=SqlWorkerHeartbeats(session_factory),
            domain_locks=SqlDomainLocks(session_factory),
            idempotency=SqlIdempotencyKeys(session_factory),
            webhooks=webhooks,
            dispatcher=dispatcher,
            stats=SqlSystemStats(session_factory),
            simulations=simulations,
            llm_gateway=llm_gateway,
            model_check=model_check,
            runner=runner,
            simulation_runner=simulation_runner,
        )
    finally:
        # O exportador de spans tem fila propria: sem o shutdown, os ultimos
        # spans do processo morrem com ele (CA-019.2).
        tracing.shutdown()
        await http_gateway.aclose()
        await poster.aclose()
        await engine.dispose()


def llm_disabled_warning(check: ModelCheck) -> str | None:
    """Motivo para desligar a IA, ou None quando vale tentar usa-la.

    Chave ausente nao entra aqui: nesse caso o proprio gateway se declara
    desabilitado e o aviso padrao da CA-002.2 ja e o correto.
    """
    if check.checked and check.available is False:
        return f"Análise de IA desabilitada: {check.detail}"
    return None


async def check_model_on_boot(http_gateway: OpenRouterGateway) -> ModelCheck:
    """Verificacao do modelo na subida (CA-002.3). Nunca aborta o boot."""
    try:
        return await asyncio.wait_for(check_model(http_gateway), timeout=MODEL_CHECK_TIMEOUT_SECS)
    except Exception as exc:  # noqa: BLE001 - boot nao falha por verificacao de modelo
        detail = f"verificacao do modelo nao concluiu: {exc.__class__.__name__}"
        logger.warning("%s; o app segue no ar em modo heuristico se as chamadas falharem", detail)
        return ModelCheck(model=http_gateway.model, checked=True, available=None, detail=detail)


def configure_logging(settings: Settings) -> None:
    """Instala os logs estruturados do processo (SPEC-017).

    Continua morando aqui, como ponto unico de subida de web, worker e
    `make cleanup`; a implementacao esta em `observability.logging_setup`, que
    e quem conhece formatters, contexto e mascaramento.
    """
    _configure_logging(settings)


def log_config(settings: Settings, *, process: str) -> None:
    """Configuracao efetiva na subida, com segredos mascarados (T-005.7)."""
    shown = " ".join(f"{name}={value}" for name, value in settings.masked().items())
    logger.info("%s: configuracao %s", process, shown)


def warn_if_exposed(settings: Settings) -> bool:
    """CA-005.8: bind em todas as interfaces sem `API_KEY` gera `warning` na subida.

    So o processo web chama: e ele que abre a porta.
    """
    if not settings.exposed_without_api_key:
        return False
    logger.warning(EXPOSED_WITHOUT_API_KEY_WARNING)
    return True
