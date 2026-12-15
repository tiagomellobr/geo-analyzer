"""Autenticacao e endurecimento do transporte HTTP do MCP (CA-023.2).

Codigo separado do `security.py` da API apesar da semelhanca: aqui nao ha
FastAPI nem injecao de dependencia — a rota `/mcp` e um app ASGI cru, porque o
gerenciador de sessao do SDK fala ASGI direto. Tentar reusar o `Depends` da API
exigiria embrulhar o gerenciador em uma rota do FastAPI, e o corpo da requisicao
(que o SDK le em streaming, inclusive SSE) teria de passar por ela.

Tres diferencas de comportamento em relacao a API, todas deliberadas:

* **Sem chave, so em loopback.** Um cliente MCP e configurado uma vez em um
  arquivo de JSON e depois esquecido, e o `/mcp` entrega analise, historico e
  disparo de crawl. Com bind alcancavel pela rede e `MCP_API_KEY` vazia o
  transporte nem e montado (`settings.mcp_http_enabled`), em vez de subir
  aberto; em `127.0.0.1` ele sobe sem chave, como a API REST sem `API_KEY`.
* **Dois headers aceitos.** `Authorization: Bearer` e o que os clientes de MCP
  mandam; `X-API-Key` e o mesmo header da API REST, aceito para quem ja tem um
  script configurado e so quer apontar para `/mcp`.
* **`Origin` e conferido.** O endpoint responde a `POST` de qualquer pagina que
  o navegador do usuario abrir; sem essa checagem, um site qualquer poderia
  falar com o `localhost:8000` dele (DNS rebinding). A chave ja barraria a
  chamada, mas o navegador e quem anexaria cookies e nao a chave, entao o
  cuidado e barato e vale.
"""

from __future__ import annotations

from dataclasses import dataclass
from secrets import compare_digest
from urllib.parse import urlsplit

from geo_analyzer.interface.api.errors import RATE_LIMITED, UNAUTHORIZED
from geo_analyzer.settings import Settings

BEARER_PREFIX = "bearer "
API_KEY_HEADER = "x-api-key"
AUTH_HEADER = "authorization"
ORIGIN_HEADER = "origin"

MISSING_KEY = (
    "chave do MCP ausente: envie 'Authorization: Bearer <MCP_API_KEY>' ou o header X-API-Key"
)
WRONG_KEY = "chave do MCP invalida"
FOREIGN_ORIGIN = "origem nao permitida para o endpoint MCP local"
RATE_LIMITED_MESSAGE = "limite de {limit} chamadas por minuto excedido"

LOCAL_HOSTS = frozenset({"localhost", "127.0.0.1", "::1", "[::1]"})
"""As origens que um cliente local legitimo apresenta."""


@dataclass(frozen=True, slots=True)
class Decision:
    """O veredito sobre uma requisicao, antes de ela chegar ao SDK."""

    allowed: bool
    status_code: int = 200
    code: str = ""
    message: str = ""
    retry_after_secs: int = 0

    @property
    def headers(self) -> dict[str, str]:
        if self.retry_after_secs > 0:
            return {"Retry-After": str(self.retry_after_secs)}
        return {}


ALLOWED = Decision(allowed=True)


def _refuse(status: int, code: str, message: str, *, retry_after: int = 0) -> Decision:
    return Decision(
        allowed=False,
        status_code=status,
        code=code,
        message=message,
        retry_after_secs=retry_after,
    )


def presented_key(headers: dict[str, str]) -> str | None:
    """A chave que veio na requisicao, de qualquer um dos dois headers.

    `Authorization` tem precedencia por ser o header do protocolo; um cliente
    que mande os dois com valores diferentes esta mal configurado, e escolher o
    do protocolo e o que faz o erro aparecer no lugar certo.
    """
    raw = headers.get(AUTH_HEADER, "")
    if raw.lower().startswith(BEARER_PREFIX):
        token = raw[len(BEARER_PREFIX) :].strip()
        return token or None
    alternativo = headers.get(API_KEY_HEADER, "").strip()
    return alternativo or None


def origin_allowed(origin: str) -> bool:
    """`Origin` ausente (cliente que nao e navegador) ou local."""
    if not origin or origin.lower() == "null":
        return True
    host = urlsplit(origin).hostname
    return host is not None and host.lower() in LOCAL_HOSTS


def authorize(headers: dict[str, str], *, settings: Settings) -> Decision:
    """O veredito de autenticacao, no vocabulario de erro da API (CA-015.7).

    Chave ausente e chave errada dao a mesma `401` com mensagens diferentes:
    "faltou o header" ja e visivel na propria requisicao, entao distinguir
    ajuda quem configura e nao entrega nada a quem nao tem a chave.
    """
    if not origin_allowed(headers.get(ORIGIN_HEADER, "")):
        return _refuse(403, UNAUTHORIZED, FOREIGN_ORIGIN)
    expected = settings.MCP_API_KEY.get_secret_value().strip()
    if not expected:
        # Sem chave o `/mcp` so e montado em bind de loopback (CA-023.2), e ai
        # ele segue aberto, como a API REST sem `API_KEY`: exigir uma chave que
        # o usuario nao definiu transformaria "subiu" em "subiu e recusa tudo".
        # Fora do loopback a montagem nao acontece; a recusa aqui e a rede de
        # seguranca para quem montar a rota por outro caminho.
        if settings.app_host_is_loopback:
            return ALLOWED
        return _refuse(401, UNAUTHORIZED, MISSING_KEY)
    presented = presented_key(headers)
    if presented is None:
        return _refuse(401, UNAUTHORIZED, MISSING_KEY)
    if not compare_digest(presented, expected):
        return _refuse(401, UNAUTHORIZED, WRONG_KEY)
    return ALLOWED


def rate_limited(*, limit: int, retry_after_secs: int) -> Decision:
    """A recusa por limite, com `Retry-After` como na API (CA-015.9)."""
    return _refuse(
        429,
        RATE_LIMITED,
        RATE_LIMITED_MESSAGE.format(limit=limit),
        retry_after=max(1, retry_after_secs),
    )
