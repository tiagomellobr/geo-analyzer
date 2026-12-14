"""T-002.3 — cache de inferencias (CA-002.5).

O criterio de conclusao e medido onde importa: contagem de requisicoes HTTP.
"""

from __future__ import annotations

import json
from typing import Any

import httpx
import pytest
import respx

from geo_analyzer.domain.entities.criterion import CriterionName
from geo_analyzer.domain.ports.llm import LlmEvaluation, LlmUnavailable
from geo_analyzer.infrastructure.llm.cache import (
    CachedLlmGateway,
    InMemoryLlmCacheStore,
    LlmCacheKey,
    hash_url,
)
from geo_analyzer.infrastructure.llm.factory import build_llm_gateway
from tests.unit.infrastructure.llm.test_openrouter import CHAT_URL, chat_reply, make_settings

URL = "https://exemplo.com/artigo"
CONTENT = "Um texto qualquer para avaliar."


async def evaluate(gateway: Any, criterion: CriterionName | None = None) -> LlmEvaluation:
    return await gateway.evaluate_criterion(
        criterion=criterion or CriterionName.FLUENCY_OPTIMIZATION,
        page_url=URL,
        content_excerpt=CONTENT,
    )


@respx.mock
async def test_segunda_chamada_identica_nao_gera_request() -> None:
    """CA-002.5: cache hit retorna sem chamar a API."""
    route = respx.post(CHAT_URL).mock(return_value=httpx.Response(200, json=chat_reply(66)))
    http_gateway, cached = build_llm_gateway(make_settings())

    first = await evaluate(cached)
    second = await evaluate(cached)
    await http_gateway.aclose()

    assert route.call_count == 1
    assert first == second
    assert second.score == 66.0


@respx.mock
async def test_criterio_diferente_e_chave_diferente() -> None:
    route = respx.post(CHAT_URL).mock(return_value=httpx.Response(200, json=chat_reply()))
    http_gateway, cached = build_llm_gateway(make_settings())

    await evaluate(cached, CriterionName.FLUENCY_OPTIMIZATION)
    await evaluate(cached, CriterionName.TECHNICAL_TERMS)
    await http_gateway.aclose()

    assert route.call_count == 2


@respx.mock
async def test_conteudo_alterado_invalida_o_cache() -> None:
    route = respx.post(CHAT_URL).mock(return_value=httpx.Response(200, json=chat_reply()))
    http_gateway, cached = build_llm_gateway(make_settings())

    await evaluate(cached)
    await cached.evaluate_criterion(
        criterion=CriterionName.FLUENCY_OPTIMIZATION,
        page_url=URL,
        content_excerpt="O autor reescreveu a pagina inteira.",
    )
    await http_gateway.aclose()

    assert route.call_count == 2


@respx.mock
async def test_modelo_diferente_invalida_o_cache() -> None:
    respx.post(CHAT_URL).mock(return_value=httpx.Response(200, json=chat_reply()))
    store = InMemoryLlmCacheStore()
    http_a, _ = build_llm_gateway(make_settings())
    gateway_a = CachedLlmGateway(http_a, store, model="modelo/a", max_content_chars=500)
    gateway_b = CachedLlmGateway(http_a, store, model="modelo/b", max_content_chars=500)

    await evaluate(gateway_a)
    await evaluate(gateway_b)
    await http_a.aclose()

    assert len(store) == 2


@respx.mock
async def test_cache_desabilitado_nao_le_mas_grava() -> None:
    """CA-002.5: `LLM_CACHE_ENABLED=false` desativa apenas a leitura."""
    route = respx.post(CHAT_URL).mock(return_value=httpx.Response(200, json=chat_reply()))
    store = InMemoryLlmCacheStore()
    http_gateway = build_llm_gateway(make_settings())[0]
    cached = CachedLlmGateway(
        http_gateway, store, model="m", max_content_chars=500, read_enabled=False
    )

    await evaluate(cached)
    await evaluate(cached)
    await http_gateway.aclose()

    assert route.call_count == 2
    assert len(store) == 1


