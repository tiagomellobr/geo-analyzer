"""Guarda anti-fabricacao das sugestoes de reescrita (T-008.4b, CA-008.5).

**Por que isto existe.** Os prompts do repositorio oficial do estudo pedem
fabricacao explicita: `more_quotes_mine` manda inventar citacoes "even though
fake and artificial", `stats_optimization_mine` aceita estatisticas "even if
hypothetical" e `citing_credible_sources_mine` inventa as fontes. Replicar isso
produziria uma ferramenta de desinformacao. O produto implementa os
**criterios** do paper, nao os prompts do paper.

A guarda tem duas metades, e esta aqui so a segunda: o prompt pede placeholder
marcado quando o dado nao existe (`infrastructure/llm/prompts.py`), e esta
funcao **verifica** o que voltou. Ela e pura — compara a sugestao com o
conteudo original e nao sabe o que e um LLM —, o que permite testar a regra sem
chamar modelo nenhum.

O que e recusado: percentual, ano, trecho entre aspas ou URL que **nao exista**
no conteudo original e **nao esteja** dentro de um placeholder marcado. O que
esta entre colchetes e, por definicao, um espaco a preencher pelo usuario, e
nao uma afirmacao do sistema — por isso `[INSERIR ESTATISTICA COM FONTE: % de
adocao em 2024]` passa, e "73% dos especialistas" nao.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from enum import StrEnum

PLACEHOLDER_RE = re.compile(r"\[[^\[\]]*\]")
"""Placeholder marcado: qualquer trecho entre colchetes."""

PLACEHOLDER_EXAMPLE = "[INSERIR ESTATISTICA COM FONTE]"
"""Forma sugerida ao modelo e mostrada ao usuario."""

UI_NOTICE = (
    "Sugestões nunca inventam dados. Placeholders marcados precisam ser "
    "preenchidos por você com fonte real."
)
"""Texto literal da CA-008.5 exibido na UI de reescrita.

Vai acentuado porque a CA o cita verbatim, como o `PROXY_LABEL` da CA-001.5b:
estes dois textos sao contrato com quem le a tela, nao mensagem interna.
"""

_PERCENT_RE = re.compile(r"\d{1,3}(?:[.,]\d+)?\s*%")
_YEAR_RE = re.compile(r"\b(?:1[0-9]{3}|20[0-9]{2})\b")
_QUOTE_DELIMITERS = '"\u201c\u201d\u00ab\u00bb'
"""Aspas que marcam citacao atribuida: retas, curvas duplas e guillemets.

