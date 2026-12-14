"""Webhooks de notificacao e suas entregas (SPEC-016).

Um webhook e um endereco que o usuario cadastrou para ser avisado quando um job
termina. A regra central vive em `WebhookDelivery`: cada tentativa de entrega e
um registro, e o proximo horario de reenvio sai de uma escada de backoff fixa.

Leitura da CA-016.4 adotada aqui: "ate 3 tentativas com backoff 1min -> 5min ->
30min" sao as tres **reentregas** que seguem o primeiro envio, e "3 falhas
consecutivas" sao essas mesmas tres. A escada tem exatamente tres degraus; le-la
como duas reentregas deixaria o degrau de 30 minutos sem uso nenhum, e le-la
como tres envios no total nunca chegaria nele.
"""

from __future__ import annotations

import secrets
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta
from enum import StrEnum
from typing import Any

from geo_analyzer.domain.errors import UnknownWebhookEvent

SECRET_BYTES = 32
"""32 bytes hex de segredo por webhook (CA-016.1)."""

DELIVERY_TIMEOUT_SECS = 10.0
"""Timeout de cada POST de entrega (CA-016.4)."""

RETRY_BACKOFF_SECS: tuple[float, ...] = (60.0, 300.0, 1800.0)
"""Espera antes de cada reentrega: 1min, 5min, 30min (CA-016.4)."""

MAX_ATTEMPTS = len(RETRY_BACKOFF_SECS) + 1
"""Envios por entrega: o primeiro mais as tres reentregas da escada."""

SIGNATURE_HEADER = "X-GEO-Signature"
"""Header da assinatura HMAC-SHA256 do corpo bruto (CA-016.3)."""

DELIVERY_HISTORY = 20
"""Tentativas exibidas na listagem de entregas (CA-016.6)."""

RETENTION_DAYS = 30
"""Retencao das entregas; a poda e da SPEC-021."""


class WebhookEvent(StrEnum):
    """Eventos que um webhook pode assinar (CA-016.1).

    `PING` nao e assinavel: ele existe so para o botao "testar" (CA-016.5) e e
    enviado a um webhook qualquer que seja a lista de eventos dele — testar a
    configuracao de um endpoint que so quer `job.failed` nao pode exigir que o
    usuario reprovoque uma falha.
    """

    JOB_COMPLETED = "job.completed"
    JOB_FAILED = "job.failed"
    REGRESSION_DETECTED = "regression.detected"
    PING = "ping"


SUBSCRIBABLE_EVENTS: tuple[WebhookEvent, ...] = (
    WebhookEvent.JOB_COMPLETED,
    WebhookEvent.JOB_FAILED,
    WebhookEvent.REGRESSION_DETECTED,
)
"""Os tres eventos que a CA-016.1 oferece no cadastro, nesta ordem."""

EVENT_LABELS: Mapping[WebhookEvent, str] = {
    WebhookEvent.JOB_COMPLETED: "analise concluida",
    WebhookEvent.JOB_FAILED: "analise falhou",
    WebhookEvent.REGRESSION_DETECTED: "regressao detectada",
    WebhookEvent.PING: "teste de configuracao",
}


class WebhookStatus(StrEnum):
    """Saude do endpoint (CA-016.4)."""

    ACTIVE = "active"
    FAILING = "failing"
    """Tres reentregas falharam: o envio fica suspenso ate reativacao manual."""


def parse_event(raw: str) -> WebhookEvent:
    """Converte o valor do formulario, ou levanta `UnknownWebhookEvent`.

    O `<input type=checkbox>` nao garante nada: o POST pode vir de um script.
    `ping` e recusado como assinatura, pela razao descrita em `WebhookEvent`.
    """
    try:
        event = WebhookEvent(raw.strip().lower())
    except ValueError as exc:
        aceitos = ", ".join(item.value for item in SUBSCRIBABLE_EVENTS)
        raise UnknownWebhookEvent(f"evento invalido: use {aceitos}") from exc
    if event not in SUBSCRIBABLE_EVENTS:
        aceitos = ", ".join(item.value for item in SUBSCRIBABLE_EVENTS)
        raise UnknownWebhookEvent(f"evento invalido: use {aceitos}")
    return event


def new_secret() -> str:
    """Segredo de 32 bytes em hex, exibido uma unica vez (CA-016.1)."""
    return secrets.token_hex(SECRET_BYTES)


