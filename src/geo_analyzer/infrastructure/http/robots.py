"""Consulta ao `robots.txt` de um site (CA-003.4).

Existia so dentro da descoberta por sitemap, onde o parser e carregado uma vez
por job. A tool `geo_analyze_url` baixa **uma** pagina avulsa e precisa da mesma
resposta: cair direto na URL informada baixaria exatamente o caminho que o site
pediu para nao baixar.

O parser e guardado por origem no proprio objeto. Uma analise avulsa costuma ser
seguida de outra no mesmo site, e baixar o `robots.txt` de novo a cada pagina
seria uma requisicao extra por chamada, do tipo que o dono do site conta.
"""

from __future__ import annotations

import logging
from urllib.parse import urljoin, urlsplit
from urllib.robotparser import RobotFileParser

import httpx

from geo_analyzer.settings import Settings

logger = logging.getLogger(__name__)


def origin_of(url: str) -> str:
    """Esquema e host da URL, que e onde o `robots.txt` mora."""
    parts = urlsplit(url)
    return f"{parts.scheme}://{parts.netloc}"


class RobotsGate:
    """Carrega e aplica o `robots.txt`, com cache por origem."""

    def __init__(self, settings: Settings, *, client: httpx.AsyncClient | None = None) -> None:
        self._settings = settings
        self._owns_client = client is None
        self._client = client or httpx.AsyncClient(
            timeout=httpx.Timeout(settings.CRAWL_TIMEOUT_SECS),
            follow_redirects=True,
            headers={"User-Agent": settings.CRAWLER_USER_AGENT},
        )
        self._cache: dict[str, RobotFileParser] = {}

    async def allows(self, url: str) -> bool:
        """`RobotsPolicy`: o site permite baixar esta URL?"""
        if not self._settings.RESPECT_ROBOTS_TXT:
            return True
        return self.can_fetch(await self.load(origin_of(url)), url)

    def can_fetch(self, robots: RobotFileParser, url: str) -> bool:
        """Decisao pura sobre um parser ja carregado."""
        if not self._settings.RESPECT_ROBOTS_TXT:
            return True
        return robots.can_fetch(self._settings.CRAWLER_USER_AGENT, url)

    async def load(self, origin: str) -> RobotFileParser:
        """O parser da origem; `robots.txt` ausente ou com erro libera tudo.

        Indisponivel e **permissivo** de proposito: a alternativa seria um site
        sem `robots.txt` (a maioria) nunca poder ser analisado.
        """
        guardado = self._cache.get(origin)
        if guardado is not None:
            return guardado
        parser = RobotFileParser()
        parser.set_url(urljoin(origin, "/robots.txt"))
        try:
            response = await self._client.get(urljoin(origin, "/robots.txt"))
        except (httpx.HTTPError, httpx.InvalidURL) as exc:
            logger.info("robots.txt indisponivel em %s (%s)", origin, exc)
            parser.parse([])
        else:
            parser.parse(response.text.splitlines() if response.status_code < 400 else [])
        self._cache[origin] = parser
        return parser

    async def aclose(self) -> None:
        if self._owns_client:
            await self._client.aclose()
