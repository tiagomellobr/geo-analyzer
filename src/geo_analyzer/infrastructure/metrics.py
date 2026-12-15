"""Metricas Prometheus (SPEC-018).

Registry proprio, nunca o default do `prometheus_client`: o registry global traz
as metricas de processo da biblioteca e, pior, impede que dois apps convivam na
mesma execucao de teste. Aqui ha um `CollectorRegistry` so, criado no import e
zeravel por `reset()`.

Duas naturezas de metrica, e a diferenca e a CA-018.4:

- **contadas em memoria** — `geo_job_duration_seconds`, `geo_llm_requests_total`,
  `geo_llm_tokens_total`, `geo_http_requests_total`,
  `geo_http_request_duration_seconds`. Sao eventos: so existem porque alguem os
  viu acontecer, e reiniciar o processo zera-los e o comportamento correto (o
  Prometheus trata o `reset` de counter sozinho);
- **recalculadas na coleta** — `geo_jobs_total`, `geo_pages_analyzed_total`,
  `geo_queue_pending_jobs`, `geo_db_pool_in_use`. O valor delas esta no banco, e
  um contador em memoria passaria a mentir depois do primeiro restart. Elas
  moram em `DbSnapshot`, preenchido por consulta imediatamente antes de cada
  raspagem, e expostas por um collector proprio.

Cardinalidade (restricao da SPEC-018): nenhum label carrega URL. O label `path`
das metricas HTTP e o *padrao* da rota (`/jobs/{job_id}`), nunca o caminho
pedido — um `path` com o id do job faria uma serie nova por analise.
"""

from __future__ import annotations

import logging
from collections.abc import Iterable, Iterator, Mapping
from dataclasses import dataclass, field
from typing import Any

from prometheus_client import CollectorRegistry, Counter, Histogram, generate_latest
from prometheus_client.core import CounterMetricFamily, GaugeMetricFamily
from prometheus_client.registry import Collector

from geo_analyzer.domain.entities.job import JobStatus

logger = logging.getLogger(__name__)

CONTENT_TYPE = "text/plain; version=0.0.4; charset=utf-8"
"""Content-Type do formato texto do Prometheus (CA-018.1)."""

LLM_OUTCOMES = ("success", "cache_hit", "error", "fallback")
"""Valores de `outcome` da CA-018.2."""

TOKEN_DIRECTIONS = ("prompt", "completion")

JOB_STATUSES = (JobStatus.COMPLETED.value, JobStatus.FAILED.value, JobStatus.CANCELLED.value)
"""Os status que a CA-018.2 pede em `geo_jobs_total`: os terminais."""

DURATION_BUCKETS = (1.0, 5.0, 15.0, 30.0, 60.0, 120.0, 300.0, 600.0, 1800.0, 3600.0)
"""Faixas de duracao de job, em segundos. Um job vai de segundos a uma hora."""

HTTP_BUCKETS = (0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0, 10.0)
"""Faixas default do `prometheus_client` para latencia HTTP."""

MCP_OUTCOMES = ("ok", "erro", "degradado")
"""Desfechos de uma chamada de tool do MCP (CA-023.8).

`degradado` e a resposta que saiu com valor heuristico no lugar do veredito do
LLM: contar isso como `ok` esconderia justamente a degradacao que a premissa
global 8 permite, e como `erro` mentiria sobre uma resposta que o agente usou.
"""

MCP_BUCKETS = (0.01, 0.05, 0.1, 0.5, 1.0, 2.5, 5.0, 10.0, 30.0, 60.0)
"""Faixas de duracao de uma tool: de catalogo em memoria a crawl com LLM."""


