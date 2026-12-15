"""Monta o servidor MCP a partir do catalogo (CA-023.3, CA-023.4).

Um lugar so constroi o `MCPServer`, e os dois transportes o usam: o HTTP
embutido na web (`asgi.py`) e o stdio (`geo_analyzer.mcp_server`). Montar duas
vezes deixaria as instrucoes e o conjunto de tools divergirem entre o Claude
Desktop e o `/mcp`, que e exatamente o tipo de diferenca que ninguem percebe ate
alguem reclamar que "no meu cliente nao tem essa tool".

As `instructions` sao o que o cliente mostra ao modelo no `initialize`, antes de
qualquer chamada. Elas sao curtas de proposito: ocupam contexto em toda conversa,
entao dizem o minimo — o que o servidor mede, que o numero e um proxy e nao uma
medicao de citacao real, e qual tool ler primeiro. O detalhe fica em `geo_guide`,
que o modelo chama quando precisar.
"""

from __future__ import annotations

from collections.abc import Sequence

from mcp.server.mcpserver import MCPServer
from mcp_types import ToolAnnotations

from geo_analyzer.domain.criteria.score import PROXY_LABEL
from geo_analyzer.interface.mcp.catalog import CATALOG, Annotations, ToolSpec
from geo_analyzer.interface.mcp.context import McpContext
from geo_analyzer.interface.mcp.middleware import ToolObservability
from geo_analyzer.interface.mcp.tools.registry import adapt
from geo_analyzer.version import app_version

SERVER_NAME = "geo-analyzer"
SERVER_TITLE = "GEO Analyzer"

INSTRUCTIONS = f"""\
O GEO Analyzer mede o quanto um conteudo esta preparado para ser citado por
motores generativos (ChatGPT, Perplexity, Google AI Overviews).

O GEO Score e um {PROXY_LABEL}. Ele nao diz, e nao pode dizer, se uma pagina foi
citada de verdade: mede o texto contra criterios do paper "GEO: Generative Engine
Optimization" (KDD 2024).

Comece por `geo_guide`, que explica o fluxo, os criterios e os limites em poucas
linhas. Para medir um rascunho use `geo_analyze_text`; para uma pagina publicada,
`geo_analyze_url`; para o que mudar primeiro, `geo_recommendations`.

Nao invente numero, criterio nem ganho percentual: tudo que o produto afirma vem
das tools. Quando uma tool recusa, ela diz o proximo passo — siga esse passo em
vez de tentar outra tool.\
"""
"""Maximo de 15 linhas (CA-023.3): entra no contexto de toda conversa."""


def to_tool_annotations(annotations: Annotations, *, title: str) -> ToolAnnotations:
    """As anotacoes do catalogo no formato do protocolo."""
    return ToolAnnotations(
        title=title,
        read_only_hint=annotations.read_only,
        destructive_hint=annotations.destructive,
        idempotent_hint=annotations.idempotent,
        open_world_hint=annotations.open_world,
    )


def build_server(
    ctx: McpContext,
    specs: Sequence[ToolSpec] | None = None,
) -> MCPServer:
    """O servidor com as tools pedidas registradas.

    Sem `specs` registra o catalogo inteiro: o default serve o teste de
    contrato, enquanto quem sobe o processo passa o resultado de
    `catalog.select_tools` (que respeita `MCP_TOOLS` e `MCP_ALLOW_SIMULATION`).

    So tools: nem `resources` nem `prompts`. Um recurso MCP e lido pelo cliente
    sem o servidor saber quando — e aqui toda leitura interessante depende de
    parametro (qual job, qual URL, qual perfil), que e o que uma tool tem e um
    recurso nao.
    """
    server: MCPServer = MCPServer(
        name=SERVER_NAME,
        title=SERVER_TITLE,
        version=app_version(),
        instructions=INSTRUCTIONS,
        middleware=[ToolObservability()],
    )
    for spec in specs if specs is not None else CATALOG:
        server.add_tool(
            adapt(spec.factory(ctx)),
            name=spec.name,
            title=spec.title,
            description=spec.description,
            annotations=to_tool_annotations(spec.annotations, title=spec.title),
        )
    return server
