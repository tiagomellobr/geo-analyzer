"""O que as tools do MCP recebem para trabalhar (SPEC-023, restricoes tecnicas).

Nenhuma tool fala com repositorio, `httpx` ou OpenRouter diretamente: ela recebe
este contexto e chama os casos de uso e as queries que a tela ja chama. Uma tool
que montasse a propria avaliacao faria o numero do agente divergir do numero da
tela — e seria o agente, e nao o usuario, a descobrir isso tarde.

O contexto e montado uma vez por processo (web ou stdio) a partir do
`bootstrap.Runtime`, e as tools o recebem por closure, nunca como argumento de
tool: argumento entra no `inputSchema` publicado ao cliente.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

from geo_analyzer.application.queries.worker_health import WorkerHealth, classify_worker
from geo_analyzer.domain.criteria.profiles import DEFAULT_PROFILE, available_profiles
from geo_analyzer.domain.ports.fetcher import HostResolver, HtmlFetcher, RobotsPolicy
from geo_analyzer.domain.ports.llm import LlmGateway
from geo_analyzer.domain.ports.repositories import (
    ActivityLog,
    BenchmarkRepository,
    IdempotencyKeys,
    JobRepository,
    PageRepository,
    SimulationRepository,
    WorkerHeartbeats,
)
from geo_analyzer.settings import Settings

STDIO = "stdio"
HTTP = "http"
"""Transportes, para o log e a metrica da CA-023.8."""

NO_WORKER_WARNING = (
    "Nenhum worker deu sinal nos ultimos 60s: o job foi enfileirado, mas so sera "
    "processado quando um worker estiver no ar (make worker, ou RUN_EMBEDDED_WORKER=true)"
)
"""Aviso da tool que enfileira (restricao tecnica da SPEC-023).

Vai na resposta, e nao so no painel: no stdio quem chamou pode ser o unico
processo vivo do produto, e sem o aviso o agente anunciaria "analise iniciada"
para um job que nunca comeca.
"""


class QueueNotifier(Protocol):
    """Worker embutido, acordado ao enfileirar (o mesmo da borda web)."""

    def notify(self) -> None: ...


@dataclass(frozen=True, slots=True)
class McpContext:
    """Tudo que as tools precisam, por porta."""

    settings: Settings
    jobs: JobRepository
    pages: PageRepository
    benchmarks: BenchmarkRepository
    simulations: SimulationRepository
    activity: ActivityLog
    resolver: HostResolver
    fetcher: HtmlFetcher
    robots: RobotsPolicy | None = None
    """Consulta ao `robots.txt` antes de baixar uma pagina avulsa (CA-003.4).

    Opcional porque o teste que mede texto nao baixa nada; ausente, nenhuma
    tool baixa pagina sem passar antes pela politica de SSRF.
    """
    llm: LlmGateway | None = None
    llm_disabled_warning: str | None = None
    """Motivo de a IA estar desligada no servidor inteiro (CA-002.3)."""
    heartbeats: WorkerHeartbeats | None = None
    idempotency: IdempotencyKeys | None = None
    queue: QueueNotifier | None = None
    transport: str = HTTP

    @property
    def llm_enabled(self) -> bool:
        return self.llm is not None and self.llm.enabled

    def profile_or_default(self, requested: str | None) -> str:
        """Perfil pedido, ou o do servidor; nome desconhecido cai no default.

        Mesma tolerancia da `POST /api/v1/jobs`: perfil errado nao e motivo
        para recusar a analise, e a resposta diz com qual perfil ela foi feita.
        """
        if requested and requested in available_profiles():
            return requested
        if requested:
            return DEFAULT_PROFILE
        configured = self.settings.WEIGHT_PROFILE
        return configured if configured in available_profiles() else DEFAULT_PROFILE

    async def worker_warning(self) -> str | None:
        """`NO_WORKER_WARNING` quando nao ha worker vivo; None quando ha.

        Banco inacessivel tambem devolve o aviso: na duvida entre "ha worker" e
        "nao ha", avisar e o lado seguro — o custo e uma linha a mais, e o custo
        do silencio e um job que ninguem roda.
        """
        if self.heartbeats is None:
            return NO_WORKER_WARNING
        try:
            age = await self.heartbeats.seconds_since_last_beat()
        except Exception:  # noqa: BLE001 - diagnostico nao pode derrubar a tool
            return NO_WORKER_WARNING
        return None if classify_worker(age) is WorkerHealth.OK else NO_WORKER_WARNING