@respx.mock
async def test_falha_do_llm_nao_e_cacheada() -> None:
    route = respx.post(CHAT_URL).mock(return_value=httpx.Response(500))
    store = InMemoryLlmCacheStore()
    http_gateway = build_llm_gateway(make_settings())[0]
    cached = CachedLlmGateway(http_gateway, store, model="m", max_content_chars=500)

    with pytest.raises(LlmUnavailable):
        await evaluate(cached)
    await http_gateway.aclose()

    assert len(store) == 0
    assert route.call_count == 3  # a falha retentou; nada entrou no cache


@respx.mock
async def test_entrada_corrompida_e_reavaliada() -> None:
    """Cache quebrado nao pode quebrar a analise: no pior caso, chama a API."""
    route = respx.post(CHAT_URL).mock(return_value=httpx.Response(200, json=chat_reply(40)))
    store = InMemoryLlmCacheStore()
    http_gateway = build_llm_gateway(make_settings())[0]
    cached = CachedLlmGateway(http_gateway, store, model="m", max_content_chars=500)

    await evaluate(cached)  # popula
    key = next(iter(store._entries))  # noqa: SLF001 - inspecao deliberada no teste
    store._entries[key] = {"score": "nao e numero"}  # noqa: SLF001

    evaluation = await evaluate(cached)
    await http_gateway.aclose()

    assert evaluation.score == 40.0
    assert route.call_count == 2


class BrokenStore:
    """Store que falha em tudo: o gateway deve ignorar e seguir."""

    async def get(self, key: LlmCacheKey) -> dict[str, object] | None:
        raise RuntimeError("banco fora do ar")

    async def put(self, key: LlmCacheKey, response: Any) -> None:
        raise RuntimeError("banco fora do ar")


@respx.mock
async def test_store_quebrado_nao_impede_a_avaliacao() -> None:
    respx.post(CHAT_URL).mock(return_value=httpx.Response(200, json=chat_reply(90)))
    http_gateway = build_llm_gateway(make_settings())[0]
    cached = CachedLlmGateway(http_gateway, BrokenStore(), model="m", max_content_chars=500)

    evaluation = await evaluate(cached)
    await http_gateway.aclose()

    assert evaluation.score == 90.0


def test_hash_url_e_estavel_e_nao_guarda_a_url() -> None:
    assert hash_url(URL) == hash_url(f"  {URL}  ")
    assert hash_url(URL) != hash_url("https://exemplo.com/outro")
    assert "exemplo.com" not in hash_url(URL)
    assert len(hash_url(URL)) == 64


@respx.mock
async def test_resumo_nao_passa_pelo_cache() -> None:
    route = respx.post(CHAT_URL).mock(
        return_value=httpx.Response(200, json={"choices": [{"message": {"content": "Resumo."}}]})
    )
    http_gateway, cached = build_llm_gateway(make_settings())

    for _ in range(2):
        await cached.summarize_page(page_url=URL, title="t", scores={})
    await http_gateway.aclose()

    assert route.call_count == 2
    assert json.loads(route.calls[0].request.content)["model"]


@respx.mock
async def test_reescrita_nao_passa_pelo_cache() -> None:
    """CA-008.2 — gerar de novo tem de gerar de novo, nao servir a anterior."""
    route = respx.post(CHAT_URL).mock(
        return_value=httpx.Response(
            200,
            json={"choices": [{"message": {"content": '{"before": "a b", "after": "c d"}'}}]},
        )
    )
    http_gateway, cached = build_llm_gateway(make_settings())

    for _ in range(2):
        await cached.suggest_rewrite(
            criterion=CriterionName.CITE_SOURCES,
            page_url=URL,
            content_excerpt="a b",
        )
    await http_gateway.aclose()

    assert route.call_count == 2
