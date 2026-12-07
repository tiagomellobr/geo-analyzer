"""Resolucao DNS: implementacao da porta `HostResolver`.

Existe para que `domain.url_policy` continue pura. Toda a politica de SSRF vive
no dominio; aqui so acontece o I/O.
"""

from __future__ import annotations

import asyncio
import socket

DNS_TIMEOUT_SECS = 5.0


class SystemHostResolver:
    """Resolve pelo resolver do sistema, em thread separada."""

    def __init__(self, *, timeout: float = DNS_TIMEOUT_SECS) -> None:
        self._timeout = timeout

    async def resolve(self, host: str) -> tuple[str, ...]:
        """Enderecos do host. Tupla vazia quando nao resolve.

        Nao levanta: a politica trata "nao resolveu" como host bloqueado, que e
        o comportamento seguro (CA-001.2).
        """
        try:
            infos = await asyncio.wait_for(
                asyncio.to_thread(
                    socket.getaddrinfo, host, None, socket.AF_UNSPEC, socket.SOCK_STREAM
                ),
                timeout=self._timeout,
            )
        except (OSError, TimeoutError):
            return ()
        return tuple(dict.fromkeys(str(info[4][0]) for info in infos))
