"""GEO Score: soma ponderada dos 8 criterios do paper, com penalidade de stuffing.

**O que este score NAO e** (CA-001.5b): ele e um proxy heuristico de
caracteristicas do conteudo. A metrica do paper (Position-Adjusted Word Count)
mede a participacao citacional da pagina dentro de uma resposta efetivamente
gerada por um motor generativo, e exige rodar uma engine sobre queries — o que a
SPEC-022 implementa separadamente.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from types import MappingProxyType

from geo_analyzer.domain.criteria.catalog import antipattern_names, scored_names
from geo_analyzer.domain.criteria.profiles import DEFAULT_PROFILE, weights_for
from geo_analyzer.domain.entities.criterion import CriterionName, CriterionResult
from geo_analyzer.domain.entities.page import Badge

STUFFING_PENALTY_FACTOR = 0.09
"""Penalidade maxima de 9%, refletindo os -8,7% de PAWC medidos no paper."""

SCORE_TYPE = "heuristic_proxy"
"""Rotulo exportado junto ao score (CA-001.5b)."""

PROXY_LABEL = "proxy heurístico de conteúdo — não é medição de citação real"
"""Texto exato da CA-001.5b. Obrigatorio em toda tela e export que mostre o score.

O paper nao define score por pagina: o que o produto calcula e uma construcao
propria com pesos derivados dos deltas de PAWC. Quem ve o numero precisa ver
isso junto, sempre."""


@dataclass(frozen=True, slots=True)
class GeoScore:
    """Resultado do calculo, com o caminho todo visivel para a UI e os exports."""

    value: float
    badge: Badge
    weighted_sum: float
    stuffing_severity: float
    profile: str
    weights_used: Mapping[CriterionName, float] = field(default_factory=dict)

    @property
    def score_type(self) -> str:
        return SCORE_TYPE

    @property
    def stuffing_penalty_points(self) -> float:
        """Quantos pontos a penalidade de stuffing removeu."""
        return self.weighted_sum - self.value


def effective_weights(
    profile: str = DEFAULT_PROFILE,
    *,
    ignored: frozenset[CriterionName] = frozenset(),
) -> Mapping[CriterionName, float]:
    """Pesos do perfil, renormalizados sem os criterios ignorados (CA-024.3).

    `ignored` existe para o criterio que o **formato da entrada** nao permite
    medir: um texto puro nao carrega link, e `cite_sources` ali nao vale zero —
    ele nao foi medido. Zerar o criterio faria a tool do MCP recomendar
    adicionar fontes para fechar um gap que nao existe; tira-lo do calculo e
    dividir o peso entre os demais mede o que o texto de fato mostrou.

    Sem `ignored` (o caso de toda pagina baixada) o resultado e exatamente
    `weights_for(profile)`.
    """
    weights = weights_for(profile)
    if not ignored:
        return weights
    kept = {name: weights[name] for name in scored_names() if name not in ignored}
    total = sum(kept.values())
    if total <= 0.0:
        return MappingProxyType({})
    return MappingProxyType({name: value / total for name, value in kept.items()})


def calculate_geo_score(
    results: Mapping[CriterionName, CriterionResult],
    profile: str = DEFAULT_PROFILE,
    *,
    ignored: frozenset[CriterionName] = frozenset(),
) -> GeoScore:
    """Calcula o GEO Score (0-100).

    Criterio ausente conta como zero: a pagina nao demonstrou aquele atributo.
    Criterios informativos sao ignorados por construcao — eles nao estao em
    `scored_names()`.

    `ignored` e diferente de ausente: o criterio sai do calculo e o peso dele e
    redistribuido entre os outros, em vez de entrar como zero (ver
    `effective_weights`).
    """
    weights = effective_weights(profile, ignored=ignored)

    weighted_sum = 0.0
    for name, weight in weights.items():
        result = results.get(name)
        weighted_sum += weight * (result.score if result else 0.0)

    severity = _stuffing_severity(results)
    value = weighted_sum * (1.0 - STUFFING_PENALTY_FACTOR * severity)

    return GeoScore(
        value=value,
        badge=Badge.from_score(value),
        weighted_sum=weighted_sum,
        stuffing_severity=severity,
        profile=profile,
        weights_used=weights,
    )


def _stuffing_severity(results: Mapping[CriterionName, CriterionResult]) -> float:
    """Severidade do anti-padrao; zero quando o criterio nao foi avaliado."""
    severities = [results[name].severity for name in antipattern_names() if name in results]
    return max(severities) if severities else 0.0
