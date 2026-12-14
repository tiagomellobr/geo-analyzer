"""Anotacoes de pagina e status operacional das recomendacoes (SPEC-010).

Duas coisas diferentes que a Fase 10 registra sobre o *trabalho* feito em cima
de uma analise, e nao sobre a analise em si:

- `PageNote` e texto livre do operador sobre uma pagina ("o cliente nao quer
  mudar este titulo"), em ordem cronologica;
- `RecommendationStatus` e o andamento de uma recomendacao do plano de acao
  (SPEC-008) naquela pagina: `pendente`, `em andamento` ou `concluida`.

O status e por `(page_id, criterion)`, nao por recomendacao: o plano e
recalculado a cada leitura a partir dos resultados gravados, entao uma
recomendacao nao tem identidade propria que sobreviva a uma reanalise. O
criterio tem — e e dele que o usuario fala quando diz "ja corrigi as citacoes".
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum

from geo_analyzer.domain.entities.criterion import CriterionName


class RecStatus(StrEnum):
    """Andamento operacional de uma recomendacao (CA-010.2).

    Os valores sao os rotulos literais da CA-010.2, acento incluido: eles
    aparecem na tela e no relatorio estatico, e manter uma traducao a parte
    criaria duas fontes para a mesma palavra.
    """

    PENDING = "pendente"
    IN_PROGRESS = "em andamento"
    DONE = "concluída"

    @property
    def is_done(self) -> bool:
        return self is RecStatus.DONE


DEFAULT_STATUS = RecStatus.PENDING
"""Recomendacao sem registro nenhum esta pendente.

Nao e um default decorativo: a ausencia de linha em `recommendation_status`
significa "ninguem mexeu nisto ainda", que e exatamente `pendente`. Gravar uma
linha `pendente` para cada criterio de cada pagina na hora da analise encheria
a tabela de registros que nao dizem nada.
"""


def parse_status(raw: str) -> RecStatus:
    """Le o status vindo do formulario. Valor desconhecido levanta `ValueError`.

    Nao silencia para o default: um `POST` com status que nao existe so chega
    por formulario montado a mao, e trata-lo como `pendente` apagaria uma marca
    de "concluida" sem avisar ninguem.
    """
    return RecStatus(raw.strip())


@dataclass(frozen=True, slots=True)
class PageNote:
    """Uma observacao livre do operador sobre uma pagina (CA-010.1)."""

    id: str
    page_id: str
    body: str
    created_at: datetime | None = None


@dataclass(frozen=True, slots=True)
class RecommendationStatus:
    """O andamento de um criterio em uma pagina (CA-010.2)."""

    page_id: str
    criterion: CriterionName
    status: RecStatus
    updated_at: datetime | None = None
