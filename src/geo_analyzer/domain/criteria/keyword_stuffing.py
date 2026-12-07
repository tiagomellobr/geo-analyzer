"""keyword_stuffing — **-8,7% de PAWC no paper**: o unico metodo que piorou.

Tratado como anti-padrao: nao e um criterio a maximizar. A funcao
`stuffing_severity` devolve 0-1 e alimenta a penalidade do GEO Score
(CA-001.5). O `CriterionResult` guarda o complemento (100 = texto limpo) para
manter a convencao "maior e melhor" de todos os criterios.
"""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass
from typing import ClassVar

from geo_analyzer.domain.criteria.scoring import clamp, content_words, normalized
from geo_analyzer.domain.entities.criterion import CriterionName, CriterionResult
from geo_analyzer.domain.entities.page import PageContent

MIN_WORDS_TO_JUDGE = 30
"""Abaixo disso nao ha amostra para acusar stuffing."""

TERM_DENSITY_FLOOR = 0.08
TERM_DENSITY_CEILING = 0.25
NGRAM_SIZE = 3
NGRAM_FLOOR = 0.04
NGRAM_CEILING = 0.20

WEIGHT_TERM_DENSITY = 0.5
WEIGHT_NGRAM = 0.4
WEIGHT_KEYWORD_LIST = 0.1

SEVERITY_FAIL_THRESHOLD = 0.25

_SEGMENT_RE = re.compile(r"[,;|]")


def stuffing_severity(content: PageContent) -> float:
    """Severidade do keyword stuffing, em 0-1. Texto natural fica em 0."""
    words = content.words
    if len(words) < MIN_WORDS_TO_JUDGE:
        return 0.0

    meaningful = content_words(words)
    if not meaningful:
        return 0.0

    term_density = Counter(meaningful).most_common(1)[0][1] / len(meaningful)
    severity_term = _ramp(term_density, TERM_DENSITY_FLOOR, TERM_DENSITY_CEILING)

    severity_ngram = _ramp(_top_ngram_ratio(meaningful), NGRAM_FLOOR, NGRAM_CEILING)
    severity_list = _keyword_list_ratio(content)

    severity = (
        WEIGHT_TERM_DENSITY * severity_term
        + WEIGHT_NGRAM * severity_ngram
        + WEIGHT_KEYWORD_LIST * severity_list
    )
    return clamp(severity, 0.0, 1.0)


def _ramp(value: float, floor: float, ceiling: float) -> float:
    """0 abaixo do piso, 1 acima do teto, linear no meio."""
    if value <= floor:
        return 0.0
    if value >= ceiling:
        return 1.0
    return (value - floor) / (ceiling - floor)


def _top_ngram_ratio(tokens: list[str]) -> float:
    if len(tokens) < NGRAM_SIZE * 2:
        return 0.0
    ngrams = [tuple(tokens[i : i + NGRAM_SIZE]) for i in range(len(tokens) - NGRAM_SIZE + 1)]
    most_common = Counter(ngrams).most_common(1)[0][1]
    if most_common < 2:
        return 0.0
    return most_common / len(ngrams)


def _keyword_list_ratio(content: PageContent) -> float:
    """Fracao de segmentos que parecem lista de palavras-chave sem sintaxe."""
    segments = [s.strip() for s in _SEGMENT_RE.split(content.text) if s.strip()]
    if len(segments) < 3:
        return 0.0

    keyword_like = 0
    for segment in segments:
        tokens = normalized(segment).split()
        if 2 <= len(tokens) <= 6 and all(len(t) >= 3 for t in tokens):
            keyword_like += 1
    return keyword_like / len(segments)


@dataclass(frozen=True, slots=True)
class KeywordStuffing:
    name: ClassVar[CriterionName] = CriterionName.KEYWORD_STUFFING

    def evaluate(self, content: PageContent) -> CriterionResult:
        severity = stuffing_severity(content)
        score = (1.0 - severity) * 100.0

        if severity >= SEVERITY_FAIL_THRESHOLD:
            details = (
                f"Repeticao artificial de palavras-chave detectada "
                f"(severidade {severity:.2f}). No estudo, esta e a unica tecnica que "
                "REDUZIU a visibilidade em motores generativos (-8,7%). Remova a repeticao."
            )
        else:
            details = "Nenhuma repeticao artificial de palavras-chave detectada."

        return CriterionResult(
            name=self.name,
            score=score,
            passed=severity < SEVERITY_FAIL_THRESHOLD,
            details=details,
        )
