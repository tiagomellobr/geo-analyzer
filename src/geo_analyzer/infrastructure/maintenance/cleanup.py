"""Rotinas de limpeza (SPEC-021), o agendamento delas e `make cleanup`.

Cinco rotinas, uma por tipo de dado temporario:

| Tabela | Corte | Intervalo | CA |
|---|---|---|---|
| `llm_cache` | `LLM_CACHE_TTL_DAYS` (90) | semanal | CA-021.1 |
| `webhook_deliveries` | 30 dias | diario | CA-021.2 |
| `idempotency_keys` | 24 horas | horario | CA-021.3 |
| `job_discovered_urls` | `DISCOVERED_URLS_TTL_DAYS` (30) | diario | CA-021.4 |
| `domain_locks` | vencidos | diario | CA-021.8 |

Mais a poda dos PDFs exportados em `PDF_CACHE_DIR` (CA-004.2), que e disco e
nao banco.

Dois jeitos de rodar, com as mesmas funcoes: `make cleanup` executa todas agora
(CA-021.7) e o `MaintenanceScheduler` as executa no laco do worker, cada uma no
seu intervalo (CA-021.5), sem cron externo.

**Nenhuma rotina apaga dado do usuario** (CA-021.6): jobs, paginas, resultados
de criterio, anotacoes, status de recomendacao, agendamentos e benchmarks nao
sao tocados por nenhum `DELETE` deste modulo. O que sai e cache, historico de
entrega, chave de deduplicacao, lock vencido e a lista de URLs *descobertas*
de um job ja terminado — nunca a lista *selecionada*, que vive em
`jobs.pages_list`.
"""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from typing import Any, cast

from sqlalchemy import CursorResult, delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from geo_analyzer.bootstrap import configure_logging
from geo_analyzer.domain.entities.job import JobStatus
from geo_analyzer.infrastructure.db.engine import create_engine, create_session_factory
from geo_analyzer.infrastructure.db.models import (
    DomainLockRow,
    IdempotencyKeyRow,
    JobDiscoveredUrlRow,
    JobRow,
    LlmCacheEntry,
    WebhookDeliveryRow,
)
from geo_analyzer.infrastructure.pdf.cache import PdfCache
from geo_analyzer.settings import Settings, load_settings

logger = logging.getLogger("geo_analyzer.maintenance.cleanup")  # __name__ vira "__main__" com -m


TERMINAL_STATUSES = tuple(status.value for status in JobStatus if status.is_terminal)


WEBHOOK_DELIVERY_TTL_DAYS = 30
"""Retencao do historico de entregas (CA-021.2). Fixo: e historico de
diagnostico, nao dado configuravel, e a tela mostra as ultimas 20 de qualquer
jeito."""

IDEMPOTENCY_TTL_HOURS = 24
"""Validade da chave `Idempotency-Key` (CA-021.3).

O mesmo prazo que a CA-014.2 usa para considerar uma chave repetida: apagar
antes faria uma repeticao dentro da janela criar um job novo."""


