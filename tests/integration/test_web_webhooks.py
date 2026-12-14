"""T-016.2 e T-016.5 — as telas de webhook.

Sem banco e sem rede: repositorio em memoria e dispatcher dublado. O que se
verifica e a borda — o segredo exibido uma unica vez (CA-016.1), os botoes de
ativar/testar (CA-016.5) e a listagem de entregas (CA-016.6).
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Mapping
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from geo_analyzer.domain.entities.webhook import (
    MAX_ATTEMPTS,
    Webhook,
    WebhookDelivery,
    WebhookEvent,
    WebhookStatus,
)
from geo_analyzer.interface.deps import (
    get_webhook_dispatcher,
    get_webhook_repository,
)
from geo_analyzer.main import create_app
from geo_analyzer.settings import Settings
from tests.doubles import InMemoryWebhookRepository, webhook_fixture

DESTINO = "https://automacao.exemplo.com/geo"


class SpyDispatcher:
    """Registra o `send_now` do botao "testar", sem rede."""

    def __init__(self, repo: InMemoryWebhookRepository) -> None:
        self._repo = repo
        self.sent: list[tuple[str, WebhookEvent, dict[str, Any]]] = []

    async def send_now(
        self, webhook: Webhook, event: WebhookEvent, payload: Mapping[str, Any]
    ) -> WebhookDelivery:
        self.sent.append((webhook.id, event, dict(payload)))
        delivery = WebhookDelivery(
            id=f"d{len(self.sent)}",
            webhook_id=webhook.id,
            event=event,
            payload=dict(payload),
            status_code=204,
            response_ms=18,
            attempt=1,
            created_at=datetime.now(UTC),
        )
        return await self._repo.record_attempt(delivery)


@pytest.fixture
def webhooks() -> InMemoryWebhookRepository:
    return InMemoryWebhookRepository()


@pytest.fixture
def dispatcher(webhooks: InMemoryWebhookRepository) -> SpyDispatcher:
    return SpyDispatcher(webhooks)


@pytest.fixture
def hooks_app(webhooks: InMemoryWebhookRepository, dispatcher: SpyDispatcher) -> FastAPI:
    app = create_app(
        Settings(
            DATABASE_URL="postgresql+asyncpg://geo:geo@127.0.0.1:5433/geo_test",
            _env_file=None,  # type: ignore[call-arg]
        )
    )
    app.dependency_overrides[get_webhook_repository] = lambda: webhooks
    app.dependency_overrides[get_webhook_dispatcher] = lambda: dispatcher
    return app


@pytest.fixture
async def web(hooks_app: FastAPI) -> AsyncIterator[AsyncClient]:
    transport = ASGITransport(app=hooks_app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        yield client


# ------------------------------------------------------------------ cadastro


async def test_tela_lista_os_tres_eventos_da_ca(web: AsyncClient) -> None:
    corpo = (await web.get("/settings/webhooks")).text
    for event in ("job.completed", "job.failed", "regression.detected"):
        assert event in corpo
    assert "ping" not in corpo, "`ping` nao e assinavel no cadastro"


async def test_cadastro_grava_url_normalizada_e_eventos(
    web: AsyncClient, webhooks: InMemoryWebhookRepository
) -> None:
    """CA-016.1."""
    response = await web.post(
        "/settings/webhooks",
        data={"url": "automacao.exemplo.com/geo", "events": ["job.completed", "job.failed"]},
    )

    assert response.status_code == 303
    webhook = next(iter(webhooks.webhooks.values()))
    assert webhook.url == DESTINO
    assert webhook.events == (WebhookEvent.JOB_COMPLETED, WebhookEvent.JOB_FAILED)
    assert webhook.active is True
    assert webhook.status is WebhookStatus.ACTIVE


async def test_segredo_de_32_bytes_aparece_uma_unica_vez(
    web: AsyncClient, webhooks: InMemoryWebhookRepository
) -> None:
    """CA-016.1: recarregar a pagina nao reexibe o segredo."""
    await web.post("/settings/webhooks", data={"url": DESTINO, "events": ["job.completed"]})
    segredo = next(iter(webhooks.webhooks.values())).secret
    assert len(segredo) == 64

    primeira = (await web.get("/settings/webhooks")).text
    segunda = (await web.get("/settings/webhooks")).text

    assert segredo in primeira
    assert 'id="new-secret"' in primeira
    assert segredo not in segunda
    assert 'id="new-secret"' not in segunda


async def test_cadastro_sem_evento_e_recusado(
    web: AsyncClient, webhooks: InMemoryWebhookRepository
) -> None:
    response = await web.post("/settings/webhooks", data={"url": DESTINO})

    assert response.status_code == 400
    assert 'id="webhook-error"' in response.text
    assert webhooks.webhooks == {}


async def test_cadastro_com_evento_invalido_e_recusado(
    web: AsyncClient, webhooks: InMemoryWebhookRepository
) -> None:
    response = await web.post(
        "/settings/webhooks", data={"url": DESTINO, "events": ["job.explodiu"]}
    )
    assert response.status_code == 400
    assert webhooks.webhooks == {}


async def test_cadastro_com_url_invalida_e_recusado(
    web: AsyncClient, webhooks: InMemoryWebhookRepository
) -> None:
    response = await web.post(
        "/settings/webhooks", data={"url": "ftp://x", "events": ["job.completed"]}
    )
    assert response.status_code == 400
    assert webhooks.webhooks == {}


async def test_receptor_local_e_aceito(
    web: AsyncClient, webhooks: InMemoryWebhookRepository
) -> None:
    """O destino e um script do proprio usuario: `127.0.0.1` e o caso comum."""
    response = await web.post(
        "/settings/webhooks",
        data={"url": "http://127.0.0.1:9000/hook", "events": ["job.completed"]},
    )

    assert response.status_code == 303
    assert next(iter(webhooks.webhooks.values())).url == "http://127.0.0.1:9000/hook"


# ------------------------------------------------------------------ estado


async def test_toggle_alterna_active(web: AsyncClient, webhooks: InMemoryWebhookRepository) -> None:
    """CA-016.5."""
    await webhooks.add(webhook_fixture())

    await web.post("/settings/webhooks/w1/toggle")
    assert webhooks.webhooks["w1"].active is False

    await web.post("/settings/webhooks/w1/toggle")
    assert webhooks.webhooks["w1"].active is True


async def test_toggle_de_webhook_inexistente_da_404(web: AsyncClient) -> None:
    assert (await web.post("/settings/webhooks/nada/toggle")).status_code == 404


async def test_exclusao_remove_o_webhook_e_as_entregas(
    web: AsyncClient, webhooks: InMemoryWebhookRepository
) -> None:
    await webhooks.add(webhook_fixture())
    await webhooks.enqueue(
        WebhookDelivery(id="d1", webhook_id="w1", event=WebhookEvent.JOB_COMPLETED)
    )

    response = await web.post("/settings/webhooks/w1/delete")

    assert response.status_code == 303
    assert webhooks.webhooks == {}
    assert webhooks.deliveries == {}


async def test_exclusao_de_webhook_inexistente_da_404(web: AsyncClient) -> None:
    assert (await web.post("/settings/webhooks/nada/delete")).status_code == 404


async def test_reativar_tira_de_failing(
    web: AsyncClient, webhooks: InMemoryWebhookRepository
) -> None:
    """CA-016.4: a saida da suspensao e manual."""
    await webhooks.add(webhook_fixture(status=WebhookStatus.FAILING, failure_count=4))

    response = await web.post("/settings/webhooks/w1/reactivate")

    assert response.status_code == 303
    assert webhooks.webhooks["w1"].receives_events
    assert webhooks.webhooks["w1"].failure_count == 0


# ------------------------------------------------------------------ teste manual


async def test_botao_testar_envia_ping_sintetico(
    web: AsyncClient, webhooks: InMemoryWebhookRepository, dispatcher: SpyDispatcher
) -> None:
    """CA-016.5."""
    await webhooks.add(webhook_fixture())

    response = await web.post("/settings/webhooks/w1/test")

    assert response.status_code == 303
    assert response.headers["location"] == "/settings/webhooks/w1/deliveries"
    webhook_id, event, payload = dispatcher.sent[0]
    assert webhook_id == "w1"
    assert event is WebhookEvent.PING
    assert payload["event"] == "ping"
    assert payload["webhook_id"] == "w1"
    assert "timestamp" in payload


async def test_testar_funciona_com_webhook_suspenso(
    web: AsyncClient, webhooks: InMemoryWebhookRepository, dispatcher: SpyDispatcher
) -> None:
    """E assim que se confere se o outro lado voltou, antes de reativar."""
    await webhooks.add(webhook_fixture(active=False, status=WebhookStatus.FAILING))

    assert (await web.post("/settings/webhooks/w1/test")).status_code == 303
    assert dispatcher.sent[0][1] is WebhookEvent.PING


async def test_testar_webhook_inexistente_da_404(web: AsyncClient) -> None:
    assert (await web.post("/settings/webhooks/nada/test")).status_code == 404


# ------------------------------------------------------------------ entregas


async def test_listagem_mostra_as_ultimas_vinte_tentativas(
    web: AsyncClient, webhooks: InMemoryWebhookRepository
) -> None:
    """CA-016.6."""
    await webhooks.add(webhook_fixture())
    agora = datetime.now(UTC)
    for n in range(25):
        await webhooks.enqueue(
            WebhookDelivery(
                id=f"d{n:02d}",
                webhook_id="w1",
                event=WebhookEvent.JOB_COMPLETED,
                status_code=204,
                response_ms=10 + n,
                attempt=1,
                created_at=agora + timedelta(seconds=n),
            )
        )

    corpo = (await web.get("/settings/webhooks/w1/deliveries")).text

    assert corpo.count('data-delivery="') == 20
    assert 'data-delivery="d24"' in corpo
    assert 'data-delivery="d04"' not in corpo
    assert "34 ms" in corpo


async def test_listagem_mostra_status_tempo_e_tentativa(
    web: AsyncClient, webhooks: InMemoryWebhookRepository
) -> None:
    await webhooks.add(webhook_fixture())
    await webhooks.enqueue(
        WebhookDelivery(
            id="d1",
            webhook_id="w1",
            event=WebhookEvent.REGRESSION_DETECTED,
            status_code=500,
            response_ms=240,
            error="HTTP 500",
            attempt=2,
            next_retry_at=datetime.now(UTC) + timedelta(minutes=5),
            created_at=datetime.now(UTC),
        )
    )

    corpo = (await web.get("/settings/webhooks/w1/deliveries")).text

    assert "regression.detected" in corpo
    assert "500" in corpo
    assert "240 ms" in corpo
    assert f"2/{MAX_ATTEMPTS}" in corpo
    assert "reenvio marcado" in corpo


async def test_webhook_suspenso_mostra_aviso_e_botao_de_reativar(
    web: AsyncClient, webhooks: InMemoryWebhookRepository
) -> None:
    """CA-016.4: aviso na UI enquanto o envio esta suspenso."""
    await webhooks.add(webhook_fixture(status=WebhookStatus.FAILING, failure_count=4))

    corpo = (await web.get("/settings/webhooks/w1/deliveries")).text

    assert 'id="webhook-failing"' in corpo
    assert "/settings/webhooks/w1/reactivate" in corpo


async def test_webhook_saudavel_nao_mostra_o_aviso(
    web: AsyncClient, webhooks: InMemoryWebhookRepository
) -> None:
    await webhooks.add(webhook_fixture())
    assert 'id="webhook-failing"' not in (await web.get("/settings/webhooks/w1/deliveries")).text


async def test_lista_marca_suspenso_e_pausado_de_formas_diferentes(
    web: AsyncClient, webhooks: InMemoryWebhookRepository
) -> None:
    await webhooks.add(webhook_fixture(webhook_id="suspenso", status=WebhookStatus.FAILING))
    await webhooks.add(webhook_fixture(webhook_id="pausado", active=False))

    corpo = (await web.get("/settings/webhooks")).text

    assert 'data-status="failing"' in corpo
    assert "suspenso por falha" in corpo
    assert "pausado" in corpo


async def test_entregas_de_webhook_inexistente_da_404(web: AsyncClient) -> None:
    assert (await web.get("/settings/webhooks/nada/deliveries")).status_code == 404


async def test_navbar_leva_para_webhooks_e_para_a_api(web: AsyncClient) -> None:
    """T-015.8: o link "API" na navbar."""
    corpo = (await web.get("/settings/webhooks")).text
    assert 'href="/settings/webhooks"' in corpo
    assert 'href="/api/docs"' in corpo
