"""Resolucao DNS (porta `HostResolver`).

Nao depende de DNS real: `socket.getaddrinfo` e substituido. O que importa e o
contrato — nunca levantar, e devolver tupla vazia quando nao resolve, porque a
politica de SSRF trata isso como host bloqueado (CA-001.2).
"""

from __future__ import annotations

import asyncio
import socket

import pytest

from geo_analyzer.infrastructure.http import resolver as resolver_module
from geo_analyzer.infrastructure.http.resolver import SystemHostResolver

IPV4 = (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 0))
IPV4_DUP = (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 0))
IPV6 = (socket.AF_INET6, socket.SOCK_STREAM, 6, "", ("2606:2800:220:1:248:1893:25c8:1946", 0, 0, 0))


async def test_devolve_enderecos_sem_duplicata(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        resolver_module.socket, "getaddrinfo", lambda *a, **k: [IPV4, IPV4_DUP, IPV6]
    )

    ips = await SystemHostResolver().resolve("exemplo.com")

    assert ips == ("93.184.216.34", "2606:2800:220:1:248:1893:25c8:1946")


async def test_host_inexistente_devolve_vazio(monkeypatch: pytest.MonkeyPatch) -> None:
    def falha(*_args: object, **_kwargs: object) -> list[object]:
        raise socket.gaierror("Name or service not known")

    monkeypatch.setattr(resolver_module.socket, "getaddrinfo", falha)

    assert await SystemHostResolver().resolve("nao-existe.invalid") == ()


async def test_timeout_devolve_vazio(monkeypatch: pytest.MonkeyPatch) -> None:
    """DNS lento estoura o `wait_for` real e cai no caminho seguro."""

    async def lento(*_args: object, **_kwargs: object) -> object:
        await asyncio.sleep(5)
        raise AssertionError("nao deveria chegar aqui")

    monkeypatch.setattr(resolver_module.asyncio, "to_thread", lento)

    assert await SystemHostResolver(timeout=0.01).resolve("lento.exemplo") == ()
