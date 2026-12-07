"""T-001.9 — `DiscoverUrlsUseCase`. Sem rede, sem banco: so portas dubladas.

A descoberta e o unico ponto onde uma URL de fora entra no sistema, por isso
ela carrega a validacao de SSRF (CA-001.2) e o corte de URLs de outro host.
"""

from __future__ import annotations

import pytest

from geo_analyzer.application.use_cases.discover_urls import DiscoverUrlsUseCase
from geo_analyzer.domain.errors import BlockedHost, MalformedUrl, UnsupportedScheme
from geo_analyzer.domain.ports.fetcher import DiscoveredUrls
from geo_analyzer.settings import Settings
from tests.doubles import StubResolver, StubSitemap

SITE = "https://site.com/"


def _settings(**kwargs: object) -> Settings:
    return Settings(
        DATABASE_URL="postgresql+asyncpg://geo:geo@127.0.0.1:5433/geo_test",
        _env_file=None,  # type: ignore[call-arg]
        **kwargs,  # type: ignore[arg-type]
    )


def _use_case(
    discovered: DiscoveredUrls | Exception,
    *,
    settings: Settings | None = None,
    resolver: StubResolver | None = None,
) -> DiscoverUrlsUseCase:
    return DiscoverUrlsUseCase(
        sitemap=StubSitemap(discovered),
        resolver=resolver or StubResolver(),
        settings=settings or _settings(),
    )


async def test_devolve_as_urls_do_sitemap() -> None:
    found = await _use_case(
        DiscoveredUrls(
            urls=("https://site.com/a", "https://site.com/b"),
            sitemap_url="https://site.com/sitemap.xml",
        )
    ).execute(SITE)

    assert found.urls == ("https://site.com/a", "https://site.com/b")
    assert found.sitemap_url == "https://site.com/sitemap.xml"
    assert found.warning is None


async def test_normaliza_a_url_de_entrada() -> None:
    sitemap = StubSitemap(DiscoveredUrls(urls=("https://site.com/a",)))
    use_case = DiscoverUrlsUseCase(sitemap=sitemap, resolver=StubResolver(), settings=_settings())

    await use_case.execute("HTTPS://Site.com:443/caminho#ancora")

    assert sitemap.calls == ["https://site.com/caminho"]


async def test_esquema_nao_suportado_e_rejeitado() -> None:
    with pytest.raises(UnsupportedScheme):
        await _use_case(DiscoveredUrls(urls=())).execute("ftp://site.com/a")


async def test_url_sem_host_e_rejeitada() -> None:
    with pytest.raises(MalformedUrl):
        await _use_case(DiscoveredUrls(urls=())).execute("https:///caminho")


async def test_host_privado_e_rejeitado_apos_dns() -> None:
    """CA-001.2: a checagem acontece depois da resolucao, nao pelo texto do host."""
    resolver = StubResolver({"interno.exemplo": ("10.0.0.5",)})

    with pytest.raises(BlockedHost):
        await _use_case(DiscoveredUrls(urls=()), resolver=resolver).execute(
            "https://interno.exemplo/"
        )

    assert resolver.calls == ["interno.exemplo"]


async def test_allow_private_hosts_libera_a_intranet() -> None:
    resolver = StubResolver({"interno.exemplo": ("10.0.0.5",)})
    use_case = _use_case(
        DiscoveredUrls(urls=("https://interno.exemplo/a",)),
        settings=_settings(ALLOW_PRIVATE_HOSTS=True),
        resolver=resolver,
    )

    found = await use_case.execute("https://interno.exemplo/")

    assert found.urls == ("https://interno.exemplo/a",)


async def test_url_de_outro_host_no_sitemap_vai_para_skipped() -> None:
    """Sitemap e conteudo de terceiro: nao pode virar vetor de SSRF nem de crawl alheio."""
    found = await _use_case(
        DiscoveredUrls(
            urls=("https://site.com/a", "http://127.0.0.1:8000/admin", "https://outro.com/x")
        )
    ).execute(SITE)

    assert found.urls == ("https://site.com/a",)
    assert ("http://127.0.0.1:8000/admin", "off_site") in found.skipped
    assert ("https://outro.com/x", "off_site") in found.skipped


async def test_subdominio_do_site_e_aceito() -> None:
    found = await _use_case(
        DiscoveredUrls(urls=("https://site.com/a", "https://blog.site.com/b"))
    ).execute(SITE)

    assert found.urls == ("https://site.com/a", "https://blog.site.com/b")


