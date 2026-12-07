"""Download de paginas (T-001.7): retry, limite de concorrencia e falha isolada.

`no_sleep` troca `asyncio.sleep` por um registro das esperas: o retry e testado
sem que a suite espere de verdade, e o valor pedido fica verificavel.
"""

from __future__ import annotations

import asyncio
from collections.abc import Iterator

import httpx
import pytest
import respx

from geo_analyzer.infrastructure.http import fetcher as fetcher_module
from geo_analyzer.infrastructure.http.fetcher import HttpxHtmlFetcher
from geo_analyzer.settings import Settings

HTML = (
    "<html><head><title>Pagina</title></head><body><p>Texto com varias palavras.</p></body></html>"
)


@pytest.fixture
def waits(monkeypatch: pytest.MonkeyPatch) -> Iterator[list[float]]:
    """Registra as esperas pedidas e devolve o controle na hora."""
    recorded: list[float] = []

    async def fake_sleep(seconds: float) -> None:
        recorded.append(seconds)

    monkeypatch.setattr(fetcher_module.asyncio, "sleep", fake_sleep)
    yield recorded


@pytest.fixture
def crawl_settings() -> Settings:
    return Settings(
        DATABASE_URL="postgresql+asyncpg://geo:geo@127.0.0.1:5433/geo_test",
        CRAWL_CONCURRENCY=2,
        CRAWL_DELAY_MS=0,
        _env_file=None,  # type: ignore[call-arg]
    )


def _fetcher(settings: Settings) -> HttpxHtmlFetcher:
    return HttpxHtmlFetcher(settings, client=httpx.AsyncClient(follow_redirects=True))


@respx.mock
async def test_baixa_e_extrai(crawl_settings: Settings) -> None:
    respx.get("https://site.com/a").mock(
        return_value=httpx.Response(200, html=HTML),
    )
    result = await _fetcher(crawl_settings).fetch("https://site.com/a")

    assert result.ok
    assert result.status_code == 200
    assert result.content is not None
    assert result.content.title == "Pagina"


@respx.mock
async def test_429_respeita_retry_after_e_tenta_de_novo(
    crawl_settings: Settings, waits: list[float]
) -> None:
    route = respx.get("https://site.com/a").mock(
        side_effect=[
            httpx.Response(429, headers={"Retry-After": "3"}),
            httpx.Response(200, html=HTML),
        ]
    )
    result = await _fetcher(crawl_settings).fetch("https://site.com/a")

    assert result.ok
    assert route.call_count == 2
    assert waits == [3.0]


@respx.mock
async def test_retry_after_absurdo_e_limitado_a_30s(
    crawl_settings: Settings, waits: list[float]
) -> None:
    respx.get("https://site.com/a").mock(
        side_effect=[
            httpx.Response(429, headers={"Retry-After": "99999"}),
            httpx.Response(200, html=HTML),
        ]
    )
    await _fetcher(crawl_settings).fetch("https://site.com/a")

    assert waits == [30.0]


@respx.mock
async def test_429_persistente_vira_erro_sem_levantar(
    crawl_settings: Settings, waits: list[float]
) -> None:
    route = respx.get("https://site.com/a").mock(return_value=httpx.Response(429))
    result = await _fetcher(crawl_settings).fetch("https://site.com/a")

    assert not result.ok
    assert result.error == "HTTP 429"
    assert route.call_count == 1 + fetcher_module.RETRIES_429


@respx.mock
async def test_5xx_transitorio_tem_uma_retentativa(
    crawl_settings: Settings, waits: list[float]
) -> None:
    route = respx.get("https://site.com/a").mock(
        side_effect=[httpx.Response(503), httpx.Response(200, html=HTML)]
    )
    result = await _fetcher(crawl_settings).fetch("https://site.com/a")

    assert result.ok
    assert route.call_count == 2
    assert waits == [fetcher_module.RETRY_DELAY_5XX_SECS]


@respx.mock
async def test_404_nao_tem_retentativa(crawl_settings: Settings, waits: list[float]) -> None:
    route = respx.get("https://site.com/a").mock(return_value=httpx.Response(404))
    result = await _fetcher(crawl_settings).fetch("https://site.com/a")

    assert result.error == "HTTP 404"
    assert route.call_count == 1
    assert waits == []


@respx.mock
async def test_erro_de_conexao_tenta_uma_vez_e_devolve_erro(
    crawl_settings: Settings, waits: list[float]
) -> None:
    route = respx.get("https://site.com/a").mock(
        side_effect=httpx.ConnectError("sem rota para o host")
    )
    result = await _fetcher(crawl_settings).fetch("https://site.com/a")

    assert not result.ok
    assert "ConnectError" in (result.error or "")
    assert route.call_count == 2


