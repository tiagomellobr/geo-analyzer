"""A ponte entre o envelope das tools e o protocolo (CA-023.5, CA-023.8).

O SDK devolve o retorno de uma tool como `structuredContent` mais um bloco de
texto com o JSON. Isso basta para um cliente que le JSON e nao basta para um
modelo: ele precisa da frase de resumo antes do JSON, e precisa que a recusa
chegue marcada como erro, nao como um sucesso cujo corpo diz "error".

Entao este middleware faz duas coisas com o resultado de `tools/call`:

* **Prepoe o `summary` como primeiro bloco de texto.** O modelo le o resumo
  mesmo em um cliente que so mostre texto e mesmo quando corta o JSON por
  tamanho.
* **Promove `error` a `isError`.** O protocolo tem um campo para "a tool
  recusou"; deixar a recusa como sucesso faria o agente seguir adiante com
  `data: null` e inventar o resto.

E registra a chamada: contador, histograma e uma linha de log estruturado
(CA-023.8). O resultado chega ao middleware **ja serializado** como dicionario
de wire (`content`, `structuredContent`, `isError`), e nao como
`CallToolResult`; os dois formatos estao tratados porque isso e detalhe interno
do runner e nao faz parte do contrato publico do SDK.

Erros de infraestrutura (excecao que escapa da tool) nao viram envelope aqui: o
SDK ja os transforma em resultado de erro, e o unico acrescimo e a metrica com
desfecho `erro` e o log com o tipo da excecao — a mensagem nao e reescrita,
porque o texto do erro e o que permite achar a causa no log do servidor.
"""

from __future__ import annotations

import logging
import time
from typing import Any

from mcp.server.context import CallNext, HandlerResult, ServerRequestContext

from geo_analyzer.infrastructure import metrics

logger = logging.getLogger(__name__)

TOOLS_CALL = "tools/call"

OK = "ok"
ERRO = "erro"
DEGRADADO = "degradado"
"""Desfechos da CA-023.8: `degradado` e a resposta com avisos (IA fora, corte)."""


def _text_block(text: str) -> dict[str, Any]:
    return {"type": "text", "text": text}


def _summary_of(structured: Any) -> str | None:
    if isinstance(structured, dict):
        summary = structured.get("summary")
        if isinstance(summary, str) and summary.strip():
            return summary
    return None


def _failed(structured: Any) -> bool:
    return isinstance(structured, dict) and bool(structured.get("error"))


def _degraded(structured: Any) -> bool:
    return isinstance(structured, dict) and bool(structured.get("warnings"))


def _decorate(result: HandlerResult) -> tuple[HandlerResult, str]:
    """O resultado com resumo e `isError`, mais o desfecho para a metrica."""
    if isinstance(result, dict):
        structured = result.get("structuredContent")
        summary = _summary_of(structured)
        if summary is not None:
            blocos = result.get("content")
            atuais = list(blocos) if isinstance(blocos, list) else []
            result["content"] = [_text_block(summary), *atuais]
        if _failed(structured):
            result["isError"] = True
            return result, ERRO
        if bool(result.get("isError")):
            return result, ERRO
        return result, DEGRADADO if _degraded(structured) else OK
    # `CallToolResult` (ou qualquer modelo): nada a reescrever com seguranca,
    # so o desfecho para a metrica.
    is_error = bool(getattr(result, "is_error", False))
    return result, ERRO if is_error else OK


class ToolObservability:
    """Middleware de contexto do SDK: `(ctx, call_next) -> resultado`."""

    async def __call__(
        self,
        ctx: ServerRequestContext[Any, Any],
        call_next: CallNext,
    ) -> HandlerResult:
        if ctx.method != TOOLS_CALL:
            return await call_next(ctx)
        nome = ctx.params.get("name") if ctx.params else None
        tool = nome if isinstance(nome, str) else "<desconhecida>"
        inicio = time.perf_counter()
        try:
            result = await call_next(ctx)
        except Exception as exc:
            self._record(tool, ERRO, time.perf_counter() - inicio, detail=type(exc).__qualname__)
            raise
        decorado, outcome = _decorate(result)
        self._record(tool, outcome, time.perf_counter() - inicio)
        return decorado

    def _record(self, tool: str, outcome: str, elapsed: float, *, detail: str = "") -> None:
        metrics.METRICS.observe_mcp_tool(tool=tool, outcome=outcome, duration_secs=elapsed)
        logger.info(
            "mcp tool=%s outcome=%s duracao_ms=%d%s",
            tool,
            outcome,
            int(elapsed * 1000),
            f" excecao={detail}" if detail else "",
        )
