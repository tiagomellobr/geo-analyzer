"""Markdown e texto puro viram `PageContent` (T-024.2, CA-024.3).

Par do `extractor` de HTML, e pela mesma razao: `PageContent` nao conhece
marcacao nenhuma, entao a conversao mora na infraestrutura e os criterios
continuam recebendo texto, titulos, links e contagens.

**Por que um adaptador proprio em vez de converter para HTML.** O rascunho que
o agente de IA mede e Markdown, e o que decide o score nao e a prosa: e a
estrutura. `cite_sources` (peso alto, +27,7% no paper) conta **link externo**;
`content_structure` conta hierarquia de headings. Jogar o Markdown no extrator
de HTML como texto solto apagaria as duas coisas, e o criterio iria a zero sem
que faltasse nada ao conteudo.

Este modulo nao e um renderizador de Markdown: ele le o que os criterios
consomem (titulos, paragrafos, itens de lista, links) e ignora o resto —
enfase, tabela, imagem, citacao em bloco. Bloco de codigo e **removido antes
de tudo**, porque `# comentario` dentro dele nao e titulo e uma URL em exemplo
de codigo nao e fonte citada.
"""

from __future__ import annotations

import re
from urllib.parse import urljoin, urlsplit

from geo_analyzer.domain.entities.page import Heading, Link, PageContent

PLAIN_URL = "about:blank"
"""URL de um texto que nao veio de pagina nenhuma (CA-024.3).

Esquema sem host: nenhum link e classificado como interno por engano, e a
politica de SSRF nunca ve este valor — nada e baixado a partir dele.
"""

_FENCE_RE = re.compile(r"^(?P<fence>```+|~~~+).*?^(?P=fence)[ \t]*$", re.MULTILINE | re.DOTALL)
_HEADING_RE = re.compile(r"^(#{1,6})\s+(.*?)(?:\s+#+)?\s*$")
_SETEXT_H1_RE = re.compile(r"^=+\s*$")
_SETEXT_H2_RE = re.compile(r"^-{2,}\s*$")
_LIST_ITEM_RE = re.compile(r"^\s*(?:[-*+]|\d{1,3}[.)])\s+(?P<item>.+)$")
_INLINE_LINK_RE = re.compile(r"\[(?P<text>[^\]]*)\]\((?P<href>[^)\s]+)(?:\s+\"[^\"]*\")?\)")
_REFERENCE_RE = re.compile(r"^\s*\[(?P<label>[^\]]+)\]:\s*(?P<href>\S+)", re.MULTILINE)
_AUTOLINK_RE = re.compile(r"<(?P<href>https?://[^>\s]+)>")
_BARE_URL_RE = re.compile(r"(?<![(\[<\"'])\bhttps?://[^\s<>\"')\]]+")
_INLINE_CODE_RE = re.compile(r"`[^`]*`")
_EMPHASIS_RE = re.compile(r"(\*\*|__|\*|_)(?P<inner>[^*_]+)\1")
_IMAGE_RE = re.compile(r"!\[(?P<alt>[^\]]*)\]\([^)]*\)")
_QUOTE_PREFIX_RE = re.compile(r"^\s*>\s?")
_TRAILING_PUNCTUATION = ".,;:!?"

MIN_PARAGRAPH_WORDS = 3
"""Mesmo corte do extrator de HTML: bloco com menos que isso nao e paragrafo."""


def extract(markdown: str, *, url: str = PLAIN_URL, title: str | None = None) -> PageContent:
    """Converte Markdown em `PageContent`.

    `title` ausente cai no primeiro `h1` do documento, como o extrator de HTML
    cai no `<title>` e depois no `<h1>`.
    """
    body = _FENCE_RE.sub("\n", markdown or "")
    headings = _headings(body)
    links = _links(body, base_url=url)
    paragraphs, list_items = _blocks(body)
    text = "\n\n".join(paragraphs)

    return PageContent(
        url=url,
        title=title or (headings[0].text if headings else None),
        meta_description=None,
        text=text,
        headings=headings,
        links=links,
        list_items=list_items,
        paragraphs=tuple(paragraphs),
    )


def extract_plain(text: str, *, url: str = PLAIN_URL, title: str | None = None) -> PageContent:
    """Converte texto puro em `PageContent`, sem inferir estrutura nenhuma.

    Nenhum heading, nenhum item de lista: um texto que comeca com `# ` nao
    declarou um titulo, e tratar marcacao em quem nao a usa inventaria
    estrutura que o autor nao escreveu. URL escrita por extenso **continua**
    sendo link: ela e fonte citada em qualquer formato, e descarta-la zeraria
    `cite_sources` em um texto que cita fontes.
    """
    cleaned = (text or "").strip()
    paragraphs = tuple(
        block for block in (_clean(part) for part in re.split(r"\n\s*\n", cleaned)) if block
    )
    return PageContent(
        url=url,
        title=title,
        meta_description=None,
        text="\n\n".join(paragraphs),
        headings=(),
        links=_bare_links(cleaned, base_url=url),
        list_items=0,
        paragraphs=paragraphs,
    )


