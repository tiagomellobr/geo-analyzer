"""Job de analise: ciclo de vida e transicoes validas."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, replace
from datetime import datetime
from enum import StrEnum
from types import MappingProxyType

from geo_analyzer.domain.errors import InvalidStatusTransition


class JobStatus(StrEnum):
    """Estados do job (CA-006.1, CA-012.1, CA-013.1)."""

    PENDING = "pending"
    DISCOVERING = "discovering"
    SELECTING = "selecting"
    QUEUED_DOMAIN_LIMIT = "queued_domain_limit"
    CRAWLING = "crawling"
    ANALYZING = "analyzing"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"

    @property
    def is_terminal(self) -> bool:
        return self in _TERMINAL

    @property
    def is_active(self) -> bool:
        return not self.is_terminal

    def can_transition_to(self, target: JobStatus) -> bool:
        return target in ALLOWED_TRANSITIONS[self]


_TERMINAL = frozenset({JobStatus.COMPLETED, JobStatus.FAILED, JobStatus.CANCELLED})
_INTERRUPTIONS = frozenset({JobStatus.FAILED, JobStatus.CANCELLED})

ALLOWED_TRANSITIONS: Mapping[JobStatus, frozenset[JobStatus]] = MappingProxyType(
    {
        JobStatus.PENDING: frozenset({JobStatus.DISCOVERING}) | _INTERRUPTIONS,
        JobStatus.DISCOVERING: frozenset({JobStatus.SELECTING}) | _INTERRUPTIONS,
        JobStatus.SELECTING: (
            frozenset({JobStatus.CRAWLING, JobStatus.QUEUED_DOMAIN_LIMIT}) | _INTERRUPTIONS
        ),
        JobStatus.QUEUED_DOMAIN_LIMIT: (
            frozenset({JobStatus.CRAWLING, JobStatus.PENDING}) | _INTERRUPTIONS
        ),
        JobStatus.CRAWLING: frozenset({JobStatus.ANALYZING}) | _INTERRUPTIONS,
        # analyzing -> completed cobre tanto o sucesso limpo quanto a conclusao
        # com aviso (CA-003.2), que nao e falha.
        JobStatus.ANALYZING: frozenset({JobStatus.COMPLETED}) | _INTERRUPTIONS,
        JobStatus.COMPLETED: frozenset(),
        JobStatus.FAILED: frozenset(),
        JobStatus.CANCELLED: frozenset(),
    }
)


@dataclass(frozen=True, slots=True)
class Job:
    """Uma execucao de analise sobre um site.

    Imutavel: `transition_to` devolve uma nova instancia. Isso mantem a regra de
    ciclo de vida testavel e livre de efeito colateral.
    """

    id: str
    url: str
    status: JobStatus = JobStatus.PENDING
    weight_profile: str = "geral"
    total_pages: int = 0
    processed_pages: int = 0
    attempts: int = 0
    created_at: datetime | None = None
    updated_at: datetime | None = None
    finished_at: datetime | None = None
    cancelled_at: datetime | None = None
    warning_message: str | None = None
    error_message: str | None = None

    @property
    def progress_percent(self) -> int:
        if self.total_pages <= 0:
            return 0
        return min(100, int(self.processed_pages * 100 / self.total_pages))

    def transition_to(
        self,
        status: JobStatus,
        *,
        now: datetime | None = None,
        error_message: str | None = None,
        warning_message: str | None = None,
    ) -> Job:
        """Move o job para `status`, ou levanta `InvalidStatusTransition`."""
        if not self.status.can_transition_to(status):
            raise InvalidStatusTransition(
                f"transicao invalida: {self.status.value} -> {status.value}"
            )

        changes: dict[str, object] = {"status": status, "updated_at": now}
        if status.is_terminal:
            changes["finished_at"] = now
        if status is JobStatus.CANCELLED:
            changes["cancelled_at"] = now
        if error_message is not None:
            changes["error_message"] = error_message
        if warning_message is not None:
            changes["warning_message"] = warning_message

        return replace(self, **changes)  # type: ignore[arg-type]

    def claimed(self, *, now: datetime | None = None) -> Job:
        """Job assumido por um worker: sai da fila (`pending -> discovering`) e
        conta mais uma tentativa."""
        return replace(
            self.transition_to(JobStatus.DISCOVERING, now=now), attempts=self.attempts + 1
        )

    def returned_to_queue(self, *, now: datetime | None = None) -> Job:
        """Devolve o job em andamento para `pending`.

        Usado quando o worker e encerrado no meio do processamento: o job volta
        para a fila e o proximo worker o retoma, sem baixar de novo as paginas
        ja gravadas (CA-014.3). Nao e uma transicao do ciclo de vida normal, por
        isso nao esta em `ALLOWED_TRANSITIONS`. Job terminado nao volta.
        """
        if self.status.is_terminal:
            raise InvalidStatusTransition(f"job {self.status.value} nao pode voltar para a fila")
        return replace(self, status=JobStatus.PENDING, updated_at=now)
