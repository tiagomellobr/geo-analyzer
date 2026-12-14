"""T-016.3 e T-016.4 — dispatcher: assinatura, fila e reenvio.

Sem rede: o `StubPoster` responde o que o teste combinou. O que se verifica e a
CA-016.3 (assinatura recalculavel sobre o corpo bruto), a CA-016.2 (so os
assinantes recebem) e a CA-016.4 (escada de reenvio e suspensao).
"""

from __future__ import annotations

import hashlib
import hmac
import json
from datetime import UTC, datetime, timedelta

from geo_analyzer.domain.entities.webhook import (
    MAX_ATTEMPTS,
    SIGNATURE_HEADER,
    WebhookEvent,
    WebhookStatus,
)
from geo_analyzer.domain.ports.webhooks import PostOutcome
from geo_analyzer.infrastructure.webhooks.dispatcher import (
    WebhookDispatcher,
    serialize,
    sign,
)
from tests.doubles import InMemoryWebhookRepository, StubPoster, webhook_fixture

PAYLOAD = {"event": "job.completed", "job_id": "j1", "geo_score_avg": 72.4}
FALHA = PostOutcome(status_code=500, response_ms=12, error="HTTP 500")
TIMEOUT = PostOutcome(status_code=None, response_ms=10000, error="timeout apos 10s")
SUCESSO = PostOutcome(status_code=204, response_ms=31)


def _dispatcher(repo: InMemoryWebhookRepository, poster: StubPoster) -> WebhookDispatcher:
    return WebhookDispatcher(webhooks=repo, poster=poster)


# ------------------------------------------------------------------ assinatura


def test_assinatura_e_recalculavel_pelo_receptor() -> None:
    """CA-016.3: o receptor valida refazendo o HMAC do corpo que recebeu."""
    body = serialize(PAYLOAD)
    assinatura = sign(body, secret="segredo-de-teste")

    esperado = hmac.new(b"segredo-de-teste", body, hashlib.sha256).hexdigest()
    assert assinatura == f"sha256={esperado}"


def test_header_da_assinatura_e_o_da_spec() -> None:
    assert SIGNATURE_HEADER == "X-GEO-Signature"


def test_corpo_serializado_e_estavel_entre_reenvios() -> None:
    """Reenvio tem de produzir os mesmos bytes, ou a assinatura muda sozinha."""
    assert serialize(PAYLOAD) == serialize(dict(reversed(list(PAYLOAD.items()))))
    assert json.loads(serialize(PAYLOAD)) == PAYLOAD


# ------------------------------------------------------------------ enfileirar


async def test_enqueue_grava_uma_entrega_por_assinante() -> None:
    repo = InMemoryWebhookRepository()
    await repo.add(webhook_fixture(webhook_id="w1"))
    await repo.add(webhook_fixture(webhook_id="w2", events=(WebhookEvent.JOB_FAILED,)))
    poster = StubPoster(SUCESSO)

    enfileiradas = await _dispatcher(repo, poster).enqueue_event(
        WebhookEvent.JOB_COMPLETED, PAYLOAD
    )

    assert enfileiradas == 1
    assert [item.webhook_id for item in repo.deliveries.values()] == ["w1"]
    assert poster.calls == [], "enfileirar nao envia: quem envia e o laco do worker"


async def test_webhook_pausado_ou_suspenso_nao_recebe() -> None:
    """CA-016.5 e CA-016.4: os dois estados tiram o endpoint da fila."""
    repo = InMemoryWebhookRepository()
    await repo.add(webhook_fixture(webhook_id="pausado", active=False))
    await repo.add(webhook_fixture(webhook_id="suspenso", status=WebhookStatus.FAILING))

    assert (
        await _dispatcher(repo, StubPoster()).enqueue_event(WebhookEvent.JOB_COMPLETED, PAYLOAD)
        == 0
    )
    assert repo.deliveries == {}


# ------------------------------------------------------------------ entregar


async def test_flush_envia_o_corpo_assinado_para_a_url_cadastrada() -> None:
    """CA-016.2 + CA-016.3 ponta a ponta."""
    repo = InMemoryWebhookRepository()
    webhook = await repo.add(webhook_fixture())
    poster = StubPoster(SUCESSO)
    dispatcher = _dispatcher(repo, poster)
    await dispatcher.enqueue_event(WebhookEvent.JOB_COMPLETED, PAYLOAD)

    tentadas = await dispatcher.flush()

    assert tentadas == 1
    url, body, assinatura = poster.calls[0]
    assert url == webhook.url
    assert json.loads(body) == PAYLOAD
    assert assinatura == sign(body, secret=webhook.secret)

    entrega = next(iter(repo.deliveries.values()))
    assert entrega.delivered
    assert entrega.status_code == 204
    assert entrega.response_ms == 31
    assert entrega.attempt == 1
    assert not entrega.pending


async def test_flush_vazio_nao_envia_nada() -> None:
    repo = InMemoryWebhookRepository()
    poster = StubPoster(SUCESSO)
    assert await _dispatcher(repo, poster).flush() == 0
    assert poster.calls == []


async def test_entrega_assumida_nao_sai_duas_vezes_na_mesma_rodada() -> None:
    """O claim zera `next_retry_at`: uma segunda varredura nao a reencontra."""
    repo = InMemoryWebhookRepository()
    await repo.add(webhook_fixture())
    poster = StubPoster(SUCESSO)
    dispatcher = _dispatcher(repo, poster)
    await dispatcher.enqueue_event(WebhookEvent.JOB_COMPLETED, PAYLOAD)

    await dispatcher.flush()
    await dispatcher.flush()

    assert len(poster.calls) == 1


