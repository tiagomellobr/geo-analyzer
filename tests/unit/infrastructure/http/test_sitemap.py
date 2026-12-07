"""Descoberta de URLs por sitemap (T-001.6).

CA-001.1 (robots + 5 fallbacks + index recursivo), CA-003.2 (sitemap ausente ou
invalido e aviso, nao erro) e CA-003.4 (robots.txt respeitado).
"""

from __future__ import annotations

import httpx
import pytest
import respx

from geo_analyzer.infrastructure.http.sitemap import (
    NO_SITEMAP_WARNING,
    SITE_BLOCKED_WARNING,
    SITEMAP_ALL_BLOCKED_WARNING,
    SitemapDiscovery,
)
from geo_analyzer.settings import Settings


def _xml(*locs: str, tag: str = "url") -> str:
    corpo = "".join(f"<{tag}><loc>{loc}</loc></{tag}>" for loc in locs)
    raiz = "urlset" if tag == "url" else "sitemapindex"
    return (
        f'<?xml version="1.0" encoding="UTF-8"?>'
        f'<{raiz} xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">{corpo}</{raiz}>'
    )


@pytest.fixture
def crawl_settings() -> Settings:
    return Settings(
        DATABASE_URL="postgresql+asyncpg://geo:geo@127.0.0.1:5433/geo_test",
        _env_file=None,  # type: ignore[call-arg]
    )


def _discovery(settings: Settings) -> SitemapDiscovery:
    return SitemapDiscovery(settings, client=httpx.AsyncClient(follow_redirects=True))


def _no_robots() -> None:
    respx.get("https://site.com/robots.txt").mock(return_value=httpx.Response(404))


@respx.mock
async def test_usa_a_diretiva_sitemap_do_robots(crawl_settings: Settings) -> None:
    respx.get("https://site.com/robots.txt").mock(
        return_value=httpx.Response(200, text="User-agent: *\nSitemap: https://site.com/mapa.xml\n")
    )
    respx.get("https://site.com/mapa.xml").mock(
        return_value=httpx.Response(200, text=_xml("https://site.com/a", "https://site.com/b"))
    )

    found = await _discovery(crawl_settings).discover("https://site.com/")

    assert found.sitemap_url == "https://site.com/mapa.xml"
    assert found.urls == ("https://site.com/a", "https://site.com/b")
    assert found.warning is None


@respx.mock
async def test_cai_para_sitemap_xml_quando_robots_nao_declara(crawl_settings: Settings) -> None:
    _no_robots()
    respx.get("https://site.com/sitemap.xml").mock(
        return_value=httpx.Response(200, text=_xml("https://site.com/a"))
    )

    found = await _discovery(crawl_settings).discover("https://site.com/")

    assert found.sitemap_url == "https://site.com/sitemap.xml"
    assert found.urls == ("https://site.com/a",)


@respx.mock
async def test_tenta_o_proximo_caminho_quando_o_primeiro_da_404(crawl_settings: Settings) -> None:
    _no_robots()
    respx.get("https://site.com/sitemap.xml").mock(return_value=httpx.Response(404))
    respx.get("https://site.com/sitemap_index.xml").mock(
        return_value=httpx.Response(200, text=_xml("https://site.com/a"))
    )

    found = await _discovery(crawl_settings).discover("https://site.com/")

    assert found.sitemap_url == "https://site.com/sitemap_index.xml"


@respx.mock
async def test_sitemap_index_e_percorrido(crawl_settings: Settings) -> None:
    _no_robots()
    respx.get("https://site.com/sitemap.xml").mock(
        return_value=httpx.Response(
            200,
            text=_xml("https://site.com/s1.xml", "https://site.com/s2.xml", tag="sitemap"),
        )
    )
    respx.get("https://site.com/s1.xml").mock(
        return_value=httpx.Response(200, text=_xml("https://site.com/a"))
    )
    respx.get("https://site.com/s2.xml").mock(
        return_value=httpx.Response(200, text=_xml("https://site.com/b", "https://site.com/a"))
    )

    found = await _discovery(crawl_settings).discover("https://site.com/")

    assert found.urls == ("https://site.com/a", "https://site.com/b")


