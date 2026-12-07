"""Perfis de peso por tipo de conteudo (CA-001.5c).

A secao 5.1 do paper mostra que o metodo mais eficaz varia por dominio da
query. O produto reflete isso reforcando os criterios pertinentes e
renormalizando os pesos para somar 1,0.

| Dominio / tipo (paper)                     | Metodo que se destaca |
|--------------------------------------------|-----------------------|
| Perguntas factuais                         | Cite Sources          |
| Debate, historico                          | Authoritative         |
| Law & Government, opiniao                  | Statistics Addition   |
| People & Society, explicacao, historia      | Quotation Addition    |
"""

from __future__ import annotations

from collections.abc import Mapping
from types import MappingProxyType

from geo_analyzer.domain.criteria.catalog import base_weights, scored_names
from geo_analyzer.domain.entities.criterion import CriterionName
from geo_analyzer.domain.errors import UnknownWeightProfile

BOOST_FACTOR = 1.3
"""Fator aplicado aos criterios reforcados antes da renormalizacao."""

DEFAULT_PROFILE = "geral"

PROFILE_BOOSTS: Mapping[str, frozenset[CriterionName]] = MappingProxyType(
    {
        DEFAULT_PROFILE: frozenset(),
        "factual": frozenset({CriterionName.CITE_SOURCES}),
        "opiniao_debate": frozenset(
            {CriterionName.AUTHORITATIVE_TONE, CriterionName.STATISTICS_ADDITION}
        ),
        "juridico_governo": frozenset({CriterionName.STATISTICS_ADDITION}),
        "sociedade_historia": frozenset({CriterionName.QUOTATION_ADDITION}),
    }
)


def weights_for(profile: str) -> Mapping[CriterionName, float]:
    """Pesos do perfil, renormalizados para somar exatamente 1,0."""
    try:
        boosted = PROFILE_BOOSTS[profile]
    except KeyError as exc:
        disponiveis = ", ".join(sorted(PROFILE_BOOSTS))
        raise UnknownWeightProfile(
            f"perfil de pesos desconhecido: '{profile}'. Disponiveis: {disponiveis}"
        ) from exc

    base = base_weights()
    raw = {name: base[name] * (BOOST_FACTOR if name in boosted else 1.0) for name in scored_names()}
    total = sum(raw.values())
    return MappingProxyType({name: value / total for name, value in raw.items()})


def available_profiles() -> tuple[str, ...]:
    return tuple(sorted(PROFILE_BOOSTS))
