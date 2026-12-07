"""quotation_addition — +42,6% de PAWC no paper: o metodo de maior impacto.

Detecta citacoes diretas. Uma aspa com atribuicao clara vale muito mais que uma
aspa solta, e uma atribuicao sem aspas vale pouco.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import ClassVar

from geo_analyzer.domain.criteria.lexicon import ATTRIBUTION_MARKERS
from geo_analyzer.domain.criteria.scoring import (
    count_phrases,
    diminishing_returns,
    normalized,
    per_words,
)
from geo_analyzer.domain.entities.criterion import CriterionName, CriterionResult
from geo_analyzer.domain.entities.page import PageContent

QUOTE_RE = re.compile(r"[\"“«]([^\"”»]{12,400})[\"”»]", re.UNICODE)
ATTRIBUTION_WINDOW = 140
"""Quantos caracteres antes/depois da aspa procurar pela atribuicao."""

WEIGHT_QUOTE_WITH_SOURCE = 1.0
WEIGHT_BARE_QUOTE = 0.5
WEIGHT_SOURCE_WITHOUT_QUOTE = 0.25
HALF_LIFE = 2.0
MAX_EVIDENCE = 5


@dataclass(frozen=True, slots=True)
class QuotationAddition:
    name: ClassVar[CriterionName] = CriterionName.QUOTATION_ADDITION

    def evaluate(self, content: PageContent) -> CriterionResult:
        text = content.text
        haystack = normalized(text)

        with_source = 0
        bare = 0
        evidence: list[str] = []

        for match in QUOTE_RE.finditer(text):
            window_start = max(0, match.start() - ATTRIBUTION_WINDOW)
            window_end = min(len(haystack), match.end() + ATTRIBUTION_WINDOW)
            window = haystack[window_start:window_end]
            if any(normalized(m) in window for m in ATTRIBUTION_MARKERS):
                with_source += 1
            else:
                bare += 1
            if len(evidence) < MAX_EVIDENCE:
                evidence.append(match.group(0)[:180])

        total_quotes = with_source + bare
        attributions = len(count_phrases(text, ATTRIBUTION_MARKERS))
        lonely_attributions = max(0, attributions - with_source)

        weighted = (
            WEIGHT_QUOTE_WITH_SOURCE * with_source
            + WEIGHT_BARE_QUOTE * bare
            + WEIGHT_SOURCE_WITHOUT_QUOTE * lonely_attributions
        )
        density = per_words(weighted, content.word_count)
        score = diminishing_returns(density, half_life=HALF_LIFE * 2)

        if with_source:
            details = f"{with_source} citacao(oes) direta(s) com fonte atribuida."
        elif total_quotes:
            details = f"{total_quotes} trecho(s) entre aspas, sem atribuicao de fonte clara."
        elif lonely_attributions:
            details = f"{lonely_attributions} mencao(oes) a fonte sem citacao direta entre aspas."
        else:
            details = "Nenhuma citacao direta com atribuicao de fonte."

        return CriterionResult(
            name=self.name,
            score=score,
            passed=score >= 50.0,
            details=details,
            evidence=tuple(evidence),
        )
