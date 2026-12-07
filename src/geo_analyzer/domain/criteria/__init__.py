"""Registro dos criterios de analise.

Cada criterio e uma funcao pura sobre `PageContent`. Esta lista e a unica porta
de entrada: quem analisa uma pagina chama `evaluate_all`.
"""

from __future__ import annotations

from collections.abc import Mapping

from geo_analyzer.domain.criteria.authoritative_tone import AuthoritativeTone
from geo_analyzer.domain.criteria.cite_sources import CiteSources
from geo_analyzer.domain.criteria.easy_to_understand import EasyToUnderstand
from geo_analyzer.domain.criteria.fluency_optimization import FluencyOptimization
from geo_analyzer.domain.criteria.informative import (
    ContentDepth,
    ContentStructure,
    MetadataQuality,
    SchemaMarkup,
)
from geo_analyzer.domain.criteria.keyword_stuffing import KeywordStuffing
from geo_analyzer.domain.criteria.quotation_addition import QuotationAddition
from geo_analyzer.domain.criteria.statistics_addition import StatisticsAddition
from geo_analyzer.domain.criteria.technical_terms import TechnicalTerms
from geo_analyzer.domain.criteria.unique_words import UniqueWords
from geo_analyzer.domain.entities.criterion import CriterionName, CriterionResult
from geo_analyzer.domain.entities.page import PageContent
from geo_analyzer.domain.ports.criterion import Criterion

ALL_CRITERIA: tuple[Criterion, ...] = (
    # Pontuaveis, na ordem de impacto medido no paper
    QuotationAddition(),
    StatisticsAddition(),
    FluencyOptimization(),
    CiteSources(),
    TechnicalTerms(),
    EasyToUnderstand(),
    AuthoritativeTone(),
    UniqueWords(),
    # Anti-padrao
    KeywordStuffing(),
    # Informativos (fora do score)
    ContentStructure(),
    MetadataQuality(),
    SchemaMarkup(),
    ContentDepth(),
)

_BY_NAME: Mapping[CriterionName, Criterion] = {c.name: c for c in ALL_CRITERIA}


def get_criterion(name: CriterionName) -> Criterion:
    return _BY_NAME[name]


def evaluate_all(content: PageContent) -> dict[CriterionName, CriterionResult]:
    """Avalia os 13 criterios sobre o conteudo da pagina."""
    return {criterion.name: criterion.evaluate(content) for criterion in ALL_CRITERIA}


__all__ = [
    "ALL_CRITERIA",
    "evaluate_all",
    "get_criterion",
]
