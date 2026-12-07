"""Extracao de HTML para `PageContent` (T-001.8).

Fronteira entre o HTML cru e o dominio. Os criterios nunca veem uma tag: o que
sai daqui e texto, titulos, links classificados, metadados e tipos de JSON-LD.
"""

from __future__ import annotations

import json
import re
from urllib.parse import urljoin, urlsplit

from selectolax.lexbor import LexborHTMLParser, LexborNode

from geo_analyzer.domain.entities.page import Heading, Link, PageContent

NOISE_TAGS = ("script", "style", "noscript", "template", "svg", "iframe", "form")
"""Removidos antes de extrair texto: nao sao conteudo de leitura."""

MAIN_SELECTORS = ("main", "article", '[role="main"]', "#content", ".content")
"""Preferidos para o corpo; cai para `body` quando nenhum existe."""

_WHITESPACE = re.compile(r"[ \t\x0b\f\r]+")
_BLANK_LINES = re.compile(r"\n{2,}")


def extract(html: str, *, url: str) -> PageContent:
    """Converte HTML em `PageContent`."""
    tree = LexborHTMLParser(html)
    for tag in NOISE_TAGS:
        for node in tree.css(tag):
            node.decompose()

    body = _main_node(tree)
    paragraphs = _paragraphs(body)
    text = "\n\n".join(paragraphs) if paragraphs else _clean(body.text() if body else "")

    return PageContent(
        url=url,
        title=_title(tree),
        meta_description=_meta(tree, "description"),
        text=text,
        headings=_headings(body or tree.body),
        links=_links(tree, base_url=url),
        og_tags=_og_tags(tree),
        json_ld_types=_json_ld_types(html),
        list_items=_list_items(body or tree.body),
        paragraphs=tuple(paragraphs),
    )


def _main_node(tree: LexborHTMLParser) -> LexborNode | None:
    for selector in MAIN_SELECTORS:
        node = tree.css_first(selector)
        if node is not None and node.text(strip=True):
            return node
    return tree.body


def _paragraphs(node: LexborNode | None) -> list[str]:
    if node is None:
        return []
    blocks: list[str] = []
    for element in node.css("p, li, blockquote, dd, figcaption"):
        chunk = _clean(element.text())
        if len(chunk.split()) >= 3:
            blocks.append(chunk)
    return blocks


def _title(tree: LexborHTMLParser) -> str | None:
    node = tree.css_first("title")
    if node is not None:
        title = _clean(node.text())
        if title:
            return title
    og_title = _property_content(tree, "og:title")
    if og_title:
        return og_title
    h1 = tree.css_first("h1")
    return _clean(h1.text()) if h1 is not None else None


def _meta(tree: LexborHTMLParser, name: str) -> str | None:
    node = tree.css_first(f'meta[name="{name}"]')
    if node is None:
        return _property_content(tree, f"og:{name}")
    value = _clean(node.attributes.get("content") or "")
    return value or None


def _property_content(tree: LexborHTMLParser, prop: str) -> str | None:
    node = tree.css_first(f'meta[property="{prop}"]')
    if node is None:
        return None
    value = _clean(node.attributes.get("content") or "")
    return value or None


def _og_tags(tree: LexborHTMLParser) -> dict[str, str]:
    tags: dict[str, str] = {}
    for node in tree.css("meta[property]"):
        prop = (node.attributes.get("property") or "").strip().lower()
        if not prop.startswith("og:"):
            continue
        content = _clean(node.attributes.get("content") or "")
        if content:
            tags[prop] = content
    return tags


def _headings(node: LexborNode | None) -> tuple[Heading, ...]:
    if node is None:
        return ()
    headings: list[Heading] = []
    for level in range(1, 7):
        for element in node.css(f"h{level}"):
            text = _clean(element.text())
            if text:
                headings.append(Heading(level=level, text=text))
    return tuple(headings)


def _links(tree: LexborHTMLParser, *, base_url: str) -> tuple[Link, ...]:
    base_host = (urlsplit(base_url).hostname or "").lower()
    links: list[Link] = []
    seen: set[str] = set()

    for node in tree.css("a[href]"):
        raw = (node.attributes.get("href") or "").strip()
        if not raw or raw.startswith(("#", "mailto:", "tel:", "javascript:")):
            continue
        absolute = urljoin(base_url, raw)
        if urlsplit(absolute).scheme not in ("http", "https"):
            continue
        if absolute in seen:
            continue
        seen.add(absolute)

        host = (urlsplit(absolute).hostname or "").lower()
        is_external = bool(host) and host != base_host and not host.endswith("." + base_host)
        links.append(Link(href=absolute, text=_clean(node.text()), is_external=is_external))
    return tuple(links)


def _list_items(node: LexborNode | None) -> int:
    return len(node.css("li")) if node is not None else 0


def _json_ld_types(html: str) -> tuple[str, ...]:
    """Tipos declarados em blocos JSON-LD.

    Le do HTML original porque `extract` remove as tags `script` antes de
    extrair texto.
    """
    types: list[str] = []
    for match in re.finditer(
        r'<script[^>]+type=["\']application/ld\+json["\'][^>]*>(.*?)</script>',
        html,
        re.DOTALL | re.IGNORECASE,
    ):
        try:
            payload = json.loads(match.group(1).strip())
        except (json.JSONDecodeError, ValueError):
            continue
        types.extend(_types_from(payload))
    return tuple(dict.fromkeys(t for t in types if t))


def _types_from(payload: object) -> list[str]:
    if isinstance(payload, dict):
        found: list[str] = []
        raw = payload.get("@type")
        if isinstance(raw, str):
            found.append(raw)
        elif isinstance(raw, list):
            found.extend(str(item) for item in raw)
        for value in payload.values():
            if isinstance(value, dict | list):
                found.extend(_types_from(value))
        return found
    if isinstance(payload, list):
        found = []
        for item in payload:
            found.extend(_types_from(item))
        return found
    return []


def _clean(text: str) -> str:
    collapsed = _WHITESPACE.sub(" ", text or "")
    lines = [line.strip() for line in collapsed.splitlines()]
    joined = "\n".join(line for line in lines if line)
    return _BLANK_LINES.sub("\n\n", joined).strip()
