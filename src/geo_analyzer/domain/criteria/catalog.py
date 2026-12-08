"""Catalogo dos criterios: natureza, peso e procedencia no estudo.

Fonte unica de verdade sobre "de onde vem cada numero". Consumido pelo score,
pela priorizacao de recomendacoes e pela UI, de modo que nenhum percentual seja
reescrito em outro lugar (premissa global 9 das specs).

Pesos: participacao proporcional de cada metodo no ganho total de PAWC medido na
Tabela 1 do paper — `peso_i = delta_i / 182,1`.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from types import MappingProxyType

from geo_analyzer.domain.entities.criterion import CriterionKind, CriterionName

PAPER_DELTA_SUM = 182.1
"""Soma dos deltas positivos de PAWC: 42,6 + 32,8 + 28,7 + 27,7 + 18,5 + 13,8 + 11,8 + 6,2."""

PAPER_BASELINE_PAWC = 19.5
"""PAWC da fonte sem otimizacao na Tabela 1 do paper: a referencia de todos os deltas."""

NOT_EVALUATED = "Heuristica de SEO classico: nao avaliada pelo estudo GEO."


@dataclass(frozen=True, slots=True)
class CriterionSpec:
    """Metadados de um criterio."""

    name: CriterionName
    kind: CriterionKind
    label: str
    weight: float
    paper_delta: float | None
    paper_note: str
    effort: str
    """Esforco estimado de implementacao pelo usuario: baixo, medio ou alto (CA-008.1)."""


def default_paper_note(delta: float) -> str:
    """Procedencia de um criterio sem ressalva: so o delta da Tabela 1.

    Comparar o `paper_note` com isto diz se o criterio tem ressalva propria
    (significancia contestada, classificacao de nao-performante), sem duplicar
    essa informacao em um segundo campo.
    """
    return f"Tabela 1 do paper: {delta:+.1f}% em Position-Adjusted Word Count."


def _scored(
    name: CriterionName,
    label: str,
    delta: float,
    weight: float,
    effort: str,
    note: str = "",
) -> CriterionSpec:
    return CriterionSpec(
        name=name,
        kind=CriterionKind.SCORED,
        label=label,
        weight=weight,
        paper_delta=delta,
        paper_note=note or default_paper_note(delta),
        effort=effort,
    )


CATALOG: Mapping[CriterionName, CriterionSpec] = MappingProxyType(
    {
        CriterionName.QUOTATION_ADDITION: _scored(
            CriterionName.QUOTATION_ADDITION,
            "Citacoes diretas (aspas com fonte)",
            42.6,
            0.23,
            "medio",
        ),
        CriterionName.STATISTICS_ADDITION: _scored(
            CriterionName.STATISTICS_ADDITION,
            "Dados e estatisticas",
            32.8,
            0.18,
            "medio",
        ),
        CriterionName.FLUENCY_OPTIMIZATION: _scored(
            CriterionName.FLUENCY_OPTIMIZATION,
            "Fluidez e legibilidade",
            28.7,
            0.16,
            "alto",
        ),
        CriterionName.CITE_SOURCES: _scored(
            CriterionName.CITE_SOURCES,
            "Referencias a fontes externas",
            27.7,
            0.15,
            "baixo",
        ),
        CriterionName.TECHNICAL_TERMS: _scored(
            CriterionName.TECHNICAL_TERMS,
            "Termos tecnicos",
            18.5,
            0.10,
            "medio",
        ),
        CriterionName.EASY_TO_UNDERSTAND: _scored(
            CriterionName.EASY_TO_UNDERSTAND,
            "Facil de entender",
            13.8,
            0.08,
            "alto",
        ),
        CriterionName.AUTHORITATIVE_TONE: _scored(
            CriterionName.AUTHORITATIVE_TONE,
            "Tom autoritativo",
            11.8,
            0.07,
            "medio",
            note=(
                "Tabela 1 do paper: +11,8% em Position-Adjusted Word Count, mas a secao 4 "
                'afirma "no significant improvement" e classifica o metodo como '
                "nao-performante. Contradicao da propria fonte: peso baixo no produto."
            ),
        ),
        CriterionName.UNIQUE_WORDS: _scored(
            CriterionName.UNIQUE_WORDS,
            "Vocabulario unico",
            6.2,
            0.03,
            "baixo",
            note=(
                "Tabela 1 do paper: +6,2% em Position-Adjusted Word Count. Classificado "
                "pelo paper como metodo nao-performante: retorno baixo."
            ),
        ),
        CriterionName.KEYWORD_STUFFING: CriterionSpec(
            name=CriterionName.KEYWORD_STUFFING,
            kind=CriterionKind.ANTIPATTERN,
            label="Keyword stuffing (anti-padrao)",
            weight=0.0,
            paper_delta=-8.7,
            paper_note=(
                "Tabela 1 do paper: -8,7% em Position-Adjusted Word Count (-9,1% medido no "
                "Perplexity.ai). Unica tecnica testada que REDUZIU a visibilidade."
            ),
            effort="baixo",
        ),
        CriterionName.CONTENT_STRUCTURE: CriterionSpec(
            name=CriterionName.CONTENT_STRUCTURE,
            kind=CriterionKind.INFORMATIVE,
            label="Estrutura de conteudo",
            weight=0.0,
            paper_delta=None,
            paper_note=NOT_EVALUATED,
            effort="baixo",
        ),
        CriterionName.METADATA_QUALITY: CriterionSpec(
            name=CriterionName.METADATA_QUALITY,
            kind=CriterionKind.INFORMATIVE,
            label="Qualidade dos metadados",
            weight=0.0,
            paper_delta=None,
            paper_note=NOT_EVALUATED,
            effort="baixo",
        ),
        CriterionName.SCHEMA_MARKUP: CriterionSpec(
            name=CriterionName.SCHEMA_MARKUP,
            kind=CriterionKind.INFORMATIVE,
            label="Schema.org (JSON-LD)",
            weight=0.0,
            paper_delta=None,
            paper_note=NOT_EVALUATED,
            effort="medio",
        ),
        CriterionName.CONTENT_DEPTH: CriterionSpec(
            name=CriterionName.CONTENT_DEPTH,
            kind=CriterionKind.INFORMATIVE,
            label="Profundidade do conteudo",
            weight=0.0,
            paper_delta=None,
            paper_note=NOT_EVALUATED,
            effort="alto",
        ),
    }
)


def _names_of_kind(kind: CriterionKind) -> tuple[CriterionName, ...]:
    return tuple(name for name, spec in CATALOG.items() if spec.kind is kind)


def scored_names() -> tuple[CriterionName, ...]:
    """Os 8 criterios que compoem o GEO Score, do maior para o menor peso."""
    return _names_of_kind(CriterionKind.SCORED)


def antipattern_names() -> tuple[CriterionName, ...]:
    return _names_of_kind(CriterionKind.ANTIPATTERN)


def informative_names() -> tuple[CriterionName, ...]:
    return _names_of_kind(CriterionKind.INFORMATIVE)


def base_weights() -> Mapping[CriterionName, float]:
    return MappingProxyType({name: CATALOG[name].weight for name in scored_names()})
