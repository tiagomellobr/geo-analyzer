"""Entrega HTTP de um webhook (CA-016.3, CA-016.4).

A unica responsabilidade e: fazer o POST com timeout de 10s, medir quanto
demorou e devolver o resultado sem levantar. Toda a politica — quem recebe o
que, quando reenviar, quando suspender — fica no dispatcher.
"""

from __future__ import annotations

import logging
import time

import httpx

from geo_analyzer.domain.entities.webhook import DELIVERY_TIMEOUT_SECS, SIGNATURE_HEADER
from geo_analyzer.domain.ports.webhooks import PostOutcome

logger = logging.getLogger(__name__)

CONTENT_TYPE = "application/json"
USER_AGENT = "GEOAnalyzer-Webhook/1.0"


class HttpxWebhookPoster:
    """Implementa `WebhookPoster` sobre httpx."""

    def __init__(
        self,
        *,
        client: httpx.AsyncClient | None = None,
        timeout: float = DELIVERY_TIMEOUT_SECS,
    ) -> None:
        self._owns_client = client is None
        self._client = client or httpx.AsyncClient(timeout=httpx.Timeout(timeout))

    async def post(self, url: str, *, body: bytes, signature: str) -> PostOutcome:
        """POST do corpo bruto, assinado. Nunca levanta.

        `content=body` e nao `json=`: a assinatura da CA-016.3 cobre exatamente
        estes bytes, e deixar o httpx reserializar mudaria separadores e ordem,
        quebrando o HMAC que o receptor recalcula.

        Redirecionamento nao e seguido: um `301` para outro host entregaria o
        corpo assinado a um endereco que o usuario nao cadastrou. O `3xx` e
        registrado como resposta nao aceita, e a UI mostra o status.
        """
        started = time.perf_counter()
        try:
            response = await self._client.post(
                url,
                content=body,
                headers={
                    "Content-Type": CONTENT_TYPE,
                    "User-Agent": USER_AGENT,
                    SIGNATURE_HEADER: signature,
                },
                follow_redirects=False,
            )
        except httpx.TimeoutException:
            return PostOutcome(
                response_ms=_elapsed_ms(started),
                error=f"timeout apos {DELIVERY_TIMEOUT_SECS:.0f}s",
            )
        except httpx.HTTPError as exc:
            return PostOutcome(
                response_ms=_elapsed_ms(started),
                error=f"{exc.__class__.__name__}: {exc}",
            )
        outcome = PostOutcome(
            status_code=response.status_code,
            response_ms=_elapsed_ms(started),
            error=None if 200 <= response.status_code < 300 else f"HTTP {response.status_code}",
        )
        return outcome

    async def aclose(self) -> None:
        if self._owns_client:
            await self._client.aclose()


def _elapsed_ms(started: float) -> int:
    return max(0, round((time.perf_counter() - started) * 1000))