@respx.mock
async def test_timeout_recuperado_na_segunda_tentativa(
    crawl_settings: Settings, waits: list[float]
) -> None:
    respx.get("https://site.com/a").mock(
        side_effect=[httpx.ReadTimeout("estourou"), httpx.Response(200, html=HTML)]
    )
    result = await _fetcher(crawl_settings).fetch("https://site.com/a")

    assert result.ok


@respx.mock
async def test_conteudo_nao_html_e_rejeitado(crawl_settings: Settings) -> None:
    respx.get("https://site.com/a.pdf").mock(
        return_value=httpx.Response(
            200, content=b"%PDF-1.7", headers={"content-type": "application/pdf"}
        )
    )
    result = await _fetcher(crawl_settings).fetch("https://site.com/a.pdf")

    assert not result.ok
    assert "nao-HTML" in (result.error or "")


@respx.mock
async def test_fetch_many_isola_falha_de_uma_pagina(crawl_settings: Settings) -> None:
    respx.get("https://site.com/ok").mock(return_value=httpx.Response(200, html=HTML))
    respx.get("https://site.com/ruim").mock(return_value=httpx.Response(500))
    respx.get("https://site.com/outra").mock(return_value=httpx.Response(200, html=HTML))

    results = await _fetcher(crawl_settings).fetch_many(
        ["https://site.com/ok", "https://site.com/ruim", "https://site.com/outra"]
    )

    assert [r.ok for r in results] == [True, False, True]


@respx.mock
async def test_crawl_delay_espaca_requisicoes_ao_mesmo_host(waits: list[float]) -> None:
    """CA-003.4: a primeira sai na hora; as seguintes esperam o atraso."""
    settings = Settings(
        DATABASE_URL="postgresql+asyncpg://geo:geo@127.0.0.1:5433/geo_test",
        CRAWL_CONCURRENCY=3,
        CRAWL_DELAY_MS=500,
        _env_file=None,  # type: ignore[call-arg]
    )
    respx.get(url__regex=r"https://site\.com/p\d").mock(return_value=httpx.Response(200, html=HTML))

    await _fetcher(settings).fetch_many(
        ["https://site.com/p1", "https://site.com/p2", "https://site.com/p3"]
    )

    # o relogio do loop corre de verdade (so o sleep e dublado), por isso a folga
    assert len(waits) == 2
    assert waits[0] == pytest.approx(0.5, abs=0.05)
    assert waits[1] == pytest.approx(1.0, abs=0.05)


@respx.mock
async def test_crawl_delay_nao_espaca_hosts_diferentes(waits: list[float]) -> None:
    settings = Settings(
        DATABASE_URL="postgresql+asyncpg://geo:geo@127.0.0.1:5433/geo_test",
        CRAWL_CONCURRENCY=3,
        CRAWL_DELAY_MS=500,
        _env_file=None,  # type: ignore[call-arg]
    )
    respx.get(url__regex=r"https://(a|b)\.site\.com/p").mock(
        return_value=httpx.Response(200, html=HTML)
    )

    await _fetcher(settings).fetch_many(["https://a.site.com/p", "https://b.site.com/p"])

    assert waits == []


@respx.mock
async def test_sem_crawl_delay_ninguem_espera(crawl_settings: Settings, waits: list[float]) -> None:
    respx.get(url__regex=r"https://site\.com/p\d").mock(return_value=httpx.Response(200, html=HTML))

    await _fetcher(crawl_settings).fetch_many(["https://site.com/p1", "https://site.com/p2"])

    assert waits == []


@respx.mock
async def test_concorrencia_nao_passa_do_limite(crawl_settings: Settings) -> None:
    """CA-001.3: no maximo `CRAWL_CONCURRENCY` requisicoes em voo."""
    em_voo = 0
    pico = 0

    async def lento(request: httpx.Request) -> httpx.Response:
        nonlocal em_voo, pico
        em_voo += 1
        pico = max(pico, em_voo)
        await asyncio.sleep(0)
        em_voo -= 1
        return httpx.Response(200, html=HTML)

    respx.get(url__regex=r"https://site\.com/p\d").mock(side_effect=lento)

    await _fetcher(crawl_settings).fetch_many([f"https://site.com/p{i}" for i in range(6)])

    assert pico <= crawl_settings.CRAWL_CONCURRENCY
