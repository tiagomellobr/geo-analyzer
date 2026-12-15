"""T-022.3 — Word Count (Eq. 2) e Position-Adjusted Word Count (Eq. 3).

CA-022.4: uma resposta sintetica de posicoes conhecidas reproduz o valor
calculado a mao, e a fonte citada na primeira sentenca pontua mais que a mesma
citacao na ultima. As contas abaixo estao abertas nos testes para que o valor
"calculado a mao" seja conferivel.

Decaimento: `e^(−pos/(|S|−1))`, com `|S|` o numero de sentencas — igual a 1
quando ha uma sentenca so (nota de fidelidade 1 do modulo).
"""

from __future__ import annotations

import math

import pytest

from geo_analyzer.domain.metrics.citations import extract_citations
from geo_analyzer.domain.metrics.pawc import (
    normalize_to_one,
    position_adjusted_word_count,
    word_count_impression,
)


def test_pawc_reproduz_o_valor_calculado_a_mao() -> None:
    """CA-022.4: duas sentencas de 3 palavras, uma citacao em cada.

    - s0: "O céu é azul [1]." -> 3 palavras (ceu, azul, [1].), pos 0, cita a fonte 0
    - s1: "O mar é verde [2]." -> 3 palavras, pos 1, cita a fonte 1

    Peso: `3 * e^0 = 3` e `3 * e^-1 ≈ 1,1036`; total de palavras = 6.
    bruto = (3/6, e^-1 * 3/6) = (0,5, 0,1839); normalizado ≈ (0,7311, 0,2689).
    """
    resposta = extract_citations("O céu é azul [1]. O mar é verde [2].", num_sources=2)

    imp = position_adjusted_word_count(resposta)

    esperado_bruto = (0.5, 3 * math.exp(-1) / 6)
    assert imp.raw == pytest.approx(esperado_bruto, abs=1e-9)
    soma = 0.5 + esperado_bruto[1]
    assert imp.normalized == pytest.approx((0.5 / soma, esperado_bruto[1] / soma), abs=1e-9)
    assert imp.for_source(0) == pytest.approx(0.7311, abs=1e-4)


def test_primeira_sentenca_pontua_mais_que_a_ultima() -> None:
    """CA-022.4: a mesma citacao vale menos no fim da resposta."""
    no_inicio = position_adjusted_word_count(
        extract_citations("O céu é azul [1]. O mar é verde [2].", num_sources=2)
    )
    no_fim = position_adjusted_word_count(
        extract_citations("O céu é azul [2]. O mar é verde [1].", num_sources=2)
    )

    assert no_inicio.for_source(0) > no_fim.for_source(0)


def test_uma_sentenca_so_tem_fator_de_decaimento_1() -> None:
    """Com `|S| = 1` nao ha posicao a descontar: o peso e o da contagem."""
    resposta = extract_citations("Só uma frase citada [1].", num_sources=2)

    imp = position_adjusted_word_count(resposta)

    assert imp.raw[0] == pytest.approx(1.0)


def test_sentenca_com_k_citacoes_divide_o_peso_por_k() -> None:
    """`[1][2]` na mesma sentenca reparte o peso; marcador repetido conta."""
    resposta = extract_citations("O céu é azul [1][2]. O mar é verde [2].", num_sources=2)

    imp = position_adjusted_word_count(resposta)

    # s0: 3 palavras, k=2 -> 1,5 para cada. s1: 3 palavras * e^-1 -> 3e^-1 para a fonte 1.
    esperado_0 = 1.5 / 6
    esperado_1 = (1.5 + 3 * math.exp(-1)) / 6
    assert imp.raw == pytest.approx((esperado_0, esperado_1), abs=1e-9)


def test_word_count_nao_desconta_a_posicao() -> None:
    """Eq. 2: mesma fracao de palavras, sem o fator exponencial."""
    resposta = extract_citations("O céu é azul [1]. O mar é verde [2].", num_sources=2)

    imp = word_count_impression(resposta)

    assert imp.raw == pytest.approx((0.5, 0.5))
    assert imp.normalized == pytest.approx((0.5, 0.5))


def test_resposta_sem_citacao_distribui_uniforme_no_normalizado() -> None:
    """Soma zero vira `1/n`: zeros nao distinguem fonte e quebrariam a Eq. 4."""
    resposta = extract_citations("Texto sem citacao nenhuma aqui.", num_sources=3)

    imp = position_adjusted_word_count(resposta)

    assert imp.raw == (0.0, 0.0, 0.0)
    assert imp.normalized == pytest.approx((1 / 3, 1 / 3, 1 / 3))


def test_sem_fontes_impressao_vazia() -> None:
    resposta = extract_citations("Qualquer coisa.", num_sources=0)

    imp = position_adjusted_word_count(resposta)

    assert imp.raw == () and imp.normalized == ()


def test_for_source_fora_da_faixa_devolve_zero() -> None:
    resposta = extract_citations("O céu é azul [1].", num_sources=2)

    imp = position_adjusted_word_count(resposta)

    assert imp.for_source(9) == 0.0


def test_normalize_to_one_basico() -> None:
    assert normalize_to_one([2.0, 2.0]) == pytest.approx((0.5, 0.5))
    assert normalize_to_one([]) == ()
