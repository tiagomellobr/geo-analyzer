"""technical_terms — +18,5% de PAWC no paper.

Densidade de vocabulario especializado. Aproximado por duas medidas: proporcao
de palavras longas (10+ letras, tipicas de termos tecnicos em portugues) e
proporcao de palavras de conteudo sobre o total.

Tensiona com `easy_to_understand` por construcao (CA-008.6).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import ClassVar

from geo_analyzer.domain.criteria.scoring import content_words, ratio_score
from geo_analyzer.domain.entities.criterion import CriterionName, CriterionResult
from geo_analyzer.domain.entities.page import PageContent

LONG_WORD_LETTERS = 10
TARGET_LONG_RATIO = 0.15
TARGET_CONTENT_RATIO = 0.55

WEIGHT_LONG = 0.7
WEIGHT_CONTENT = 0.3
MAX_EVIDENCE = 8


@dataclass(frozen=True, slots=True)
class TechnicalTerms:
    name: ClassVar[CriterionName] = CriterionName.TECHNICAL_TERMS

    def evaluate(self, content: PageContent) -> CriterionResult:
        words = content.words
        if not words:
            return CriterionResult(
                name=self.name,
                score=0.0,
                passed=False,
                details="Sem texto analisavel.",
            )

        meaningful = content_words(words)
        long_words = [w for w in meaningful if len(w) >= LONG_WORD_LETTERS]

        long_ratio = len(long_words) / len(words)
        content_ratio = len(meaningful) / len(words)

        score = WEIGHT_LONG * ratio_score(long_ratio, TARGET_LONG_RATIO) + (
            WEIGHT_CONTENT * ratio_score(content_ratio, TARGET_CONTENT_RATIO)
        )

        details = (
            f"{len(long_words)} termo(s) especializado(s) em {len(words)} palavras "
            f"({long_ratio * 100:.1f}% de vocabulario tecnico)."
        )
        return CriterionResult(
            name=self.name,
            score=score,
            passed=score >= 50.0,
            details=details,
            evidence=tuple(dict.fromkeys(long_words))[:MAX_EVIDENCE],
        )
