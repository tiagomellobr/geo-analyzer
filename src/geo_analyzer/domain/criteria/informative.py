"""Heuristicas de SEO classico — **nao avaliadas pelo paper**.

Os quatro criterios deste modulo ficam FORA do GEO Score (CA-001.4). Motivo
registrado nas specs: a unica tecnica de SEO classico que o estudo testou
(keyword stuffing) foi a unica que reduziu a visibilidade. Nao ha evidencia no
paper de que metadados, schema.org, profundidade ou hierarquia de headings
aumentem citacao em motores generativos.

Eles permanecem no produto porque sao uteis para SEO tradicional, sempre
rotulados como diagnostico informativo.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import ClassVar

from geo_analyzer.domain.criteria.scoring import ratio_score
from geo_analyzer.domain.entities.criterion import CriterionName, CriterionResult
from geo_analyzer.domain.entities.page import PageContent

IDEAL_TITLE_LENGTH = (50, 60)
ACCEPTABLE_TITLE_LENGTH = (30, 70)
IDEAL_DESCRIPTION_LENGTH = (150, 160)
ACCEPTABLE_DESCRIPTION_LENGTH = (120, 180)
DEPTH_TARGET_WORDS = 600


@dataclass(frozen=True, slots=True)
class ContentStructure:
    """Hierarquia de titulos e listas."""

    name: ClassVar[CriterionName] = CriterionName.CONTENT_STRUCTURE

    def evaluate(self, content: PageContent) -> CriterionResult:
        h1 = len(content.headings_at(1))
        h2 = len(content.headings_at(2))
        h3 = len(content.headings_at(3))

        if h1 == 1:
            h1_points = 30.0
        elif h1 > 1:
            h1_points = 15.0
        else:
            h1_points = 0.0

        if h2 >= 2:
            h2_points = 30.0
        elif h2 == 1:
            h2_points = 20.0
        else:
            h2_points = 0.0

        h3_points = 10.0 if h3 else 0.0

        if content.list_items >= 3:
            list_points = 30.0
        elif content.list_items >= 1:
            list_points = 15.0
        else:
            list_points = 0.0

        score = h1_points + h2_points + h3_points + list_points
        details = (
            f"{h1} h1, {h2} h2, {h3} h3 e {content.list_items} item(ns) de lista. "
            "Heuristica de SEO classico: nao avaliada pelo estudo GEO."
        )
        return CriterionResult(
            name=self.name,
            score=score,
            passed=score >= 50.0,
            details=details,
        )


@dataclass(frozen=True, slots=True)
class MetadataQuality:
    """Title, meta description e Open Graph."""

    name: ClassVar[CriterionName] = CriterionName.METADATA_QUALITY

    def evaluate(self, content: PageContent) -> CriterionResult:
        title_points = _length_points(
            content.title, IDEAL_TITLE_LENGTH, ACCEPTABLE_TITLE_LENGTH, full=40.0
        )
        description_points = _length_points(
            content.meta_description,
            IDEAL_DESCRIPTION_LENGTH,
            ACCEPTABLE_DESCRIPTION_LENGTH,
            full=40.0,
        )

        og_count = len(content.og_tags)
        if og_count >= 3:
            og_points = 20.0
        elif og_count >= 1:
            og_points = 10.0
        else:
            og_points = 0.0

        score = title_points + description_points + og_points
        title_length = len(content.title or "")
        description_length = len(content.meta_description or "")
        details = (
            f"Title com {title_length} caracteres (ideal 50-60), meta description com "
            f"{description_length} (ideal 150-160), {og_count} tag(s) Open Graph. "
            "Heuristica de SEO classico: nao avaliada pelo estudo GEO."
        )
        return CriterionResult(
            name=self.name,
            score=score,
            passed=score >= 50.0,
            details=details,
        )


def _length_points(
    value: str | None,
    ideal: tuple[int, int],
    acceptable: tuple[int, int],
    *,
    full: float,
) -> float:
    if not value:
        return 0.0
    length = len(value)
    if ideal[0] <= length <= ideal[1]:
        return full
    if acceptable[0] <= length <= acceptable[1]:
        return full * 0.625
    return full * 0.25


@dataclass(frozen=True, slots=True)
class SchemaMarkup:
    """Presenca de JSON-LD schema.org."""

    name: ClassVar[CriterionName] = CriterionName.SCHEMA_MARKUP

    def evaluate(self, content: PageContent) -> CriterionResult:
        types = content.json_ld_types
        score = 100.0 if types else 0.0
        details = (
            f"JSON-LD presente: {', '.join(types)}."
            if types
            else "Nenhum bloco JSON-LD schema.org encontrado."
        ) + " Heuristica de SEO classico: nao avaliada pelo estudo GEO."
        return CriterionResult(
            name=self.name,
            score=score,
            passed=bool(types),
            details=details,
            evidence=types,
        )


@dataclass(frozen=True, slots=True)
class ContentDepth:
    """Volume de conteudo."""

    name: ClassVar[CriterionName] = CriterionName.CONTENT_DEPTH

    def evaluate(self, content: PageContent) -> CriterionResult:
        word_count = content.word_count
        score = ratio_score(word_count, DEPTH_TARGET_WORDS)
        details = (
            f"{word_count} palavras (referencia de mercado: 600+). "
            "Heuristica de SEO classico: nao avaliada pelo estudo GEO."
        )
        return CriterionResult(
            name=self.name,
            score=score,
            passed=word_count >= DEPTH_TARGET_WORDS,
            details=details,
        )