# ----------------------------------------------------------------- internals


def _headings(markdown: str) -> tuple[Heading, ...]:
    """Titulos ATX (`## Texto`) e Setext (texto sublinhado por `===`/`---`)."""
    found: list[Heading] = []
    lines = markdown.splitlines()
    for index, line in enumerate(lines):
        match = _HEADING_RE.match(line)
        if match is not None:
            text = _inline_text(match.group(2))
            if text:
                found.append(Heading(level=len(match.group(1)), text=text))
            continue
        previous = lines[index - 1].strip() if index else ""
        if not previous or _LIST_ITEM_RE.match(lines[index - 1] if index else ""):
            continue
        if _SETEXT_H1_RE.match(line):
            found.append(Heading(level=1, text=_inline_text(previous)))
        elif _SETEXT_H2_RE.match(line):
            found.append(Heading(level=2, text=_inline_text(previous)))
    return tuple(found)


def _links(markdown: str, *, base_url: str) -> tuple[Link, ...]:
    """Links de marcacao, autolinks, referencias e URLs soltas, nessa ordem."""
    collected: list[tuple[str, str]] = [
        (match.group("href"), _inline_text(match.group("text")))
        for match in _INLINE_LINK_RE.finditer(_IMAGE_RE.sub(" ", markdown))
    ]
    collected += [(match.group("href"), "") for match in _AUTOLINK_RE.finditer(markdown)]
    collected += [
        (match.group("href"), match.group("label")) for match in _REFERENCE_RE.finditer(markdown)
    ]
    collected += [(raw, "") for raw in _BARE_URL_RE.findall(_INLINE_CODE_RE.sub(" ", markdown))]
    return _as_links(collected, base_url=base_url)


def _bare_links(text: str, *, base_url: str) -> tuple[Link, ...]:
    return _as_links([(raw, "") for raw in _BARE_URL_RE.findall(text)], base_url=base_url)


def _as_links(raw_links: list[tuple[str, str]], *, base_url: str) -> tuple[Link, ...]:
    """Normaliza, descarta o que nao e navegavel e classifica interno/externo.

    As regras sao as do extrator de HTML (CA-001.4): ancora, `mailto:` e `tel:`
    ficam de fora, o endereco relativo e resolvido contra a pagina, e o host
    igual ou subdominio do host da pagina e interno. Repeticao e descartada
    pelo mesmo motivo de la: quatro links para a mesma fonte sao uma fonte.
    """
    base_host = (urlsplit(base_url).hostname or "").lower()
    links: list[Link] = []
    seen: set[str] = set()

    for raw, text in raw_links:
        href = raw.strip().rstrip(_TRAILING_PUNCTUATION)
        if not href or href.startswith(("#", "mailto:", "tel:", "javascript:")):
            continue
        absolute = urljoin(base_url, href)
        if urlsplit(absolute).scheme not in ("http", "https"):
            continue
        if absolute in seen:
            continue
        seen.add(absolute)
        host = (urlsplit(absolute).hostname or "").lower()
        is_external = bool(host) and host != base_host and not host.endswith("." + base_host)
        links.append(Link(href=absolute, text=text, is_external=is_external))
    return tuple(links)


def _blocks(markdown: str) -> tuple[list[str], int]:
    """Paragrafos legiveis e quantos itens de lista o documento tem."""
    paragraphs: list[str] = []
    list_items = 0
    buffer: list[str] = []

    def flush() -> None:
        if not buffer:
            return
        block = _clean(" ".join(buffer))
        if len(block.split()) >= MIN_PARAGRAPH_WORDS:
            paragraphs.append(block)
        buffer.clear()

    for line in markdown.splitlines():
        stripped = line.strip()
        if not stripped:
            flush()
            continue
        if _HEADING_RE.match(line) or _SETEXT_H1_RE.match(line) or _SETEXT_H2_RE.match(line):
            flush()
            continue
        item = _LIST_ITEM_RE.match(line)
        if item is not None:
            flush()
            list_items += 1
            text = _inline_text(item.group("item"))
            if len(text.split()) >= MIN_PARAGRAPH_WORDS:
                paragraphs.append(text)
            continue
        if _REFERENCE_RE.match(line):
            continue
        buffer.append(_inline_text(_QUOTE_PREFIX_RE.sub("", line)))
    flush()
    return paragraphs, list_items


def _inline_text(markdown: str) -> str:
    """Texto legivel de uma linha: link vira o rotulo, enfase e marcacao somem."""
    text = _IMAGE_RE.sub(lambda match: match.group("alt"), markdown)
    text = _INLINE_LINK_RE.sub(lambda match: match.group("text"), text)
    text = _AUTOLINK_RE.sub(lambda match: match.group("href"), text)
    text = _EMPHASIS_RE.sub(lambda match: match.group("inner"), text)
    text = text.replace("`", "")
    return _clean(text)


def _clean(text: str) -> str:
    return re.sub(r"[ \t]+", " ", text or "").strip()
