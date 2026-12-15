"""O catalogo de tools do servidor MCP (CA-023.4, CA-023.7).

Uma lista so, lida por tres lugares: o registro no SDK (`server.py`), a selecao
de `MCP_TOOLS` e o teste de contrato. A alternativa — decorar cada funcao onde
ela mora — espalharia nome, descricao e anotacao por seis arquivos, e a
divergencia apareceria como "a tool existe no Claude Desktop e nao existe no meu
script".

As **anotacoes vem da classe** da tool, nao de cada entrada: e a anotacao que faz
o cliente pedir confirmacao antes de executar, e deixar isso por tool tornaria
inevitavel que uma nova nascesse marcada como leitura por descuido. `geo_benchmark`
e `geo_start_site_analysis` sao de escrita porque enfileiram job e fazem crawl;
`geo_analyze_url` e leitura **e** mundo aberto ao mesmo tempo, sem contradicao:
nao muda estado nenhum do produto, mas faz o servidor bater em um host de
terceiro, e quem aprova a chamada precisa saber disso.

Nenhuma tool e destrutiva. Apagar coisa e da tela, onde existe uma pessoa
olhando; um agente que decidisse limpar o historico "para reduzir ruido" nao
teria como ser desfeito.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass
from enum import StrEnum
from typing import Any

from pydantic import BaseModel

from geo_analyzer.interface.mcp.context import McpContext
from geo_analyzer.interface.mcp.schemas import (
    AnalysisData,
    BenchmarkData,
    CompareData,
    CriteriaData,
    GuideData,
    HistoryData,
    JobCreatedData,
    JobData,
    JobResultsData,
    RecommendationsData,
    SimulationBudgetData,
)
from geo_analyzer.interface.mcp.tools import analysis as analysis_tools
from geo_analyzer.interface.mcp.tools import insights as insight_tools
from geo_analyzer.interface.mcp.tools import instructions as instruction_tools
from geo_analyzer.interface.mcp.tools import jobs as job_tools
from geo_analyzer.interface.mcp.tools import simulation as simulation_tools
from geo_analyzer.settings import ConfigError

ToolFactory = Callable[[McpContext], Callable[..., Awaitable[Any]]]


class ToolClass(StrEnum):
    """Classes da tabela da CA-023.4."""

    LOCAL_READ = "leitura_local"
    """Texto fixo e catalogo: nao toca banco, rede nem LLM."""

    ANALYSIS = "analise"
    """Pode chamar o LLM; nao grava nada e nao sai para a rede."""

    NETWORK_READ = "analise_com_rede"
    """Baixa uma pagina de fora; continua sem mudar estado."""

    STORED_READ = "consulta"
    """So le o banco."""

    WRITE = "escrita"
    """Enfileira job e dispara crawl."""

    COSTLY = "custosa"
    """Gasta dinheiro por chamada. Fora do catalogo por default."""


@dataclass(frozen=True, slots=True)
class Annotations:
    """As anotacoes de tool, sem depender do SDK neste modulo."""

    read_only: bool
    open_world: bool
    idempotent: bool | None = None
    destructive: bool = False


ANNOTATIONS: dict[ToolClass, Annotations] = {
    ToolClass.LOCAL_READ: Annotations(read_only=True, open_world=False, idempotent=True),
    ToolClass.ANALYSIS: Annotations(read_only=True, open_world=False, idempotent=True),
    ToolClass.NETWORK_READ: Annotations(read_only=True, open_world=True),
    ToolClass.STORED_READ: Annotations(read_only=True, open_world=False, idempotent=True),
    ToolClass.WRITE: Annotations(read_only=False, open_world=True, idempotent=False),
    ToolClass.COSTLY: Annotations(read_only=False, open_world=True, idempotent=False),
}


@dataclass(frozen=True, slots=True)
class ToolSpec:
    """Uma tool do catalogo."""

    name: str
    title: str
    description: str
    tool_class: ToolClass
    data_model: type[BaseModel]
    """O `T` do `Envelope[T]` que a tool devolve, para a recusa generica."""
    factory: ToolFactory

    @property
    def annotations(self) -> Annotations:
        return ANNOTATIONS[self.tool_class]

    @property
    def costly(self) -> bool:
        return self.tool_class is ToolClass.COSTLY


CATALOG: tuple[ToolSpec, ...] = (
    ToolSpec(
        name="geo_guide",
        title="Como usar o GEO Analyzer",
        description=instruction_tools.GUIDE_DESCRIPTION,
        tool_class=ToolClass.LOCAL_READ,
        data_model=GuideData,
        factory=instruction_tools.build_guide,
    ),
    ToolSpec(
        name="geo_list_criteria",
        title="Criterios e pesos",
        description=instruction_tools.CRITERIA_DESCRIPTION,
        tool_class=ToolClass.LOCAL_READ,
        data_model=CriteriaData,
        factory=instruction_tools.build_list_criteria,
    ),
    ToolSpec(
        name="geo_analyze_text",
        title="Medir um texto",
        description=analysis_tools.ANALYZE_TEXT_DESCRIPTION,
        tool_class=ToolClass.ANALYSIS,
        data_model=AnalysisData,
        factory=analysis_tools.build_analyze_text,
    ),
    ToolSpec(
        name="geo_analyze_url",
        title="Medir uma pagina publicada",
        description=analysis_tools.ANALYZE_URL_DESCRIPTION,
        tool_class=ToolClass.NETWORK_READ,
        data_model=AnalysisData,
        factory=analysis_tools.build_analyze_url,
    ),
    ToolSpec(
        name="geo_recommendations",
        title="Plano de acao priorizado",
        description=analysis_tools.RECOMMENDATIONS_DESCRIPTION,
        tool_class=ToolClass.ANALYSIS,
        data_model=RecommendationsData,
        factory=analysis_tools.build_recommendations_tool,
    ),
    ToolSpec(
        name="geo_compare_texts",
        title="Comparar duas versoes",
        description=analysis_tools.COMPARE_DESCRIPTION,
        tool_class=ToolClass.ANALYSIS,
        data_model=CompareData,
        factory=analysis_tools.build_compare_texts,
    ),
    ToolSpec(
        name="geo_start_site_analysis",
        title="Analisar um site inteiro",
        description=job_tools.START_DESCRIPTION,
        tool_class=ToolClass.WRITE,
        data_model=JobCreatedData,
        factory=job_tools.build_start_site_analysis,
    ),
    ToolSpec(
        name="geo_get_job",
        title="Andamento de uma analise",
        description=job_tools.GET_JOB_DESCRIPTION,
        tool_class=ToolClass.STORED_READ,
        data_model=JobData,
        factory=job_tools.build_get_job,
    ),
    ToolSpec(
        name="geo_get_job_results",
        title="Resultado de uma analise",
        description=job_tools.RESULTS_DESCRIPTION,
        tool_class=ToolClass.STORED_READ,
        data_model=JobResultsData,
        factory=job_tools.build_get_job_results,
    ),
    ToolSpec(
        name="geo_history",
        title="Historico de um dominio",
        description=insight_tools.HISTORY_DESCRIPTION,
        tool_class=ToolClass.STORED_READ,
        data_model=HistoryData,
        factory=insight_tools.build_history_tool,
    ),
    ToolSpec(
        name="geo_benchmark",
        title="Benchmark competitivo",
        description=insight_tools.BENCHMARK_DESCRIPTION,
        tool_class=ToolClass.WRITE,
        data_model=BenchmarkData,
        factory=insight_tools.build_benchmark_tool,
    ),
    ToolSpec(
        name="geo_simulate_visibility",
        title="Simulacao de visibilidade (paga)",
        description=simulation_tools.SIMULATION_DESCRIPTION,
        tool_class=ToolClass.COSTLY,
        data_model=SimulationBudgetData,
        factory=simulation_tools.build_simulate_visibility,
    ),
)
"""As 12 tools da v1, na ordem em que o agente deveria conhece-las."""

BY_NAME: dict[str, ToolSpec] = {spec.name: spec for spec in CATALOG}

UNKNOWN_TOOL_ERROR = "MCP_TOOLS: nome de tool desconhecido: {unknown}. Disponiveis: {available}"
"""Erro de subida da CA-023.7, no mesmo estilo das outras validacoes de `.env`."""


def default_tools(*, allow_simulation: bool) -> tuple[ToolSpec, ...]:
    """O catalogo que sobe sem `MCP_TOOLS`: tudo, menos o que custa dinheiro."""
    return tuple(spec for spec in CATALOG if allow_simulation or not spec.costly)


def select_tools(names: Sequence[str], *, allow_simulation: bool = False) -> tuple[ToolSpec, ...]:
    """As tools pedidas em `MCP_TOOLS`, na ordem do catalogo.

    Nome desconhecido **impede a subida**, como as demais validacoes de
    configuracao (CA-005.2): servir um catalogo menor do que o pedido faria o
    usuario procurar o erro no cliente, que e o lugar errado.

    A simulacao so entra quando `MCP_ALLOW_SIMULATION=true`, mesmo pedida pelo
    nome: a variavel e o consentimento para a unica tool que gasta dinheiro, e
    uma lista nao pode passar por cima dele.
    """
    if not names:
        return default_tools(allow_simulation=allow_simulation)
    desconhecidos = [name for name in names if name not in BY_NAME]
    if desconhecidos:
        raise ConfigError(
            UNKNOWN_TOOL_ERROR.format(
                unknown=", ".join(sorted(desconhecidos)),
                available=", ".join(spec.name for spec in CATALOG),
            )
        )
    escolhidos = set(names)
    return tuple(
        spec
        for spec in CATALOG
        if spec.name in escolhidos and (allow_simulation or not spec.costly)
    )
