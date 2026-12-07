"""Descoberta de URLs por sitemap (T-001.6).

CA-001.1: le a diretiva `Sitemap:` do `robots.txt` e, se nao achar, tenta 5
caminhos comuns; sitemap index e percorrido recursivamente com protecao contra
ciclo.
CA-003.2: sitemap ausente ou XML invalido vira **aviso**, nao erro — o job
conclui como `completed` analisando ao menos a URL informada (CA-003.3).
CA-003.4: `robots.txt` e respeitado por padrao; URL bloqueada vai para
`skipped` com o motivo `robots_disallow`.
"""

from __future__ import annotations

import logging
from urllib.parse import urljoin, urlsplit
from urllib.robotparser import RobotFileParser

import httpx
from lxml import etree

from geo_analyzer.domain.ports.fetcher import ROBOTS_DISALLOW_REASON, DiscoveredUrls
from geo_analyzer.settings import Settings

logger = logging.getLogger(__name__)

FALLBACK_PATHS: tuple[str, ...] = (
    "/sitemap.xml",
    "/sitemap_index.xml",
    "/sitemap-index.xml",
    "/sitemap/sitemap.xml",
    "/wp-sitemap.xml",
)

MAX_SITEMAP_DEPTH = 5
MAX_SITEMAPS = 50
SITEMAP_NS = "{http://www.sitemaps.org/schemas/sitemap/0.9}"
NO_SITEMAP_WARNING = (
    "Sitemap nao encontrado ou invalido: a analise cobre apenas a URL informada. "
    "Publique um sitemap.xml para analisar o site inteiro."
)
SITEMAP_ALL_BLOCKED_WARNING = (
    "Todas as URLs do sitemap estao bloqueadas pelo robots.txt. "
    "Use RESPECT_ROBOTS_TXT=false para analisar o proprio site."
)
SITE_BLOCKED_WARNING = (
    "A URL informada esta bloqueada pelo robots.txt: nenhuma pagina foi analisada. "
    "Use RESPECT_ROBOTS_TXT=false para analisar o proprio site."
)


class SitemapDiscovery:
    """Implementa `SitemapSource` sobre httpx + lxml."""

    def __init__(
        self,
        settings: Settings,
        *,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        self._settings = settings
        self._owns_client = client is None
        self._client = client or httpx.AsyncClient(
            timeout=httpx.Timeout(settings.CRAWL_TIMEOUT_SECS),
            follow_redirects=True,
            headers={"User-Agent": settings.CRAWLER_USER_AGENT},
        )

    async def discover(self, site_url: str) -> DiscoveredUrls:
        origin = _origin(site_url)
        robots = await self._load_robots(origin)

        candidates = list(robots.site_maps() or ())
        candidates.extend(urljoin(origin, path) for path in FALLBACK_PATHS)

        urls: list[str] = []
        used_sitemap: str | None = None
        visited: set[str] = set()

        for candidate in dict.fromkeys(candidates):
            found = await self._walk(candidate, visited=visited, depth=0)
            if found:
                urls = found
                used_sitemap = candidate
                break

        if not urls:
            return self._fallback(robots, site_url, warning=NO_SITEMAP_WARNING)

        allowed, skipped = self._apply_robots(robots, urls)
        if not allowed:
            fallback = self._fallback(robots, site_url, warning=SITEMAP_ALL_BLOCKED_WARNING)
            return DiscoveredUrls(
                urls=fallback.urls,
                sitemap_url=used_sitemap,
                warning=fallback.warning,
                skipped=skipped + fallback.skipped,
            )

        return DiscoveredUrls(urls=tuple(allowed), sitemap_url=used_sitemap, skipped=skipped)

    async def aclose(self) -> None:
        if self._owns_client:
            await self._client.aclose()

    # ------------------------------------------------------------- internals

    def _fallback(self, robots: RobotFileParser, site_url: str, *, warning: str) -> DiscoveredUrls:
        """Sem sitemap utilizavel, sobra a URL informada — se o robots permitir.

        Cair na URL informada sem consultar o `robots.txt` baixaria exatamente a
        pagina que o site pediu para nao baixar (CA-003.3). Quando ela esta
        bloqueada, a descoberta volta vazia e o motivo vai em `skipped`: o job
        conclui com aviso, sem nenhuma requisicao ao caminho proibido.
        """
        if self._can_fetch(robots, site_url):
            return DiscoveredUrls(urls=(site_url,), warning=warning)
        return DiscoveredUrls(
            urls=(),
            warning=SITE_BLOCKED_WARNING,
            skipped=((site_url, ROBOTS_DISALLOW_REASON),),
        )

    def _can_fetch(self, robots: RobotFileParser, url: str) -> bool:
        if not self._settings.RESPECT_ROBOTS_TXT:
            return True
        return robots.can_fetch(self._settings.CRAWLER_USER_AGENT, url)

    async def _load_robots(self, origin: str) -> RobotFileParser:
        parser = RobotFileParser()
        parser.set_url(urljoin(origin, "/robots.txt"))
        try:
            response = await self._client.get(urljoin(origin, "/robots.txt"))
        except (httpx.HTTPError, httpx.InvalidURL) as exc:
            logger.info("robots.txt indisponivel em %s (%s)", origin, exc)
            parser.parse([])
            return parser

        if response.status_code >= 400:
            parser.parse([])
            return parser

        parser.parse(response.text.splitlines())
        return parser

    async def _walk(self, sitemap_url: str, *, visited: set[str], depth: int) -> list[str]:
        """Le um sitemap, seguindo indices. Protegido contra ciclo e profundidade."""
        if depth > MAX_SITEMAP_DEPTH or len(visited) >= MAX_SITEMAPS:
            return []
        if sitemap_url in visited:
            return []
        visited.add(sitemap_url)

        try:
            response = await self._client.get(sitemap_url)
        except (httpx.HTTPError, httpx.InvalidURL) as exc:
            logger.info("sitemap inacessivel %s (%s)", sitemap_url, exc)
            return []
        if response.status_code >= 400:
            return []

        try:
            root = etree.fromstring(response.content)  # noqa: S320 - resolve_entities desligado
        except etree.XMLSyntaxError as exc:
            logger.info("sitemap com XML invalido %s (%s)", sitemap_url, exc)
            return []

        nested = _locs(root, "sitemap")
        if nested:
            collected: list[str] = []
            for child in nested:
                collected.extend(await self._walk(child, visited=visited, depth=depth + 1))
            return list(dict.fromkeys(collected))

        return list(dict.fromkeys(_locs(root, "url")))

    def _apply_robots(
        self, robots: RobotFileParser, urls: list[str]
    ) -> tuple[list[str], tuple[tuple[str, str], ...]]:
        if not self._settings.RESPECT_ROBOTS_TXT:
            return urls, ()

        allowed: list[str] = []
        skipped: list[tuple[str, str]] = []
        for url in urls:
            if self._can_fetch(robots, url):
                allowed.append(url)
            else:
                skipped.append((url, ROBOTS_DISALLOW_REASON))
        return allowed, tuple(skipped)


def _locs(root: etree._Element, parent_tag: str) -> list[str]:
    """`<loc>` dentro de `<url>` ou `<sitemap>`, com ou sem namespace."""
    found: list[str] = []
    for prefix in (SITEMAP_NS, ""):
        for element in root.findall(f"{prefix}{parent_tag}/{prefix}loc"):
            value = (element.text or "").strip()
            if value:
                found.append(value)
        if found:
            break
    return found


def _origin(url: str) -> str:
    parts = urlsplit(url)
    return f"{parts.scheme}://{parts.netloc}"
