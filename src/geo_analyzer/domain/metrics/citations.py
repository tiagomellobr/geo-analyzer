"""Extracao de citacoes e segmentacao de sentencas (CA-022.3).

A resposta de um motor generativo e um texto corrido em que cada afirmacao
carrega a fonte entre colchetes. Para medir quanto da resposta veio de cada
fonte sao precisas duas coisas: saber **onde** cada sentenca esta (a posicao
absoluta entra no decaimento da Eq. 3) e **quem** ela cita.

Duas decisoes deste modulo se afastam da implementacao de referencia do estudo:

1. **Citacao fora da faixa e descartada.** Em `utils.py` do repositorio oficial,
   um `[0]` vira indice `-1` em Python e credita silenciosamente a **ultima**
   fonte. A CA-022.3 exige o descarte explicito, com registro de
   `citacao alucinada`: creditar a fonte errada por acidente de indexacao
   inverteria o resultado de uma simulacao inteira sem avisar ninguem.
2. **A segmentacao e por regex, nao por NLTK.** O estudo usa `sent_tokenize`; o
   produto nao carrega um modelo de linguagem so para cortar frases. O corte
   acontece depois de `.`, `!`, `?` ou quebra de linha, e abreviacoes comuns do
   portugues e do ingles nao cortam (ver `_ABBREVIATIONS`).

O que **nao** diverge: uma sentenca com `k` marcadores de citacao divide o peso
por `k` contando marcadores repetidos, como no laco do estudo. `[1][2][2]` da
um terco a fonte 1 e dois tercos a fonte 2 — repetir a citacao e, para o
estudo, insistir naquela fonte.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass

CITATION_PATTERN = re.compile(r"\[[^\w\s]*\d+[^\w\s]*\]")
"""Regex do estudo (`src/utils.py` do repositorio oficial), sem alteracao.

Casa `[1]`, `[ 1 ]`? Nao: `\s` esta excluido das bordas. Casa `[1]`, `[-1]`,
`[*1*]` e `[#1]`, que e justamente a tolerancia a enfeite de formatacao que o
estudo quis. O numero e lido depois, por `_DIGITS`.
"""

_DIGITS = re.compile(r"\d+")

_SENTENCE_BREAK = re.compile(r"(?<=[.!?])[\s ]+|\n+")
"""Fim de sentenca: pontuacao final seguida de espaco, ou quebra de linha."""

_ABBREVIATIONS = frozenset(
    {
        "sr.",
        "sra.",
        "dr.",
        "dra.",
        "prof.",
        "profa.",
        "etc.",
        "ex.",
        "fig.",
        "p.",
        "pag.",
        "pp.",
        "vs.",
        "no.",
        "nos.",
        "mr.",
        "mrs.",
        "ms.",
        "e.g.",
        "i.e.",
        "cf.",
        "approx.",
    }
)
"""Palavras que terminam em ponto sem terminar a sentenca."""

MIN_WORD_CHARS = 2
"""`get_num_words` do estudo conta so tokens com **mais** de 2 caracteres.

Divergencia declarada B.5 do Apendice B: e uma peculiaridade da implementacao
de referencia, mantida por compatibilidade e documentada na UI. Trocar a
contagem mudaria todos os numeros em relacao ao paper.
"""


def get_num_words(text: str) -> int:
    """Contagem de palavras do estudo: tokens com mais de 2 caracteres."""
    return sum(1 for token in text.split() if len(token.strip()) > MIN_WORD_CHARS)


@dataclass(frozen=True, slots=True)
class Sentence:
    """Uma sentenca da resposta, com a posicao absoluta e as fontes que cita.

    `position` conta **todas** as sentencas, inclusive as que nao citam ninguem:
    e isso que faz o decaimento da Eq. 3 medir onde a citacao aparece na
    resposta inteira, e nao entre as citadas.
    """

    text: str
    position: int
    cited: tuple[int, ...] = ()
    """Indices de fonte 0-based, na ordem em que aparecem, com repeticao."""
    hallucinated: tuple[int, ...] = ()
    """Numeros citados fora da faixa `1..n`, descartados (CA-022.3)."""

    @property
    def word_count(self) -> int:
        return get_num_words(self.text)

    @property
    def citation_count(self) -> int:
        """`k` da divisao de peso: quantos marcadores validos a sentenca tem."""
        return len(self.cited)


@dataclass(frozen=True, slots=True)
class CitedAnswer:
    """Uma resposta gerada, ja segmentada e com as citacoes resolvidas."""

    sentences: tuple[Sentence, ...]
    num_sources: int

    @property
    def total_words(self) -> int:
        """Denominador das Eq. 2 e Eq. 3: palavras da resposta inteira."""
        return sum(sentence.word_count for sentence in self.sentences)

    @property
    def hallucinations(self) -> tuple[int, ...]:
        """Todos os numeros citados fora da faixa, na ordem de aparicao."""
        return tuple(number for sentence in self.sentences for number in sentence.hallucinated)

    @property
    def hallucination_count(self) -> int:
        return len(self.hallucinations)

    @property
    def cited_sources(self) -> tuple[int, ...]:
        """Indices de fonte citados ao menos uma vez, ordenados."""
        return tuple(sorted({index for s in self.sentences for index in s.cited}))


def split_sentences(answer: str) -> tuple[str, ...]:
    """Corta a resposta em sentencas, preservando a ordem.

    Sentenca vazia nao entra: ela nao tem palavras nem citacao, e contaria uma
    posicao a mais no decaimento sem representar texto nenhum.
    """
    pieces: list[str] = []
    for raw in _SENTENCE_BREAK.split(answer.strip()):
        piece = raw.strip()
        if not piece:
            continue
        if pieces and _ends_with_abbreviation(pieces[-1]):
            # "Fig. 3 mostra..." e uma sentenca so: o corte anterior caiu
            # dentro de uma abreviacao e e desfeito aqui.
            pieces[-1] = f"{pieces[-1]} {piece}"
            continue
        pieces.append(piece)
    return tuple(pieces)


def extract_citations(answer: str, *, num_sources: int) -> CitedAnswer:
    """Segmenta a resposta e resolve as citacoes de cada sentenca (CA-022.3).

    `num_sources` e quantas fontes foram apresentadas ao motor: citacao fora de
    `1..num_sources` — inclusive `[0]` — e descartada e registrada como
    alucinada, nunca creditada a fonte alguma.
    """
    sentences = tuple(
        _resolve(text, position=position, num_sources=num_sources)
        for position, text in enumerate(split_sentences(answer))
    )
    return CitedAnswer(sentences=sentences, num_sources=max(0, num_sources))


def _resolve(text: str, *, position: int, num_sources: int) -> Sentence:
    cited: list[int] = []
    hallucinated: list[int] = []
    for marker in CITATION_PATTERN.findall(text):
        digits = _DIGITS.search(marker)
        if digits is None:  # pragma: no cover - a regex exige ao menos um digito
            continue
        number = int(digits.group(0))
        if 1 <= number <= num_sources:
            cited.append(number - 1)
        else:
            hallucinated.append(number)
    return Sentence(
        text=text,
        position=position,
        cited=tuple(cited),
        hallucinated=tuple(hallucinated),
    )


def total_hallucinations(answers: Sequence[CitedAnswer]) -> int:
    """Citacoes alucinadas somadas em um conjunto de respostas."""
    return sum(answer.hallucination_count for answer in answers)


def _ends_with_abbreviation(piece: str) -> bool:
    last = piece.rsplit(maxsplit=1)[-1].lower() if piece.split() else ""
    return last in _ABBREVIATIONS
