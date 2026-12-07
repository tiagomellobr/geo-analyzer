"""easy_to_understand — +13,8% de PAWC no paper.

Flesch Reading Ease adaptado ao portugues, com bonus por estrutura de leitura
(listas e subtitulos). O teto da legibilidade pura e 90: os 10 pontos restantes
sao reservados a estrutura, para que o bonus sempre tenha efeito.

Tensiona com `technical_terms` por construcao (CA-008.6).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import ClassVar

from geo_analyzer.domain.criteria.scoring import clamp, flesch_reading_ease_pt
from geo_analyzer.domain.entities.criterion import CriterionName, CriterionResult
from geo_analyzer.domain.entities.page import PageContent

READABILITY_CAP = 90.0
STRUCTURE_BONUS = 10.0
LIST_ITEMS_FOR_FULL_BONUS = 4
SUBHEADINGS_FOR_FULL_BONUS = 2


@dataclass(frozen=True, slots=True)
class EasyToUnderstand:
    name: ClassVar[CriterionName] = CriterionName.EASY_TO_UNDERSTAND

    def evaluate(self, content: PageContent) -> CriterionResult:
        words = content.words
        sentences = content.sentences
        if not words or not sentences:
            return CriterionResult(
                name=self.name,
                score=0.0,
                passed=False,
                details="Sem texto analisavel.",
            )

        flesch = flesch_reading_ease_pt(words, len(sentences))
        readability = min(flesch, READABILITY_CAP)

        subheadings = len(content.headings_at(2)) + len(content.headings_at(3))
        list_part = min(1.0, content.list_items / LIST_ITEMS_FOR_FULL_BONUS)
        heading_part = min(1.0, subheadings / SUBHEADINGS_FOR_FULL_BONUS)
        bonus = STRUCTURE_BONUS * (0.5 * list_part + 0.5 * heading_part)

        score = clamp(readability + bonus)
        details = (
            f"Flesch adaptado {flesch:.0f}/100; {content.list_items} item(ns) de lista "
            f"e {subheadings} subtitulo(s) ajudam a leitura."
        )
        return CriterionResult(
            name=self.name,
            score=score,
            passed=score >= 50.0,
            details=details,
        )
