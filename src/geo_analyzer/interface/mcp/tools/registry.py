"""A ponte entre as fabricas de tools e o SDK do MCP (CA-023.4, CA-023.5).

Duas coisas acontecem aqui, e nenhuma delas pertence a uma tool:

1. **`McpToolError` vira envelope.** Uma excecao que escapa para o SDK chega ao
   agente como "Error executing tool X" — sem codigo, sem proxima acao, e sem
   como o modelo se corrigir. O adaptador captura e devolve a recusa no mesmo
   formato de qualquer resposta.
2. **A assinatura e preservada.** O SDK le `inspect.signature` da funcao
   registrada para publicar o `inputSchema`, e `functools.wraps` deixa o
   wrapper transparente (`__wrapped__`), de modo que o schema publicado
   continua sendo o da tool e nao `(*args, **kwargs)`.

A recusa sai como dicionario, nao como `Envelope(...)`: o adaptador nao sabe o
tipo de `data` daquela tool, e um envelope nao parametrizado seria recusado na
validacao do `outputSchema` (ver `envelope.refusal_payload`).
"""

from __future__ import annotations

import functools
from collections.abc import Awaitable, Callable
from typing import Any

from geo_analyzer.interface.mcp.envelope import McpToolError, refusal_payload

ToolCallable = Callable[..., Awaitable[Any]]


def adapt(fn: ToolCallable) -> ToolCallable:
    """A tool com a recusa ja tratada, pronta para `MCPServer.add_tool`."""

    @functools.wraps(fn)
    async def adapted(*args: Any, **kwargs: Any) -> Any:
        try:
            return await fn(*args, **kwargs)
        except McpToolError as exc:
            return refusal_payload(exc.code, exc.message, next_step=exc.next_step)

    return adapted