Apostrofo e aspas simples ficam **de fora** de proposito. Em portugues o
apostrofo e letra interna (d'agua) e aspas simples marcam enfase, nao fala
atribuida: incluir os dois fazia a guarda recusar sugestao legitima e dizer ao
usuario que o modelo inventou dado quando ele nao inventou.
"""

MIN_QUOTE_CHARS = 4
"""Aspas com menos caracteres que isso sao enfase, nao citacao atribuida."""

_QUOTE_RE = re.compile(
    f"[{_QUOTE_DELIMITERS}]([^{_QUOTE_DELIMITERS}]{{{MIN_QUOTE_CHARS},}})[{_QUOTE_DELIMITERS}]"
)
_URL_RE = re.compile(r"https?://[^\s<>\"'\)\]]+", re.IGNORECASE)
_WHITESPACE_RE = re.compile(r"\s+")


class FabricationKind(StrEnum):
    """O que foi inventado."""

    PERCENT = "percent"
    YEAR = "year"
    QUOTE = "quote"
    URL = "url"


@dataclass(frozen=True, slots=True)
class Fabrication:
    """Um dado presente na sugestao e ausente do conteudo original."""

    kind: FabricationKind
    value: str

    @property
    def description(self) -> str:
        return f"{_LABELS[self.kind]}: {self.value}"


_LABELS: dict[FabricationKind, str] = {
    FabricationKind.PERCENT: "percentual ausente do conteudo original",
    FabricationKind.YEAR: "ano ausente do conteudo original",
    FabricationKind.QUOTE: "citacao ausente do conteudo original",
    FabricationKind.URL: "URL ausente do conteudo original",
}


@dataclass(frozen=True, slots=True)
class FabricationCheck:
    """Resultado da verificacao de uma sugestao."""

    fabrications: tuple[Fabrication, ...] = ()
    has_placeholder: bool = False

    @property
    def ok(self) -> bool:
        """Sugestao aceitavel: nenhum dado inventado."""
        return not self.fabrications

    @property
    def reason(self) -> str:
        """Motivo legivel da recusa, para log e para o aviso ao usuario."""
        if self.ok:
            return ""
        return "; ".join(item.description for item in self.fabrications)


def validate_no_fabrication(original: str, suggestion: str) -> FabricationCheck:
    """Verifica a sugestao contra o conteudo original (CA-008.5).

    `original` e o texto da pagina como ela esta hoje; `suggestion` e a
    reescrita proposta. Dado dentro de placeholder nao e avaliado: ele ja esta
    marcado como "a preencher".
    """
    has_placeholder = bool(PLACEHOLDER_RE.search(suggestion))
    body = PLACEHOLDER_RE.sub(" ", suggestion)
    text_haystack = _comparable(original)
    numeric_haystack = _numeric(original)

    found: list[Fabrication] = []
    percents = _PERCENT_RE.findall(body)
    found += _missing(percents, numeric_haystack, FabricationKind.PERCENT, _numeric)
    found += _missing(_YEAR_RE.findall(body), numeric_haystack, FabricationKind.YEAR, _numeric)
    found += _missing(_QUOTE_RE.findall(body), text_haystack, FabricationKind.QUOTE, _comparable)
    found += _missing(_URL_RE.findall(body), text_haystack, FabricationKind.URL, _url)

    return FabricationCheck(fabrications=tuple(found), has_placeholder=has_placeholder)


def is_verbatim(original: str, excerpt: str) -> bool:
    """O trecho `antes` foi mesmo copiado da pagina?

    A CA-008.5 proibe inventar dado na sugestao; um "antes" parafraseado
    inventa o **ponto de partida**, o que e pior: a tela mostraria lado a lado
    um texto que a pagina nao tem com uma reescrita dele. A comparacao ignora
    caixa e espacos, porque o modelo reformata quebra de linha mesmo copiando.
    """
    needle = _comparable(excerpt)
    return bool(needle) and needle in _comparable(original)


# ----------------------------------------------------------------- internals


def _missing(
    values: Sequence[str],
    haystack: str,
    kind: FabricationKind,
    normalize: Callable[[str], str],
) -> list[Fabrication]:
    """Os valores que nao aparecem no conteudo original, sem repetir o mesmo.

    `haystack` ja vem normalizado pela **mesma** funcao que normaliza o valor:
    comparar numero sem espaco contra texto com espaco acusaria fabricacao em
    todo numero que o modelo reformatou.
    """
    out: list[Fabrication] = []
    seen: set[str] = set()
    for value in values:
        needle = normalize(value)
        if not needle or needle in seen:
            continue
        seen.add(needle)
        if needle not in haystack:
            out.append(Fabrication(kind=kind, value=value.strip()))
    return out


def _comparable(text: str) -> str:
    """Forma de comparacao: minusculas e espacos colapsados.

    Nao remove acento: trocar "educacao" por "educação" nao e fabricacao, mas
    comparar sem acento tambem nao esconde nenhum dado inventado — o ganho nao
    compensa a perda de precisao em citacoes.
    """
    return _WHITESPACE_RE.sub(" ", text).strip().lower()


def _numeric(text: str) -> str:
    """Numero comparavel: sem espacos e com virgula decimal normalizada.

    `32,8 %`, `32.8%` e `32,8%` sao o mesmo dado; a sugestao nao pode ser
    recusada so porque o modelo formatou diferente do original.
    """
    return _WHITESPACE_RE.sub("", text).replace(",", ".").lower()


def _url(text: str) -> str:
    """URL comparavel: minusculas e sem pontuacao final de frase."""
    return text.strip().rstrip(".,;:").lower()
