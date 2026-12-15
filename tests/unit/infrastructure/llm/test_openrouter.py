"""T-002.1 e T-002.4 — OpenRouterGateway (CA-002.1, CA-002.6, CA-002.7).

Nenhum teste toca a rede: todo trafego passa por `respx`. Nenhum teste dorme: o
`sleep` do gateway e injetado e so registra os atrasos pedidos.
"""

from __future__ import annotations

import asyncio
import json
from typing import Any

import httpx
import pytest
import respx

from geo_analyzer.domain.entities.criterion import CriterionName
from geo_analyzer.domain.ports.llm import LlmUnavailable
from geo_analyzer.infrastructure.llm.openrouter import OpenRouterGateway
from geo_analyzer.settings import Settings

BASE_URL = "https://openrouter.test/api/v1"
CHAT_URL = f"{BASE_URL}/chat/completions"
MODELS_URL = f"{BASE_URL}/models"
MODEL = "google/gemini-2.0-flash-001"


def make_settings(**overrides: Any) -> Settings:
    values: dict[str, Any] = {
        "DATABASE_URL": "postgresql+asyncpg://u:p@localhost:5432/db",
        "OPENROUTER_API_KEY": "sk-test-123",
        "OPENROUTER_BASE_URL": BASE_URL,
        "OPENROUTER_MODEL": MODEL,
        "OPENROUTER_APP_URL": "http://localhost:8000",
        "LLM_TIMEOUT_SECS": 7,
        "LLM_CONCURRENCY": 2,
        "LLM_MAX_CONTENT_CHARS": 500,
        "RUN_EMBEDDED_WORKER": False,
    }
    values.update(overrides)
    return Settings(_env_file=None, **values)  # type: ignore[call-arg]


class Sleeps:
    """Substitui `asyncio.sleep`: registra o atraso em vez de esperar."""

    def __init__(self) -> None:
        self.delays: list[float] = []

    async def __call__(self, delay: float) -> None:
        self.delays.append(delay)


def chat_reply(score: float = 80, recommendation: str = "Mantenha o ritmo.") -> dict[str, Any]:
    body = json.dumps({"score": score, "recommendation": recommendation})
    return {"choices": [{"message": {"role": "assistant", "content": body}}]}


async def evaluate(gateway: OpenRouterGateway, content: str = "Um texto qualquer.") -> Any:
    return await gateway.evaluate_criterion(
        criterion=CriterionName.FLUENCY_OPTIMIZATION,
        page_url="https://exemplo.com/artigo",
        content_excerpt=content,
    )


@respx.mock
async def test_requisicao_segue_a_ca_002_1() -> None:
    route = respx.post(CHAT_URL).mock(return_value=httpx.Response(200, json=chat_reply(73)))
    gateway = OpenRouterGateway(make_settings(), sleep=Sleeps())

    evaluation = await evaluate(gateway)
    await gateway.aclose()

    assert evaluation.score == 73.0
    assert evaluation.recommendation == "Mantenha o ritmo."

    request = route.calls[0].request
    assert request.headers["Authorization"] == "Bearer sk-test-123"
    assert request.headers["Content-Type"] == "application/json"
    assert request.headers["HTTP-Referer"] == "http://localhost:8000"
    assert request.headers["X-Title"] == "GEO Analyzer"

    payload = json.loads(request.content)
    assert payload["model"] == MODEL
    assert payload["response_format"] == {"type": "json_object"}
    assert [m["role"] for m in payload["messages"]] == ["system", "user"]


@respx.mock
async def test_conteudo_truncado_no_limite_configurado() -> None:
    route = respx.post(CHAT_URL).mock(return_value=httpx.Response(200, json=chat_reply()))
    gateway = OpenRouterGateway(make_settings(LLM_MAX_CONTENT_CHARS=50), sleep=Sleeps())

    await evaluate(gateway, "b" * 5000)
    await gateway.aclose()

    user_message = json.loads(route.calls[0].request.content)["messages"][1]["content"]
    assert "b" * 50 in user_message
    assert "b" * 51 not in user_message


