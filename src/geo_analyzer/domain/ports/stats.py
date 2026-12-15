"""Porta de estatisticas operacionais (SPEC-018, SPEC-020).

Contagens agregadas sobre o estado do sistema: quantos jobs por status, quantos
esperam na fila, quais workers deram sinal, quais jobs estao presos. Nada disso
e dado de um job em particular, e por isso nao cabe no `JobRepository` — este e
o contrato de quem **observa** o sistema, nao de quem o opera.

Porta propria tambem por uma razao de coleta: a CA-018.4 exige que os
contadores com valor no banco sejam recalculados por consulta a cada raspagem,
em vez de mantidos em memoria. Quem implementa isto e um objeto de leitura, com
uma consulta por numero, e nao o repositorio que grava jobs.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Protocol

from geo_analyzer.domain.entities.job import Job


@dataclass(frozen=True, slots=True)
class WorkerBeat:
    """Um processo worker e a idade do sinal de vida dele (CA-020.1)."""

    worker_id: str
    last_seen_at: datetime
    age_secs: float


class SystemStats(Protocol):
    """Leituras agregadas do banco para metricas e para o painel de saude."""

    async def db_latency_ms(self) -> float:
        """Tempo de ida e volta de um `SELECT 1` (CA-020.1)."""
        ...

    async def jobs_by_status(self, *, since: datetime | None = None) -> Mapping[str, int]:
        """Quantos jobs em cada status; `since` filtra por `created_at`."""
        ...

    async def count_ready(self) -> int:
        """Tamanho da fila: jobs que um worker pode assumir agora (CA-018.3)."""
        ...

    async def count_pages(self) -> int:
        """Paginas analisadas desde sempre (CA-018.2)."""
        ...

    async def list_workers(self) -> Sequence[WorkerBeat]:
        """Workers registrados, do sinal mais recente para o mais antigo."""
        ...

    async def list_stuck(self, *, older_than_secs: float) -> Sequence[Job]:
        """Jobs em `crawling`/`analyzing` parados ha mais que isto (CA-020.3)."""
        ...

    async def list_failed(self, *, limit: int) -> Sequence[Job]:
        """Os jobs `failed` mais recentes, com a mensagem de erro (CA-020.4)."""
        ...

    async def postgres_version(self) -> str:
        """Versao do servidor PostgreSQL, para o diagnostico (CA-020.5)."""
        ...
