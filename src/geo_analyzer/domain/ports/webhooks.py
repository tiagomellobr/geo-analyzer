"""Porta de envio de webhooks (SPEC-016).

O dominio declara o que precisa — entregar um corpo assinado em uma URL e saber
como foi —, e a infraestrutura implementa com httpx. Separar assim e o que
permite testar o dispatcher (escada de backoff, assinatura, suspensao) sem rede.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol


@dataclass(frozen=True, slots=True)
class PostOutcome:
    """Como terminou um POST de entrega.

    `status_code` e `None` quando nao houve resposta (timeout, DNS, conexao
    recusada); `error` explica o motivo. Os dois campos nunca faltam juntos: ou
    o receptor respondeu, ou ha um erro escrito.
    """

    status_code: int | None = None
    response_ms: int | None = None
    error: str | None = None

    @property
    def accepted(self) -> bool:
        """Qualquer 2xx conta como aceito (CA-016.4)."""
        return self.status_code is not None and 200 <= self.status_code < 300


class WebhookPoster(Protocol):
    """Entrega um corpo ja serializado e ja assinado."""

    async def post(self, url: str, *, body: bytes, signature: str) -> PostOutcome:
        """POST com timeout de `DELIVERY_TIMEOUT_SECS`. Nunca levanta.

        `body` vai como esta: a assinatura da CA-016.3 e do corpo **bruto**, e
        reserializar o JSON aqui invalidaria o HMAC que o receptor recalcula.
        """
        ...
