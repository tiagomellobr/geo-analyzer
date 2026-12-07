"""Montagem do gateway de LLM.

Um unico lugar decide a pilha: OpenRouter embrulhado no cache. A interface e o
worker pedem o gateway pronto e nao conhecem nenhuma das duas pecas.
"""

from __future__ import annotations

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from geo_analyzer.infrastructure.llm.cache import (
    CachedLlmGateway,
    InMemoryLlmCacheStore,
    LlmCacheStore,
)
from geo_analyzer.infrastructure.llm.openrouter import OpenRouterGateway
from geo_analyzer.infrastructure.llm.sql_cache import SqlLlmCacheStore
from geo_analyzer.settings import Settings


def build_llm_gateway(
    settings: Settings,
    *,
    session_factory: async_sessionmaker[AsyncSession] | None = None,
) -> tuple[OpenRouterGateway, CachedLlmGateway]:
    """Devolve `(gateway_http, gateway_com_cache)`.

    O primeiro e retornado para que o chamador possa verificar o modelo na
    subida (CA-002.3) e fechar o pool HTTP no shutdown; o segundo e o que os
    casos de uso consomem.
    """
    http_gateway = OpenRouterGateway(settings)
    store: LlmCacheStore = (
        SqlLlmCacheStore(session_factory, ttl_days=settings.LLM_CACHE_TTL_DAYS)
        if session_factory is not None
        else InMemoryLlmCacheStore()
    )
    cached = CachedLlmGateway(
        http_gateway,
        store,
        model=settings.OPENROUTER_MODEL,
        max_content_chars=settings.LLM_MAX_CONTENT_CHARS,
        read_enabled=settings.LLM_CACHE_ENABLED,
    )
    return http_gateway, cached
