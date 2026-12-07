"""authoritative_tone — +11,8% de PAWC na Tabela 1 do paper.

Ressalva importante: a §4 do paper afirma textualmente "no significant
improvement" para este metodo e o classifica entre os nao-performantes. Ele
entra no produto com peso baixo e com a ressalva visivel na UI (CA-001.4).

A heuristica mede hedging: linguagem que enfraquece a afirmacao.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import ClassVar

from geo_analyzer.domain.criteria.lexicon import HEDGING_PHRASES
from geo_analyzer.domain.criteria.scoring import clamp, count_phrases
from geo_analyzer.domain.entities.criterion import CriterionName, CriterionResult
from geo_analyzer.domain.entities.page import PageContent

PENALTY_PER_HEDGE_PER_100_WORDS = 12.0
MAX_EVIDENCE = 6


@dataclass(frozen=True, slots=True)
class AuthoritativeTone:
    name: ClassVar[CriterionName] = CriterionName.AUTHORITATIVE_TONE

    def evaluate(self, content: PageContent) -> CriterionResult:
        word_count = content.word_count
        if word_count == 0:
            return CriterionResult(
                name=self.name,
                score=0.0,
                passed=False,
                details="Sem texto analisavel.",
            )

        hedges = count_phrases(content.text, HEDGING_PHRASES)
        per_100 = len(hedges) * 100.0 / word_count
        score = clamp(100.0 - PENALTY_PER_HEDGE_PER_100_WORDS * per_100)

        if hedges:
            details = (
                f"{len(hedges)} expressao(oes) de hedging em {word_count} palavras "
                f"({per_100:.1f} por 100 palavras), o que enfraquece o tom."
            )
        else:
            details = "Nenhum hedging detectado: o texto afirma de forma direta."

        return CriterionResult(
            name=self.name,
            score=score,
            passed=score >= 50.0,
            details=details,
            evidence=tuple(dict.fromkeys(hedges))[:MAX_EVIDENCE],
        )
