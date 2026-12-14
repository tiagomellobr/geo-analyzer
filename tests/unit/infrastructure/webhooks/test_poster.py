"""T-016.3 — o POST da entrega, com `respx` no lugar da rede.

O que se verifica: os cabecalhos da CA-016.3, o corpo que sai byte a byte, o
timeout de 10s da CA-016.4 e o tratamento de resposta fora da faixa 2xx.
"""

from __future__ import annotations

import httpx
import pytest
import respx

from geo_analyzer.domain.entities.webhook import DELIVERY_TIMEOUT_SECS, SIGNATURE_HEADER
from geo_analyzer.infrastructure.webhooks.poster import CONTENT_TYPE, HttpxWebhookPoster

DESTINO = "https://receptor.exemplo.com/geo"
CORPO = b'{"event":"job.completed"}'
ASSINATURA = "sha256=abc123"


@pytest.fixture
async def poster() -> HttpxWebhookPoster:
    return HttpxWebhookPoster()


@respx.mock
async def test_envia_corpo_bruto_e_cabecalhos_da_assinatura(
    poster: HttpxWebhookPoster,
) -> None:
    rota = respx.post(DESTINO).mock(return_value=httpx.Response(204))

    outcome = await poster.post(DESTINO, body=CORPO, signature=ASSINATURA)

    assert outcome.accepted
    assert outcome.status_code == 204
    assert outcome.error is None
    assert outcome.response_ms is not None and outcome.response_ms >= 0

    pedido = rota.calls.last.request
    assert pedido.content == CORPO, "o corpo nao pode ser reserializado: o HMAC e dele"
    assert pedido.headers[SIGNATURE_HEADER] == ASSINATURA
    assert pedido.headers["content-type"] == CONTENT_TYPE
    await poster.aclose()


@respx.mock
async def test_resposta_nao_2xx_vira_erro_legivel(poster: HttpxWebhookPoster) -> None:
    respx.post(DESTINO).mock(return_value=httpx.Response(500))

    outcome = await poster.post(DESTINO, body=CORPO, signature=ASSINATURA)

    assert not outcome.accepted
    assert outcome.status_code == 500
    assert outcome.error == "HTTP 500"
    await poster.aclose()


@respx.mock
async def test_timeout_nao_levanta_e_explica_o_motivo(
    poster: HttpxWebhookPoster,
) -> None:
    """CA-016.4: timeout de 10s conta como falha, nao como excecao."""
    respx.post(DESTINO).mock(side_effect=httpx.ReadTimeout("demorou"))

    outcome = await poster.post(DESTINO, body=CORPO, signature=ASSINATURA)

    assert outcome.status_code is None
    assert outcome.error is not None and "timeout" in outcome.error
    assert not outcome.accepted
    await poster.aclose()


@respx.mock
async def test_erro_de_conexao_tambem_volta_como_resultado(
    poster: HttpxWebhookPoster,
) -> None:
    respx.post(DESTINO).mock(side_effect=httpx.ConnectError("recusada"))

    outcome = await poster.post(DESTINO, body=CORPO, signature=ASSINATURA)

    assert outcome.status_code is None
    assert outcome.error is not None and "ConnectError" in outcome.error
    await poster.aclose()


@respx.mock
async def test_redirecionamento_nao_e_seguido(poster: HttpxWebhookPoster) -> None:
    """Um 301 para outro host entregaria o corpo assinado a quem ninguem cadastrou."""
    respx.post(DESTINO).mock(
        return_value=httpx.Response(301, headers={"Location": "https://outro.exemplo.com/"})
    )
    outro = respx.post("https://outro.exemplo.com/").mock(return_value=httpx.Response(200))

    outcome = await poster.post(DESTINO, body=CORPO, signature=ASSINATURA)

    assert outcome.status_code == 301
    assert not outcome.accepted
    assert not outro.called
    await poster.aclose()


async def test_timeout_default_e_o_de_dez_segundos_da_ca() -> None:
    poster = HttpxWebhookPoster()
    timeout = poster._client.timeout  # noqa: SLF001 - o teste confere a configuracao
    assert timeout.read == pytest.approx(DELIVERY_TIMEOUT_SECS)
    assert timeout.connect == pytest.approx(DELIVERY_TIMEOUT_SECS)
    await poster.aclose()


async def test_cliente_emprestado_nao_e_fechado_pelo_poster() -> None:
    """Quem passou o cliente continua dono dele: o lifespan fecha o seu."""
    client = httpx.AsyncClient()
    await HttpxWebhookPoster(client=client).aclose()
    assert not client.is_closed
    await client.aclose()
