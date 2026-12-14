"""Aviso de posicao no ranking (T-008.6, CA-008.4).

A secao 5.2 do paper (Tabela 2) mede o efeito das otimizacoes **por posicao da
fonte no ranking de busca**, e o achado e contraintuitivo: as mesmas tecnicas
que mais ajudam quem esta em 5o lugar *prejudicam* quem ja esta em 1o.

O produto nao esconde isso. Quem informa que a pagina ja esta no topo recebe o
aviso de perda potencial; quem esta no fim da primeira pagina recebe o ganho
esperado, que reforca a prioridade; quem nao sabe (o default) recebe a tabela
inteira e decide. **O aviso nunca oculta nem bloqueia recomendacao alguma**: e
informacao sobre o risco, nao um veto.

Funcao pura: recebe o rank (1-5 ou None) e devolve o aviso. Sem I/O, sem UI.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from enum import StrEnum
from types import MappingProxyType

from geo_analyzer.domain.entities.criterion import CriterionName

MIN_RANK = 1
MAX_RANK = 5
"""O estudo mede as 5 primeiras posicoes (Tabela 2)."""

TOP_RANKS = (1, 2)
BOTTOM_RANKS = (4, 5)


class RankAdviceKind(StrEnum):
    """Natureza do aviso para a faixa de rank informada."""

    LOSS = "loss"
    """Rank 1-2: as otimizacoes reduziram a visibilidade nessa faixa."""

    GAIN = "gain"
    """Rank 4-5: as otimizacoes renderam ganho expressivo nessa faixa."""

    UNKNOWN = "unknown"
    """Rank nao informado: a tabela completa, sem recomendacao de faixa."""

    NEUTRAL = "neutral"
    """Rank 3: faixa intermediaria, entre a perda e o ganho medidos."""


@dataclass(frozen=True, slots=True)
class RankEffect:
    """Efeito medido de um metodo, por posicao da fonte (Tabela 2 do paper)."""

    criterion: CriterionName
    label: str
    rank_1: float
    """Variacao percentual medida para fonte em 1o lugar."""
    rank_5: float
    """Variacao percentual medida para fonte em 5o lugar."""


RANK_TABLE: tuple[RankEffect, ...] = (
    RankEffect(CriterionName.CITE_SOURCES, "Cite Sources", -30.3, 115.1),
    RankEffect(CriterionName.QUOTATION_ADDITION, "Quotation Addition", -22.9, 99.7),
    RankEffect(CriterionName.STATISTICS_ADDITION, "Statistics Addition", -20.6, 97.9),
)
"""Os tres metodos cujo efeito por rank o paper reporta na secao 5.2."""

TOP_RANK_WARNING = (
    "Seu conteúdo já está no topo. No estudo (§5.2, Tabela 2), estas "
    "otimizações reduziram a visibilidade de fontes rank 1 em até 30,3% "
    "(Cite Sources), 22,9% (Quotation Addition) e 20,6% (Statistics Addition). "
    "Para conteúdo rank 5, as mesmas técnicas renderam +115,1%, +99,7% e +97,9%."
)
"""Texto literal da CA-008.4 para rank 1 ou 2.

