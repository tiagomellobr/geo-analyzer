"""statistics_addition — +32,8% de PAWC no paper.

Conta dados quantitativos. Um numero solto nao conta: so conta numero com
qualificador (percentual, proporcao, multiplicador, unidade, separador de
milhar). Ano isolado e explicitamente ignorado.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import ClassVar

from geo_analyzer.domain.criteria.lexicon import STAT_UNITS
from geo_analyzer.domain.criteria.scoring import (
    diminishing_returns,
    normalized,
    per_words,
)
from geo_analyzer.domain.entities.criterion import CriterionName, CriterionResult
from geo_analyzer.domain.entities.page import PageContent

NUMBER = r"\d+(?:[.,]\d+)*"

PATTERNS: tuple[re.Pattern[str], ...] = (
    # 42%, 0,5 %
    re.compile(rf"{NUMBER}\s*%"),
    # 7 em cada 10 / 3 out of 4
    re.compile(rf"{NUMBER}\s+(?:em cada|de cada|out of)\s+{NUMBER}", re.IGNORECASE),
    # separador de milhar: 1.600 / 1,600,000
    re.compile(r"\d{1,3}(?:[.,]\d{3})+"),
    # decimal: 0,5 / 3.14
    re.compile(r"\d+[.,]\d+"),
    # numero + unidade/escala
    re.compile(
        rf"{NUMBER}\s*(?:{'|'.join(re.escape(u) for u in STAT_UNITS)})\b",
        re.IGNORECASE,
    ),
    # R$ 1,2 / US$ 300
    re.compile(rf"(?:R\$|US\$|€|\$)\s*{NUMBER}"),
)

HALF_LIFE = 4.0
MAX_EVIDENCE = 6


@dataclass(frozen=True, slots=True)
class StatisticsAddition:
    name: ClassVar[CriterionName] = CriterionName.STATISTICS_ADDITION

    def evaluate(self, content: PageContent) -> CriterionResult:
        haystack = normalized(content.text)
        spans: dict[tuple[int, int], str] = {}
        for pattern in PATTERNS:
            for match in pattern.finditer(haystack):
                spans[(match.start(), match.end())] = match.group(0).strip()

        snippets = [value for _, value in sorted(_drop_contained(spans).items())]
        count = len(snippets)
        density = per_words(count, content.word_count)
        score = diminishing_returns(density, half_life=HALF_LIFE)

        details = (
            f"{count} dado(s) quantitativo(s) identificado(s)."
            if count
            else "Nenhum dado quantitativo: o texto nao traz percentuais, proporcoes nem metricas."
        )
        return CriterionResult(
            name=self.name,
            score=score,
            passed=score >= 50.0,
            details=details,
            evidence=tuple(snippets[:MAX_EVIDENCE]),
        )


def _drop_contained(spans: dict[tuple[int, int], str]) -> dict[tuple[int, int], str]:
    """Remove casamentos contidos em outro maior.

    Sem isso, "0,5%" conta duas vezes (percentual e decimal) e "1.600 gigawatts"
    conta como dois dados.
    """
    keys = sorted(spans, key=lambda s: (s[0], -s[1]))
    kept: list[tuple[int, int]] = []
    for start, end in keys:
        if any(k_start <= start and end <= k_end for k_start, k_end in kept):
            continue
        kept.append((start, end))
    return {key: spans[key] for key in kept}
