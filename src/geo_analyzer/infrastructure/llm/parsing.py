"""Leitura da resposta do LLM (CA-002.4).

O modelo deveria devolver `{"score": 0-100, "recommendation": "..."}`. Quando o
modelo nao suporta `response_format`, o JSON vem embutido em texto — por isso o
parser tolera prosa em volta do objeto. O que ele nao tolera e ambiguidade: JSON
invalido, score fora de 0-100 ou recomendacao vazia levantam `LlmUnavailable`,
e quem chamou cai no fallback heuristico.
"""

from __future__ import annotations

import json
import re
from typing import Any

from geo_analyzer.domain.metrics.subjective import clamp_rubric
from geo_analyzer.domain.ports.llm import (
    LlmEvaluation,
    LlmUnavailable,
    RewriteDraft,
    RubricScore,
)

_JSON_OBJECT_RE = re.compile(r"\{.*\}", re.DOTALL)
_FENCE_RE = re.compile(r"^\s*```(?:json)?\s*|\s*```\s*$", re.IGNORECASE)

_WHITESPACE_RE = re.compile(r"\s+")

MAX_RECOMMENDATION_CHARS = 1200
MAX_SUMMARY_CHARS = 1500
MAX_RATIONALE_CHARS = 400
"""Justificativa do juiz: uma frase. O que vale e a nota."""
MAX_REWRITE_CHARS = 2000
"""Teto de cada lado do antes/depois: o trecho e um paragrafo, nao a pagina."""


def parse_evaluation(raw: str) -> LlmEvaluation:
    """Converte a resposta textual do modelo em `LlmEvaluation`."""
    data = _load_object(raw)

    score = _coerce_score(data.get("score"))
    recommendation = _coerce_recommendation(data.get("recommendation"))

    return LlmEvaluation(score=score, recommendation=recommendation)


def parse_summary(raw: str) -> str:
    """Resumo textual em um paragrafo; `LlmUnavailable` quando nao ha nada util.

    Quebras de linha viram espaco (o card e o PDF mostram um paragrafo so) e o
    texto e limitado a `MAX_SUMMARY_CHARS`, para que um modelo prolixo nao
    estoure a coluna nem o layout.
    """
    text = _WHITESPACE_RE.sub(" ", _strip_fences(raw)).strip()
    if not text:
        raise LlmUnavailable("resumo vazio na resposta do LLM")
    if len(text) > MAX_SUMMARY_CHARS:
        text = text[:MAX_SUMMARY_CHARS].rstrip() + "…"
    return text


def parse_rewrite(raw: str) -> RewriteDraft:
    """Converte a resposta do modelo em `RewriteDraft` (CA-008.2).

    Campo ausente, vazio ou de tipo inesperado e indisponibilidade, nao
    sugestao parcial: um "depois" sem o "antes" correspondente nao pode ser
    mostrado no modo comparativo e nem validado contra o original.
    """
    data = _load_object(raw)
    before = _coerce_excerpt(data.get("before"), field="before")
    after = _coerce_excerpt(data.get("after"), field="after")
    return RewriteDraft(before=before, after=after)


def parse_rubric(raw: str) -> RubricScore:
    """Converte a resposta do juiz em `RubricScore` (CA-022.5).

    A nota fora de 1-5 e **truncada**, nao recusada: a CA-022.5 pede o
    truncamento, e um juiz que respondeu `0` ou `7` ainda informou a direcao da
    avaliacao. O que continua sendo indisponibilidade e nao haver nota alguma:
    sem numero nao ha rubrica, e inventar 3 (o meio da escala) seria fabricar
    medicao.
    """
    data = _load_object(raw)
    value = data.get("score")
    if isinstance(value, bool) or value is None:
        raise LlmUnavailable(f"nota ausente ou invalida na resposta do juiz: {value!r}")
    if isinstance(value, int | float):
        score = float(value)
    elif isinstance(value, str):
        try:
            score = float(value.strip().replace(",", "."))
        except ValueError as exc:
            raise LlmUnavailable(f"nota nao numerica na resposta do juiz: {value!r}") from exc
    else:
        raise LlmUnavailable(f"nota de tipo inesperado na resposta do juiz: {value!r}")

    rationale = data.get("rationale")
    text = _WHITESPACE_RE.sub(" ", rationale).strip() if isinstance(rationale, str) else ""
    return RubricScore(value=clamp_rubric(score), rationale=text[:MAX_RATIONALE_CHARS])


def _coerce_excerpt(value: object, *, field: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise LlmUnavailable(f"campo '{field}' ausente na sugestao de reescrita")
    return _WHITESPACE_RE.sub(" ", value).strip()[:MAX_REWRITE_CHARS]


def _load_object(raw: str) -> dict[str, Any]:
    text = _strip_fences(raw).strip()
    if not text:
        raise LlmUnavailable("resposta do LLM vazia")

    for candidate in (text, _embedded_object(text)):
        if candidate is None:
            continue
        try:
            loaded = json.loads(candidate)
        except json.JSONDecodeError:
            continue
        if isinstance(loaded, dict):
            return loaded

    raise LlmUnavailable(f"resposta do LLM nao e um objeto JSON: {text[:120]!r}")


def _embedded_object(text: str) -> str | None:
    match = _JSON_OBJECT_RE.search(text)
    return match.group(0) if match else None


def _strip_fences(raw: str) -> str:
    return _FENCE_RE.sub("", raw)


def _coerce_score(value: object) -> float:
    if isinstance(value, bool) or value is None:
        raise LlmUnavailable(f"score ausente ou invalido na resposta do LLM: {value!r}")
    if isinstance(value, int | float):
        score = float(value)
    elif isinstance(value, str):
        try:
            score = float(value.strip().replace(",", "."))
        except ValueError as exc:
            raise LlmUnavailable(f"score nao numerico na resposta do LLM: {value!r}") from exc
    else:
        raise LlmUnavailable(f"score de tipo inesperado na resposta do LLM: {value!r}")

    if not 0.0 <= score <= 100.0:
        raise LlmUnavailable(f"score fora de 0-100 na resposta do LLM: {score}")
    return score


def _coerce_recommendation(value: object) -> str:
    if not isinstance(value, str) or not value.strip():
        raise LlmUnavailable("recomendacao ausente na resposta do LLM")
    return value.strip()[:MAX_RECOMMENDATION_CHARS]
