"""T-002.3 — cache de LLM em PostgreSQL (CA-002.5).

Requer banco: `make db-up`. Sem banco, a fixture `db_engine` pula os testes.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import delete, select, update
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from geo_analyzer.infrastructure.db.engine import create_session_factory
from geo_analyzer.infrastructure.db.models import LlmCacheEntry
from geo_analyzer.infrastructure.llm.cache import LlmCacheKey
from geo_analyzer.infrastructure.llm.sql_cache import SqlLlmCacheStore

pytestmark = pytest.mark.db

KEY = LlmCacheKey(
    url_hash="a" * 64,
    criterion="fluency_optimization",
    model="google/gemini-2.0-flash-001",
    prompt_hash="b" * 64,
)
RESPONSE = {"score": 71.5, "recommendation": "Encurte as frases longas."}


@pytest.fixture
async def session_factory(
    db_engine: AsyncEngine,
) -> AsyncIterator[async_sessionmaker[AsyncSession]]:
    """Garante a tabela e limpa as entradas do teste no fim."""
    async with db_engine.begin() as conn:
        await conn.run_sync(LlmCacheEntry.__table__.create, checkfirst=True)

    factory = create_session_factory(db_engine)
    yield factory

    async with factory() as session:
        await session.execute(delete(LlmCacheEntry).where(LlmCacheEntry.url_hash == KEY.url_hash))
        await session.commit()


async def test_miss_depois_hit(session_factory: async_sessionmaker[AsyncSession]) -> None:
    store = SqlLlmCacheStore(session_factory)

    assert await store.get(KEY) is None

    await store.put(KEY, RESPONSE)

    assert await store.get(KEY) == RESPONSE


async def test_chave_parcialmente_diferente_e_miss(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    store = SqlLlmCacheStore(session_factory)
    await store.put(KEY, RESPONSE)

    outro_modelo = LlmCacheKey(
        url_hash=KEY.url_hash,
        criterion=KEY.criterion,
        model="outro/modelo",
        prompt_hash=KEY.prompt_hash,
    )
    outro_prompt = LlmCacheKey(
        url_hash=KEY.url_hash,
        criterion=KEY.criterion,
        model=KEY.model,
        prompt_hash="c" * 64,
    )

    assert await store.get(outro_modelo) is None
    assert await store.get(outro_prompt) is None


async def test_gravacao_repetida_nao_estoura_o_indice_unico(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """Duas paginas em paralelo podem gerar a mesma chave: nao e erro."""
    store = SqlLlmCacheStore(session_factory)

    await store.put(KEY, RESPONSE)
    await store.put(KEY, RESPONSE)

    async with session_factory() as session:
        rows = (
            await session.execute(
                select(LlmCacheEntry.id).where(LlmCacheEntry.url_hash == KEY.url_hash)
            )
        ).all()
    assert len(rows) == 1


async def test_entrada_vencida_e_tratada_como_miss(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """`LLM_CACHE_TTL_DAYS` vale na leitura, sem depender da limpeza fisica."""
    store = SqlLlmCacheStore(session_factory, ttl_days=90)
    await store.put(KEY, RESPONSE)

    async with session_factory() as session:
        await session.execute(
            update(LlmCacheEntry)
            .where(LlmCacheEntry.url_hash == KEY.url_hash)
            .values(created_at=datetime.now(UTC) - timedelta(days=91))
        )
        await session.commit()

    assert await store.get(KEY) is None
    assert await SqlLlmCacheStore(session_factory).get(KEY) == RESPONSE  # ttl_days=0: sem corte