@dataclass(frozen=True, slots=True)
class CleanupReport:
    """Quantas linhas cada rotina removeu em uma passada."""

    llm_cache: int = 0
    pdf_cache: int = 0
    discovered_urls: int = 0
    webhook_deliveries: int = 0
    idempotency_keys: int = 0
    domain_locks: int = 0

    @property
    def total(self) -> int:
        return (
            self.llm_cache
            + self.pdf_cache
            + self.discovered_urls
            + self.webhook_deliveries
            + self.idempotency_keys
            + self.domain_locks
        )

    def summary(self) -> str:
        """Linha da CA-021.5, na ordem em que as rotinas rodam."""
        return (
            f"cleanup: removed {self.llm_cache} llm_cache, "
            f"{self.pdf_cache} pdf_cache, {self.discovered_urls} discovered_urls, "
            f"{self.webhook_deliveries} webhook_deliveries, "
            f"{self.idempotency_keys} idempotency_keys, {self.domain_locks} domain_locks"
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
    removed = await _delete(
        session_factory, delete(LlmCacheEntry).where(LlmCacheEntry.created_at < cutoff)
    )
    _log("llm_cache", removed)
    return removed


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
    removed = await _delete(
        session_factory, delete(JobDiscoveredUrlRow).where(JobDiscoveredUrlRow.job_id.in_(antigos))
    )
    _log("discovered_urls", removed)
    return removed


async def cleanup_webhook_deliveries(
    session_factory: async_sessionmaker[AsyncSession],
    *,
    ttl_days: int = WEBHOOK_DELIVERY_TTL_DAYS,
    now: datetime | None = None,
) -> int:
    """CA-021.2: apaga entregas de webhook com mais de `ttl_days`.

    Apaga a *entrega*, nunca o webhook: o endpoint cadastrado e configuracao do
    usuario (CA-021.6) e nao expira. Entrega ainda com reenvio marcado
    (`next_retry_at` preenchido) tambem sai se for velha o bastante — uma
    tentativa agendada ha mais de 30 dias ja nao vai acontecer.
    """
    if ttl_days <= 0:
        return 0
    cutoff = (now or datetime.now(UTC)) - timedelta(days=ttl_days)
    removed = await _delete(
        session_factory, delete(WebhookDeliveryRow).where(WebhookDeliveryRow.created_at < cutoff)
    )
    _log("webhook_deliveries", removed)
    return removed


async def cleanup_idempotency_keys(
    session_factory: async_sessionmaker[AsyncSession],
    *,
    ttl_hours: int = IDEMPOTENCY_TTL_HOURS,
    now: datetime | None = None,
) -> int:
    """CA-021.3: apaga chaves de idempotencia com mais de `ttl_hours`.

    Apagar a chave nao apaga o job que ela criou: a tabela nao tem FK para
    `jobs` justamente por isso. O efeito de apagar e que a mesma
    `Idempotency-Key` passa a valer como nova — que e o comportamento da
    CA-014.2 depois da janela.
    """
    if ttl_hours <= 0:
        return 0
    cutoff = (now or datetime.now(UTC)) - timedelta(hours=ttl_hours)
    removed = await _delete(
        session_factory, delete(IdempotencyKeyRow).where(IdempotencyKeyRow.created_at < cutoff)
    )
    _log("idempotency_keys", removed)
    return removed


async def cleanup_domain_locks(
    session_factory: async_sessionmaker[AsyncSession],
    *,
    now: datetime | None = None,
) -> int:
    """CA-021.8: apaga os locks de dominio ja vencidos.

    Nao corrige bug nenhum. O lock vencido ja e **tomado** pelo proximo job do
    mesmo dominio (CA-012.3) e nunca bloqueia nada; a linha so sobraria para
    sempre no caso de um dominio que nao for crawleado de novo. Por isso a
    rotina pode rodar a qualquer momento, inclusive com jobs em andamento: ela
    nao tira slot de ninguem, porque so apaga o que ja nao vale.

    O corte usa a hora do banco (`now()`), e nao a do processo: e a mesma fonte
    que gravou `expires_at`, e so ela garante que "vencido" signifique a mesma
    coisa para o worker e para a limpeza.
    """
    limite = func.now() if now is None else now
    removed = await _delete(
        session_factory, delete(DomainLockRow).where(DomainLockRow.expires_at < limite)
    )
    _log("domain_locks", removed)
    return removed


async def _delete(session_factory: async_sessionmaker[AsyncSession], stmt: Any) -> int:
    """Executa o `DELETE` em transacao propria e devolve `cursor.rowcount`."""
    async with session_factory() as session, session.begin():
        result = cast("CursorResult[Any]", await session.execute(stmt))
        return int(result.rowcount or 0)


def _log(rotina: str, removed: int) -> None:
    """Uma linha por rotina (CA-021.5), em `info`."""
    logger.info("cleanup: removed %s %s", removed, rotina)


async def run_cleanup(settings: Settings) -> CleanupReport:
    """CA-021.7: roda **todas** as rotinas agora, com banco proprio.

    Abre o proprio engine porque e o alvo do `make cleanup`, chamado como
    processo solto por quem roda o app de forma intermitente. O laco do worker
    usa o `MaintenanceScheduler`, que reaproveita a `session_factory` dele.
    """
    engine = create_engine(settings)
    try:
        report = await run_all(create_session_factory(engine), settings=settings)
    finally:
        await engine.dispose()
    removed_pdf = await asyncio.to_thread(PdfCache.from_settings(settings).prune_expired)
    _log("pdf_cache", removed_pdf)
    report = replace(report, pdf_cache=removed_pdf)
    logger.info(report.summary())
    return report


async def run_all(
    session_factory: async_sessionmaker[AsyncSession], *, settings: Settings
) -> CleanupReport:
    """Todas as rotinas de banco, uma depois da outra, sobre a fabrica dada.

    Em serie e de proposito: sao cinco `DELETE` indexados que rodam em
    segundos, e dispara-los juntos so tomaria cinco conexoes do pool que o
    worker esta usando para processar jobs.
    """
    return CleanupReport(
        llm_cache=await cleanup_llm_cache(session_factory, ttl_days=settings.LLM_CACHE_TTL_DAYS),
        discovered_urls=await cleanup_discovered_urls(
            session_factory, ttl_days=settings.DISCOVERED_URLS_TTL_DAYS
        ),
        webhook_deliveries=await cleanup_webhook_deliveries(session_factory),
        idempotency_keys=await cleanup_idempotency_keys(session_factory),
        domain_locks=await cleanup_domain_locks(session_factory),
    )


HOUR = 3600.0
DAY = 24 * HOUR
WEEK = 7 * DAY

INTERVALS = {
    "llm_cache": WEEK,
    "webhook_deliveries": DAY,
    "idempotency_keys": HOUR,
    "discovered_urls": DAY,
    "domain_locks": DAY,
}
"""Intervalos da T-021.5, por rotina.

Cada um e proporcional ao que a tabela acumula: chave de idempotencia nasce a
cada requisicao de API e vive 24h, entao se olha de hora em hora; o cache de
LLM vive 90 dias e caber-lhe-ia ate uma limpeza mensal.
"""


class MaintenanceScheduler:
    """Executa cada rotina de limpeza no intervalo dela, dentro do worker.

    Sem cron externo (restricao da SPEC-021): o worker ja e um processo que
    roda sempre, e um agendamento no sistema operacional tiraria do `make dev`
    a propriedade de ser um comando so.

    O relogio e **do processo**, nao do banco: nao ha tabela de "ultima
    limpeza". A consequencia e que um app reiniciado toda hora roda as rotinas
    diarias em toda subida — o que custa cinco `DELETE` que nao encontram nada,
    e e barato demais para justificar o estado persistido.
    """

    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        *,
        settings: Settings,
        intervals: Mapping[str, float] | None = None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._session_factory = session_factory
        self._settings = settings
        self._intervals = dict(intervals or INTERVALS)
        self._clock = clock
        self._last: dict[str, float] = {}
        """Quando cada rotina rodou pela ultima vez. Vazio = tudo vencido, o
        que faz a primeira passada rodar tudo na subida."""

    def due(self, name: str) -> bool:
        last = self._last.get(name)
        return last is None or (self._clock() - last) >= self._intervals.get(name, DAY)

    async def tick(self) -> CleanupReport:
        """Roda o que estiver vencido agora e devolve o que saiu.

        Nunca levanta: limpeza e manutencao e nao pode derrubar o worker que
        processa a fila. A rotina que falhou continua marcada como vencida e e
        tentada de novo no proximo tique.
        """
        report = CleanupReport(
            llm_cache=await self._maybe(
                "llm_cache",
                lambda: cleanup_llm_cache(
                    self._session_factory, ttl_days=self._settings.LLM_CACHE_TTL_DAYS
                ),
            ),
            discovered_urls=await self._maybe(
                "discovered_urls",
                lambda: cleanup_discovered_urls(
                    self._session_factory, ttl_days=self._settings.DISCOVERED_URLS_TTL_DAYS
                ),
            ),
            webhook_deliveries=await self._maybe(
                "webhook_deliveries",
                lambda: cleanup_webhook_deliveries(self._session_factory),
            ),
            idempotency_keys=await self._maybe(
                "idempotency_keys",
                lambda: cleanup_idempotency_keys(self._session_factory),
            ),
            domain_locks=await self._maybe(
                "domain_locks", lambda: cleanup_domain_locks(self._session_factory)
            ),
        )
        return report

    async def _maybe(self, name: str, routine: Callable[[], Awaitable[int]]) -> int:
        if not self.due(name):
            return 0
        try:
            removed = await routine()
        except Exception:  # noqa: BLE001 - limpeza nunca derruba o worker
            logger.exception("cleanup: rotina %s falhou; sera tentada de novo", name)
            return 0
        self._last[name] = self._clock()
        return removed


def main() -> None:
    settings = load_settings()
    configure_logging(settings)
    asyncio.run(run_cleanup(settings))


if __name__ == "__main__":
    main()
