"""T-002.6 — a subida do app nao depende do LLM (CA-002.3).

O engine do SQLAlchemy conecta sob demanda, entao estes testes exercitam o
lifespan sem PostgreSQL: o que esta sob teste e o gateway de LLM.
"""

from __future__ import annotations

import httpx
import respx

from geo_analyzer.main import create_app
from tests.unit.infrastructure.llm.test_openrouter import MODEL, MODELS_URL, make_settings


@respx.mock
async def test_app_sobe_e_verifica_o_modelo() -> None:
    route = respx.get(MODELS_URL).mock(
        return_value=httpx.Response(200, json={"data": [{"id": MODEL}]})
    )
    app = create_app(make_settings())

    async with app.router.lifespan_context(app):
        assert route.call_count == 1
        assert app.state.model_check.available is True
        assert app.state.llm_gateway.enabled is True


@respx.mock
async def test_chave_invalida_nao_aborta_a_subida() -> None:
    """CA-002.3: chave invalida -> log warning e o app no ar."""
    respx.get(MODELS_URL).mock(return_value=httpx.Response(401, json={"error": "invalid"}))
    app = create_app(make_settings())

    async with app.router.lifespan_context(app):
        assert app.state.model_check.available is None
        assert app.state.llm_gateway is not None


@respx.mock
async def test_sem_chave_nao_ha_verificacao() -> None:
    route = respx.get(MODELS_URL)
    app = create_app(make_settings(OPENROUTER_API_KEY=""))

    async with app.router.lifespan_context(app):
        assert route.call_count == 0
        assert app.state.model_check.checked is False
        assert app.state.llm_gateway.enabled is False


@respx.mock
async def test_lifespan_monta_os_webhooks_e_o_dispatcher() -> None:
    """SPEC-016: as rotas e o worker encontram o dispatcher ja montado.

    O engine conecta sob demanda, entao isto exercita a montagem sem banco: o
    que esta sob teste e o fio entre `open_runtime` e `app.state`.
    """
    respx.get(MODELS_URL).mock(return_value=httpx.Response(200, json={"data": [{"id": MODEL}]}))
    app = create_app(make_settings())

    assert app.state.webhook_dispatcher is None, "antes do lifespan nao ha dispatcher"

    async with app.router.lifespan_context(app):
        assert app.state.webhook_repository is not None
        assert app.state.webhook_dispatcher is not None
        assert app.state.api_rate_limiter.limit == app.state.settings.API_RATE_LIMIT
