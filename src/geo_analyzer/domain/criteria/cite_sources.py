"""cite_sources — +27,7% de PAWC no paper (Tabela 1).

Detecta referencias a fontes externas confiaveis. Links para dominios de
autoridade valem muito mais que links externos comuns.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import ClassVar
from urllib.parse import urlsplit

from geo_analyzer.domain.criteria.lexicon import AUTHORITY_DOMAINS, AUTHORITY_SUFFIXES
from geo_analyzer.domain.criteria.scoring import ratio_score
from geo_analyzer.domain.entities.criterion import CriterionName, CriterionResult
from geo_analyzer.domain.entities.page import Link, PageContent

AUTHORITY_WEIGHT = 1.0
COMMON_WEIGHT = 0.25
TARGET_POINTS = 4.0
"""Quatro fontes de autoridade = 100 pontos."""

MAX_EVIDENCE = 8


def is_authority(href: str) -> bool:
    """Link para orgao publico, universidade ou repositorio cientifico."""
    host = (urlsplit(href).hostname or "").lower()
    if not host:
        return False
    if host in AUTHORITY_DOMAINS:
        return True
    if any(host.endswith(suffix) for suffix in AUTHORITY_SUFFIXES):
        return True
    return any(host.endswith("." + domain) for domain in AUTHORITY_DOMAINS)


@dataclass(frozen=True, slots=True)
class CiteSources:
    name: ClassVar[CriterionName] = CriterionName.CITE_SOURCES

    def evaluate(self, content: PageContent) -> CriterionResult:
        authority: list[Link] = []
        common: list[Link] = []
        for link in content.external_links:
            (authority if is_authority(link.href) else common).append(link)

        points = AUTHORITY_WEIGHT * len(authority) + COMMON_WEIGHT * len(common)
        score = ratio_score(points, TARGET_POINTS)

        if authority:
            details = (
                f"{len(authority)} link(s) para fontes de autoridade "
                f"e {len(common)} link(s) externo(s) comuns."
            )
        elif common:
            details = (
                f"{len(common)} link(s) externo(s), nenhum para fonte de autoridade "
                "(.gov, .edu, repositorios cientificos)."
            )
        else:
            details = "Nenhum link externo: o conteudo nao referencia fontes."

        evidence = tuple(link.href for link in (*authority, *common))[:MAX_EVIDENCE]
        return CriterionResult(
            name=self.name,
            score=score,
            passed=score >= 50.0,
            details=details,
            evidence=evidence,
        )
