"""Download de paginas (T-001.7) com retry e limite de concorrencia.

CA-001.3: ate `CRAWL_CONCURRENCY` paginas em paralelo, timeout por pagina,
falha individual nao aborta o job.
CA-003.1: retry para 429 (respeitando `Retry-After`, no maximo 30s), uma
retentativa para 5xx transitorio e uma para erro de conexao.
CA-003.4: `CRAWL_DELAY_MS` espaca as requisicoes **ao mesmo host**.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Sequence
from urllib.parse import urlsplit

import httpx

from geo_analyzer.domain.ports.fetcher import FetchedPage
from geo_analyzer.infrastructure.http import extractor
from geo_analyzer.settings import Settings

logger = logging.getLogger(__name__)

MAX_RETRY_AFTER_SECS = 30.0
RETRIES_429 = 2
RETRY_DELAY_5XX_SECS = 2.0
TRANSIENT_STATUS = frozenset({500, 502, 503, 504, 408, 425})
MAX_BYTES = 5 * 1024 * 1024
"""Teto de 5 MiB por pagina: corta download de binario servido como HTML."""


class HttpxHtmlFetcher:
    """Implementa `HtmlFetcher` sobre httpx."""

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
        self._semaphore = asyncio.Semaphore(settings.CRAWL_CONCURRENCY)
        self._throttle = _HostThrottle(settings.CRAWL_DELAY_MS)

    async def fetch(self, url: str) -> FetchedPage:
        """Baixa uma pagina. Nunca levanta: a falha vem no proprio resultado."""
        async with self._semaphore:
            await self._throttle.wait(url)
            return await self._fetch_with_retry(url)

    async def fetch_many(self, urls: Sequence[str]) -> Sequence[FetchedPage]:
        """Baixa em paralelo; o semaforo limita quantas saem de fato."""
        return list(await asyncio.gather(*(self.fetch(url) for url in urls)))

    async def aclose(self) -> None:
        if self._owns_client:
            await self._client.aclose()

    # ------------------------------------------------------------- internals

    async def _fetch_with_retry(self, url: str) -> FetchedPage:
        attempts_429 = 0
        tried_transient = False
        tried_network = False

        while True:
            try:
                response = await self._client.get(url)
            except (httpx.TimeoutException, httpx.TransportError) as exc:
                if not tried_network:
                    tried_network = True
                    await asyncio.sleep(RETRY_DELAY_5XX_SECS)
                    continue
                return FetchedPage(url=url, content=None, error=f"{type(exc).__name__}: {exc}")

            if response.status_code == 429 and attempts_429 < RETRIES_429:
                attempts_429 += 1
                await asyncio.sleep(_retry_after(response))
                continue

            if response.status_code in TRANSIENT_STATUS and not tried_transient:
                tried_transient = True
                await asyncio.sleep(RETRY_DELAY_5XX_SECS)
                continue

            return self._to_page(url, response)

    def _to_page(self, url: str, response: httpx.Response) -> FetchedPage:
        if response.status_code >= 400:
            return FetchedPage(
                url=url,
                content=None,
                status_code=response.status_code,
                error=f"HTTP {response.status_code}",
            )

        content_type = response.headers.get("content-type", "")
        if "html" not in content_type.lower() and content_type:
            return FetchedPage(
                url=url,
                content=None,
                status_code=response.status_code,
                error=f"conteudo nao-HTML ({content_type})",
            )

        body = response.text[:MAX_BYTES]
        final_url = str(response.url) or url
        try:
            content = extractor.extract(body, url=final_url)
        except Exception as exc:  # noqa: BLE001 - HTML quebrado nao derruba o job
            logger.warning("falha ao extrair %s: %s", url, exc)
            return FetchedPage(
                url=url,
                content=None,
                status_code=response.status_code,
                error=f"falha ao extrair conteudo: {exc}",
            )

        return FetchedPage(url=url, content=content, status_code=response.status_code)


class _HostThrottle:
    """Garante `delay_ms` entre duas requisicoes ao mesmo host (CA-003.4).

    Dormir o atraso antes de cada requisicao nao bastaria: com
    `CRAWL_CONCURRENCY` maior que 1, N corrotinas dormiriam em paralelo e
    sairiam juntas, sem espacamento nenhum. Por isso o controle e por host e sob
    lock: cada requisicao reserva o proximo horario livre daquele host.
    """

    def __init__(self, delay_ms: int) -> None:
        self._delay = max(delay_ms, 0) / 1000
        self._locks: dict[str, asyncio.Lock] = {}
        self._next_at: dict[str, float] = {}

    async def wait(self, url: str) -> None:
        if not self._delay:
            return
        host = (urlsplit(url).netloc or url).lower()
        lock = self._locks.setdefault(host, asyncio.Lock())
        async with lock:
            agora = asyncio.get_running_loop().time()
            liberado_em = self._next_at.get(host, agora)
            if liberado_em > agora:
                await asyncio.sleep(liberado_em - agora)
                agora = liberado_em
            self._next_at[host] = agora + self._delay


def _retry_after(response: httpx.Response) -> float:
    """Segundos a esperar, do header `Retry-After`, limitado a 30s."""
    raw = response.headers.get("retry-after", "")
    try:
        seconds = float(raw)
    except ValueError:
        seconds = RETRY_DELAY_5XX_SECS
    return min(max(seconds, 0.0), MAX_RETRY_AFTER_SECS)
