"""Painel de saude local (SPEC-020): tudo o que `GET /system` mostra.

Os dados vem **exclusivamente** de consultas ao proprio banco (CA-020.1) e de
coisas que o processo ja sabe de si (versao, configuracao). Nenhuma chamada de
rede: o painel precisa funcionar justamente quando a rede esta ruim, e um
`GET /models` do OpenRouter aqui faria a pagina de diagnostico demorar 30s
quando o problema fosse o OpenRouter.

O estado do LLM vem da verificacao feita na subida (CA-002.3), que ja respondeu
"a chave existe?" e "o modelo responde?" uma vez, no momento certo.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from geo_analyzer.application.queries.worker_health import WorkerHealth, classify_worker
from geo_analyzer.domain.entities.job import Job, JobStatus
from geo_analyzer.domain.ports.stats import SystemStats, WorkerBeat
from geo_analyzer.observability.logging_setup import scrub_secrets

STUCK_AFTER_SECS = 3600.0
"""Uma hora sem mexer no job: a CA-020.3 define "preso" assim."""

RECENT_WINDOW = timedelta(hours=24)
"""Janela da CA-020.1 para o resumo de jobs."""

FAILED_LIMIT = 10
"""Os ultimos 10 jobs `failed` (CA-020.4)."""

LLM_OFF = "sem chave: modo heuristico"
LLM_OK = "chave configurada; modelo respondeu na subida"
LLM_UNAVAILABLE = "chave configurada, mas o modelo nao respondeu"
LLM_UNKNOWN = "chave configurada; verificacao do modelo nao concluiu"


@dataclass(frozen=True, slots=True)
class JobsWindow:
    """Jobs criados nas ultimas 24h, por desfecho (CA-020.1)."""

    total: int = 0
    completed: int = 0
    failed: int = 0
    cancelled: int = 0

    @property
    def running(self) -> int:
        """Nem concluidos, nem falhos, nem cancelados: ainda em andamento ou na fila."""
        return max(0, self.total - self.completed - self.failed - self.cancelled)

    @property
    def error_rate(self) -> float:
        """Percentual de falhas sobre o que **terminou**, nao sobre o total.

        Contar os jobs ainda em andamento no denominador faria a taxa de erro
        cair sozinha enquanto a fila cresce, que e o oposto do que um painel de
        saude deve mostrar.
        """
        finished = self.completed + self.failed + self.cancelled
        return 0.0 if finished == 0 else self.failed / finished * 100.0


@dataclass(frozen=True, slots=True)
class LlmState:
    """Estado da IA no processo, como a verificacao de subida o deixou."""

    configured: bool
    model: str
    detail: str

    @property
    def healthy(self) -> bool:
        return self.configured and self.detail == LLM_OK


@dataclass(frozen=True, slots=True)
class SystemReport:
    """O painel inteiro (CA-020.1, CA-020.3 a CA-020.5)."""

    db_latency_ms: float | None
    """None quando o banco nao respondeu: a pagina continua abrindo."""
    db_error: str | None
    workers: tuple[WorkerBeat, ...]
    worker_health: WorkerHealth
    jobs_24h: JobsWindow
    queue_pending: int
    stuck: tuple[Job, ...]
    failed: tuple[Job, ...]
    llm: LlmState
    app_version: str
    python_version: str
    postgres_version: str
    config: Mapping[str, str]
    """Configuracao efetiva com segredos mascarados (CA-020.5)."""

    @property
    def db_ok(self) -> bool:
        return self.db_error is None

    @property
    def healthy(self) -> bool:
        """Tudo verde: banco de pe, worker vivo e nenhum job preso."""
        return self.db_ok and self.worker_health is WorkerHealth.OK and not self.stuck


def describe_llm(
    *, configured: bool, model: str, available: bool | None, checked: bool
) -> LlmState:
    """Traduz a `ModelCheck` da subida para o texto do painel."""
    if not configured:
        return LlmState(configured=False, model=model, detail=LLM_OFF)
    if not checked or available is None:
        return LlmState(configured=True, model=model, detail=LLM_UNKNOWN)
    return LlmState(configured=True, model=model, detail=LLM_OK if available else LLM_UNAVAILABLE)


def summarize_window(counts: Mapping[str, int]) -> JobsWindow:
    """Contagem por status -> resumo da janela de 24h."""
    return JobsWindow(
        total=sum(counts.values()),
        completed=counts.get(JobStatus.COMPLETED.value, 0),
        failed=counts.get(JobStatus.FAILED.value, 0),
        cancelled=counts.get(JobStatus.CANCELLED.value, 0),
    )


def worst_health(workers: Sequence[WorkerBeat]) -> WorkerHealth:
    """Saude do conjunto: o sinal **mais recente** manda (CA-005.3).

    Um worker morto cujo registro ainda esta na tabela nao torna o sistema
    doente se outro esta batendo ponto agora — quem decide e o mais novo, que e
    a mesma regra do `/healthz`.
    """
    if not workers:
        return classify_worker(None)
    return classify_worker(min(worker.age_secs for worker in workers))


async def build_system_report(
    stats: SystemStats | None,
    *,
    llm: LlmState,
    app_version: str,
    python_version: str,
    config: Mapping[str, str],
    now: datetime | None = None,
) -> SystemReport:
    """Monta o painel. Banco fora vira diagnostico, nao erro 500.

    A pagina de saude e a que o usuario abre **porque** algo esta errado: se ela
    deixasse de carregar quando o banco cai, seria inutil no unico momento em
    que importa.
    """
    momento = now or datetime.now(UTC)
    if stats is None:
        # Processo sem banco montado (app criado sem lifespan, em teste): o
        # painel abre e diz o que falta, em vez de estourar um 500.
        return _db_down(
            RuntimeError("banco nao montado neste processo"),
            llm=llm,
            app_version=app_version,
            python_version=python_version,
            config=config,
        )
    try:
        latency = await stats.db_latency_ms()
    except Exception as exc:  # noqa: BLE001 - o painel reporta a falha
        return _db_down(
            exc,
            llm=llm,
            app_version=app_version,
            python_version=python_version,
            config=config,
        )

    workers = tuple(await stats.list_workers())
    return SystemReport(
        db_latency_ms=latency,
        db_error=None,
        workers=workers,
        worker_health=worst_health(workers),
        jobs_24h=summarize_window(await stats.jobs_by_status(since=momento - RECENT_WINDOW)),
        queue_pending=await stats.count_ready(),
        stuck=tuple(await stats.list_stuck(older_than_secs=STUCK_AFTER_SECS)),
        failed=tuple(await stats.list_failed(limit=FAILED_LIMIT)),
        llm=llm,
        app_version=app_version,
        python_version=python_version,
        postgres_version=await stats.postgres_version(),
        config=config,
    )


def _db_down(
    exc: BaseException,
    *,
    llm: LlmState,
    app_version: str,
    python_version: str,
    config: Mapping[str, str],
) -> SystemReport:
    return SystemReport(
        db_latency_ms=None,
        # CA-020.5: a falha de conexao costuma trazer a URL do banco inteira,
        # senha incluida. O mesmo mascaramento do log vale para a tela.
        db_error=scrub_secrets(f"{exc.__class__.__name__}: {exc}"),
        workers=(),
        worker_health=WorkerHealth.UNKNOWN,
        jobs_24h=JobsWindow(),
        queue_pending=0,
        stuck=(),
        failed=(),
        llm=llm,
        app_version=app_version,
        python_version=python_version,
        postgres_version="—",
        config=config,
    )
