"""Rotinas de limpeza (SPEC-021) e `make cleanup` (CA-021.7).

Hoje existem os dados temporarios do cache de LLM (`llm_cache`, CA-021.1), dos
PDFs exportados (`PDF_CACHE_DIR`, CA-004.2) e das URLs descobertas de jobs
antigos (`job_discovered_urls`, CA-021.4). As demais rotinas da SPEC-021
dependem de tabelas que ainda nao existem (webhooks, idempotencia) e entram com
elas; o agendamento no laco do worker e a T-021.5.

Nenhuma rotina toca jobs, paginas ou resultados (CA-021.6).
"""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, cast

from sqlalchemy import CursorResult, delete, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from geo_analyzer.bootstrap import configure_logging
from geo_analyzer.domain.entities.job import JobStatus
from geo_analyzer.infrastructure.db.engine import create_engine, create_session_factory
from geo_analyzer.infrastructure.db.models import JobDiscoveredUrlRow, JobRow, LlmCacheEntry
from geo_analyzer.infrastructure.pdf.cache import PdfCache
from geo_analyzer.settings import Settings, load_settings

logger = logging.getLogger("geo_analyzer.maintenance.cleanup")  # __name__ vira "__main__" com -m


TERMINAL_STATUSES = tuple(status.value for status in JobStatus if status.is_terminal)


@dataclass(frozen=True, slots=True)
class CleanupReport:
    llm_cache: int
    pdf_cache: int
    discovered_urls: int = 0

    def summary(self) -> str:
        """Linha da CA-021.5."""
        return (
            f"cleanup: removed {self.llm_cache} llm_cache, "
            f"{self.pdf_cache} pdf_cache, {self.discovered_urls} discovered_urls"
        )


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


async def cleanup_discovered_urls(
    session_factory: async_sessionmaker[AsyncSession],
    *,
    ttl_days: int,
    now: datetime | None = None,
) -> int:
    """CA-021.4: apaga as URLs descobertas de jobs terminados ha mais de `ttl_days`.

    So job **terminado** entra: a lista descoberta de um job que ainda espera
    selecao e exatamente o que a tela de selecao mostra (CA-006.2), e apaga-la
    deixaria o usuario sem nada para escolher. `jobs.pages_list` nao e tocado,
    de modo que o dashboard e os exports do job antigo continuam inteiros.

    `ttl_days <= 0` desliga a rotina: nada sai.
    """
    if ttl_days <= 0:
        return 0
    cutoff = (now or datetime.now(UTC)) - timedelta(days=ttl_days)
    antigos = (
        select(JobRow.id)
        .where(JobRow.status.in_(TERMINAL_STATUSES), JobRow.finished_at < cutoff)
        .scalar_subquery()
    )
    async with session_factory() as session, session.begin():
        result = cast(
            "CursorResult[Any]",
            await session.execute(
                delete(JobDiscoveredUrlRow).where(JobDiscoveredUrlRow.job_id.in_(antigos))
            ),
        )
        return int(result.rowcount or 0)


async def run_cleanup(settings: Settings) -> CleanupReport:
    engine = create_engine(settings)
    try:
        session_factory = create_session_factory(engine)
        removed_llm = await cleanup_llm_cache(session_factory, ttl_days=settings.LLM_CACHE_TTL_DAYS)
        removed_urls = await cleanup_discovered_urls(
            session_factory, ttl_days=settings.DISCOVERED_URLS_TTL_DAYS
        )
    finally:
        await engine.dispose()
    removed_pdf = await asyncio.to_thread(PdfCache.from_settings(settings).prune_expired)
    report = CleanupReport(
        llm_cache=removed_llm, pdf_cache=removed_pdf, discovered_urls=removed_urls
    )
    logger.info(report.summary())
    return report


def main() -> None:
    settings = load_settings()
    configure_logging(settings)
    asyncio.run(run_cleanup(settings))


if __name__ == "__main__":
    main()
