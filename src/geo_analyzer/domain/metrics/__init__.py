"""Metricas de visibilidade do estudo GEO (SPEC-022).

Funcoes puras: nenhuma delas toca rede, banco ou LLM. Recebem o texto de uma
resposta gerada e devolvem numeros — e e por isso que a reproducao das Eq. 2 e
Eq. 3 do paper pode ser testada contra valores calculados a mao.
"""

from __future__ import annotations

from geo_analyzer.domain.metrics.citations import (
    CITATION_PATTERN,
    CitedAnswer,
    Sentence,
    extract_citations,
    get_num_words,
    split_sentences,
)
from geo_analyzer.domain.metrics.comparison import (
    WITHIN_NOISE_LABEL,
    Aggregate,
    Gain,
    VariantLabel,
    aggregate,
    relative_gain,
)
from geo_analyzer.domain.metrics.pawc import (
    Impression,
    normalize_to_one,
    position_adjusted_word_count,
    word_count_impression,
)
from geo_analyzer.domain.metrics.subjective import (
    RUBRIC_MAX,
    RUBRIC_MIN,
    calibrate_to,
    clamp_rubric,
)

__all__ = [
    "CITATION_PATTERN",
    "RUBRIC_MAX",
    "RUBRIC_MIN",
    "WITHIN_NOISE_LABEL",
    "Aggregate",
    "CitedAnswer",
    "Gain",
    "Impression",
    "Sentence",
    "VariantLabel",
    "aggregate",
    "calibrate_to",
    "clamp_rubric",
    "extract_citations",
    "get_num_words",
    "normalize_to_one",
    "position_adjusted_word_count",
    "relative_gain",
    "split_sentences",
    "word_count_impression",
]
