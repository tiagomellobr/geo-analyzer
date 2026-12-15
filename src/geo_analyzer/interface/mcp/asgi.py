"""O endpoint `/mcp` do transporte HTTP (CA-023.1, CA-023.2, CA-023.9).

App ASGI cru, e nao rota de FastAPI, porque o gerenciador de sessao do SDK fala
ASGI direto: ele le o corpo em streaming e, no modo SSE, mantem a resposta
aberta enquanto manda eventos. Uma rota de FastAPI teria de materializar o corpo
e devolver uma resposta so, que e o oposto do que esse transporte faz.

Montado como `Route("/mcp", ...)` e nao como `app.mount("/mcp", ...)`: um mount
casa o prefixo e redireciona `/mcp` para `/mcp/` com `307`, e um cliente de MCP
que siga o redirecionamento perde o `POST` (muitos clientes nao reenviam corpo
apos redirect). A rota exata responde no caminho que a documentacao promete.

A autenticacao acontece **antes** do gerenciador: uma requisicao sem chave nao
deve nem criar sessao. O erro sai no formato da API REST (CA-015.7), para quem
lê o log de um script e o log do agente ver o mesmo vocabulario.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from typing import Any

from starlette.responses import JSONResponse
from starlette.types import Receive, Scope, Send

from geo_analyzer.interface.api.errors import INTERNAL_ERROR, error_payload
from geo_analyzer.interface.api.ratelimit import UNKNOWN_CLIENT, SlidingWindowLimiter
from geo_analyzer.interface.mcp import security
from geo_analyzer.settings import Settings

logger = logging.getLogger(__name__)

MCP_PATH = "/mcp"
MCP_METHODS = ["POST", "GET", "DELETE"]
"""`POST` manda mensagem, `GET` abre o stream de volta, `DELETE` encerra a sessao."""


def client_of(scope: Scope) -> str:
    """IP de origem para o rate limit, ou `desconhecido` (mesma regra da API)."""
    client = scope.get("client")
    if isinstance(client, (tuple, list)) and client:
        return str(client[0])
    return UNKNOWN_CLIENT


def headers_of(scope: Scope) -> dict[str, str]:
    """Headers em minusculas, como o ASGI os entrega (bytes)."""
    raw: Any = scope.get("headers") or []
    return {key.decode("latin-1").lower(): value.decode("latin-1") for key, value in raw}


NOT_READY = "transporte MCP ainda subindo; tente de novo em instantes"


class McpEndpoint:
    """Autentica, limita e entrega a requisicao ao gerenciador de sessao.

    O gerenciador chega por funcao, e nao pronto no construtor: ele so existe
    depois do lifespan (precisa do runtime aberto), enquanto a rota precisa
    existir desde a montagem do app — um teste que suba o app sem lifespan ainda
    ve `/mcp` responder, com `503` em vez de `404`, que e a verdade.
    """

    def __init__(
        self,
        *,
        manager: Callable[[], Any | None],
        settings: Settings,
        limiter: SlidingWindowLimiter,
    ) -> None:
        self._manager = manager
        self._settings = settings
        self._limiter = limiter

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        decision = security.authorize(headers_of(scope), settings=self._settings)
        if decision.allowed:
            decision = self._rate_check(scope)
        if not decision.allowed:
            logger.info(
                "mcp recusado status=%d codigo=%s cliente=%s",
                decision.status_code,
                decision.code,
                client_of(scope),
            )
            response = JSONResponse(
                error_payload(decision.code, decision.message),
                status_code=decision.status_code,
                headers=decision.headers,
            )
            await response(scope, receive, send)
            return
        manager = self._manager()
        if manager is None:
            response = JSONResponse(error_payload(INTERNAL_ERROR, NOT_READY), status_code=503)
            await response(scope, receive, send)
            return
        await manager.handle_request(scope, receive, send)

    def _rate_check(self, scope: Scope) -> security.Decision:
        """CA-015.9 aplicada ao MCP: janela deslizante por IP.

        A chamada ja autenticada ainda e limitada: a chave e unica e um agente
        em laco nao e malicioso, so repetitivo — e o custo de um laco sem limite
        aqui e a fila de jobs do usuario, nao um invasor.
        """
        verdict = self._limiter.check(client_of(scope))
        if verdict.allowed:
            return security.ALLOWED
        return security.rate_limited(
            limit=self._limiter.limit, retry_after_secs=verdict.retry_after_secs
        )


def build_manager(server: Any) -> Any:
    """O gerenciador de sessao do SDK para um `MCPServer`.

    `_lowlevel_server` e privado no SDK, e e o que `StreamableHTTPSessionManager`
    recebe: a alternativa publica (`server.streamable_http_app()`) devolve um
    Starlette inteiro, que so serviria montado — e e justamente o mount que
    causa o `307` em `/mcp`. Fica isolado nesta funcao para que uma mudanca de
    API do SDK quebre um lugar so.
    """
    from mcp.server.streamable_http_manager import StreamableHTTPSessionManager

    return StreamableHTTPSessionManager(app=server._lowlevel_server)  # noqa: SLF001