@respx.mock
async def test_json_invalido_vira_llm_unavailable() -> None:
    respx.post(CHAT_URL).mock(
        return_value=httpx.Response(
            200, json={"choices": [{"message": {"content": "nao sei avaliar"}}]}
        )
    )
    gateway = OpenRouterGateway(make_settings(), sleep=Sleeps())

    with pytest.raises(LlmUnavailable):
        await evaluate(gateway)
    await gateway.aclose()


@respx.mock
async def test_resposta_sem_choices_vira_llm_unavailable() -> None:
    respx.post(CHAT_URL).mock(return_value=httpx.Response(200, json={"id": "x"}))
    gateway = OpenRouterGateway(make_settings(), sleep=Sleeps())

    with pytest.raises(LlmUnavailable):
        await evaluate(gateway)
    await gateway.aclose()


@respx.mock
async def test_429_depois_200_tem_sucesso_com_backoff() -> None:
    """CA-002.6: ate 2 retentativas com backoff de 2s e 8s."""
    route = respx.post(CHAT_URL).mock(
        side_effect=[
            httpx.Response(429, json={"error": {"message": "rate limited"}}),
            httpx.Response(200, json=chat_reply(64)),
        ]
    )
    sleeps = Sleeps()
    gateway = OpenRouterGateway(make_settings(), sleep=sleeps)

    evaluation = await evaluate(gateway)
    await gateway.aclose()

    assert evaluation.score == 64.0
    assert route.call_count == 2
    assert sleeps.delays == [2.0]


@respx.mock
async def test_retry_after_substitui_o_backoff() -> None:
    route = respx.post(CHAT_URL).mock(
        side_effect=[
            httpx.Response(429, headers={"Retry-After": "5"}),
            httpx.Response(200, json=chat_reply()),
        ]
    )
    sleeps = Sleeps()
    gateway = OpenRouterGateway(make_settings(), sleep=sleeps)

    await evaluate(gateway)
    await gateway.aclose()

    assert route.call_count == 2
    assert sleeps.delays == [5.0]


@respx.mock
async def test_retry_after_absurdo_e_limitado_a_30s() -> None:
    respx.post(CHAT_URL).mock(
        side_effect=[
            httpx.Response(503, headers={"Retry-After": "3600"}),
            httpx.Response(200, json=chat_reply()),
        ]
    )
    sleeps = Sleeps()
    gateway = OpenRouterGateway(make_settings(), sleep=sleeps)

    await evaluate(gateway)
    await gateway.aclose()

    assert sleeps.delays == [30.0]


@respx.mock
async def test_tres_falhas_esgotam_as_tentativas() -> None:
    route = respx.post(CHAT_URL).mock(return_value=httpx.Response(500))
    sleeps = Sleeps()
    gateway = OpenRouterGateway(make_settings(), sleep=sleeps)

    with pytest.raises(LlmUnavailable, match="retentativas"):
        await evaluate(gateway)
    await gateway.aclose()

    assert route.call_count == 3  # 1 tentativa + 2 retentativas
    assert sleeps.delays == [2.0, 8.0]


@respx.mock
async def test_401_nao_e_retentado() -> None:
    """Chave invalida nao melhora com espera: falha na primeira."""
    route = respx.post(CHAT_URL).mock(
        return_value=httpx.Response(401, json={"error": {"message": "invalid key"}})
    )
    sleeps = Sleeps()
    gateway = OpenRouterGateway(make_settings(), sleep=sleeps)

    with pytest.raises(LlmUnavailable, match="invalid key"):
        await evaluate(gateway)
    await gateway.aclose()

    assert route.call_count == 1
    assert sleeps.delays == []


