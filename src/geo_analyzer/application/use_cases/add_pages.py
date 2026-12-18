"""Inclusao manual de paginas na descoberta de um job (CA-006.6).

Sitemap incompleto e o caso comum: muitos sites publicam um `sitemap.xml` que
nao lista tudo, e sem ele as paginas que faltam ficariam fora da analise. Esta
e a porta de entrada manual — o usuario cola as URLs que o sitemap esqueceu e
elas passam a existir em `job_discovered_urls`, do mesmo jeito que as
descobertas.

O ponto da classe e que a URL digitada **nao** e privilegiada. Ela passa pelas
mesmas tres checagens que a descoberta aplica, porque e o crawler que vai
baixa-la:

- politica de URL e SSRF (CA-001.2), com DNS resolvido pela porta `HostResolver`;
- mesmo site do job (`url_policy.same_site`): URL de outro host vira `off_site`,
  nunca entra na fila de download;
- `robots.txt` do site (CA-003.4): URL barrada vira `robots_disallow`.

URL recusada nao derruba o envio: cada uma volta com o seu motivo, e as
aprovadas entram. Quem escolhe o que analisar continua sendo a tela de selecao
(`SelectPagesUseCase`), que intersecta a escolha com o que esta descoberto — e e
por isso que basta gravar aqui para a pagina manual virar analisavel.
"""

from __future__ import annotations

import logging
from collections.abc import Sequence
from dataclasses import dataclass
from urllib.parse import urlsplit

from geo_analyzer.application.errors import JobNotAwaitingSelection, JobNotFound
from geo_analyzer.domain import url_policy
from geo_analyzer.domain.entities.skipped_url import SkipReason
from geo_analyzer.domain.errors import UrlPolicyError
from geo_analyzer.domain.ports.fetcher import HostResolver, RobotsPolicy
from geo_analyzer.domain.ports.repositories import JobRepository
from geo_analyzer.settings import Settings

logger = logging.getLogger(__name__)

OFF_SITE_MESSAGE = "de outro site: só páginas de {host} podem entrar"
ROBOTS_MESSAGE = "bloqueada pelo robots.txt do site"
DUPLICATE_MESSAGE = "já estava na lista de páginas descobertas"
INVALID_MESSAGE = "URL inválida: {detail}"


@dataclass(frozen=True, slots=True)
class RejectedUrl:
    """Uma URL manual que nao entrou, com o motivo em texto para a tela."""

    url: str
    message: str
    reason: SkipReason | None = None
    """Motivo canonico, quando ha um; `None` para URL malformada ou repetida."""


@dataclass(frozen=True, slots=True)
class AddedPages:
    """O resultado do envio: o que entrou e o que foi recusado."""

    added: tuple[str, ...] = ()
    rejected: tuple[RejectedUrl, ...] = ()

    @property
    def nothing_submitted(self) -> bool:
        return not self.added and not self.rejected


class AddPagesUseCase:
    """Acrescenta URLs informadas a mao as URLs descobertas de um job."""

    def __init__(
        self,
        *,
        jobs: JobRepository,
        resolver: HostResolver,
        robots: RobotsPolicy | None = None,
        settings: Settings,
    ) -> None:
        self._jobs = jobs
        self._resolver = resolver
        self._robots = robots
        self._settings = settings

    async def execute(self, job_id: str, raw_urls: Sequence[str]) -> AddedPages:
        """Levanta `JobNotFound` ou `JobNotAwaitingSelection`.

        So vale enquanto o job espera a selecao: depois dele seguir para o
        crawl, `pages_list` ja esta gravada e acrescentar uma URL descoberta nao
        mudaria mais o que sera baixado — daria ao usuario a impressao de ter
        incluido uma pagina que o job ignora.
        """
        job = await self._jobs.get(job_id)
        if job is None:
            raise JobNotFound(f"job '{job_id}' nao encontrado")
        if not job.awaiting_selection:
            raise JobNotAwaitingSelection(
                f"job em '{job.status.value}' nao espera selecao de paginas"
            )

        site_host = url_policy.crawl_domain(job.url)
        origin = _origin(job.url)
        known = {url.rstrip("/") for url in await self._jobs.list_discovered(job_id)}

        added: list[str] = []
        rejected: list[RejectedUrl] = []

        for raw in _candidates(raw_urls, origin=origin):
            normalized = await self._accept(raw, site_host=site_host, rejected=rejected)
            if normalized is None:
                continue
            key = normalized.rstrip("/")
            if key in known:
                rejected.append(RejectedUrl(url=normalized, message=DUPLICATE_MESSAGE))
                continue
            known.add(key)
            added.append(normalized)

        if added:
            await self._jobs.add_discovered(job_id, added)
            logger.info("job %s: %s pagina(s) adicionada(s) a mao", job.id, len(added))

        return AddedPages(added=tuple(added), rejected=tuple(rejected))

    # ------------------------------------------------------------- internals

    async def _accept(self, raw: str, *, site_host: str, rejected: list[RejectedUrl]) -> str | None:
        """A URL aprovada e normalizada, ou `None` com o motivo em `rejected`."""
        try:
            normalized = url_policy.normalize_url(raw)
            host = urlsplit(normalized).hostname or ""
            resolved = await self._resolver.resolve(host) if host else ()
            url_policy.validate_url(
                normalized,
                resolved_ips=resolved,
                allow_private_hosts=self._settings.ALLOW_PRIVATE_HOSTS,
            )
        except UrlPolicyError as exc:
            rejected.append(RejectedUrl(url=raw, message=INVALID_MESSAGE.format(detail=exc)))
            return None

        if not url_policy.same_site(host, site_host):
            rejected.append(
                RejectedUrl(
                    url=normalized,
                    message=OFF_SITE_MESSAGE.format(host=site_host),
                    reason=SkipReason.OFF_SITE,
                )
            )
            return None

        if not await self._allowed(normalized):
            rejected.append(
                RejectedUrl(
                    url=normalized,
                    message=ROBOTS_MESSAGE,
                    reason=SkipReason.ROBOTS_DISALLOW,
                )
            )
            return None

        return normalized

    async def _allowed(self, url: str) -> bool:
        """O `robots.txt` permite baixar esta URL?

        Sem porta de robots montada (nenhum processo hoje fica assim, mas a
        dependencia e opcional como no MCP), a checagem cai para o ajuste
        `RESPECT_ROBOTS_TXT`: com ele ligado e sem como consultar o site, a URL
        **nao** entra. O contrario deixaria a borda manual ser a unica do
        produto a baixar o que o site pediu para nao baixar (CA-003.4).
        """
        if not self._settings.RESPECT_ROBOTS_TXT:
            return True
        if self._robots is None:
            return False
        return await self._robots.allows(url)


def _candidates(raw_urls: Sequence[str], *, origin: str) -> list[str]:
    """Uma URL por linha, aceitando tambem varias coladas em um campo so.

    Caminho solto (`/blog/post`) e completado com a origem do job: quem esta
    olhando a lista de URLs do proprio site costuma colar o caminho, e exigir o
    `https://` inteiro so transformaria o envio em erro de digitacao.
    """
    found: list[str] = []
    for bloco in raw_urls:
        for linha in bloco.replace(",", "\n").splitlines():
            texto = linha.strip()
            if not texto:
                continue
            if texto.startswith("/") and not texto.startswith("//"):
                texto = f"{origin}{texto}"
            found.append(texto)
    return found


def _origin(url: str) -> str:
    """Esquema e host do site do job, base dos caminhos soltos."""
    parts = urlsplit(url)
    return f"{parts.scheme}://{parts.netloc}"
