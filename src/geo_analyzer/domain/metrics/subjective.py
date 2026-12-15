"""Calibracao do Subjective Impression (CA-022.5).

O paper registra na §3.4 que os escores G-Eval sao **mal calibrados**: o juiz
usa uma faixa estreita da escala 1-5 e a media dele nao e comparavel com a
fracao de palavras do PAWC. Antes de qualquer comparacao agregada, a media das
rubricas e levada a mesma media e variancia do PAWC daquela rodada.

O valor bruto 1-5 nunca e descartado: ele e o que a UI mostra por rubrica, e e
a unica leitura que um humano consegue conferir contra o texto da rubrica. O
calibrado existe so para a comparacao entre as duas metricas.
"""

from __future__ import annotations

import statistics
from collections.abc import Sequence

RUBRIC_MIN = 1.0
RUBRIC_MAX = 5.0
"""Faixa das 7 rubricas do estudo. Nota fora dela e truncada (CA-022.5)."""


def clamp_rubric(value: float) -> float:
    """Trunca a nota do juiz na faixa 1-5.

    Um modelo que responde `0` ou `9` nao esta pontuando a rubrica; truncar e
    preferivel a descartar porque a direcao da nota ainda e informacao, e
    descartar deixaria a fonte sem valor nenhum naquela rubrica.
    """
    return min(RUBRIC_MAX, max(RUBRIC_MIN, float(value)))


def calibrate_to(values: Sequence[float], reference: Sequence[float]) -> tuple[float, ...]:
    """Reescala `values` para a media e o desvio de `reference` (§3.4 do paper).

    Casos sem variancia tem tratamento explicito, e nao por acidente de divisao:

    - `values` todos iguais: nao ha o que espalhar, entao todos recebem a media
      da referencia — o juiz nao distinguiu as fontes, e inventar diferenca
      seria pior que admitir o empate;
    - `reference` sem variancia (uma fonte so, ou PAWC uniforme): o resultado e
      a propria media da referencia, pelo mesmo motivo.
    """
    if not values:
        return ()
    if not reference:
        return tuple(float(value) for value in values)

    ref_mean = statistics.fmean(reference)
    ref_dev = _stdev(reference)
    dev = _stdev(values)
    if dev == 0.0 or ref_dev == 0.0:
        return tuple(ref_mean for _ in values)

    mean = statistics.fmean(values)
    return tuple(ref_mean + (value - mean) / dev * ref_dev for value in values)


def _stdev(values: Sequence[float]) -> float:
    if len(values) < 2:
        return 0.0
    return statistics.pstdev(values)