@respx.mock
async def test_ciclo_entre_indices_nao_trava(crawl_settings: Settings) -> None:
    """A -> B -> A: o visitado corta o segundo passo por A."""
    _no_robots()
    respx.get("https://site.com/sitemap.xml").mock(
        return_value=httpx.Response(200, text=_xml("https://site.com/b.xml", tag="sitemap"))
    )
    respx.get("https://site.com/b.xml").mock(
        return_value=httpx.Response(
            200,
            text=_xml("https://site.com/sitemap.xml", "https://site.com/c.xml", tag="sitemap"),
        )
    )
    respx.get("https://site.com/c.xml").mock(
        return_value=httpx.Response(200, text=_xml("https://site.com/a"))
    )

    found = await _discovery(crawl_settings).discover("https://site.com/")

    assert found.urls == ("https://site.com/a",)


@respx.mock
async def test_sem_sitemap_nenhum_vira_aviso_com_a_url_informada(crawl_settings: Settings) -> None:
    """CA-003.2: sem sitemap o job segue e conclui, analisando so a URL dada."""
    _no_robots()
    respx.get(url__regex=r"https://site\.com/.*").mock(return_value=httpx.Response(404))

    found = await _discovery(crawl_settings).discover("https://site.com/pagina")

    assert found.urls == ("https://site.com/pagina",)
    assert found.warning == NO_SITEMAP_WARNING
    assert found.sitemap_url is None


@respx.mock
async def test_xml_invalido_vira_aviso(crawl_settings: Settings) -> None:
    _no_robots()
    respx.get("https://site.com/sitemap.xml").mock(
        return_value=httpx.Response(200, text="<urlset><url><loc>sem fechar")
    )
    respx.get(url__regex=r"https://site\.com/.*").mock(return_value=httpx.Response(404))

    found = await _discovery(crawl_settings).discover("https://site.com/pagina")

    assert found.warning == NO_SITEMAP_WARNING


@respx.mock
async def test_sitemap_sem_namespace_tambem_e_lido(crawl_settings: Settings) -> None:
    _no_robots()
    respx.get("https://site.com/sitemap.xml").mock(
        return_value=httpx.Response(
            200, text="<urlset><url><loc>https://site.com/a</loc></url></urlset>"
        )
    )

    found = await _discovery(crawl_settings).discover("https://site.com/")

    assert found.urls == ("https://site.com/a",)


@respx.mock
async def test_url_bloqueada_pelo_robots_vai_para_skipped(crawl_settings: Settings) -> None:
    """CA-003.4: a URL bloqueada nao e baixada e o motivo fica registrado."""
    respx.get("https://site.com/robots.txt").mock(
        return_value=httpx.Response(200, text="User-agent: *\nDisallow: /privado\n")
    )
    respx.get("https://site.com/sitemap.xml").mock(
        return_value=httpx.Response(
            200, text=_xml("https://site.com/publico", "https://site.com/privado/x")
        )
    )

    found = await _discovery(crawl_settings).discover("https://site.com/")

    assert found.urls == ("https://site.com/publico",)
    assert found.skipped == (("https://site.com/privado/x", "robots_disallow"),)


@respx.mock
async def test_robots_ignorado_quando_desligado() -> None:
    settings = Settings(
        DATABASE_URL="postgresql+asyncpg://geo:geo@127.0.0.1:5433/geo_test",
        RESPECT_ROBOTS_TXT=False,
        _env_file=None,  # type: ignore[call-arg]
    )
    respx.get("https://site.com/robots.txt").mock(
        return_value=httpx.Response(200, text="User-agent: *\nDisallow: /\n")
    )
    respx.get("https://site.com/sitemap.xml").mock(
        return_value=httpx.Response(200, text=_xml("https://site.com/a"))
    )

    found = await _discovery(settings).discover("https://site.com/")

    assert found.urls == ("https://site.com/a",)
    assert found.skipped == ()