@respx.mock
async def test_timeout_cai_no_fallback_sem_retentar() -> None:
    """CA-002.6: o timeout por inferencia e o limite; quem chama usa a heuristica."""
    route = respx.post(CHAT_URL).mock(side_effect=httpx.ReadTimeout("timeout"))
    sleeps = Sleeps()
    gateway = OpenRouterGateway(make_settings(), sleep=sleeps)

    with pytest.raises(LlmUnavailable, match="timeout de 7s"):
        await evaluate(gateway)
    await gateway.aclose()

    assert route.call_count == 1
    assert sleeps.delays == []


@respx.mock
async def test_erro_de_rede_vira_llm_unavailable() -> None:
    respx.post(CHAT_URL).mock(side_effect=httpx.ConnectError("sem rota"))
    gateway = OpenRouterGateway(make_settings(), sleep=Sleeps())

    with pytest.raises(LlmUnavailable, match="falha de rede"):
        await evaluate(gateway)
    await gateway.aclose()


@respx.mock
async def test_modelo_sem_response_format_repete_sem_o_campo() -> None:
    """CA-002.1: sem suporte a `response_format`, o parser le o JSON do texto."""
    route = respx.post(CHAT_URL).mock(
        side_effect=[
            httpx.Response(400, json={"error": {"message": "response_format is not supported"}}),
            httpx.Response(
                200,
                json={
                    "choices": [
                        {
                            "message": {
                                "content": 'Avaliei: {"score": 55, '
                                '"recommendation": "Encurte as frases."}'
                            }
                        }
                    ]
                },
            ),
            httpx.Response(200, json=chat_reply()),
        ]
    )
    sleeps = Sleeps()
    gateway = OpenRouterGateway(make_settings(), sleep=sleeps)

    evaluation = await evaluate(gateway)

    assert evaluation.score == 55.0
    assert route.call_count == 2
    assert "response_format" in json.loads(route.calls[0].request.content)
    assert "response_format" not in json.loads(route.calls[1].request.content)
    assert sleeps.delays == []  # nao e retry: e a mesma tentativa sem o campo

    # A segunda chamada ja sai sem o campo: a recusa e lembrada.
    await evaluate(gateway)
    await gateway.aclose()
    assert "response_format" not in json.loads(route.calls[2].request.content)


@respx.mock
async def test_criterio_sem_rubrica_nao_chama_a_api() -> None:
    route = respx.post(CHAT_URL)
    gateway = OpenRouterGateway(make_settings(), sleep=Sleeps())

    with pytest.raises(LlmUnavailable, match="rubrica"):
        await gateway.evaluate_criterion(
            criterion=CriterionName.QUOTATION_ADDITION,
            page_url="https://exemplo.com/a",
            content_excerpt="texto",
        )
    await gateway.aclose()

    assert route.call_count == 0


@respx.mock
async def test_concorrencia_limitada_por_llm_concurrency() -> None:
    """CA-002.7: no maximo LLM_CONCURRENCY inferencias simultaneas."""
    inflight = 0
    peak = 0

    async def handler(request: httpx.Request) -> httpx.Response:
        nonlocal inflight, peak
        inflight += 1
        peak = max(peak, inflight)
        await asyncio.sleep(0)  # cede o loop, dando chance de haver concorrencia
        inflight -= 1
        return httpx.Response(200, json=chat_reply())

    respx.post(CHAT_URL).mock(side_effect=handler)
    gateway = OpenRouterGateway(make_settings(LLM_CONCURRENCY=2), sleep=Sleeps())

    await asyncio.gather(*(evaluate(gateway) for _ in range(8)))
    await gateway.aclose()

    assert peak <= 2


@respx.mock
async def test_sem_chave_o_gateway_se_declara_desabilitado() -> None:
    gateway = OpenRouterGateway(make_settings(OPENROUTER_API_KEY=""), sleep=Sleeps())

    assert gateway.enabled is False
    await gateway.aclose()


