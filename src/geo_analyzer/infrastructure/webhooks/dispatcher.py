"""Dispatcher de webhooks (T-016.3, T-016.4).

Duas metades, de proposito:

- `enqueue_event` grava uma entrega pendente por webhook assinante e volta. E
  so isso que o fim de um job faz — um INSERT rapido. Um receptor lento ou fora
  do ar nao atrasa a analise (CA-016.2), e um worker que cai entre o fim do job
  e o envio nao perde o evento, porque ele ja esta no banco;
- `flush` assume as entregas vencidas e envia cada uma, gravando status, tempo
  de resposta e o proximo horario de reenvio. Roda no laco do worker, em task
  separada, e e por ela que os reenvios da CA-016.4 sobrevivem a um restart.

A assinatura (CA-016.3) e calculada sobre os mesmos bytes que vao no corpo:
`serialize` produz o JSON uma vez, e tanto o HMAC quanto o POST usam esse
resultado. Serializar duas vezes — uma para assinar, outra para enviar — seria
o jeito mais facil de publicar uma assinatura que nao confere.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import logging
import uuid
from collections.abc import Mapping
from datetime import UTC, datetime
from typing import Any

from geo_analyzer.domain.entities.webhook import (
    MAX_ATTEMPTS,
    Webhook,
    WebhookDelivery,
    WebhookEvent,
)
from geo_analyzer.domain.ports.repositories import WebhookRepository
from geo_analyzer.domain.ports.webhooks import WebhookPoster

logger = logging.getLogger(__name__)

CLAIM_BATCH = 50
"""Entregas assumidas por varredura. Teto para nao segurar a transacao."""


def serialize(payload: Mapping[str, Any]) -> bytes:
    """Corpo canonico da entrega.

    `sort_keys` e separadores fixos: o receptor pode recalcular o HMAC sobre os
    bytes que recebeu, e um reenvio da mesma entrega tem de produzir exatamente
    o mesmo corpo e a mesma assinatura.
    """
    return json.dumps(
        dict(payload), ensure_ascii=False, sort_keys=True, separators=(",", ":")
    ).encode("utf-8")


def sign(body: bytes, *, secret: str) -> str:
    """`sha256=<hex>` do HMAC-SHA256 do corpo bruto (CA-016.3)."""
    digest = hmac.new(secret.encode("utf-8"), body, hashlib.sha256).hexdigest()
    return f"sha256={digest}"


class WebhookDispatcher:
    """Enfileira eventos e entrega o que estiver vencido."""

    def __init__(
        self,
        *,
        webhooks: WebhookRepository,
        poster: WebhookPoster,
    ) -> None:
        self._webhooks = webhooks
        self._poster = poster

    # ------------------------------------------------------------- enfileirar

    async def enqueue_event(self, event: WebhookEvent, payload: Mapping[str, Any]) -> int:
        """Grava uma entrega pendente por assinante do evento; quantas foram.

        Nunca levanta: notificacao e um efeito colateral do job, e a CA-016.2
        pede que ela nao bloqueie o worker — muito menos que o reprove. O mesmo
        principio do resumo de IA da Fase 4.
        """
        try:
            alvos = await self._webhooks.for_event(event)
        except Exception:
            logger.exception("falha ao consultar webhooks do evento %s", event.value)
            return 0
        enfileiradas = 0
        for webhook in alvos:
            try:
                await self._webhooks.enqueue(_pending(webhook, event, payload))
                enfileiradas += 1
            except Exception:
                logger.exception(
                    "falha ao enfileirar %s para o webhook %s", event.value, webhook.id
                )
        if enfileiradas:
            logger.info("webhooks: %s entrega(s) de %s enfileirada(s)", enfileiradas, event.value)
        return enfileiradas

    # ------------------------------------------------------------- entregar

    async def flush(self) -> int:
        """Envia as entregas vencidas; quantas foram tentadas.

        Sequencial de proposito: a fila de notificacao de um app local tem
        poucas linhas, e enviar em paralelo so somaria conexoes simultaneas a um
        receptor que ja pode estar em dificuldade.
        """
        try:
            devidas = await self._webhooks.claim_due(limit=CLAIM_BATCH)
        except Exception:
            logger.exception("falha ao assumir entregas de webhook vencidas")
            return 0
        for delivery in devidas:
            try:
                await self._attempt(delivery)
            except Exception:
                logger.exception("falha ao entregar o webhook %s", delivery.webhook_id)
        return len(devidas)

    async def send_now(
        self, webhook: Webhook, event: WebhookEvent, payload: Mapping[str, Any]
    ) -> WebhookDelivery:
        """Entrega **agora**, sem passar pela fila, e devolve o registro.

        E o botao "testar" da CA-016.5: quem clicou esta olhando a tela e
        espera o resultado daquele clique. Como todo envio, fica registrado em
        `webhook_deliveries`.
        """
        delivery = await self._webhooks.enqueue(_pending(webhook, event, payload))
        return await self._attempt(delivery, webhook=webhook)

    async def _attempt(
        self, delivery: WebhookDelivery, *, webhook: Webhook | None = None
    ) -> WebhookDelivery:
        """Um envio: assina, posta, grava o resultado e ajusta o webhook."""
        target = webhook or await self._webhooks.get(delivery.webhook_id)
        if target is None:
            # Webhook excluido entre o enfileiramento e o envio. A entrega
            # tambem ja caiu por CASCADE; nao ha nada a gravar.
            return delivery
        body = serialize(delivery.payload)
        outcome = await self._poster.post(
            target.url, body=body, signature=sign(body, secret=target.secret)
        )
        gravada = await self._webhooks.record_attempt(
            delivery.after_attempt(
                status_code=outcome.status_code,
                response_ms=outcome.response_ms,
                error=outcome.error,
                now=_now(),
            )
        )
        await self._update_health(target, gravada)
        return gravada

    async def _update_health(self, webhook: Webhook, delivery: WebhookDelivery) -> None:
        """Sucesso zera a contagem; esgotamento suspende o envio (CA-016.4).

        O `ping` do botao "testar" conta como qualquer outro envio: um endpoint
        que responde ao teste esta de fato no ar, e um que nao responde esta de
        fato fora. O que o sucesso **nao** faz e tirar o webhook de `failing`:
        a CA pede reativacao manual, e o teste existe justamente para dizer ao
        usuario que ja da para clicar nela.
        """
        if delivery.delivered:
            if webhook.failure_count:
                await self._webhooks.save(webhook.after_success())
            return
        esgotou = delivery.attempt >= MAX_ATTEMPTS
        atualizado = webhook.after_failure(exhausted=esgotou)
        await self._webhooks.save(atualizado)
        if esgotou:
            logger.warning(
                "webhook %s suspenso apos %s tentativa(s) sem sucesso: %s",
                webhook.id,
                delivery.attempt,
                delivery.error or f"HTTP {delivery.status_code}",
            )


def _pending(webhook: Webhook, event: WebhookEvent, payload: Mapping[str, Any]) -> WebhookDelivery:
    """Entrega ainda sem envio, marcada para sair na proxima varredura."""
    return WebhookDelivery(
        id=str(uuid.uuid4()),
        webhook_id=webhook.id,
        event=event,
        payload=dict(payload),
        next_retry_at=_now(),
    )


def _now() -> datetime:
    return datetime.now(UTC)