Acentuado e com o `§` da spec: a CA cita este aviso verbatim, como o
`PROXY_LABEL` da CA-001.5b. Os textos das outras faixas seguem a mesma voz.
"""

BOTTOM_RANK_WARNING = (
    "Seu conteúdo está no fim da primeira página, que é onde o estudo mediu o "
    "maior ganho: para fontes rank 5, Cite Sources rendeu +115,1%, Quotation "
    "Addition +99,7% e Statistics Addition +97,9% de visibilidade (§5.2, "
    "Tabela 2). Priorize estes três métodos."
)

NEUTRAL_RANK_WARNING = (
    "Rank 3 fica entre as duas pontas medidas pelo estudo (§5.2, Tabela 2): "
    "fontes rank 1 perderam até 30,3% de visibilidade com estas otimizações e "
    "fontes rank 5 ganharam até 115,1%. Trate os números como faixa, não como "
    "previsão para esta posição."
)

UNKNOWN_RANK_WARNING = (
    "Posição no ranking não informada. O efeito medido pelo estudo (§5.2, "
    "Tabela 2) depende dela: as mesmas técnicas que renderam até +115,1% para "
    "fontes rank 5 reduziram até 30,3% a visibilidade de fontes rank 1. "
    "Informe a posição para ver o aviso da sua faixa."
)

DISCLAIMER = "Aviso informativo: ele não oculta nem desativa nenhuma recomendação do plano de ação."

_HEADLINES: Mapping[RankAdviceKind, str] = MappingProxyType(
    {
        RankAdviceKind.LOSS: "Atenção: otimizar pode custar visibilidade nesta posição",
        RankAdviceKind.GAIN: "Ganho esperado nesta posição",
        RankAdviceKind.NEUTRAL: "Posição intermediária",
        RankAdviceKind.UNKNOWN: "Efeito por posição no ranking",
    }
)

_MESSAGES: Mapping[RankAdviceKind, str] = MappingProxyType(
    {
        RankAdviceKind.LOSS: TOP_RANK_WARNING,
        RankAdviceKind.GAIN: BOTTOM_RANK_WARNING,
        RankAdviceKind.NEUTRAL: NEUTRAL_RANK_WARNING,
        RankAdviceKind.UNKNOWN: UNKNOWN_RANK_WARNING,
    }
)


@dataclass(frozen=True, slots=True)
class RankAdvice:
    """O aviso pronto para a tela."""

    rank: int | None
    kind: RankAdviceKind
    headline: str
    message: str
    table: tuple[RankEffect, ...] = ()
    """Preenchida so quando o rank e desconhecido (CA-008.4)."""

    @property
    def disclaimer(self) -> str:
        return DISCLAIMER

    @property
    def known(self) -> bool:
        return self.rank is not None


def valid_rank(value: int | None) -> bool:
    """Rank aceito: 1 a 5, ou None para desconhecido."""
    return value is None or MIN_RANK <= value <= MAX_RANK


def parse_rank(raw: str | None) -> int | None:
    """Le o rank do formulario. Vazio, invalido ou fora de 1-5 vira None.

    Rank e um campo opcional de conveniencia: texto fora da faixa significa
    "nao informado", e nao um erro que impeca de salvar o resto.
    """
    if raw is None:
        return None
    text = raw.strip()
    if not text:
        return None
    try:
        value = int(text)
    except ValueError:
        return None
    return value if valid_rank(value) and value is not None else None


def advise(rank: int | None) -> RankAdvice:
    """Aviso da faixa do rank informado (CA-008.4)."""
    if rank is None or not valid_rank(rank):
        return RankAdvice(
            rank=None,
            kind=RankAdviceKind.UNKNOWN,
            headline=_HEADLINES[RankAdviceKind.UNKNOWN],
            message=_MESSAGES[RankAdviceKind.UNKNOWN],
            table=RANK_TABLE,
        )
    kind = _kind_for(rank)
    return RankAdvice(
        rank=rank,
        kind=kind,
        headline=_HEADLINES[kind],
        message=_MESSAGES[kind],
    )


def rank_options() -> Sequence[tuple[str, str]]:
    """Opcoes do seletor de rank: valor do formulario e rotulo."""
    return (
        ("", "desconhecido"),
        *((str(n), f"{n}º lugar") for n in range(MIN_RANK, MAX_RANK + 1)),
    )


def _kind_for(rank: int) -> RankAdviceKind:
    if rank in TOP_RANKS:
        return RankAdviceKind.LOSS
    if rank in BOTTOM_RANKS:
        return RankAdviceKind.GAIN
    return RankAdviceKind.NEUTRAL