@dataclass(slots=True)
class DbSnapshot:
    """Ultimos numeros lidos do banco, servidos ao collector (CA-018.4).

    `fresh` separa "ainda nao consultamos" de "consultamos e deu zero": sem
    isso, uma coleta feita com o banco fora publicaria zeros que pareceriam
    medidas boas. Sem leitura, as series simplesmente nao saem.
    """

    jobs_by_status: Mapping[str, int] = field(default_factory=dict)
    pages_analyzed: int = 0
    queue_pending: int = 0
    db_pool_in_use: int = 0
    fresh: bool = False

    def update(
        self,
        *,
        jobs_by_status: Mapping[str, int],
        pages_analyzed: int,
        queue_pending: int,
        db_pool_in_use: int,
    ) -> None:
        self.jobs_by_status = dict(jobs_by_status)
        self.pages_analyzed = pages_analyzed
        self.queue_pending = queue_pending
        self.db_pool_in_use = db_pool_in_use
        self.fresh = True

    def clear(self) -> None:
        self.jobs_by_status = {}
        self.pages_analyzed = 0
        self.queue_pending = 0
        self.db_pool_in_use = 0
        self.fresh = False


class DbBackedCollector(Collector):
    """Expoe o `DbSnapshot` como metricas, sem guardar estado proprio."""

    def __init__(self, snapshot: DbSnapshot) -> None:
        self._snapshot = snapshot

    def collect(self) -> Iterator[Any]:
        snapshot = self._snapshot
        if not snapshot.fresh:
            return
        jobs = CounterMetricFamily(
            "geo_jobs", "Jobs de analise por status terminal", labels=["status"]
        )
        for status in JOB_STATUSES:
            jobs.add_metric([status], float(snapshot.jobs_by_status.get(status, 0)))
        yield jobs
        pages = CounterMetricFamily("geo_pages_analyzed", "Paginas analisadas")
        pages.add_metric([], float(snapshot.pages_analyzed))
        yield pages
        yield GaugeMetricFamily(
            "geo_queue_pending_jobs",
            "Jobs esperando por um worker",
            value=float(snapshot.queue_pending),
        )
        yield GaugeMetricFamily(
            "geo_db_pool_in_use",
            "Conexoes do pool do banco em uso",
            value=float(snapshot.db_pool_in_use),
        )


class Metrics:
    """Registry, metricas de evento e o sink que o nucleo enxerga."""

    def __init__(self) -> None:
        self.registry = CollectorRegistry()
        self.snapshot = DbSnapshot()
        self.registry.register(DbBackedCollector(self.snapshot))

        self.job_duration = Histogram(
            "geo_job_duration_seconds",
            "Duracao de um job de analise, do claim ao estado final",
            buckets=DURATION_BUCKETS,
            registry=self.registry,
        )
        self.llm_requests = Counter(
            "geo_llm_requests",
            "Inferencias de LLM por desfecho",
            labelnames=["outcome"],
            registry=self.registry,
        )
        self.llm_tokens = Counter(
            "geo_llm_tokens",
            "Tokens de LLM consumidos",
            labelnames=["direction"],
            registry=self.registry,
        )
        self.http_requests = Counter(
            "geo_http_requests",
            "Requisicoes HTTP atendidas",
            labelnames=["method", "path", "status"],
            registry=self.registry,
        )
        self.http_duration = Histogram(
            "geo_http_request_duration_seconds",
            "Duracao das requisicoes HTTP",
            labelnames=["method", "path"],
            buckets=HTTP_BUCKETS,
            registry=self.registry,
        )
        self.mcp_tool_calls = Counter(
            "geo_mcp_tool_calls",
            "Chamadas de tool do servidor MCP por desfecho",
            labelnames=["tool", "outcome"],
            registry=self.registry,
        )
        self.mcp_tool_duration = Histogram(
            "geo_mcp_tool_duration_seconds",
            "Duracao de uma chamada de tool do servidor MCP",
            labelnames=["tool"],
            buckets=MCP_BUCKETS,
            registry=self.registry,
        )
        # As series de `outcome` e `direction` nascem em zero: sem isto,
        # `geo_llm_requests_total{outcome="error"}` so apareceria depois do
        # primeiro erro, e um alerta sobre ela ficaria sem dado justamente
        # enquanto tudo vai bem (T-018.3).
        for outcome in LLM_OUTCOMES:
            self.llm_requests.labels(outcome=outcome)
        for direction in TOKEN_DIRECTIONS:
            self.llm_tokens.labels(direction=direction)

    # ------------------------------------------------------------- eventos

    def observe_job(self, *, duration_secs: float) -> None:
        self.job_duration.observe(duration_secs)

    def observe_llm(self, outcome: str) -> None:
        if outcome not in LLM_OUTCOMES:
            return
        self.llm_requests.labels(outcome=outcome).inc()

    def observe_tokens(self, *, prompt: int = 0, completion: int = 0) -> None:
        if prompt:
            self.llm_tokens.labels(direction="prompt").inc(prompt)
        if completion:
            self.llm_tokens.labels(direction="completion").inc(completion)

    def observe_mcp_tool(self, *, tool: str, outcome: str, duration_secs: float) -> None:
        """CA-023.8. `tool` e o nome registrado no catalogo, nunca uma URL.

        Nome fora do catalogo nao gera serie: o label vem do nome pedido pelo
        cliente, e um cliente que inventasse nomes criaria uma serie por
        tentativa — a mesma protecao de cardinalidade do `path` das metricas
        HTTP.
        """
        if outcome not in MCP_OUTCOMES:
            return
        self.mcp_tool_calls.labels(tool=tool, outcome=outcome).inc()
        self.mcp_tool_duration.labels(tool=tool).observe(duration_secs)

    def observe_http(self, *, method: str, path: str, status: int, duration_secs: float) -> None:
        self.http_requests.labels(method=method, path=path, status=str(status)).inc()
        self.http_duration.labels(method=method, path=path).observe(duration_secs)

    # ------------------------------------------------------------- porta

    def llm_fallback(self, *, criterion: str) -> None:
        """`MetricsSink`: o criterio desistiu do LLM e usou a heuristica."""
        self.observe_llm("fallback")

    # ------------------------------------------------------------- coleta

    def render(self) -> bytes:
        return generate_latest(self.registry)


