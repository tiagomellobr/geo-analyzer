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

from geo_analyzer.domain.ports.fetcher import DiscoveredUrls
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
            return DiscoveredUrls(urls=(site_url,), warning=NO_SITEMAP_WARNING)

        allowed, skipped = self._apply_robots(robots, urls)
        if not allowed:
            return DiscoveredUrls(
                urls=(site_url,),
                sitemap_url=used_sitemap,
                warning=(
                    "Todas as URLs do sitemap estao bloqueadas pelo robots.txt. "
                    "Use RESPECT_ROBOTS_TXT=false para analisar o proprio site."
                ),
                skipped=skipped,
            )

        return DiscoveredUrls(urls=tuple(allowed), sitemap_url=used_sitemap, skipped=skipped)

    async def aclose(self) -> None:
        if self._owns_client:
            await self._client.aclose()

    # ------------------------------------------------------------- internals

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
        agent = self._settings.CRAWLER_USER_AGENT
        for url in urls:
            if robots.can_fetch(agent, url):
                allowed.append(url)
            else:
                skipped.append((url, "robots_disallow"))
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
