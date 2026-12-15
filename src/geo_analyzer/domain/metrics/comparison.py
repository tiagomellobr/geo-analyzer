"""Comparacao antes/depois e ruido da engine (Eq. 4 do paper, CA-022.6).

    melhoria = (Imp(r') − Imp(r)) / Imp(r) × 100

Duas coisas importam tanto quanto o numero:

1. **O desvio-padrao entre as `N` respostas.** A mesma entrada gera respostas
   diferentes a temperatura 0,7; a variacao entre elas e o ruido da engine
   (CA-022.2), e um ganho menor que ele nao e ganho.
2. **A rodada de controle `identity`.** Rodar a simulacao duas vezes com o
   **mesmo** conteudo mede o ruido diretamente, como a linha `identity` do
   `run_geo.py`. Quando ela existe, e ela o piso de significancia; sem ela, o
   piso e o desvio das respostas da propria rodada.
"""

from __future__ import annotations

import statistics
from collections.abc import Sequence
from dataclasses import dataclass
from enum import StrEnum

WITHIN_NOISE_LABEL = "dentro da margem de variação"
"""Rotulo literal da CA-022.6 para o ganho que nao se distingue do ruido."""


class VariantLabel(StrEnum):
    """Rodadas de uma simulacao.

    `original` e a medicao do conteudo como esta; `variant` e a reescrita que o
    usuario quer avaliar; `identity` e o controle — o mesmo conteudo de novo,
    cujo "ganho" e, por construcao, so ruido.
    """

    ORIGINAL = "original"
    VARIANT = "variant"
    IDENTITY = "identity"

    @property
    def is_control(self) -> bool:
        return self is VariantLabel.IDENTITY


@dataclass(frozen=True, slots=True)
class Aggregate:
    """Media e dispersao de uma metrica nas `N` respostas de uma rodada."""

    mean: float
    stdev: float
    samples: int

    @property
    def has_spread(self) -> bool:
        return self.samples > 1

    @property
    def varies(self) -> bool:
        """Houve variacao de fato entre as amostras?

        Diferente de `has_spread`, que so diz que havia mais de uma: `± 0,0%`
        repetido em toda linha e ruido visual, e nao informacao — quando as
        respostas concordam, o numero sozinho ja diz isso.
        """
        return self.has_spread and self.stdev > 0


def aggregate(values: Sequence[float]) -> Aggregate:
    """Media e desvio-padrao populacional de uma metrica.

    Populacional, e nao amostral: as `N` respostas **sao** a populacao medida —
    nao ha inferencia sobre respostas que nao foram geradas. Com uma resposta
    so o desvio e 0, que e a leitura honesta: nao houve com o que comparar.
    """
    if not values:
        return Aggregate(mean=0.0, stdev=0.0, samples=0)
    if len(values) == 1:
        return Aggregate(mean=float(values[0]), stdev=0.0, samples=1)
    return Aggregate(
        mean=statistics.fmean(values),
        stdev=statistics.pstdev(values),
        samples=len(values),
    )


@dataclass(frozen=True, slots=True)
class Gain:
    """Ganho relativo de uma rodada sobre a rodada original (Eq. 4)."""

    before: float
    after: float
    percent: float | None
    """`None` quando a base e zero: nao ha ganho relativo sobre nada."""
    noise: float
    """Piso de significancia usado (desvio da rodada ou do controle)."""
    within_noise: bool

    @property
    def label(self) -> str | None:
        """Rotulo da CA-022.6, ou `None` quando o ganho se destaca do ruido."""
        return WITHIN_NOISE_LABEL if self.within_noise else None


def relative_gain(
    *,
    before: Aggregate,
    after: Aggregate,
    control_noise: float | None = None,
) -> Gain:
    """Eq. 4 entre duas rodadas, com o ganho comparado ao ruido.

    O piso de ruido e o desvio da rodada de controle quando ela existe; sem ela,
    o maior desvio entre as duas rodadas comparadas — tomar o menor deixaria um
    ganho ser declarado significativo por causa da rodada mais estavel.

    Base zero nao vira ganho infinito: `percent` fica `None` e a UI mostra o
    valor absoluto das duas rodadas, que e a unica leitura defensavel.
    """
    noise = control_noise if control_noise is not None else max(before.stdev, after.stdev)
    delta = after.mean - before.mean
    percent = (delta / before.mean * 100.0) if before.mean > 0 else None
    return Gain(
        before=before.mean,
        after=after.mean,
        percent=percent,
        noise=noise,
        within_noise=abs(delta) <= noise,
    )
