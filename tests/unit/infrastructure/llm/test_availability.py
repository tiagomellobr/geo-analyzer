"""T-002.6 — verificacao do modelo na subida (CA-002.3)."""

from __future__ import annotations

import logging

import httpx
import pytest
import respx

from geo_analyzer.infrastructure.llm.availability import check_model
from geo_analyzer.infrastructure.llm.openrouter import OpenRouterGateway
from tests.unit.infrastructure.llm.test_openrouter import MODEL, MODELS_URL, make_settings


@respx.mock
async def test_modelo_disponivel() -> None:
    respx.get(MODELS_URL).mock(return_value=httpx.Response(200, json={"data": [{"id": MODEL}]}))
    gateway = OpenRouterGateway(make_settings())

    check = await check_model(gateway)
    await gateway.aclose()

    assert check.checked is True
    assert check.available is True
    assert check.usable is True


@respx.mock
async def test_modelo_indisponivel_gera_warning_sem_abortar(
    caplog: pytest.LogCaptureFixture,
) -> None:
    respx.get(MODELS_URL).mock(
        return_value=httpx.Response(200, json={"data": [{"id": "outro/modelo"}]})
    )
    gateway = OpenRouterGateway(make_settings())

    with caplog.at_level(logging.WARNING):
        check = await check_model(gateway)
    await gateway.aclose()

    assert check.available is False
    assert check.usable is False
    assert MODEL in check.detail
    assert any(r.levelno == logging.WARNING for r in caplog.records)


@respx.mock
async def test_chave_invalida_gera_warning_e_nao_condena_o_modelo(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """CA-002.3: chave invalida e `warning`; o app sobe."""
    respx.get(MODELS_URL).mock(return_value=httpx.Response(401, json={"error": "invalid"}))
    gateway = OpenRouterGateway(make_settings())

    with caplog.at_level(logging.WARNING):
        check = await check_model(gateway)
    await gateway.aclose()

    assert check.checked is True
    assert check.available is None  # a verificacao falhou, nao o modelo
    assert check.usable is True
    assert any(r.levelno == logging.WARNING for r in caplog.records)


@respx.mock
async def test_sem_chave_nada_e_perguntado() -> None:
    route = respx.get(MODELS_URL)
    gateway = OpenRouterGateway(make_settings(OPENROUTER_API_KEY=""))

    check = await check_model(gateway)
    await gateway.aclose()

    assert route.call_count == 0
    assert check.checked is False
    assert check.usable is False
    assert "OPENROUTER_API_KEY" in check.detail


@respx.mock
async def test_openrouter_fora_do_ar_nao_derruba_a_verificacao() -> None:
    respx.get(MODELS_URL).mock(side_effect=httpx.ConnectError("sem rota"))
    gateway = OpenRouterGateway(make_settings())

    check = await check_model(gateway)
    await gateway.aclose()

    assert check.available is None
    assert check.usable is True
