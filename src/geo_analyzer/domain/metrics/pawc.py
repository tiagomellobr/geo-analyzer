"""Word Count (Eq. 2) e Position-Adjusted Word Count (Eq. 3) do paper.

    Imp_pwc(c_i, r) = Σ_{s ∈ S_ci} |s| · e^(−pos(s)/|S|)  /  Σ_{s ∈ S_r} |s|

Tres notas de fidelidade:

1. **O divisor do decaimento e `|S| − 1`, nao `|S|`.** A Eq. 3 impressa no paper
   traz `|S|`, mas a implementacao de referencia normaliza a posicao pelo
   **ultimo indice** — com isso a primeira sentenca pesa `e^0 = 1` e a ultima
   pesa `e^(−1)`, qualquer que seja o tamanho da resposta. A CA-022.4 e a
   T-022.3 fixam esse comportamento; com uma sentenca so o fator e 1, sem
   divisao por zero.
2. **`|s|` e a contagem de palavras do estudo** (`get_num_words`: tokens com
   mais de 2 caracteres), nao a contagem natural.
3. **Uma sentenca com `k` citacoes divide o peso por `k`.** Marcador repetido
   conta, como no laco do estudo.

As duas metricas sao a mesma formula; a unica diferenca e o fator de
decaimento. O Word Count e exibido como metrica secundaria (CA-022.4).
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass

from geo_analyzer.domain.metrics.citations import CitedAnswer


@dataclass(frozen=True, slots=True)
class Impression:
    """Visibilidade de cada fonte em uma resposta.

    `raw` e a fracao da resposta atribuida a fonte — o valor da equacao, que
    pode somar menos que 1 quando parte da resposta nao cita ninguem.
    `normalized` e o mesmo vetor reescalado para somar 1, que e o que a CA-022.4
    manda comparar entre rodadas: sem isso, uma rodada em que o motor citou
    pouco pareceria ruim para todas as fontes ao mesmo tempo.
    """

    raw: tuple[float, ...]
    normalized: tuple[float, ...]

    def __post_init__(self) -> None:
        if len(self.raw) != len(self.normalized):
            raise ValueError("impressao bruta e normalizada precisam ter o mesmo tamanho")

    @property
    def num_sources(self) -> int:
        return len(self.raw)

    def for_source(self, index: int) -> float:
        """Valor normalizado da fonte, 0.0 fora da faixa."""
        if 0 <= index < len(self.normalized):
            return self.normalized[index]
        return 0.0


def position_adjusted_word_count(answer: CitedAnswer) -> Impression:
    """Eq. 3: palavras citadas, descontadas pela posicao na resposta."""
    return _impression(answer, decay=True)


def word_count_impression(answer: CitedAnswer) -> Impression:
    """Eq. 2: a mesma fracao de palavras, sem desconto de posicao."""
    return _impression(answer, decay=False)


def _impression(answer: CitedAnswer, *, decay: bool) -> Impression:
    n = answer.num_sources
    if n <= 0:
        return Impression(raw=(), normalized=())

    totals = [0.0] * n
    total_words = answer.total_words
    last_index = max(1, len(answer.sentences) - 1)

    for sentence in answer.sentences:
        if not sentence.cited or total_words <= 0:
            continue
        weight = float(sentence.word_count)
        if decay:
            weight *= math.exp(-sentence.position / last_index)
        share = weight / sentence.citation_count
        for index in sentence.cited:
            totals[index] += share

    raw = tuple(value / total_words if total_words > 0 else 0.0 for value in totals)
    return Impression(raw=raw, normalized=normalize_to_one(raw))


def normalize_to_one(values: Sequence[float]) -> tuple[float, ...]:
    """Reescala para somar 1; soma zero vira distribuicao uniforme `1/n`.

    Uniforme e a escolha da CA-022.4 para a resposta que nao citou ninguem:
    um vetor de zeros nao distingue as fontes, e dar 0 a todas faria a
    comparacao antes/depois dividir por zero no ganho relativo (Eq. 4).
    """
    if not values:
        return ()
    total = sum(values)
    if total <= 0:
        uniform = 1.0 / len(values)
        return tuple(uniform for _ in values)
    return tuple(value / total for value in values)
