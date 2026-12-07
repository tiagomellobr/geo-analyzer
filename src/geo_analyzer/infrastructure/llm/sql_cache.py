"""Cache de LLM em PostgreSQL (CA-002.5).

Leitura respeita `LLM_CACHE_TTL_DAYS`: entrada vencida e tratada como miss, sem
precisar de limpeza previa (a limpeza fisica e a SPEC-021). Gravacao usa
`ON CONFLICT DO NOTHING` — duas paginas analisadas em paralelo podem produzir a
mesma chave, e a corrida nao e um erro.
"""

from __future__ import annotations

from collections.abc import Mapping
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from geo_analyzer.infrastructure.db.models import LlmCacheEntry
from geo_analyzer.infrastructure.llm.cache import CachedResponse, LlmCacheKey


class SqlLlmCacheStore:
    """`LlmCacheStore` sobre a tabela `llm_cache`."""

    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        *,
        ttl_days: int = 0,
    ) -> None:
        self._session_factory = session_factory
        self._ttl_days = ttl_days

    async def get(self, key: LlmCacheKey) -> CachedResponse | None:
        stmt = select(LlmCacheEntry.response).where(
            LlmCacheEntry.url_hash == key.url_hash,
            LlmCacheEntry.criterion == key.criterion,
            LlmCacheEntry.model == key.model,
            LlmCacheEntry.prompt_hash == key.prompt_hash,
        )
        cutoff = self._cutoff()
        if cutoff is not None:
            stmt = stmt.where(LlmCacheEntry.created_at >= cutoff)

        async with self._session_factory() as session:
            response: dict[str, Any] | None = (
                await session.execute(stmt.limit(1))
            ).scalar_one_or_none()
        return response

    async def put(self, key: LlmCacheKey, response: CachedResponse) -> None:
        stmt = (
            insert(LlmCacheEntry)
            .values(
                url_hash=key.url_hash,
                criterion=key.criterion,
                model=key.model,
                prompt_hash=key.prompt_hash,
                response=_jsonable(response),
            )
            .on_conflict_do_nothing(constraint="uq_llm_cache_key")
        )
        async with self._session_factory() as session:
            await session.execute(stmt)
            await session.commit()

    def _cutoff(self) -> datetime | None:
        if self._ttl_days <= 0:
            return None
        return datetime.now(UTC) - timedelta(days=self._ttl_days)


def _jsonable(response: Mapping[str, object]) -> dict[str, Any]:
    return dict(response)
