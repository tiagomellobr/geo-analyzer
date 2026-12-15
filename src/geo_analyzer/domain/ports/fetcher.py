"""Portas de acesso a rede: busca de HTML e descoberta de URLs."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Protocol

from geo_analyzer.domain.entities.page import PageContent
from geo_analyzer.domain.entities.skipped_url import SkipReason

ROBOTS_DISALLOW_REASON = SkipReason.ROBOTS_DISALLOW
OFF_SITE_REASON = SkipReason.OFF_SITE


@dataclass(frozen=True, slots=True)
class FetchedPage:
    """Resultado de baixar uma pagina.

    `content` e `None` quando a busca falhou; `error` explica o motivo. Falha de
    uma pagina nao aborta o job (CA-001.3).
    """

    url: str
    content: PageContent | None
    status_code: int | None = None
    error: str | None = None

    @property
    def ok(self) -> bool:
        return self.content is not None and self.error is None


@dataclass(frozen=True, slots=True)
class DiscoveredUrls:
    """URLs encontradas para um site.

    `warning` carrega o aviso de sitemap ausente ou invalido, que conclui o job
    como `completed` e nao como `failed` (CA-003.2).
    """

    urls: tuple[str, ...]
    sitemap_url: str | None = None
    warning: str | None = None
    skipped: tuple[tuple[str, str], ...] = ()
    """Pares (url, motivo) — por exemplo robots_disallow (CA-003.3)."""


class HtmlFetcher(Protocol):
    """Baixa paginas e devolve o conteudo ja extraido."""

    async def fetch(self, url: str) -> FetchedPage: ...

    async def fetch_many(self, urls: Sequence[str]) -> Sequence[FetchedPage]:
        """Baixa em paralelo, respeitando o limite de concorrencia configurado."""
        ...


class SitemapSource(Protocol):
    """Descobre as URLs de um site."""

    async def discover(self, site_url: str) -> DiscoveredUrls: ...


class HostResolver(Protocol):
    """Resolve um host em enderecos IP.

    Existe para que a politica de SSRF (`domain.url_policy`) permaneca pura: a
    resolucao DNS e I/O e acontece aqui.
    """

    async def resolve(self, host: str) -> tuple[str, ...]: ...


class RobotsPolicy(Protocol):
    """Diz se o `robots.txt` do site permite baixar uma URL.

    Porta propria, e nao um detalhe do fetcher: a descoberta por sitemap ja
    consulta o `robots.txt` do site inteiro, enquanto quem baixa **uma** pagina
    avulsa (a tool `geo_analyze_url`) precisa da mesma resposta para uma URL so.
    Sem isso, a borda que um agente aponta para onde quiser seria a unica do
    produto a ignorar a diretiva (CA-003.4).
    """

    async def allows(self, url: str) -> bool: ...
