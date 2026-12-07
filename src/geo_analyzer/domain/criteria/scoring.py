"""Funcoes auxiliares de pontuacao. Puras e sem estado."""

from __future__ import annotations

import math
import re
import unicodedata
from collections.abc import Iterable, Sequence

from geo_analyzer.domain.criteria.lexicon import PT_VOWELS, STOPWORDS

_NON_WORD = re.compile(r"[^\w\s]+", re.UNICODE)


def clamp(value: float, low: float = 0.0, high: float = 100.0) -> float:
    return max(low, min(high, value))


def strip_accents(text: str) -> str:
    """Remove acentos, para comparar com as listas lexicais sem acento."""
    decomposed = unicodedata.normalize("NFD", text)
    return "".join(ch for ch in decomposed if unicodedata.category(ch) != "Mn")


def normalized(text: str) -> str:
    """Minusculas, sem acento. Forma canonica para busca de expressoes."""
    return strip_accents(text.lower())


def count_phrases(text: str, phrases: Iterable[str]) -> list[str]:
    """Ocorrencias das expressoes no texto, na forma normalizada.

    Devolve a lista de expressoes encontradas (com repeticao), para servir de
    evidencia na UI.
    """
    haystack = normalized(text)
    found: list[str] = []
    for phrase in phrases:
        needle = normalized(phrase)
        start = 0
        while True:
            index = haystack.find(needle, start)
            if index < 0:
                break
            if _is_standalone(haystack, index, len(needle)):
                found.append(phrase)
            start = index + len(needle)
    return found


def _is_standalone(haystack: str, index: int, length: int) -> bool:
    """Evita casar 'assim' dentro de 'assimetria'."""
    before = haystack[index - 1] if index > 0 else " "
    after_pos = index + length
    after = haystack[after_pos] if after_pos < len(haystack) else " "
    return not (before.isalnum() or before == "_") and not (after.isalnum() or after == "_")


def content_words(words: Sequence[str]) -> list[str]:
    """Palavras com carga semantica: fora da lista de stopwords e com 3+ letras."""
    return [w for w in (normalized(x) for x in words) if len(w) >= 3 and w not in STOPWORDS]


def diminishing_returns(count: float, *, half_life: float) -> float:
    """Pontua uma contagem com retorno decrescente, em 0-100.

    `half_life` e o valor de `count` que produz ~63 pontos. Nunca satura em 100,
    o que mantem a pontuacao monotonica: mais citacoes sempre pontuam mais.
    """
    if count <= 0 or half_life <= 0:
        return 0.0
    return clamp(100.0 * (1.0 - math.exp(-count / half_life)))


def per_words(count: float, word_count: int, *, window: int = 500, floor: int = 100) -> float:
    """Converte contagem absoluta em contagem por `window` palavras.

    `floor` evita que um texto de 10 palavras com 1 ocorrencia pareça densissimo.
    """
    base = max(word_count, floor)
    return count * window / base


def ideal_range(value: float, low: float, high: float, *, tolerance: float) -> float:
    """100 dentro de [low, high], caindo linearmente ate zero a `tolerance` de distancia."""
    if low <= value <= high:
        return 100.0
    distance = low - value if value < low else value - high
    if tolerance <= 0:
        return 0.0
    return clamp(100.0 * (1.0 - distance / tolerance))


def ratio_score(value: float, target: float) -> float:
    """Proporcao `value` pontuada contra o alvo `target` (atingir o alvo = 100)."""
    if target <= 0:
        return 0.0
    return clamp(value / target * 100.0)


def count_syllables(word: str) -> int:
    """Silabas aproximadas: grupos de vogais. Heuristica suficiente para Flesch."""
    letters = normalized(word)
    groups = 0
    previous_was_vowel = False
    for char in letters:
        is_vowel = char in PT_VOWELS
        if is_vowel and not previous_was_vowel:
            groups += 1
        previous_was_vowel = is_vowel
    return max(1, groups)


def flesch_reading_ease_pt(words: Sequence[str], sentence_count: int) -> float:
    """Flesch Reading Ease adaptado ao portugues (Martins et al.).

    `248.835 - 1.015 * (palavras/frases) - 84.6 * (silabas/palavras)`
    """
    word_count = len(words)
    if word_count == 0 or sentence_count == 0:
        return 0.0
    words_per_sentence = word_count / sentence_count
    syllables_per_word = sum(count_syllables(w) for w in words) / word_count
    raw = 248.835 - 1.015 * words_per_sentence - 84.6 * syllables_per_word
    return clamp(raw)


def strip_punctuation(text: str) -> str:
    return _NON_WORD.sub(" ", text)