@respx.mock
async def test_list_models() -> None:
    respx.get(MODELS_URL).mock(
        return_value=httpx.Response(200, json={"data": [{"id": MODEL}, {"id": "outro/modelo"}]})
    )
    gateway = OpenRouterGateway(make_settings(), sleep=Sleeps())

    models = await gateway.list_models()
    await gateway.aclose()

    assert models == (MODEL, "outro/modelo")


@respx.mock
async def test_list_models_com_falha_vira_llm_unavailable() -> None:
    respx.get(MODELS_URL).mock(return_value=httpx.Response(401, text="nope"))
    gateway = OpenRouterGateway(make_settings(), sleep=Sleeps())

    with pytest.raises(LlmUnavailable):
        await gateway.list_models()
    await gateway.aclose()


@respx.mock
async def test_summarize_page() -> None:
    respx.post(CHAT_URL).mock(
        return_value=httpx.Response(
            200, json={"choices": [{"message": {"content": "A pagina cita poucas fontes."}}]}
        )
    )
    gateway = OpenRouterGateway(make_settings(), sleep=Sleeps())

    summary = await gateway.summarize_page(
        page_url="https://exemplo.com/a",
        title="Artigo",
        scores={CriterionName.CITE_SOURCES: 20.0},
    )
    await gateway.aclose()

    assert summary == "A pagina cita poucas fontes."


@respx.mock
async def test_suggest_rewrite() -> None:
    """T-008.4 — o gateway devolve o par antes/depois ja parseado."""
    respx.post(CHAT_URL).mock(
        return_value=httpx.Response(
            200,
            json={
                "choices": [
                    {"message": {"content": '{"before": "Frase antiga.", "after": "Frase nova."}'}}
                ]
            },
        )
    )
    gateway = OpenRouterGateway(make_settings(), sleep=Sleeps())

    draft = await gateway.suggest_rewrite(
        criterion=CriterionName.CITE_SOURCES,
        page_url="https://exemplo.com/a",
        content_excerpt="Frase antiga.",
    )
    await gateway.aclose()

    assert (draft.before, draft.after) == ("Frase antiga.", "Frase nova.")


@respx.mock
async def test_suggest_rewrite_manda_o_reforco_na_re_solicitacao() -> None:
    """CA-008.5 — a segunda chamada leva o prompt reforcado."""
    route = respx.post(CHAT_URL).mock(
        return_value=httpx.Response(
            200,
            json={"choices": [{"message": {"content": '{"before": "a b", "after": "c d"}'}}]},
        )
    )
    gateway = OpenRouterGateway(make_settings(), sleep=Sleeps())

    await gateway.suggest_rewrite(
        criterion=CriterionName.CITE_SOURCES,
        page_url="https://exemplo.com/a",
        content_excerpt="a b",
        retry=True,
    )
    await gateway.aclose()

    enviado = json.loads(route.calls[0].request.content)
    assert "RECUSADA" in enviado["messages"][1]["content"]


async def test_suggest_rewrite_recusa_criterio_sem_objetivo() -> None:
    gateway = OpenRouterGateway(make_settings(), sleep=Sleeps())

    with pytest.raises(LlmUnavailable):
        await gateway.suggest_rewrite(
            criterion=CriterionName.CONTENT_STRUCTURE,
            page_url="https://exemplo.com/a",
            content_excerpt="x",
        )
    await gateway.aclose()


# ---------------------------------------------------------- simulacao (SPEC-022)


