"""Cliente OpenRouter: a unica implementacao de `LlmGateway` que fala HTTP.

CA-002.1 (integracao), CA-002.6 (timeout e retry) e CA-002.7 (concorrencia).

Contrato com o resto do sistema: **nenhuma falha daqui derruba um job**. Timeout,
rede caida, 4xx, 5xx, rate limit esgotado ou resposta inutilizavel viram
`LlmUnavailable`, e quem chamou usa a heuristica (CA-002.6).
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable, Mapping, Sequence
from typing import Any, Final

import httpx

from geo_analyzer.domain.entities.criterion import CriterionName
from geo_analyzer.domain.entities.simulation import SubjectiveMetric
from geo_analyzer.domain.ports.llm import (
    LlmEvaluation,
    LlmUnavailable,
    RewriteDraft,
    RubricScore,
)
from geo_analyzer.infrastructure import metrics
from geo_analyzer.infrastructure.llm import prompts, sim_prompts
from geo_analyzer.infrastructure.llm.parsing import (
    parse_evaluation,
    parse_rewrite,
    parse_rubric,
    parse_summary,
)
from geo_analyzer.settings import Settings

logger = logging.getLogger(__name__)

CHAT_PATH: Final = "/chat/completions"
MODELS_PATH: Final = "/models"

RETRY_BACKOFF_SECONDS: Final[tuple[float, ...]] = (2.0, 8.0)
"""Backoff exponencial da CA-002.6: ate 2 retentativas, em 2s e 8s."""

RETRYABLE_STATUS: Final = frozenset({429, 500, 502, 503, 504})
MAX_RETRY_AFTER_SECS: Final = 30.0
APP_TITLE: Final = "GEO Analyzer"

Sleeper = Callable[[float], Awaitable[None]]


class OpenRouterGateway:
    """`LlmGateway` sobre a API do OpenRouter.

    O `httpx.AsyncClient` e compartilhado (pool reaproveitado entre inferencias)
    e o semaforo limita as chamadas simultaneas a `LLM_CONCURRENCY`, para nao
    estourar o rate limit da conta do usuario.
    """

    def __init__(
        self,
        settings: Settings,
        *,
        client: httpx.AsyncClient | None = None,
        sleep: Sleeper | None = None,
    ) -> None:
        self._settings = settings
        self._model = settings.OPENROUTER_MODEL
        self._max_chars = settings.LLM_MAX_CONTENT_CHARS
        self._sleep: Sleeper = sleep or asyncio.sleep
        self._semaphore = asyncio.Semaphore(max(1, settings.LLM_CONCURRENCY))
        self._owns_client = client is None
        self._client = client or httpx.AsyncClient(
            base_url=settings.OPENROUTER_BASE_URL.rstrip("/"),
            timeout=httpx.Timeout(float(settings.LLM_TIMEOUT_SECS)),
            headers=self._headers(settings),
        )
        self._json_mode = True
        """Desligado em definitivo na primeira recusa do modelo a `response_format`."""

    # ------------------------------------------------------------------ porta

    @property
    def enabled(self) -> bool:
        """Sem `OPENROUTER_API_KEY` o gateway nao e usado (CA-002.2)."""
        return self._settings.llm_enabled

    @property
    def model(self) -> str:
        return self._model

    async def evaluate_criterion(
        self,
        *,
        criterion: CriterionName,
        page_url: str,
        content_excerpt: str,
    ) -> LlmEvaluation:
        """Avalia um criterio subjetivo. `LlmUnavailable` em qualquer falha."""
        if not prompts.supports_llm(criterion):
            raise LlmUnavailable(f"{criterion.value} nao tem rubrica de LLM")

        messages = prompts.build_criterion_messages(
            criterion=criterion,
            page_url=page_url,
            content=content_excerpt,
            max_chars=self._max_chars,
        )
        raw = await self._chat(messages, json_object=True)
        return parse_evaluation(raw)

    async def summarize_page(
        self,
        *,
        page_url: str,
        title: str | None,
        scores: Mapping[CriterionName, float],
    ) -> str:
        """Resumo textual da pagina (consumido pela SPEC-004)."""
        messages = prompts.build_summary_messages(
            page_url=page_url,
            title=title,
            scores=scores,
            max_chars=self._max_chars,
        )
        raw = await self._chat(messages, json_object=False)
        return parse_summary(raw)

    async def suggest_rewrite(
        self,
        *,
        criterion: CriterionName,
        page_url: str,
        content_excerpt: str,
        retry: bool = False,
    ) -> RewriteDraft:
        """Sugere a reescrita de um trecho (CA-008.2). A guarda anti-fabricacao
        da CA-008.5 e aplicada pelo caso de uso, depois do parse."""
        if not prompts.supports_rewrite(criterion):
            raise LlmUnavailable(f"{criterion.value} nao tem objetivo de reescrita")

        messages = prompts.build_rewrite_messages(
            criterion=criterion,
            page_url=page_url,
            content=content_excerpt,
            max_chars=self._max_chars,
            retry=retry,
        )
        raw = await self._chat(messages, json_object=True)
        return parse_rewrite(raw)

    # ------------------------------------------------- simulacao (SPEC-022)

    @property
    def engine_model(self) -> str:
        """Modelo que responde como motor generativo (rotulo da CA-022.8)."""
        return self._model

    @property
    def judge_model(self) -> str:
        """Modelo juiz das rubricas; `SIM_JUDGE_MODEL` ou o principal (CA-022.5)."""
        return self._settings.judge_model

    async def generate_answer(
        self,
        *,
        query: str,
        sources: Sequence[str],
        temperature: float,
    ) -> str:
        """Uma resposta do motor simulado sobre as fontes numeradas (CA-022.2).

        Texto livre, nao JSON: a resposta e o objeto de medida, e pedir JSON
        mudaria a forma do que o estudo mede. A temperatura vem da simulacao
        (`SIM_TEMPERATURE`, 0,7 no paper) e nao da configuracao de avaliacao —
        a variancia entre as respostas **e** o dado da CA-022.2.
        """
        if not sources:
            raise LlmUnavailable("simulacao sem fontes nao tem o que responder")
        messages = sim_prompts.build_answer_messages(
            query=query,
            sources=sources,
            max_chars=self._settings.SIM_MAX_SOURCE_CHARS,
        )
        raw = await self._chat(messages, json_object=False, temperature=temperature)
        text = raw.strip()
        if not text:
            raise LlmUnavailable("motor simulado respondeu vazio")
        return text

    async def judge_rubric(
        self,
        *,
        metric: str,
        query: str,
        answer: str,
        source_text: str,
        source_marker: str,
    ) -> RubricScore:
        """Pontua uma rubrica de Subjective Impression, de 1 a 5 (CA-022.5)."""
        try:
            rubric = SubjectiveMetric(metric)
        except ValueError as exc:
            raise LlmUnavailable(f"rubrica desconhecida: {metric}") from exc
        messages = sim_prompts.build_judge_messages(
            metric=rubric,
            query=query,
            answer=answer,
            source_text=source_text,
            source_marker=source_marker,
            max_chars=self._settings.SIM_MAX_SOURCE_CHARS,
        )
        raw = await self._chat(messages, json_object=True, model=self._settings.judge_model)
        return parse_rubric(raw)

    # ---------------------------------------------------------------- extras

    async def list_models(self) -> tuple[str, ...]:
        """Ids dos modelos disponiveis para a chave (CA-002.3)."""
        try:
            response = await self._client.get(MODELS_PATH)
            response.raise_for_status()
            payload = response.json()
        except (httpx.HTTPError, ValueError) as exc:
            raise LlmUnavailable(f"nao foi possivel listar modelos: {exc}") from exc

        data = payload.get("data") if isinstance(payload, dict) else None
        if not isinstance(data, list):
            raise LlmUnavailable("resposta de /models sem a lista 'data'")
        return tuple(str(item["id"]) for item in data if isinstance(item, dict) and item.get("id"))

    async def aclose(self) -> None:
        """Fecha o pool HTTP, se este gateway for o dono dele."""
        if self._owns_client:
            await self._client.aclose()

    # ------------------------------------------------------------- internals

    @staticmethod
    def _headers(settings: Settings) -> dict[str, str]:
        """Headers da CA-002.1, incluindo a identificacao pedida pelo OpenRouter."""
        return {
            "Authorization": f"Bearer {settings.OPENROUTER_API_KEY.get_secret_value()}",
            "Content-Type": "application/json",
            "HTTP-Referer": settings.OPENROUTER_APP_URL,
            "X-Title": APP_TITLE,
        }

    async def _chat(
        self,
        messages: Sequence[prompts.Message],
        *,
        json_object: bool,
        temperature: float | None = None,
        model: str | None = None,
    ) -> str:
        """Uma inferencia: semaforo, retry e extracao do texto da resposta.

        Aqui tambem e onde a inferencia vira metrica (CA-018.2): uma chamada
        contada por *inferencia*, nao por tentativa HTTP — as retentativas da
        CA-002.6 sao a mesma inferencia, e conta-las separadamente faria o
        total de requisicoes nao bater com o numero de criterios avaliados.
        """
        try:
            async with self._semaphore:
                response = await self._post_chat(
                    messages, json_object=json_object, temperature=temperature, model=model
                )
            content = _first_message_content(response)
        except LlmUnavailable:
            metrics.observe_llm("error")
            raise
        metrics.observe_llm("success")
        self._count_tokens(response)
        return content

    @staticmethod
    def _count_tokens(response: httpx.Response) -> None:
        """`geo_llm_tokens_total` a partir do bloco `usage` (CA-018.2).

        Corpo ilegivel aqui nao e erro: o texto da resposta ja foi extraido com
        sucesso, e perder a contagem de tokens nao pode custar a inferencia.
        """
        try:
            usage = response.json().get("usage")
        except ValueError:
            return
        prompt_tokens, completion_tokens = metrics.tokens_from_usage(usage)
        metrics.observe_tokens(prompt=prompt_tokens, completion=completion_tokens)

    async def _post_chat(
        self,
        messages: Sequence[prompts.Message],
        *,
        json_object: bool,
        temperature: float | None = None,
        model: str | None = None,
    ) -> httpx.Response:
        payload = self._payload(
            messages, json_object=json_object, temperature=temperature, model=model
        )
        last_error = "nenhuma tentativa concluida"

        for attempt in range(len(RETRY_BACKOFF_SECONDS) + 1):
            try:
                response = await self._client.post(CHAT_PATH, json=payload)
            except httpx.TimeoutException as exc:
                # Timeout e o limite de paciencia por inferencia (CA-002.6):
                # nao se retenta, cai direto no fallback heuristico.
                raise LlmUnavailable(
                    f"timeout de {self._settings.LLM_TIMEOUT_SECS}s na chamada ao LLM"
                ) from exc
            except httpx.HTTPError as exc:
                raise LlmUnavailable(f"falha de rede na chamada ao LLM: {exc}") from exc

            if response.status_code < 400:
                return response

            last_error = f"HTTP {response.status_code}"

            if self._should_drop_json_mode(response, json_object=json_object):
                # Modelo sem suporte a response_format: repete sem ele e passa a
                # confiar no parser de JSON embutido em texto (CA-002.1).
                logger.warning(
                    "modelo %s recusou response_format=json_object; "
                    "seguindo sem ele e extraindo o JSON do texto",
                    self._model,
                )
                self._json_mode = False
                payload = self._payload(
                    messages, json_object=False, temperature=temperature, model=model
                )
                continue

            if response.status_code not in RETRYABLE_STATUS:
                raise LlmUnavailable(f"{last_error} do LLM: {_error_detail(response)}")

            if attempt == len(RETRY_BACKOFF_SECONDS):
                break

            delay = _retry_delay(response, RETRY_BACKOFF_SECONDS[attempt])
            logger.warning(
                "LLM respondeu %s; retentativa %d/%d em %.1fs",
                last_error,
                attempt + 1,
                len(RETRY_BACKOFF_SECONDS),
                delay,
            )
            await self._sleep(delay)

        raise LlmUnavailable(f"LLM indisponivel apos as retentativas ({last_error})")

    def _payload(
        self,
        messages: Sequence[prompts.Message],
        *,
        json_object: bool,
        temperature: float | None = None,
        model: str | None = None,
    ) -> dict[str, Any]:
        """Corpo da chamada. `model` e `temperature` so viajam quando pedidos.

        A avaliacao de criterio continua sem `temperature` no payload, como
        sempre esteve: quem define o default e o modelo, e manda-lo agora
        mudaria o `prompt_hash` de nada e invalidaria o cache de inferencia ja
        pago (CA-002.5). A simulacao, ao contrario, **precisa** da temperatura
        explicita: 0,7 e parte da definicao da medida (CA-022.2).
        """
        payload: dict[str, Any] = {
            "model": model or self._model,
            "messages": [dict(message) for message in messages],
        }
        if temperature is not None:
            payload["temperature"] = temperature
        if json_object and self._json_mode:
            payload["response_format"] = {"type": "json_object"}
        return payload

    def _should_drop_json_mode(self, response: httpx.Response, *, json_object: bool) -> bool:
        """400 com `response_format` no corpo: modelo sem suporte ao modo JSON."""
        if not (json_object and self._json_mode) or response.status_code != 400:
            return False
        return "response_format" in _error_detail(response).lower()


def _first_message_content(response: httpx.Response) -> str:
    """Texto da primeira escolha. Formato inesperado tambem e indisponibilidade."""
    try:
        payload = response.json()
        content = payload["choices"][0]["message"]["content"]
    except (ValueError, KeyError, IndexError, TypeError) as exc:
        raise LlmUnavailable(f"resposta do LLM em formato inesperado: {exc}") from exc

    if not isinstance(content, str) or not content.strip():
        raise LlmUnavailable("resposta do LLM sem conteudo textual")
    return content


def _retry_delay(response: httpx.Response, fallback: float) -> float:
    """`Retry-After` quando presente e sao, limitado a 30s; senao o backoff."""
    raw = response.headers.get("Retry-After")
    if not raw:
        return fallback
    try:
        seconds = float(raw.strip())
    except ValueError:
        return fallback
    if seconds <= 0:
        return fallback
    return min(seconds, MAX_RETRY_AFTER_SECS)


def _error_detail(response: httpx.Response) -> str:
    """Mensagem de erro da API, sem vazar o corpo inteiro no log."""
    try:
        payload = response.json()
    except ValueError:
        return response.text[:200]
    if isinstance(payload, dict):
        error = payload.get("error")
        if isinstance(error, dict) and error.get("message"):
            return str(error["message"])[:200]
        if isinstance(error, str):
            return error[:200]
    return str(payload)[:200]
