"""Benchmark competitivo: o site de referencia e os concorrentes (CA-009.1).

O benchmark e um registro declarativo, como o agendamento da Fase 7: diz *quem*
comparar com *quem*. Ele nao guarda score nenhum — os numeros saem dos jobs
apontados por `reference_job_id` e por `BenchmarkCompetitor.job_id`, no momento
em que a tela e desenhada.

Essa separacao e deliberada. Congelar as medias no benchmark significaria que
reanalisar o site nao atualiza a comparacao, e que excluir um job deixaria para
tras numeros sem origem verificavel. Como o benchmark so aponta, a comparacao
acompanha as analises e some junto com elas.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime


@dataclass(frozen=True, slots=True)
class Benchmark:
    """Uma comparacao entre um site de referencia e seus concorrentes."""

    id: str
    name: str
    reference_url: str
    reference_job_id: str | None = None
    """Job que fornece os numeros da referencia.

    A criacao sempre aponta para um job — a analise concluida mais recente do
    site, ou a que ela acabou de enfileirar (CA-009.1). Fica nulo depois, quando
    o job apontado e excluido (`ON DELETE SET NULL`): o benchmark sobrevive sem
    numeros desse lado e volta a te-los na proxima analise.
    """
    created_at: datetime | None = None


@dataclass(frozen=True, slots=True)
class BenchmarkCompetitor:
    """Um concorrente dentro de um benchmark."""

    id: str
    benchmark_id: str
    url: str
    job_id: str | None = None
    """Job que fornece os numeros do concorrente.

    Nulo em dois momentos: no instante entre o cadastro e o enfileiramento da
    analise — o cadastro vem primeiro justamente para que um POST repetido seja
    recusado sem disparar crawl —, e depois que o job apontado e excluido
    (`ON DELETE SET NULL`).
    """
    created_at: datetime | None = None
