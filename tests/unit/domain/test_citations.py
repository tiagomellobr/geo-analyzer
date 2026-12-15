"""T-022.2 — extracao de citacoes e segmentacao (CA-022.3).

A resposta de 5 fontes com `[0]`, `[7]` e `[2]` credita apenas a fonte 2 e
reporta 2 alucinacoes — e o criterio de aceite literal, e tambem a divergencia
declarada da implementacao de referencia (la, `[0]` vira `-1` e credita a
ultima fonte em silencio).
"""

from __future__ import annotations

from geo_analyzer.domain.metrics.citations import (
    extract_citations,
    get_num_words,
    split_sentences,
)


def test_criterio_de_aceite_ca_022_3() -> None:
    """`[0]`, `[7]` e `[2]` em 5 fontes: so a fonte 2 pontua; 2 alucinacoes."""
    resposta = "Nada aqui [0]. Tudo certo por aqui [2]. Fonte demais [7]."

    extraida = extract_citations(resposta, num_sources=5)

    assert extraida.cited_sources == (1,)
    assert extraida.hallucinations == (0, 7)
    assert extraida.hallucination_count == 2


def test_citacao_alem_do_numero_de_fontes_e_alucinada() -> None:
    extraida = extract_citations("Cita a sexta [6].", num_sources=5)

    assert extraida.cited_sources == ()
    assert extraida.hallucinations == (6,)


def test_marcador_repetido_conta_repetido() -> None:
    """`[1][1]` sao duas citacoes da fonte 1: para o estudo, e insistencia."""
    extraida = extract_citations("O ceu e azul [1][1].", num_sources=3)

    assert extraida.sentences[0].cited == (0, 0)
    assert extraida.sentences[0].citation_count == 2


def test_marcadores_com_enfeite_casam_pela_regex_do_estudo() -> None:
    """A regex `\\[[^\\w\\s]*\\d+[^\\w\\s]*\\]` aceita `[#2]` e `[-3]`."""
    extraida = extract_citations("Um [#2]. Dois [-3].", num_sources=3)

    assert extraida.cited_sources == (1, 2)


def test_posicao_absoluta_e_preservada_pela_segmentacao() -> None:
    extraida = extract_citations("Primeira. Segunda [1]. Terceira.", num_sources=2)

    assert [s.position for s in extraida.sentences] == [0, 1, 2]
    assert extraida.sentences[1].cited == (0,)


def test_abreviacao_nao_corta_a_sentenca() -> None:
    """`Fig. 3` e uma sentenca so: o ponto da abreviacao nao e fim de frase."""
    partes = split_sentences("Fig. 3 mostra o resultado [1]. Outra frase segue.")

    assert partes == ("Fig. 3 mostra o resultado [1].", "Outra frase segue.")


def test_quebra_de_linha_tambem_separa() -> None:
    partes = split_sentences("Primeira linha\nSegunda linha [2].")

    assert partes == ("Primeira linha", "Segunda linha [2].")


def test_sentenca_vazia_nao_entra() -> None:
    partes = split_sentences("Uma.   \n\n Duas.")

    assert partes == ("Uma.", "Duas.")


def test_get_num_words_conta_so_tokens_com_mais_de_2_caracteres() -> None:
    """A contagem peculiar do estudo (divergencia B.5 documentada)."""
    assert get_num_words("O céu é azul [1].") == 3  # ceu, azul, [1].
    assert get_num_words("a e i ou") == 0


def test_resposta_sem_citacao_nao_credita_ninguem() -> None:
    extraida = extract_citations("Texto corrido sem marcador algum.", num_sources=4)

    assert extraida.cited_sources == ()
    assert extraida.hallucination_count == 0
    assert extraida.total_words == 5
