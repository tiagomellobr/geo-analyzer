"""fluency_optimization — +28,7% de PAWC no paper.

Fluidez estrutural do texto: tamanho de frase, uso de conectivos e densidade de
paragrafo. Na Fase 2 este criterio passa a ser avaliado por LLM, com esta
heuristica como fallback (CA-002.5).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import ClassVar

from geo_analyzer.domain.criteria.lexicon import CONNECTIVES
from geo_analyzer.domain.criteria.scoring import count_phrases, ideal_range, ratio_score
from geo_analyzer.domain.entities.criterion import CriterionName, CriterionResult
from geo_analyzer.domain.entities.page import PageContent

IDEAL_SENTENCE_WORDS = (12.0, 22.0)
SENTENCE_TOLERANCE = 18.0
IDEAL_PARAGRAPH_WORDS = (40.0, 120.0)
PARAGRAPH_TOLERANCE = 90.0
TARGET_CONNECTIVES_PER_SENTENCE = 0.4

WEIGHT_SENTENCE = 0.5
WEIGHT_CONNECTIVE = 0.3
WEIGHT_PARAGRAPH = 0.2


@dataclass(frozen=True, slots=True)
class FluencyOptimization:
    name: ClassVar[CriterionName] = CriterionName.FLUENCY_OPTIMIZATION

    def evaluate(self, content: PageContent) -> CriterionResult:
        sentences = content.sentences
        word_count = content.word_count
        if not sentences or word_count == 0:
            return CriterionResult(
                name=self.name,
                score=0.0,
                passed=False,
                details="Sem texto analisavel.",
            )

        words_per_sentence = word_count / len(sentences)
        sentence_score = ideal_range(
            words_per_sentence, *IDEAL_SENTENCE_WORDS, tolerance=SENTENCE_TOLERANCE
        )

        connectives = count_phrases(content.text, CONNECTIVES)
        connective_score = ratio_score(
            len(connectives) / len(sentences), TARGET_CONNECTIVES_PER_SENTENCE
        )

        paragraphs = [p for p in content.paragraphs if p.strip()]
        if paragraphs:
            words_per_paragraph = word_count / len(paragraphs)
            paragraph_score = ideal_range(
                words_per_paragraph, *IDEAL_PARAGRAPH_WORDS, tolerance=PARAGRAPH_TOLERANCE
            )
        else:
            paragraph_score = 0.0

        score = (
            WEIGHT_SENTENCE * sentence_score
            + WEIGHT_CONNECTIVE * connective_score
            + WEIGHT_PARAGRAPH * paragraph_score
        )

        details = (
            f"{words_per_sentence:.1f} palavras por frase (ideal 12-22), "
            f"{len(connectives)} conectivo(s) em {len(sentences)} frase(s)."
        )
        return CriterionResult(
            name=self.name,
            score=score,
            passed=score >= 50.0,
            details=details,
            evidence=tuple(dict.fromkeys(connectives))[:6],
        )
