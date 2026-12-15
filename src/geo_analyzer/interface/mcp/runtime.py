"""Monta o `McpContext` a partir do `bootstrap.Runtime` (SPEC-023).

Dois processos sobem o MCP — a web, com o transporte HTTP embutido, e o
`make mcp`, por stdio — e os dois montam o contexto do mesmo jeito. O cliente
HTTP de crawl e criado aqui e fechado na saida: ele e o unico recurso que o MCP
abre por conta propria (o resto vem pronto do runtime), e um `AsyncClient`
largado aberto aparece como "Unclosed client session" no fim do processo.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from geo_analyzer.bootstrap import Runtime, llm_disabled_warning
from geo_analyzer.infrastructure.http.fetcher import HttpxHtmlFetcher
from geo_analyzer.infrastructure.http.resolver import SystemHostResolver
from geo_analyzer.infrastructure.http.robots import RobotsGate
from geo_analyzer.interface.mcp.context import HTTP, McpContext, QueueNotifier


@asynccontextmanager
async def open_context(
    runtime: Runtime,
    *,
    transport: str = HTTP,
    queue: QueueNotifier | None = None,
) -> AsyncIterator[McpContext]:
    """O contexto das tools, com o fetcher fechado no fim."""
    fetcher = HttpxHtmlFetcher(runtime.settings)
    robots = RobotsGate(runtime.settings)
    try:
        yield McpContext(
            settings=runtime.settings,
            jobs=runtime.jobs,
            pages=runtime.pages,
            benchmarks=runtime.benchmarks,
            simulations=runtime.simulations,
            activity=runtime.activity,
            resolver=SystemHostResolver(),
            fetcher=fetcher,
            robots=robots,
            llm=runtime.llm_gateway,
            llm_disabled_warning=llm_disabled_warning(runtime.model_check),
            heartbeats=runtime.heartbeats,
            idempotency=runtime.idempotency,
            queue=queue,
            transport=transport,
        )
    finally:
        await fetcher.aclose()
        await robots.aclose()
