"""unique_words — +6,2% de PAWC no paper.

O paper classifica este metodo como nao-performante; ele entra no score com o
menor peso (0,03) e a recomendacao avisa que o retorno e baixo (CA-008.1).

Mede variedade lexical: razao type/token e proporcao de palavras de conteudo
distintas.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import ClassVar

from geo_analyzer.domain.criteria.scoring import content_words, normalized, ratio_score
from geo_analyzer.domain.entities.criterion import CriterionName, CriterionResult
from geo_analyzer.domain.entities.page import PageContent

TARGET_TYPE_TOKEN_RATIO = 0.55
TARGET_DISTINCT_CONTENT_RATIO = 0.70

WEIGHT_TYPE_TOKEN = 0.5
WEIGHT_DISTINCT_CONTENT = 0.5


@dataclass(frozen=True, slots=True)
class UniqueWords:
    name: ClassVar[CriterionName] = CriterionName.UNIQUE_WORDS

    def evaluate(self, content: PageContent) -> CriterionResult:
        words = content.words
        if not words:
            return CriterionResult(
                name=self.name,
                score=0.0,
                passed=False,
                details="Sem texto analisavel.",
            )

        tokens = [normalized(w) for w in words]
        type_token_ratio = len(set(tokens)) / len(tokens)

        meaningful = content_words(words)
        distinct_ratio = len(set(meaningful)) / len(meaningful) if meaningful else 0.0

        score = WEIGHT_TYPE_TOKEN * ratio_score(type_token_ratio, TARGET_TYPE_TOKEN_RATIO) + (
            WEIGHT_DISTINCT_CONTENT * ratio_score(distinct_ratio, TARGET_DISTINCT_CONTENT_RATIO)
        )

        details = (
            f"{len(set(tokens))} palavras distintas em {len(tokens)} "
            f"(variedade lexical {type_token_ratio * 100:.0f}%)."
        )
        return CriterionResult(
            name=self.name,
            score=score,
            passed=score >= 50.0,
            details=details,
        )
