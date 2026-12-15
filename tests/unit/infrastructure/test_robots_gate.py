"""T-024.4 — consulta ao `robots.txt` para uma pagina avulsa (CA-003.4)."""

from __future__ import annotations

import httpx
import pytest

from geo_analyzer.infrastructure.http.robots import RobotsGate, origin_of
from geo_analyzer.settings import Settings

DISALLOW = "User-agent: *\nDisallow: /privado\n"


def _settings(**overrides: object) -> Settings:
    base: dict[str, object] = {
        "DATABASE_URL": "postgresql+asyncpg://geo:geo@127.0.0.1:5433/geo",
        "_env_file": None,
    }
    return Settings(**{**base, **overrides})  # type: ignore[arg-type]


def _gate(handler: object, **overrides: object) -> RobotsGate:
    transport = httpx.MockTransport(handler)  # type: ignore[arg-type]
    return RobotsGate(_settings(**overrides), client=httpx.AsyncClient(transport=transport))


def test_origem_e_onde_o_robots_mora() -> None:
    assert origin_of("https://exemplo.com.br/blog/post?x=1") == "https://exemplo.com.br"


async def test_caminho_proibido_e_barrado() -> None:
    gate = _gate(lambda request: httpx.Response(200, text=DISALLOW))
    assert await gate.allows("https://exemplo.com.br/privado/pagina") is False
    assert await gate.allows("https://exemplo.com.br/publico") is True


async def test_robots_ausente_libera() -> None:
    """A maioria dos sites nao tem robots.txt; recusar travaria o produto."""
    gate = _gate(lambda request: httpx.Response(404))
    assert await gate.allows("https://exemplo.com.br/qualquer") is True


async def test_robots_inacessivel_libera() -> None:
    def falha(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("sem rede", request=request)

    gate = _gate(falha)
    assert await gate.allows("https://exemplo.com.br/qualquer") is True


async def test_respect_robots_false_nem_consulta() -> None:
    """`RESPECT_ROBOTS_TXT=false` existe para analisar o proprio site."""
    pedidos: list[str] = []

    def registra(request: httpx.Request) -> httpx.Response:
        pedidos.append(str(request.url))
        return httpx.Response(200, text=DISALLOW)

    gate = _gate(registra, RESPECT_ROBOTS_TXT=False)
    assert await gate.allows("https://exemplo.com.br/privado") is True
    assert pedidos == []


async def test_robots_e_baixado_uma_vez_por_origem() -> None:
    """Uma analise avulsa costuma ser seguida de outra no mesmo site."""
    pedidos: list[str] = []

    def registra(request: httpx.Request) -> httpx.Response:
        pedidos.append(str(request.url))
        return httpx.Response(200, text=DISALLOW)

    gate = _gate(registra)
    await gate.allows("https://exemplo.com.br/a")
    await gate.allows("https://exemplo.com.br/b")
    await gate.allows("https://outro.com.br/c")
    assert pedidos == [
        "https://exemplo.com.br/robots.txt",
        "https://outro.com.br/robots.txt",
    ]


@pytest.mark.parametrize("status", [401, 403, 500])
async def test_robots_com_erro_do_servidor_libera(status: int) -> None:
    gate = _gate(lambda request: httpx.Response(status, text=DISALLOW))
    assert await gate.allows("https://exemplo.com.br/privado") is True
