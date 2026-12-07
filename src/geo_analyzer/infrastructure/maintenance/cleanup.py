"""Rotinas de limpeza (SPEC-021) e `make cleanup` (CA-021.7).

Hoje existem os dados temporarios do cache de LLM (`llm_cache`, CA-021.1) e
dos PDFs exportados (`PDF_CACHE_DIR`, CA-004.2). As demais rotinas da SPEC-021
dependem de tabelas que ainda nao existem (webhooks, idempotencia, URLs
descobertas) e entram com elas; o agendamento no laco do worker e a T-021.5.

Nenhuma rotina toca jobs, paginas ou resultados (CA-021.6).
"""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, cast

from sqlalchemy import CursorResult, delete
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from geo_analyzer.bootstrap import configure_logging
from geo_analyzer.infrastructure.db.engine import create_engine, create_session_factory
from geo_analyzer.infrastructure.db.models import LlmCacheEntry
from geo_analyzer.infrastructure.pdf.cache import PdfCache
from geo_analyzer.settings import Settings, load_settings

logger = logging.getLogger("geo_analyzer.maintenance.cleanup")  # __name__ vira "__main__" com -m


@dataclass(frozen=True, slots=True)
class CleanupReport:
    llm_cache: int
    pdf_cache: int

    def summary(self) -> str:
        """Linha da CA-021.5."""
        return f"cleanup: removed {self.llm_cache} llm_cache, {self.pdf_cache} pdf_cache"


async def cleanup_llm_cache(
    session_factory: async_sessionmaker[AsyncSession],
    *,
    ttl_days: int,
    now: datetime | None = None,
) -> int:
    """CA-021.1: apaga entradas com `created_at` mais velho que `ttl_days`.

    `ttl_days <= 0` desliga a expiracao (a leitura tambem nao expira): nada sai.
    """
    if ttl_days <= 0:
        return 0
    cutoff = (now or datetime.now(UTC)) - timedelta(days=ttl_days)
    async with session_factory() as session, session.begin():
        result = cast(
            "CursorResult[Any]",
            await session.execute(delete(LlmCacheEntry).where(LlmCacheEntry.created_at < cutoff)),
        )
        return int(result.rowcount or 0)


async def run_cleanup(settings: Settings) -> CleanupReport:
    engine = create_engine(settings)
    try:
        removed_llm = await cleanup_llm_cache(
            create_session_factory(engine), ttl_days=settings.LLM_CACHE_TTL_DAYS
        )
    finally:
        await engine.dispose()
    removed_pdf = await asyncio.to_thread(PdfCache.from_settings(settings).prune_expired)
    report = CleanupReport(llm_cache=removed_llm, pdf_cache=removed_pdf)
    logger.info(report.summary())
    return report


def main() -> None:
    settings = load_settings()
    configure_logging(settings)
    asyncio.run(run_cleanup(settings))


if __name__ == "__main__":
    main()
