"""Plano de acao: recomendacoes priorizadas por impacto (T-008.1, CA-008.1).

Funcao pura de dominio. Recebe os resultados por criterio e o perfil de pesos
ativo e devolve a lista de recomendacoes **ordenada pelo impacto estimado no
GEO Score**, que e o que a CA-008.1 pede: `peso_do_criterio x (100 - score)`.

Tres decisoes que o codigo aplica e que vale enunciar:

1. **O impacto e medido em pontos de score, nao em "alta/media/baixa".** Subir
   um criterio ao alvo acrescenta `peso x gap` ao somatorio ponderado — e
   exatamente essa a conta. Isso tambem da ao anti-padrao uma posicao honesta
   na mesma lista: o `keyword_stuffing` nao tem peso (nao soma), mas custa
   `STUFFING_PENALTY_FACTOR x severidade x somatorio` pontos, que e o quanto
   remove-lo devolve.
2. **O `keyword_stuffing` vira recomendacao de REMOCAO, nunca de adicao.** E o
   unico metodo do paper com delta negativo: pedir "mais" dele seria recomendar
   piorar.
3. **`easy_to_understand` e `technical_terms` nunca sao recomendados juntos
   para elevacao maxima** (CA-008.6). Simplificar ao maximo e tecnificar ao
   maximo sao exigencias opostas sobre o mesmo paragrafo; prometer as duas
   produz um plano impossivel. Vence o de maior peso **no perfil ativo**, e o
   outro acompanha como alternativa, com o trade-off escrito.

Os criterios informativos de SEO (CA-001.4) nao entram aqui por construcao:
eles nao estao em `scored_names()`, nao tem peso e nao pertencem ao plano GEO.
A UI os mostra em bloco separado.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from enum import StrEnum

from geo_analyzer.domain.criteria.catalog import CATALOG, default_paper_note, scored_names
from geo_analyzer.domain.criteria.keyword_stuffing import SEVERITY_FAIL_THRESHOLD
from geo_analyzer.domain.criteria.profiles import DEFAULT_PROFILE
from geo_analyzer.domain.criteria.score import (
    STUFFING_PENALTY_FACTOR,
    GeoScore,
    calculate_geo_score,
    effective_weights,
)
from geo_analyzer.domain.entities.criterion import CriterionName, CriterionResult

TARGET_SCORE = 100.0
"""Alvo de elevacao de um criterio recomendado. O teto do score ja e 100."""

LOW_SCORE_THRESHOLD = 50.0
"""Abaixo disso o criterio e considerado baixo (mesmo corte de `passed`)."""

TENSIONED_PAIR: tuple[CriterionName, CriterionName] = (
    CriterionName.EASY_TO_UNDERSTAND,
    CriterionName.TECHNICAL_TERMS,
)
"""Par tensionado da CA-008.6: elevar os dois ao maximo se contradiz."""

TRADE_OFF_TEXT: Mapping[CriterionName, str] = {
    CriterionName.TECHNICAL_TERMS: (
        "Alternativa: em vez de reforçar a terminologia técnica, simplificar a "
        "linguagem. Os dois caminhos puxam o texto em direções opostas — mais "
        "termos técnicos reduzem a facilidade de leitura, e vice-versa. Escolha "
        "um; o perfil de pesos ativo favorece o outro."
    ),
    CriterionName.EASY_TO_UNDERSTAND: (
        "Alternativa: em vez de simplificar a linguagem, reforçar a terminologia "
        "técnica do assunto. Os dois caminhos puxam o texto em direções opostas — "
        "simplificar reduz a densidade de termos técnicos, e vice-versa. Escolha "
        "um; o perfil de pesos ativo favorece o outro."
    ),
}
"""Texto do trade-off, na voz de quem **nao** foi escolhido."""

STUFFING_ACTION = (
    "Remova a repetição artificial de palavras-chave. No estudo esta é a única "
    "técnica medida que REDUZIU a visibilidade (-8,7% de PAWC); aqui ela está "
    "descontando pontos do GEO Score."
)

LOW_RETURN_NAMES: frozenset[CriterionName] = frozenset({CriterionName.UNIQUE_WORDS})
"""Criterios que o proprio paper classifica como nao-performantes."""


class RecommendationKind(StrEnum):
    """O que fazer com o criterio."""

    IMPROVE = "improve"
    """Elevar o criterio em direcao ao alvo."""

    REMOVE = "remove"
    """Retirar o padrao detectado (so o anti-padrao chega aqui)."""


@dataclass(frozen=True, slots=True)
class Recommendation:
    """Uma recomendacao do plano de acao, com tudo que a UI precisa mostrar."""

    name: CriterionName
    label: str
    kind: RecommendationKind
    score: float
    weight: float
    impact: float
    """Pontos de GEO Score que a acao devolve, no perfil ativo."""
    effort: str
    paper_delta: float | None
    paper_note: str
    details: str
    """O `details` do proprio criterio: o diagnostico que gerou a recomendacao."""
    evidence: tuple[str, ...] = ()
    alternative: Alternative | None = None

    @property
    def gap(self) -> float:
        return TARGET_SCORE - self.score

    @property
    def has_caveat(self) -> bool:
        """O criterio tem ressalva propria no paper (significancia contestada,
        classificacao de nao-performante), e nao so o delta da Tabela 1."""
        if self.paper_delta is None:
            return False
        return self.paper_note != default_paper_note(self.paper_delta)

    @property
    def low_return(self) -> bool:
        """Metodo classificado como nao-performante pelo estudo (CA-008.1)."""
        return self.name in LOW_RETURN_NAMES

    @property
    def removal(self) -> bool:
        return self.kind is RecommendationKind.REMOVE


@dataclass(frozen=True, slots=True)
class Alternative:
    """O lado nao escolhido de um par tensionado (CA-008.6)."""

    name: CriterionName
    label: str
    score: float
    weight: float
    trade_off: str


def build_recommendations(
    results: Mapping[CriterionName, CriterionResult],
    *,
    profile: str = DEFAULT_PROFILE,
    ignored: frozenset[CriterionName] = frozenset(),
) -> tuple[Recommendation, ...]:
    """Recomendacoes do plano de acao, da maior para a menor prioridade.

    Criterio ausente conta como score zero, igual ao `calculate_geo_score`: a
    pagina nao demonstrou o atributo, e isso e justamente o que ha para
    recomendar. Criterio ja no alvo sai da lista — impacto zero nao e acao.

    `ignored` tira o criterio da lista **e** do calculo de impacto dos outros
    (CA-024.3): recomendar "cite fontes" a um texto puro, em que nao ha como
    medir link, mandaria o usuario fechar um gap que ninguem mediu.
    """
    weights = effective_weights(profile, ignored=ignored)
    weighted_sum = _weighted_sum(results, weights)
    suppressed = _suppressed_by_tension(results, weights)

    items: list[Recommendation] = []
    for name in scored_names():
        if name in suppressed or name in ignored:
            continue
        result = results.get(name)
        score = result.score if result else 0.0
        if score >= TARGET_SCORE:
            continue
        spec = CATALOG[name]
        items.append(
            Recommendation(
                name=name,
                label=spec.label,
                kind=RecommendationKind.IMPROVE,
                score=score,
                weight=weights[name],
                impact=weights[name] * (TARGET_SCORE - score),
                effort=spec.effort,
                paper_delta=spec.paper_delta,
                paper_note=spec.paper_note,
                details=result.details if result else "Critério não avaliado nesta página.",
                evidence=result.evidence if result else (),
                alternative=_alternative_for(name, results, weights),
            )
        )

    stuffing = _stuffing_recommendation(results, weighted_sum)
    if stuffing is not None:
        items.append(stuffing)

    return tuple(sorted(items, key=lambda item: (-item.impact, item.name.value)))


def estimate_potential_score(
    results: Mapping[CriterionName, CriterionResult],
    recommendations: Sequence[Recommendation],
    *,
    profile: str = DEFAULT_PROFILE,
    ignored: frozenset[CriterionName] = frozenset(),
) -> GeoScore:
    """Score estimado com as recomendacoes aplicadas (T-008.5, CA-008.3).

    **Recalcula** `calculate_geo_score` com os criterios recomendados elevados
    ao alvo, em vez de somar os impactos: a penalidade de stuffing multiplica o
    somatorio, entao a soma de ganhos isolados nao bate com o recalculo sempre
    que ha stuffing — e e justamente nesse caso que a diferenca importa.

    Nao e previsao de visibilidade: a secao 5.3 do paper mostra que combinar
    metodos nao e aditivo (o melhor par, Fluency + Statistics, fica mais de
    5,5% acima do melhor isolado). A UI rotula o numero como estimativa.
    """
    elevated = dict(results)
    for item in recommendations:
        target = CriterionResult(
            name=item.name,
            score=TARGET_SCORE,
            passed=True,
            details="estimativa: criterio elevado ao alvo",
        )
        elevated[item.name] = target
    return calculate_geo_score(elevated, profile, ignored=ignored)


# ----------------------------------------------------------------- internals


def _weighted_sum(
    results: Mapping[CriterionName, CriterionResult],
    weights: Mapping[CriterionName, float],
) -> float:
    """Somatorio ponderado atual — a base da penalidade de stuffing."""
    total = 0.0
    for name, weight in weights.items():
        result = results.get(name)
        total += weight * (result.score if result else 0.0)
    return total


def _suppressed_by_tension(
    results: Mapping[CriterionName, CriterionResult],
    weights: Mapping[CriterionName, float],
) -> frozenset[CriterionName]:
    """O lado perdedor do par tensionado, quando os dois estao baixos (CA-008.6).

    Fora desse caso nada e suprimido: um dos dois ja alto nao cria contradicao
    nenhuma — elevar o que falta e compativel com manter o que ja esta bom.
    """
    first, second = TENSIONED_PAIR
    if first not in weights or second not in weights:
        # Um dos dois fora do calculo (criterio nao mensuravel no formato da
        # entrada, CA-024.3): sem os dois na mesa nao ha contradicao a resolver.
        return frozenset()
    if not (_is_low(results, first) and _is_low(results, second)):
        return frozenset()
    loser = second if weights[first] > weights[second] else first
    return frozenset({loser})


def _alternative_for(
    name: CriterionName,
    results: Mapping[CriterionName, CriterionResult],
    weights: Mapping[CriterionName, float],
) -> Alternative | None:
    """A alternativa anexada ao vencedor do par tensionado."""
    if name not in TENSIONED_PAIR:
        return None
    suppressed = _suppressed_by_tension(results, weights)
    if not suppressed or name in suppressed:
        return None
    other = next(iter(suppressed))
    result = results.get(other)
    return Alternative(
        name=other,
        label=CATALOG[other].label,
        score=result.score if result else 0.0,
        weight=weights.get(other, 0.0),
        trade_off=TRADE_OFF_TEXT[other],
    )


def _is_low(results: Mapping[CriterionName, CriterionResult], name: CriterionName) -> bool:
    result = results.get(name)
    return (result.score if result else 0.0) < LOW_SCORE_THRESHOLD


def _stuffing_recommendation(
    results: Mapping[CriterionName, CriterionResult],
    weighted_sum: float,
) -> Recommendation | None:
    """Recomendacao de remocao, so quando o anti-padrao foi mesmo detectado.

    O impacto e em pontos de score, como o dos demais: a penalidade retira
    `STUFFING_PENALTY_FACTOR x severidade` do somatorio ponderado, e e isso que
    remover a repeticao devolve.
    """
    result = results.get(CriterionName.KEYWORD_STUFFING)
    if result is None or result.severity < SEVERITY_FAIL_THRESHOLD:
        return None
    spec = CATALOG[CriterionName.KEYWORD_STUFFING]
    return Recommendation(
        name=CriterionName.KEYWORD_STUFFING,
        label=spec.label,
        kind=RecommendationKind.REMOVE,
        score=result.score,
        weight=0.0,
        impact=STUFFING_PENALTY_FACTOR * result.severity * weighted_sum,
        effort=spec.effort,
        paper_delta=spec.paper_delta,
        paper_note=spec.paper_note,
        details=f"{result.details} {STUFFING_ACTION}",
        evidence=result.evidence,
    )
