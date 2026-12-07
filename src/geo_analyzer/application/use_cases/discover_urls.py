"""Descoberta de URLs de um site (T-001.9).

Orquestra DNS -> politica de URL -> sitemap, so por portas. Dois cuidados que
nao cabem na infraestrutura ficam aqui:

- a validacao de SSRF roda **depois** da resolucao DNS (CA-001.2), e e o
  dominio puro (`url_policy`) que decide;
- o sitemap e conteudo de terceiro: URL de outro host vai para `skipped` com o
  motivo `off_site`, nunca para a fila de download;
- quem decide o fallback para a URL informada e a fonte de descoberta, que leu o
  `robots.txt`: aqui so se filtra por host. Reinjetar a URL informada quando a
  fonte devolveu vazio ressuscitaria um caminho bloqueado (CA-003.3).
"""

from __future__ import annotations

import logging
from urllib.parse import urlsplit

from geo_analyzer.domain import url_policy
from geo_analyzer.domain.ports.fetcher import (
    OFF_SITE_REASON,
    ROBOTS_DISALLOW_REASON,
    DiscoveredUrls,
    HostResolver,
    SitemapSource,
)
from geo_analyzer.settings import Settings

logger = logging.getLogger(__name__)

EMPTY_SITEMAP_WARNING = (
    "Nenhuma URL utilizavel foi descoberta: a analise cobre apenas a URL informada."
)


class DiscoverUrlsUseCase:
    """Descobre as URLs analisaveis de um site, ja validadas."""

    def __init__(
        self,
        *,
        sitemap: SitemapSource,
        resolver: HostResolver,
        settings: Settings,
    ) -> None:
        self._sitemap = sitemap
        self._resolver = resolver
        self._settings = settings

    async def execute(self, raw_url: str) -> DiscoveredUrls:
        """Valida a URL e devolve o que o sitemap trouxe, filtrado.

        Levanta `UrlPolicyError` (MalformedUrl, UnsupportedScheme, BlockedHost)
        quando a URL de entrada e inaceitavel — a borda HTTP traduz em 400.
        """
        host = urlsplit(url_policy.normalize_url(raw_url)).hostname or ""
        resolved = await self._resolver.resolve(host) if host else ()
        validated = url_policy.validate_url(
            raw_url,
            resolved_ips=resolved,
            allow_private_hosts=self._settings.ALLOW_PRIVATE_HOSTS,
        )

        found = await self._sitemap.discover(validated.normalized)
        kept, off_site = _split_by_host(found.urls, site_host=validated.host)

        if not found.urls:
            # A fonte ja aplicou o robots.txt e decidiu nao sobrar nada.
            return DiscoveredUrls(
                urls=(),
                sitemap_url=found.sitemap_url,
                warning=found.warning or EMPTY_SITEMAP_WARNING,
                skipped=found.skipped + off_site,
            )

        if not kept:
            # Tudo o que o sitemap trouxe era de outro host; a URL informada
            # ainda vale, a menos que o robots.txt a tenha bloqueado.
            if _blocked(found.skipped, validated.normalized):
                return DiscoveredUrls(
                    urls=(),
                    sitemap_url=found.sitemap_url,
                    warning=found.warning or EMPTY_SITEMAP_WARNING,
                    skipped=found.skipped + off_site,
                )
            return DiscoveredUrls(
                urls=(validated.normalized,),
                sitemap_url=found.sitemap_url,
                warning=found.warning or EMPTY_SITEMAP_WARNING,
                skipped=found.skipped + off_site,
            )

        return DiscoveredUrls(
            urls=kept,
            sitemap_url=found.sitemap_url,
            warning=found.warning,
            skipped=found.skipped + off_site,
        )


def _blocked(skipped: tuple[tuple[str, str], ...], url: str) -> bool:
    """A URL informada esta entre as barradas pelo `robots.txt`?"""
    alvo = url.rstrip("/")
    return any(
        candidate.rstrip("/") == alvo and reason == ROBOTS_DISALLOW_REASON
        for candidate, reason in skipped
    )


def _split_by_host(
    urls: tuple[str, ...], *, site_host: str
) -> tuple[tuple[str, ...], tuple[tuple[str, str], ...]]:
    """Separa as URLs do proprio site das de fora, normalizando e deduplicando."""
    kept: list[str] = []
    off_site: list[tuple[str, str]] = []
    seen: set[str] = set()

    for url in urls:
        try:
            normalized = url_policy.normalize_url(url)
        except Exception as exc:  # noqa: BLE001 - URL de terceiro nao derruba a descoberta
            logger.info("URL invalida no sitemap (%s): %s", exc, url)
            off_site.append((url, OFF_SITE_REASON))
            continue

        host = (urlsplit(normalized).hostname or "").lower()
        if not _same_site(host, site_host):
            off_site.append((url, OFF_SITE_REASON))
            continue

        key = normalized.rstrip("/")
        if key in seen:
            continue
        seen.add(key)
        kept.append(normalized)

    return tuple(kept), tuple(off_site)


def _same_site(host: str, site_host: str) -> bool:
    """`host` pertence ao site informado?

    `www.` nao define um site: `www.exemplo.com` e `exemplo.com` sao o mesmo dono, e
    e comum o usuario digitar um enquanto o sitemap lista o outro. Por isso a
    raiz e o host sem `www.`, e vale ela ou qualquer subdominio dela. O corte e
    no ponto: `evilexemplo.com` e `exemplo.com.evil.net` continuam fora.
    """
    root = _without_www(site_host.lower())
    host = host.lower()
    return bool(host) and (host == root or host.endswith("." + root))


def _without_www(host: str) -> str:
    return host[4:] if host.startswith("www.") and host.count(".") >= 2 else host
