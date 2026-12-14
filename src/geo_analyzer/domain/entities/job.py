"""Job de analise: ciclo de vida e transicoes validas.

O fluxo da CA-006.1 tem duas pausas possiveis: `selecting`, enquanto o usuario
escolhe as paginas (ou instantanea, com `auto_select`), e `queued_domain_limit`,
quando o dominio ja tem crawls demais (SPEC-012). As duas sao representadas por
status, nunca por flag solta, para que o SSE e a UI leiam um estado so.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import datetime
from enum import StrEnum
from types import MappingProxyType

from geo_analyzer.domain.entities.regression import RegressionNote
from geo_analyzer.domain.errors import EmptySelection, InvalidStatusTransition


@dataclass(frozen=True, slots=True)
class AnalyzedSite:
    """Um site que ja tem analise concluida, para escolher sem digitar a URL.

    Existe porque montar um benchmark a partir do que ja foi analisado e o caso
    comum: quem acabou de analisar o proprio site e tres concorrentes nao deveria
    disparar quatro crawls de novo para compara-los.
    """

    url: str
    last_analyzed_at: datetime | None
    """Quando terminou a analise concluida mais recente deste site."""
    runs: int = 1
    """Quantas execucoes concluidas o site tem."""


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
    auto_select: bool = False
    """Pula a tela de selecao e analisa as primeiras paginas descobertas (CA-006.4)."""
    pages_list: tuple[str, ...] | None = None
    """Paginas escolhidas para a analise (CA-006.3). `None` = ainda nao escolhidas."""
    total_pages: int = 0
    processed_pages: int = 0
    attempts: int = 0
    created_at: datetime | None = None
    updated_at: datetime | None = None
    finished_at: datetime | None = None
    cancelled_at: datetime | None = None
    warning_message: str | None = None
    error_message: str | None = None
    regression_note: RegressionNote | None = None
    """Queda de score em relacao a execucao anterior do site (CA-007.3)."""

    @property
    def awaiting_selection(self) -> bool:
        """Esta parado esperando o usuario escolher as paginas (CA-006.5)?

        Nao basta olhar o status: um job `auto_select` tambem passa por
        `selecting`, e redirecionar a tela de progresso dele para a selecao
        mandaria o usuario escolher paginas de um job que ja esta analisando.
        """
        return self.status is JobStatus.SELECTING and self.pages_list is None

    @property
    def ready_for_analysis(self) -> bool:
        """A selecao esta gravada e o job espera um worker para analisar."""
        return self.status is JobStatus.SELECTING and self.pages_list is not None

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

    def claimed_for_analysis(self, *, now: datetime | None = None) -> Job:
        """Job com a selecao gravada, assumido por um worker (`selecting -> crawling`).

        O status muda no mesmo commit do claim: sem isso o job continuaria
        visivel na fila de prontos e um segundo worker o assumiria tambem.
        """
        if self.pages_list is None:
            raise InvalidStatusTransition("job sem selecao de paginas nao pode ser analisado")
        return replace(self.transition_to(JobStatus.CRAWLING, now=now), attempts=self.attempts + 1)

    def with_selection(
        self, urls: Sequence[str], *, limit: int, now: datetime | None = None
    ) -> Job:
        """Grava a selecao de paginas, deduplicada e truncada em `limit` (CA-006.3).

        O truncamento aqui e a defesa em profundidade da CA-006.3: o front-end
        desabilita as caixas alem do limite, mas um POST montado a mao nao passa
        por ele. `total_pages` acompanha a selecao, porque e sobre ela que o
        progresso e medido.
        """
        chosen = tuple(dict.fromkeys(urls))[: max(0, limit)]
        if not chosen:
            raise EmptySelection("selecione ao menos uma pagina para analisar")
        return replace(self, pages_list=chosen, total_pages=len(chosen), updated_at=now)

    def with_regression(self, note: RegressionNote | None) -> Job:
        """Anexa (ou limpa) o alerta de regressao da CA-007.3.

        Separado de `transition_to` de proposito: a deteccao e uma consulta ao
        historico do site, nao uma regra do ciclo de vida, e um job pode
        concluir sem que ela tenha sido possivel.
        """
        return replace(self, regression_note=note)

    def returned_to_queue(self, *, now: datetime | None = None) -> Job:
        """Devolve o job em andamento para `pending`.

        Usado quando o worker e encerrado no meio do processamento: o job volta
        para a fila e o proximo worker o retoma, sem baixar de novo as paginas
        ja gravadas (CA-014.3). Nao e uma transicao do ciclo de vida normal, por
        isso nao esta em `ALLOWED_TRANSITIONS`. Job terminado nao volta.

        Job que ja tem selecao volta para `selecting`, a fila dos prontos, e nao
        para o inicio: redescobrir nao acrescentaria nada e a escolha do usuario
        continua valendo.
        """
        if self.status.is_terminal:
            raise InvalidStatusTransition(f"job {self.status.value} nao pode voltar para a fila")
        target = JobStatus.SELECTING if self.pages_list is not None else JobStatus.PENDING
        return replace(self, status=target, updated_at=now)