@respx.mock
async def test_tudo_bloqueado_nao_baixa_nem_a_url_informada(crawl_settings: Settings) -> None:
    """CA-003.3: `Disallow: /` cobre tambem a URL informada — nada e baixado."""
    respx.get("https://site.com/robots.txt").mock(
        return_value=httpx.Response(200, text="User-agent: *\nDisallow: /\n")
    )
    respx.get("https://site.com/sitemap.xml").mock(
        return_value=httpx.Response(200, text=_xml("https://site.com/a"))
    )

    found = await _discovery(crawl_settings).discover("https://site.com/inicio")

    assert found.urls == ()
    assert found.warning == SITE_BLOCKED_WARNING
    assert found.skipped == (
        ("https://site.com/a", "robots_disallow"),
        ("https://site.com/inicio", "robots_disallow"),
    )


@respx.mock
async def test_sitemap_bloqueado_mas_url_informada_liberada(crawl_settings: Settings) -> None:
    """So o caminho do sitemap esta proibido: a URL informada ainda vale."""
    respx.get("https://site.com/robots.txt").mock(
        return_value=httpx.Response(200, text="User-agent: *\nDisallow: /privado\n")
    )
    respx.get("https://site.com/sitemap.xml").mock(
        return_value=httpx.Response(200, text=_xml("https://site.com/privado/x"))
    )

    found = await _discovery(crawl_settings).discover("https://site.com/inicio")

    assert found.urls == ("https://site.com/inicio",)
    assert found.warning == SITEMAP_ALL_BLOCKED_WARNING
    assert found.skipped == (("https://site.com/privado/x", "robots_disallow"),)


@respx.mock
async def test_sem_sitemap_e_url_informada_bloqueada_nao_faz_requisicao(
    crawl_settings: Settings,
) -> None:
    """CA-003.3: sem sitemap e com `Disallow`, a URL vai para `skipped`."""
    respx.get("https://site.com/robots.txt").mock(
        return_value=httpx.Response(200, text="User-agent: *\nDisallow: /privado\n")
    )
    respx.get(url__regex=r"https://site\.com/.*sitemap.*").mock(return_value=httpx.Response(404))
    pagina = respx.get("https://site.com/privado/segredo").mock(
        return_value=httpx.Response(200, text="<html></html>")
    )

    found = await _discovery(crawl_settings).discover("https://site.com/privado/segredo")

    assert found.urls == ()
    assert found.warning == SITE_BLOCKED_WARNING
    assert found.skipped == (("https://site.com/privado/segredo", "robots_disallow"),)
    assert pagina.call_count == 0


@respx.mock
async def test_url_informada_bloqueada_e_liberada_por_configuracao() -> None:
    """CA-003.4: `RESPECT_ROBOTS_TXT=false` analisa o proprio site mesmo assim."""
    settings = Settings(
        DATABASE_URL="postgresql+asyncpg://geo:geo@127.0.0.1:5433/geo_test",
        RESPECT_ROBOTS_TXT=False,
        _env_file=None,  # type: ignore[call-arg]
    )
    respx.get("https://site.com/robots.txt").mock(
        return_value=httpx.Response(200, text="User-agent: *\nDisallow: /\n")
    )
    respx.get(url__regex=r"https://site\.com/.*sitemap.*").mock(return_value=httpx.Response(404))

    found = await _discovery(settings).discover("https://site.com/privado")

    assert found.urls == ("https://site.com/privado",)
    assert found.warning == NO_SITEMAP_WARNING
    assert found.skipped == ()


@respx.mock
async def test_robots_inacessivel_nao_bloqueia_a_descoberta(crawl_settings: Settings) -> None:
    respx.get("https://site.com/robots.txt").mock(side_effect=httpx.ConnectError("caiu"))
    respx.get("https://site.com/sitemap.xml").mock(
        return_value=httpx.Response(200, text=_xml("https://site.com/a"))
    )

    found = await _discovery(crawl_settings).discover("https://site.com/")

    assert found.urls == ("https://site.com/a",)
