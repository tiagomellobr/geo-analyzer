"""SPEC-016 — regras de dominio dos webhooks.

Sem rede e sem banco: tudo aqui e entidade pura. O que se verifica e a escada de
backoff da CA-016.4, a distincao entre "pausado" e "suspenso" e o parsing dos
eventos que chegam do formulario.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from geo_analyzer.domain.entities.webhook import (
    MAX_ATTEMPTS,
    RETRY_BACKOFF_SECS,
    SUBSCRIBABLE_EVENTS,
    Webhook,
    WebhookDelivery,
    WebhookEvent,
    WebhookStatus,
    backoff_for,
    events_to_values,
    new_secret,
    parse_event,
)
from geo_analyzer.domain.errors import UnknownWebhookEvent

AGORA = datetime(2026, 12, 14, 10, 0, tzinfo=UTC)


def _webhook(**ajustes: object) -> Webhook:
    base: dict[str, object] = {
        "id": "w1",
        "url": "https://receptor.exemplo.com/geo",
        "events": (WebhookEvent.JOB_COMPLETED,),
        "secret": "segredo",
    }
    base.update(ajustes)
    return Webhook(**base)  # type: ignore[arg-type]


def _delivery(**ajustes: object) -> WebhookDelivery:
    base: dict[str, object] = {
        "id": "d1",
        "webhook_id": "w1",
        "event": WebhookEvent.JOB_COMPLETED,
        "payload": {"event": "job.completed"},
    }
    base.update(ajustes)
    return WebhookDelivery(**base)  # type: ignore[arg-type]


# ------------------------------------------------------------------ eventos


def test_parse_event_aceita_os_tres_eventos_da_ca() -> None:
    for event in SUBSCRIBABLE_EVENTS:
        assert parse_event(event.value) is event


def test_parse_event_recusa_valor_desconhecido() -> None:
    with pytest.raises(UnknownWebhookEvent):
        parse_event("job.explodiu")


def test_parse_event_recusa_ping_como_assinatura() -> None:
    """CA-016.5: `ping` e so do botao de teste, nao uma assinatura do cadastro."""
    with pytest.raises(UnknownWebhookEvent):
        parse_event("ping")


def test_events_to_values_remove_duplicata_e_estabiliza_a_ordem() -> None:
    valores = events_to_values(
        [
            WebhookEvent.REGRESSION_DETECTED,
            WebhookEvent.JOB_COMPLETED,
            WebhookEvent.JOB_COMPLETED,
        ]
    )
    assert valores == ["job.completed", "regression.detected"]


def test_secret_tem_64_caracteres_hex() -> None:
    """CA-016.1: 32 bytes em hex."""
    secret = new_secret()
    assert len(secret) == 64
    assert int(secret, 16) >= 0
    assert secret != new_secret()


# ------------------------------------------------------------------ assinatura


def test_subscribes_so_o_que_foi_marcado() -> None:
    webhook = _webhook(events=(WebhookEvent.JOB_FAILED,))
    assert webhook.subscribes(WebhookEvent.JOB_FAILED)
    assert not webhook.subscribes(WebhookEvent.JOB_COMPLETED)


def test_ping_chega_mesmo_sem_estar_assinado() -> None:
    assert _webhook(events=(WebhookEvent.JOB_FAILED,)).subscribes(WebhookEvent.PING)


# ------------------------------------------------------------------ estado


def test_pausado_e_suspenso_sao_estados_diferentes() -> None:
    pausado = _webhook(active=False)
    suspenso = _webhook(status=WebhookStatus.FAILING)
    assert not pausado.receives_events
    assert not suspenso.receives_events
    assert pausado.status is WebhookStatus.ACTIVE
    assert suspenso.active is True


def test_toggle_nao_tira_de_failing() -> None:
    """Retomar nao e reativar: o problema do outro lado continua anotado."""
    suspenso = _webhook(active=False, status=WebhookStatus.FAILING, failure_count=4)
    retomado = suspenso.toggled()
    assert retomado.active is True
    assert retomado.status is WebhookStatus.FAILING
    assert not retomado.receives_events


def test_reactivated_zera_a_contagem_e_volta_a_receber() -> None:
    suspenso = _webhook(status=WebhookStatus.FAILING, failure_count=4)
    assert suspenso.reactivated().receives_events
    assert suspenso.reactivated().failure_count == 0


def test_after_failure_so_suspende_quando_a_escada_acaba() -> None:
    webhook = _webhook()
    parcial = webhook.after_failure(exhausted=False)
    assert parcial.failure_count == 1
    assert parcial.receives_events

    final = parcial.after_failure(exhausted=True)
    assert final.failure_count == 2
    assert final.status is WebhookStatus.FAILING


def test_after_success_zera_a_contagem() -> None:
    assert _webhook(failure_count=3).after_success().failure_count == 0


# ------------------------------------------------------------------ entregas


def test_backoff_segue_a_escada_de_um_cinco_e_trinta_minutos() -> None:
    assert RETRY_BACKOFF_SECS == (60.0, 300.0, 1800.0)
    assert [backoff_for(n) for n in (1, 2, 3)] == [60.0, 300.0, 1800.0]


def test_entrega_aceita_nao_marca_reenvio() -> None:
    entregue = _delivery(next_retry_at=AGORA).after_attempt(
        status_code=204, response_ms=35, error=None, now=AGORA
    )
    assert entregue.delivered
    assert entregue.next_retry_at is None
    assert entregue.attempt == 1


def test_falha_marca_o_proximo_degrau_da_escada() -> None:
    primeira = _delivery(next_retry_at=AGORA).after_attempt(
        status_code=500, response_ms=12, error="HTTP 500", now=AGORA
    )
    assert primeira.next_retry_at == AGORA + timedelta(seconds=60)

    segunda = primeira.after_attempt(
        status_code=None, response_ms=10000, error="timeout apos 10s", now=AGORA
    )
    assert segunda.next_retry_at == AGORA + timedelta(seconds=300)

    terceira = segunda.after_attempt(status_code=502, response_ms=20, error="HTTP 502", now=AGORA)
    assert terceira.next_retry_at == AGORA + timedelta(seconds=1800)


def test_quarta_falha_esgota_e_nao_remarca() -> None:
    """CA-016.4: o primeiro envio mais as tres reentregas da escada."""
    delivery = _delivery(next_retry_at=AGORA)
    for _ in range(MAX_ATTEMPTS):
        delivery = delivery.after_attempt(
            status_code=500, response_ms=5, error="HTTP 500", now=AGORA
        )
    assert delivery.attempt == MAX_ATTEMPTS == 4
    assert delivery.exhausted
    assert delivery.next_retry_at is None
    assert not delivery.pending


def test_dois_xx_qualquer_conta_como_entregue() -> None:
    for code in (200, 201, 202, 204, 299):
        assert _delivery(status_code=code).delivered
    for code in (199, 301, 400, 500):
        assert not _delivery(status_code=code).delivered
