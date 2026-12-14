"""View model do plano de acao de uma pagina (SPEC-008).

Funcao pura, par das outras queries: recebe a pagina, os resultados por
criterio, as sugestoes ja gravadas e devolve tudo o que a tela mostra — plano
priorizado, score potencial, aviso de rank e o bloco separado de SEO classico.
Nenhuma consulta e nenhuma decisao de UI vivem aqui.

Duas separacoes que a CA-008.1 exige e que esta funcao garante:

- **criterio informativo de SEO nunca se mistura ao plano GEO.** Ele nao tem
  peso, nao entra no score e nao foi medido pelo estudo; aparece em bloco
  proprio e rotulado;
- **o score potencial e recalculo, nao soma.** Ele vem de
  `estimate_potential_score`, que roda `calculate_geo_score` de novo com os
  criterios recomendados no alvo. A tela o rotula como estimativa e exibe a
  ressalva da secao 5.3 do paper, onde a combinacao de metodos se mostrou nao
  aditiva.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass

from geo_analyzer.domain.criteria.catalog import CATALOG, informative_names
from geo_analyzer.domain.criteria.score import GeoScore, calculate_geo_score
from geo_analyzer.domain.entities.criterion import CriterionName, CriterionResult
from geo_analyzer.domain.entities.page import Badge, Page
from geo_analyzer.domain.entities.rewrite import RewriteSuggestion
from geo_analyzer.domain.rank_advice import RankAdvice, advise
from geo_analyzer.domain.recommendations import (
    Recommendation,
    build_recommendations,
    estimate_potential_score,
)

NON_ADDITIVE_NOTICE = (
    "Estimativa, não previsão de visibilidade: a §5.3 do paper mostra que "
    "combinar métodos não é aditivo. O melhor par medido (Fluency + Statistics) "
    "ficou mais de 5,5% acima do melhor método isolado, e as combinações com "
    "Cite Sources ficaram em 31,4% em média. O número ao lado é o GEO Score "
    "recalculado com os critérios recomendados no alvo, nada mais."
)
"""Ressalva obrigatoria da CA-008.3, ao lado do score potencial."""

INFORMATIVE_BLOCK_TITLE = "SEO clássico (fora do GEO Score e fora do estudo)"
INFORMATIVE_BLOCK_NOTE = (
    "Heurísticas de SEO clássico, úteis para o site, mas não avaliadas pelo "
    "estudo GEO: elas não entram no score nem no plano de ação acima."
)

NO_KEY_TOOLTIP = "Configure OPENROUTER_API_KEY no .env para gerar sugestões de reescrita."
"""Tooltip do botao desabilitado (CA-008.2)."""


@dataclass(frozen=True, slots=True)
class SuggestionGroup:
    """As sugestoes de reescrita de um criterio, no modo antes/depois."""

    target: CriterionName
    label: str
    items: tuple[RewriteSuggestion, ...]

    @property
    def has_placeholder(self) -> bool:
        return any(item.has_placeholder for item in self.items)


@dataclass(frozen=True, slots=True)
class ActionPlanView:
    """Plano de acao completo de uma pagina."""

    page: Page
    profile: str
    recommendations: tuple[Recommendation, ...]
    current: GeoScore
    potential: GeoScore
    rank_advice: RankAdvice
    informative: tuple[CriterionResult, ...]
    suggestions: tuple[SuggestionGroup, ...] = ()
    llm_enabled: bool = False
    available: bool = True
    """A pagina foi analisada? Sem analise nao ha plano a mostrar.

    Uma pagina que falhou no download nao tem criterio avaliado, e as funcoes
    puras tratam criterio ausente como zero (igual ao score). Mostrar o plano
    nesse estado anunciaria "score atual 0,0 -> estimado 92,0" e recomendaria
    adicionar citacoes a um texto que o app nunca leu — diagnostico inventado
    sobre analise que nao existe. Mesma regra do botao "Comparar" (CA-007.2),
    que so aparece em job com retrato completo.
    """

    @property
    def gain(self) -> float:
        """Pontos que o plano inteiro devolveria, pelo recalculo."""
        return self.potential.value - self.current.value

    @property
    def potential_badge(self) -> Badge:
        return self.potential.badge

    @property
    def has_plan(self) -> bool:
        return self.available and bool(self.recommendations)

    @property
    def top(self) -> Recommendation | None:
        """A recomendacao de maior impacto, destacada no topo da tela."""
        return self.recommendations[0] if self.recommendations else None

    @property
    def notice(self) -> str:
        return NON_ADDITIVE_NOTICE

    @property
    def rewrite_tooltip(self) -> str | None:
        return None if self.llm_enabled else NO_KEY_TOOLTIP


def build_action_plan(
    page: Page,
    results: Mapping[CriterionName, CriterionResult],
    *,
    profile: str,
    suggestions: Sequence[RewriteSuggestion] = (),
    llm_enabled: bool = False,
) -> ActionPlanView:
    """Monta a view do plano de acao (CA-008.1 a CA-008.6).

    O score atual e **recalculado** a partir dos mesmos resultados, em vez de
    lido de `pages.geo_score`: o potencial sai do recalculo, e comparar um
    numero recalculado com outro gravado faria a diferenca carregar qualquer
    divergencia de arredondamento ou de perfil entre as duas origens.
    """
    recommendations = build_recommendations(results, profile=profile)
    return ActionPlanView(
        page=page,
        profile=profile,
        recommendations=recommendations,
        current=calculate_geo_score(results, profile),
        potential=estimate_potential_score(results, recommendations, profile=profile),
        rank_advice=advise(page.current_rank),
        informative=tuple(results[name] for name in informative_names() if name in results),
        suggestions=_grouped(suggestions),
        llm_enabled=llm_enabled,
        available=page.analyzed,
    )


def _grouped(suggestions: Sequence[RewriteSuggestion]) -> tuple[SuggestionGroup, ...]:
    """Agrupa por criterio, preservando a ordem em que vieram do repositorio."""
    order: list[CriterionName] = []
    buckets: dict[CriterionName, list[RewriteSuggestion]] = {}
    for item in suggestions:
        if item.target not in buckets:
            order.append(item.target)
            buckets[item.target] = []
        buckets[item.target].append(item)
    return tuple(
        SuggestionGroup(target=name, label=CATALOG[name].label, items=tuple(buckets[name]))
        for name in order
    )
