"""Pagina analisada e o conteudo extraido dela."""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from enum import StrEnum
from types import MappingProxyType

_WORD_RE = re.compile(r"[\w'’-]+", re.UNICODE)
_SENTENCE_RE = re.compile(r"[^.!?…]+(?:[.!?…]+|$)", re.UNICODE)


class Badge(StrEnum):
    """Classificacao visual do GEO Score (CA-001.5)."""

    GREEN = "green"
    YELLOW = "yellow"
    RED = "red"

    @classmethod
    def from_score(cls, score: float) -> Badge:
        """Verde 80-100, amarelo 50-79, vermelho 0-49."""
        if score >= 80.0:
            return cls.GREEN
        if score >= 50.0:
            return cls.YELLOW
        return cls.RED


@dataclass(frozen=True, slots=True)
class Heading:
    """Um titulo do documento (`<h1>` a `<h6>`)."""

    level: int
    text: str


@dataclass(frozen=True, slots=True)
class Link:
    """Um hyperlink, ja classificado como interno ou externo ao dominio da pagina."""

    href: str
    text: str
    is_external: bool


@dataclass(frozen=True, slots=True)
class PageContent:
    """Conteudo textual e estrutural de uma pagina.

    Entrada de todos os criterios. Nao conhece HTML: a extracao fica na
    infraestrutura, o que permite testar os criterios com dados sinteticos.
    """

    url: str
    title: str | None
    meta_description: str | None
    text: str
    headings: tuple[Heading, ...] = field(default=())
    links: tuple[Link, ...] = field(default=())
    og_tags: Mapping[str, str] = field(default_factory=lambda: MappingProxyType({}))
    json_ld_types: tuple[str, ...] = field(default=())
    list_items: int = 0
    paragraphs: tuple[str, ...] = field(default=())

    @property
    def words(self) -> tuple[str, ...]:
        return tuple(_WORD_RE.findall(self.text))

    @property
    def word_count(self) -> int:
        return len(self.words)

    @property
    def sentences(self) -> tuple[str, ...]:
        return tuple(s.strip() for s in _SENTENCE_RE.findall(self.text) if s.strip())

    @property
    def external_links(self) -> tuple[Link, ...]:
        return tuple(link for link in self.links if link.is_external)

    @property
    def internal_links(self) -> tuple[Link, ...]:
        return tuple(link for link in self.links if not link.is_external)

    def headings_at(self, level: int) -> tuple[Heading, ...]:
        return tuple(h for h in self.headings if h.level == level)


@dataclass(frozen=True, slots=True)
class Page:
    """Uma pagina de um job, com o resultado consolidado da analise."""

    id: str
    job_id: str
    url: str
    title: str | None = None
    word_count: int = 0
    geo_score: float | None = None
    badge: Badge | None = None
    fetch_error: str | None = None
    llm_summary: str | None = None
    current_rank: int | None = None

    @property
    def analyzed(self) -> bool:
        return self.geo_score is not None and self.fetch_error is None