@dataclass(frozen=True, slots=True)
class Webhook:
    """Um endpoint cadastrado. Imutavel: as transicoes devolvem copias."""

    id: str
    url: str
    events: tuple[WebhookEvent, ...]
    secret: str
    active: bool = True
    status: WebhookStatus = WebhookStatus.ACTIVE
    failure_count: int = 0
    """Envios que falharam em sequencia; zerado por qualquer entrega bem-sucedida."""
    created_at: datetime | None = None

    @property
    def receives_events(self) -> bool:
        """Recebe eventos agora? (CA-016.4, CA-016.5)

        Dois jeitos de nao receber: desativado pelo usuario (`active=False`) ou
        suspenso por falha (`status=failing`). Sao estados diferentes de
        proposito — o primeiro e uma escolha e o segundo e um problema, e a UI
        precisa dizer qual dos dois esta acontecendo.
        """
        return self.active and self.status is WebhookStatus.ACTIVE

    def subscribes(self, event: WebhookEvent) -> bool:
        """Assina este evento? `ping` sempre (CA-016.5)."""
        return event is WebhookEvent.PING or event in self.events

    def toggled(self) -> Webhook:
        """Alterna `active` (CA-016.5).

        Nao mexe em `status`: reativar um endpoint que esta `failing` e outra
        acao, com outro botao, porque ela afirma que o problema do lado de la
        foi resolvido.
        """
        return replace(self, active=not self.active)

    def reactivated(self) -> Webhook:
        """Tira o webhook de `failing` e zera a contagem (CA-016.4)."""
        return replace(self, status=WebhookStatus.ACTIVE, failure_count=0)

    def after_success(self) -> Webhook:
        """Entrega aceita: a contagem de falhas recomeca.

        Nao tira de `failing`: a CA-016.4 diz que o envio fica suspenso ate
        **reativacao manual**, e um `ping` bem-sucedido religar o endpoint
        sozinho apagaria o aviso que o usuario ainda nao leu. O que ele faz e
        mostrar, na lista de entregas, que o outro lado voltou — e e com essa
        informacao que o botao "Reativar" e clicado.
        """
        return replace(self, failure_count=0)

    def after_failure(self, *, exhausted: bool) -> Webhook:
        """Envio recusado. `exhausted` = a escada de reentregas acabou.

        So o esgotamento suspende o envio: suspender no primeiro erro faria uma
        indisponibilidade de um minuto no receptor custar todos os eventos
        seguintes ate alguem reparar e clicar em "reativar".
        """
        failures = self.failure_count + 1
        status = WebhookStatus.FAILING if exhausted else self.status
        return replace(self, failure_count=failures, status=status)


@dataclass(frozen=True, slots=True)
class WebhookDelivery:
    """Uma tentativa de entrega de um evento a um webhook (CA-016.6).

    `next_retry_at` e o relogio da entrega: preenchido significa "ainda ha
    reenvio marcado para este instante", e `None` significa que a entrega
    acabou — por sucesso ou por esgotamento. E essa coluna, no banco, que faz os
    reenvios sobreviverem a um restart do worker.
    """

    id: str
    webhook_id: str
    event: WebhookEvent
    payload: Mapping[str, Any] = field(default_factory=dict)
    status_code: int | None = None
    response_ms: int | None = None
    error: str | None = None
    attempt: int = 0
    """Envios ja feitos. 0 = enfileirada e ainda nao enviada."""
    next_retry_at: datetime | None = None
    created_at: datetime | None = None

    @property
    def delivered(self) -> bool:
        """O receptor aceitou? Qualquer 2xx conta (CA-016.4)."""
        return self.status_code is not None and 200 <= self.status_code < 300

    @property
    def pending(self) -> bool:
        """Ainda ha envio marcado para esta entrega?"""
        return self.next_retry_at is not None

    @property
    def exhausted(self) -> bool:
        """Gastou os envios sem ser aceita."""
        return not self.delivered and self.attempt >= MAX_ATTEMPTS

    def after_attempt(
        self,
        *,
        status_code: int | None,
        response_ms: int | None,
        error: str | None,
        now: datetime,
    ) -> WebhookDelivery:
        """Registra o resultado de um envio e marca o proximo, se houver.

        Sucesso e esgotamento zeram `next_retry_at`: nos dois casos nao ha mais
        nada a fazer com esta entrega, e deixar um horario gravado faria o laco
        de reenvio reencontra-la para sempre.
        """
        attempt = self.attempt + 1
        attempted = replace(
            self,
            attempt=attempt,
            status_code=status_code,
            response_ms=response_ms,
            error=error,
            next_retry_at=None,
        )
        if attempted.delivered or attempt >= MAX_ATTEMPTS:
            return attempted
        return replace(attempted, next_retry_at=now + timedelta(seconds=backoff_for(attempt)))


def backoff_for(attempt: int) -> float:
    """Segundos de espera depois do `attempt`-esimo envio falho (CA-016.4).

    `attempt` e 1-based: depois do primeiro envio espera-se 1 minuto. Alem da
    escada, devolve o ultimo degrau — defensivo, porque quem chama ja checou o
    esgotamento.
    """
    index = min(max(attempt, 1), len(RETRY_BACKOFF_SECS)) - 1
    return RETRY_BACKOFF_SECS[index]


def events_to_values(events: Sequence[WebhookEvent]) -> list[str]:
    """Lista de eventos pronta para o JSONB, sem duplicatas e em ordem estavel."""
    seen = {event for event in events}
    return [event.value for event in SUBSCRIBABLE_EVENTS if event in seen]