async def test_skipped_do_sitemap_e_preservado() -> None:
    found = await _use_case(
        DiscoveredUrls(
            urls=("https://site.com/a",),
            skipped=(("https://site.com/privado", "robots_disallow"),),
        )
    ).execute(SITE)

    assert found.skipped == (("https://site.com/privado", "robots_disallow"),)


async def test_aviso_de_sitemap_ausente_e_repassado() -> None:
    """CA-003.2: aviso, nao erro — o job segue com a URL informada."""
    found = await _use_case(DiscoveredUrls(urls=(SITE,), warning="Sitemap nao encontrado")).execute(
        SITE
    )

    assert found.urls == (SITE,)
    assert found.warning == "Sitemap nao encontrado"


async def test_descoberta_vazia_nao_ressuscita_a_url_informada() -> None:
    """CA-003.3: a fonte leu o robots.txt; vazio aqui significa vazio de proposito.

    Reinjetar a URL informada faria o crawler baixar exatamente o caminho que o
    `robots.txt` barrou — o fallback e decidido por quem leu o robots, nao aqui.
    """
    found = await _use_case(
        DiscoveredUrls(
            urls=(),
            warning="URL informada bloqueada pelo robots.txt",
            skipped=((SITE, "robots_disallow"),),
        )
    ).execute(SITE)

    assert found.urls == ()
    assert found.warning == "URL informada bloqueada pelo robots.txt"
    assert found.skipped == ((SITE, "robots_disallow"),)


async def test_descoberta_vazia_sem_motivo_ainda_avisa() -> None:
    found = await _use_case(DiscoveredUrls(urls=())).execute(SITE)

    assert found.urls == ()
    assert found.warning is not None


async def test_so_urls_de_fora_cai_para_a_url_informada() -> None:
    """Nada do proprio site no sitemap: a URL informada ainda e analisavel."""
    found = await _use_case(DiscoveredUrls(urls=("https://outro.com/x",))).execute(SITE)

    assert found.urls == (SITE,)
    assert found.skipped == (("https://outro.com/x", "off_site"),)


async def test_so_urls_de_fora_mas_url_informada_bloqueada_nao_analisa_nada() -> None:
    found = await _use_case(
        DiscoveredUrls(
            urls=("https://outro.com/x",),
            skipped=((SITE, "robots_disallow"),),
        )
    ).execute(SITE)

    assert found.urls == ()
    assert ((SITE, "robots_disallow")) in found.skipped


async def test_duplicatas_sao_removidas_preservando_a_ordem() -> None:
    found = await _use_case(
        DiscoveredUrls(urls=("https://site.com/a", "https://site.com/a/", "https://site.com/b"))
    ).execute(SITE)

    assert found.urls == ("https://site.com/a", "https://site.com/b")


async def test_www_informado_aceita_sitemap_no_dominio_raiz() -> None:
    """Regressao: usuario digita www., sitemap lista o dominio sem www.

    Todas as URLs do sitemap viravam `off_site` e o job analisava 1 pagina so.
    """
    found = await _use_case(
        DiscoveredUrls(urls=("https://exemplo.com/pt-br", "https://exemplo.com/lp/demo"))
    ).execute("https://www.exemplo.com/")

    assert found.urls == ("https://exemplo.com/pt-br", "https://exemplo.com/lp/demo")
    assert found.skipped == ()


async def test_www_informado_aceita_outros_subdominios_do_mesmo_site() -> None:
    found = await _use_case(
        DiscoveredUrls(urls=("https://blog.exemplo.com/post", "https://www.exemplo.com/a"))
    ).execute("https://www.exemplo.com/")

    assert found.urls == ("https://blog.exemplo.com/post", "https://www.exemplo.com/a")


async def test_dominio_raiz_informado_aceita_sitemap_com_www() -> None:
    found = await _use_case(DiscoveredUrls(urls=("https://www.site.com/a",))).execute(SITE)

    assert found.urls == ("https://www.site.com/a",)


async def test_dominio_que_so_termina_igual_continua_fora() -> None:
    """`evilexemplo.com` nao e `exemplo.com`: o corte e no ponto, nao no sufixo."""
    found = await _use_case(
        DiscoveredUrls(urls=("https://evilexemplo.com/x", "https://exemplo.com.evil.net/y"))
    ).execute("https://www.exemplo.com/")

    assert found.urls == ("https://www.exemplo.com/",)
    assert {reason for _, reason in found.skipped} == {"off_site"}
    assert len(found.skipped) == 2