# ------------------------------------------------------------------ reenvio


async def test_falha_marca_reenvio_em_um_minuto_e_nao_suspende() -> None:
    repo = InMemoryWebhookRepository()
    await repo.add(webhook_fixture())
    dispatcher = _dispatcher(repo, StubPoster(FALHA))
    await dispatcher.enqueue_event(WebhookEvent.JOB_COMPLETED, PAYLOAD)
    antes = datetime.now(UTC)

    await dispatcher.flush()

    entrega = next(iter(repo.deliveries.values()))
    assert entrega.attempt == 1
    assert entrega.pending
    assert entrega.next_retry_at is not None
    assert timedelta(seconds=55) <= entrega.next_retry_at - antes <= timedelta(seconds=65)
    assert repo.webhooks["w1"].receives_events, "uma falha nao suspende o endpoint"
    assert repo.webhooks["w1"].failure_count == 1


async def test_quatro_falhas_suspendem_o_webhook_e_param_o_envio() -> None:
    """CA-016.4: esgotada a escada, `status='failing'` e nada mais sai."""
    repo = InMemoryWebhookRepository()
    await repo.add(webhook_fixture())
    poster = StubPoster(FALHA, TIMEOUT, FALHA, FALHA)
    dispatcher = _dispatcher(repo, poster)
    await dispatcher.enqueue_event(WebhookEvent.JOB_COMPLETED, PAYLOAD)

    for _ in range(MAX_ATTEMPTS):
        await _force_due(repo)
        await dispatcher.flush()

    entrega = next(iter(repo.deliveries.values()))
    assert entrega.attempt == MAX_ATTEMPTS
    assert entrega.exhausted
    assert not entrega.pending
    assert repo.webhooks["w1"].status is WebhookStatus.FAILING

    # Envio suspenso: um evento novo nem chega a ser enfileirado.
    assert await dispatcher.enqueue_event(WebhookEvent.JOB_COMPLETED, PAYLOAD) == 0


async def test_sucesso_depois_de_falha_zera_a_contagem() -> None:
    repo = InMemoryWebhookRepository()
    await repo.add(webhook_fixture())
    dispatcher = _dispatcher(repo, StubPoster(FALHA, SUCESSO))
    await dispatcher.enqueue_event(WebhookEvent.JOB_COMPLETED, PAYLOAD)

    await dispatcher.flush()
    await _force_due(repo)
    await dispatcher.flush()

    assert repo.webhooks["w1"].failure_count == 0
    assert repo.webhooks["w1"].status is WebhookStatus.ACTIVE
    entrega = next(iter(repo.deliveries.values()))
    assert entrega.delivered
    assert entrega.attempt == 2


async def test_reenvio_repete_exatamente_o_mesmo_corpo() -> None:
    """Payload gravado, nao recalculado: o receptor recebe o evento original."""
    repo = InMemoryWebhookRepository()
    await repo.add(webhook_fixture())
    poster = StubPoster(FALHA, SUCESSO)
    dispatcher = _dispatcher(repo, poster)
    await dispatcher.enqueue_event(WebhookEvent.JOB_COMPLETED, PAYLOAD)

    await dispatcher.flush()
    await _force_due(repo)
    await dispatcher.flush()

    assert poster.bodies[0] == poster.bodies[1]


# ------------------------------------------------------------------ teste manual


async def test_send_now_entrega_na_hora_mesmo_sem_assinatura_do_evento() -> None:
    """CA-016.5: o `ping` valida a configuracao de qualquer webhook."""
    repo = InMemoryWebhookRepository()
    webhook = await repo.add(webhook_fixture(events=(WebhookEvent.JOB_FAILED,), active=False))
    poster = StubPoster(SUCESSO)

    entrega = await _dispatcher(repo, poster).send_now(
        webhook, WebhookEvent.PING, {"event": "ping"}
    )

    assert len(poster.calls) == 1
    assert entrega.delivered
    assert entrega.event is WebhookEvent.PING
    assert (await repo.list_deliveries(webhook.id))[0].id == entrega.id


async def test_ping_que_falha_tambem_conta_para_a_suspensao() -> None:
    repo = InMemoryWebhookRepository()
    webhook = await repo.add(webhook_fixture())
    await _dispatcher(repo, StubPoster(FALHA)).send_now(
        webhook, WebhookEvent.PING, {"event": "ping"}
    )
    assert repo.webhooks["w1"].failure_count == 1


async def test_ping_bem_sucedido_nao_reativa_sozinho_um_webhook_suspenso() -> None:
    """CA-016.4: a saida de `failing` e manual; o teste so mostra que da para sair."""
    repo = InMemoryWebhookRepository()
    webhook = await repo.add(webhook_fixture(status=WebhookStatus.FAILING, failure_count=4))
    await _dispatcher(repo, StubPoster(SUCESSO)).send_now(
        webhook, WebhookEvent.PING, {"event": "ping"}
    )

    atual = repo.webhooks["w1"]
    assert atual.status is WebhookStatus.FAILING
    assert atual.failure_count == 0
    assert not atual.receives_events


async def _force_due(repo: InMemoryWebhookRepository) -> None:
    """Antecipa o reenvio marcado, para nao esperar um minuto no teste."""
    import dataclasses

    for key, delivery in list(repo.deliveries.items()):
        if delivery.pending:
            repo.deliveries[key] = dataclasses.replace(delivery, next_retry_at=datetime.now(UTC))
