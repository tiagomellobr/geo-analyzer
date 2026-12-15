"""Contexto de MCP montado com duplos: sem rede, sem banco, sem LLM.

As tools recebem portas, entao o teste monta o mesmo `McpContext` que a web
monta — so que com os repositorios em memoria de `tests.doubles`. Nada aqui
chama o SDK: o contrato publicado tem teste proprio em `test_server.py`.
"""

from __future__ import annotations

from collections.abc import Mapping

import pytest

from geo_analyzer.domain.entities.criterion import CriterionName
from geo_analyzer.domain.ports.fetcher import FetchedPage
from geo_analyzer.domain.ports.llm import LlmEvaluation
from geo_analyzer.interface.mcp.context import McpContext
from geo_analyzer.settings import Settings
from tests.doubles import (
    InMemoryActivityLog,
    InMemoryBenchmarkRepository,
    InMemoryIdempotencyKeys,
    InMemoryJobRepository,
    InMemoryPageRepository,
    InMemorySimulationRepository,
    InMemoryWorkerHeartbeats,
    StubFetcher,
    StubResolver,
)


class RecordingQueue:
    """`QueueNotifier` que so conta quantas vezes foi acordado."""

    def __init__(self) -> None:
        self.calls = 0

    def notify(self) -> None:
        self.calls += 1


class StubLlm:
    """Gateway que responde o mesmo score para todo criterio subjetivo."""

    def __init__(self, *, enabled: bool = True, score: float = 90.0) -> None:
        self._enabled = enabled
        self._score = score
        self.calls: list[CriterionName] = []

    @property
    def enabled(self) -> bool:
        return self._enabled

    async def evaluate_criterion(
        self, *, criterion: CriterionName, page_url: str, content_excerpt: str
    ) -> LlmEvaluation:
        self.calls.append(criterion)
        return LlmEvaluation(score=self._score, recommendation="recomendacao do LLM")

    async def summarize_page(
        self, *, page_url: str, title: str | None, scores: Mapping[CriterionName, float]
    ) -> str:
        return "resumo"


@pytest.fixture
def mcp_settings() -> Settings:
    """Settings do MCP sem ler o `.env` de quem roda o teste."""
    return Settings(
        DATABASE_URL="postgresql+asyncpg://geo:geo@127.0.0.1:5433/geo_analyzer_test",
        MCP_API_KEY="chave-de-teste",
        _env_file=None,  # type: ignore[call-arg]
    )


@pytest.fixture
def jobs() -> InMemoryJobRepository:
    return InMemoryJobRepository()


@pytest.fixture
def pages() -> InMemoryPageRepository:
    return InMemoryPageRepository()


@pytest.fixture
def activity() -> InMemoryActivityLog:
    return InMemoryActivityLog()


@pytest.fixture
def queue() -> RecordingQueue:
    return RecordingQueue()


@pytest.fixture
def fetched() -> dict[str, FetchedPage]:
    """Mapa URL -> resposta do crawl, preenchido por cada teste."""
    return {}


@pytest.fixture
def heartbeats() -> InMemoryWorkerHeartbeats:
    """Com batida recente: o aviso de "sem worker" tem teste proprio."""
    batidas = InMemoryWorkerHeartbeats()
    batidas.seen["worker-de-teste"] = 0.0
    return batidas


@pytest.fixture
def mcp_ctx(
    mcp_settings: Settings,
    jobs: InMemoryJobRepository,
    pages: InMemoryPageRepository,
    activity: InMemoryActivityLog,
    queue: RecordingQueue,
    fetched: dict[str, FetchedPage],
    heartbeats: InMemoryWorkerHeartbeats,
) -> McpContext:
    return McpContext(
        settings=mcp_settings,
        jobs=jobs,
        pages=pages,
        benchmarks=InMemoryBenchmarkRepository(),
        simulations=InMemorySimulationRepository(),
        activity=activity,
        resolver=StubResolver(),
        fetcher=StubFetcher(fetched),
        llm=None,
        heartbeats=heartbeats,
        idempotency=InMemoryIdempotencyKeys(),
        queue=queue,
    )
