"""Construtores de dados de teste.

Mantem os testes legiveis: cada teste declara so o que importa para ele.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence

from geo_analyzer.domain.entities.criterion import CriterionName, CriterionResult
from geo_analyzer.domain.entities.page import Heading, Link, PageContent
from geo_analyzer.settings import Settings


def page_content(
    *,
    url: str = "https://exemplo.com/artigo",
    title: str | None = "Um titulo de exemplo",
    meta_description: str | None = "Uma descricao de exemplo.",
    text: str = "Frase simples de exemplo.",
    headings: Sequence[Heading] = (),
    links: Sequence[Link] = (),
    og_tags: Mapping[str, str] | None = None,
    json_ld_types: Sequence[str] = (),
    list_items: int = 0,
    paragraphs: Sequence[str] | None = None,
) -> PageContent:
    return PageContent(
        url=url,
        title=title,
        meta_description=meta_description,
        text=text,
        headings=tuple(headings),
        links=tuple(links),
        og_tags=dict(og_tags or {}),
        json_ld_types=tuple(json_ld_types),
        list_items=list_items,
        paragraphs=tuple(paragraphs if paragraphs is not None else [text]),
    )


def external(href: str, text: str = "fonte") -> Link:
    return Link(href=href, text=text, is_external=True)


def internal(href: str, text: str = "interno") -> Link:
    return Link(href=href, text=text, is_external=False)


def results(**scores: float) -> dict[CriterionName, CriterionResult]:
    """Monta um conjunto de resultados a partir de `nome_do_criterio=score`."""
    out: dict[CriterionName, CriterionResult] = {}
    for raw_name, score in scores.items():
        name = CriterionName(raw_name)
        out[name] = CriterionResult(
            name=name,
            score=float(score),
            passed=score >= 50,
            details="fixture",
        )
    return out


def all_scored_at(score: float) -> dict[CriterionName, CriterionResult]:
    """Todos os criterios pontuaveis no mesmo score, sem keyword stuffing."""
    from geo_analyzer.domain.criteria.catalog import scored_names

    out = {name.value: score for name in scored_names()}
    built = results(**out)
    built[CriterionName.KEYWORD_STUFFING] = CriterionResult(
        name=CriterionName.KEYWORD_STUFFING,
        score=100.0,
        passed=True,
        details="sem stuffing",
    )
    return built


def settings_with(base: Settings, **overrides: object) -> Settings:
    """Copia de `base` com `overrides` **validados** (`model_copy` nao valida:
    uma string em campo `SecretStr` passaria crua)."""
    values = {name: getattr(base, name) for name in type(base).model_fields}
    values.update(overrides)
    return Settings(_env_file=None, **values)  # type: ignore[call-arg, arg-type]
