"""Tools de instrucao e catalogo: `geo_guide` e `geo_list_criteria` (CA-024.1, CA-024.2).

As duas sao de leitura local: nao tocam banco, rede nem LLM. Sao as primeiras
porque o resto so faz sentido depois delas — e porque uma delas e a unica que
diz ao agente o que **nao** fazer.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable

from geo_analyzer.domain.criteria.catalog import CATALOG
from geo_analyzer.domain.criteria.profiles import (
    PROFILE_BOOSTS,
    available_profiles,
    weights_for,
)
from geo_analyzer.domain.entities.criterion import CriterionKind
from geo_analyzer.interface.mcp import guide as guide_text
from geo_analyzer.interface.mcp.analysis import KIND_LABELS
from geo_analyzer.interface.mcp.context import McpContext
from geo_analyzer.interface.mcp.envelope import Envelope
from geo_analyzer.interface.mcp.schemas import (
    CriteriaData,
    CriterionInfo,
    GuideData,
    GuideTopic,
    ProfileInfo,
)

GUIDE_DESCRIPTION = (
    "Como usar estas tools e como interpretar o GEO Score. Chame uma vez antes da primeira "
    "analise: traz o fluxo recomendado, o que o score e e nao e, os criterios pontuaveis x os "
    "informativos de SEO, as ressalvas do proprio paper, o efeito da posicao no ranking, os "
    "limites de contexto e a proibicao de inventar dado. Topicos: " + ", ".join(guide_text.TOPICS)
)

CRITERIA_DESCRIPTION = (
    "Catalogo dos 13 criterios: natureza (pontuavel, anti-padrao, informativo de SEO), peso no "
    "perfil pedido, delta de PAWC medido no paper, ressalvas e o que cada heuristica olha no "
    "texto. Tambem lista os 5 perfis de peso. Nao analisa nada: e referencia."
)


def build_guide(ctx: McpContext) -> Callable[..., Awaitable[Envelope[GuideData]]]:
    """`geo_guide`: texto fixo, sem LLM, sem banco, sem rede."""

    async def geo_guide(topic: GuideTopic | None = None) -> Envelope[GuideData]:
        chosen = topic or guide_text.OVERVIEW
        data = GuideData(
            topic=chosen,
            text=guide_text.guide(chosen),
            topics=list(guide_text.TOPICS),
        )
        return Envelope[GuideData](
            summary=f"Guia do GEO Analyzer, topico '{chosen}'. Leia antes de reportar qualquer "
            "numero ao usuario.",
            data=data,
        )

    return geo_guide


def build_list_criteria(ctx: McpContext) -> Callable[..., Awaitable[Envelope[CriteriaData]]]:
    """`geo_list_criteria`: o catalogo, lido do dominio e nunca redigitado."""

    async def geo_list_criteria(weight_profile: str | None = None) -> Envelope[CriteriaData]:
        profile = ctx.profile_or_default(weight_profile)
        weights = weights_for(profile)

        criteria = [
            CriterionInfo(
                name=name.value,
                label=spec.label,
                kind=KIND_LABELS[spec.kind],
                in_score=spec.kind is CriterionKind.SCORED,
                weight=round(weights[name], 4) if spec.kind is CriterionKind.SCORED else None,
                paper_delta=spec.paper_delta,
                paper_note=spec.paper_note,
                effort=spec.effort,
                measures=guide_text.MEASURES[name],
            )
            for name, spec in CATALOG.items()
        ]
        data = CriteriaData(
            weight_profile=profile,
            criteria=criteria,
            profiles=[
                ProfileInfo(
                    name=perfil,
                    weights={
                        name.value: round(value, 4) for name, value in weights_for(perfil).items()
                    },
                    boosted=sorted(name.value for name in PROFILE_BOOSTS[perfil]),
                )
                for perfil in available_profiles()
            ],
        )
        pontuaveis = sum(1 for item in criteria if item.in_score)
        return Envelope[CriteriaData](
            summary=(
                f"{pontuaveis} criterios compoem o GEO Score no perfil {profile}; "
                f"{len(criteria) - pontuaveis} ficam fora dele (anti-padrao e SEO classico)."
            ),
            data=data,
        )

    return geo_list_criteria