METRICS = Metrics()
"""Instancia unica do processo.

Metrica e do processo, nao do app: o worker separado nao tem FastAPI e mesmo
assim conta inferencias de LLM. Quem precisa de isolamento em teste chama
`reset()`.
"""


def reset() -> None:
    """Zera tudo. So os testes chamam, entre um cenario e outro."""
    global METRICS
    METRICS = Metrics()


def observe_llm(outcome: str) -> None:
    """Atalho para a infraestrutura de LLM, que nao recebe o objeto por injecao."""
    METRICS.observe_llm(outcome)


def observe_tokens(*, prompt: int = 0, completion: int = 0) -> None:
    METRICS.observe_tokens(prompt=prompt, completion=completion)


def tokens_from_usage(usage: Any) -> tuple[int, int]:
    """`(prompt, completion)` do bloco `usage` da resposta do OpenRouter.

    Resposta sem `usage` — ou com ele em formato inesperado — vale zero: o
    provedor nao e obrigado a mandar contagem, e um `KeyError` aqui derrubaria
    uma inferencia que ja tinha dado certo.
    """
    if not isinstance(usage, Mapping):
        return 0, 0
    return _as_int(usage.get("prompt_tokens")), _as_int(usage.get("completion_tokens"))


def _as_int(value: Any) -> int:
    try:
        return max(0, int(value))
    except (TypeError, ValueError):
        return 0


def route_path(scope: Mapping[str, Any], fallback: str = "<desconhecido>") -> str:
    """Padrao da rota que atendeu o request (`/jobs/{job_id}`).

    O Starlette poe a rota casada em `scope["route"]`; requisicao que nao casou
    com rota nenhuma (404) vira `<desconhecido>` em vez do caminho pedido. Essa
    substituicao e a propria protecao de cardinalidade: um varredor de URLs
    criaria uma serie por caminho inventado.
    """
    route = scope.get("route")
    path = getattr(route, "path", None)
    return str(path) if isinstance(path, str) and path else fallback


def pool_in_use(engine: Any) -> int:
    """Conexoes do pool em uso agora, ou 0 se o pool nao sabe informar."""
    try:
        return int(engine.pool.checkedout())
    except Exception:  # noqa: BLE001 - metrica nunca derruba a coleta
        return 0


def labels_present(text: str, names: Iterable[str]) -> bool:
    """Util de teste: todas as series nomeadas aparecem na saida?"""
    return all(name in text for name in names)