@respx.mock
async def test_generate_answer_manda_temperatura_e_le_texto_livre() -> None:
    """CA-022.2: a temperatura da simulacao viaja no payload; a resposta e texto."""
    route = respx.post(CHAT_URL).mock(
        return_value=httpx.Response(
            200, json={"choices": [{"message": {"content": "O plano X é bom [1]."}}]}
        )
    )
    gateway = OpenRouterGateway(make_settings(), sleep=Sleeps())

    resposta = await gateway.generate_answer(
        query="qual o melhor plano?", sources=["fonte um", "fonte dois"], temperature=0.7
    )
    await gateway.aclose()

    assert resposta == "O plano X é bom [1]."
    payload = json.loads(route.calls[0].request.content)
    assert payload["temperature"] == 0.7
    assert payload["model"] == MODEL
    # Texto livre, nao JSON: a resposta e o objeto de medida.
    assert "response_format" not in payload
    user = payload["messages"][1]["content"]
    assert "<source 1>" in user and "<source 2>" in user


@respx.mock
async def test_generate_answer_sem_fontes_nem_chama_a_api() -> None:
    route = respx.post(CHAT_URL)
    gateway = OpenRouterGateway(make_settings(), sleep=Sleeps())

    with pytest.raises(LlmUnavailable):
        await gateway.generate_answer(query="q", sources=[], temperature=0.7)
    await gateway.aclose()

    assert route.call_count == 0


@respx.mock
async def test_generate_answer_vazia_e_indisponibilidade() -> None:
    respx.post(CHAT_URL).mock(
        return_value=httpx.Response(200, json={"choices": [{"message": {"content": "   "}}]})
    )
    gateway = OpenRouterGateway(make_settings(), sleep=Sleeps())

    with pytest.raises(LlmUnavailable, match="vazio|conteudo textual"):
        await gateway.generate_answer(query="q", sources=["fonte"], temperature=0.7)
    await gateway.aclose()


@respx.mock
async def test_judge_rubric_usa_o_modelo_juiz_e_json_mode() -> None:
    """CA-022.5: `SIM_JUDGE_MODEL` julga; a nota chega truncada na faixa 1-5."""
    route = respx.post(CHAT_URL).mock(
        return_value=httpx.Response(
            200,
            json={"choices": [{"message": {"content": '{"score": 9, "rationale": "ótima"}'}}]},
        )
    )
    gateway = OpenRouterGateway(make_settings(SIM_JUDGE_MODEL="juiz/forte"), sleep=Sleeps())

    nota = await gateway.judge_rubric(
        metric="relevance",
        query="pergunta",
        answer="resposta [1]",
        source_text="texto da fonte",
        source_marker="[1]",
    )
    await gateway.aclose()

    assert nota.value == 5.0  # 9 truncado para o teto da escala (CA-022.5)
    assert nota.rationale == "ótima"
    payload = json.loads(route.calls[0].request.content)
    assert payload["model"] == "juiz/forte"
    assert payload["response_format"] == {"type": "json_object"}
    assert "RELEVANCIA" in payload["messages"][1]["content"]


@respx.mock
async def test_judge_rubric_sem_modelo_proprio_cai_no_principal() -> None:
    route = respx.post(CHAT_URL).mock(
        return_value=httpx.Response(
            200, json={"choices": [{"message": {"content": '{"score": 3}'}}]}
        )
    )
    gateway = OpenRouterGateway(make_settings(), sleep=Sleeps())

    nota = await gateway.judge_rubric(
        metric="influence", query="q", answer="a", source_text="s", source_marker="[1]"
    )
    await gateway.aclose()

    assert nota.value == 3.0
    assert json.loads(route.calls[0].request.content)["model"] == MODEL


@respx.mock
async def test_judge_rubric_desconhecida_nem_chama_a_api() -> None:
    """Rubrica fora das 7 e erro de configuracao, nao de LLM: falha na hora."""
    route = respx.post(CHAT_URL)
    gateway = OpenRouterGateway(make_settings(), sleep=Sleeps())

    with pytest.raises(LlmUnavailable, match="rubrica desconhecida"):
        await gateway.judge_rubric(
            metric="beleza", query="q", answer="a", source_text="s", source_marker="[1]"
        )
    await gateway.aclose()

    assert route.call_count == 0
