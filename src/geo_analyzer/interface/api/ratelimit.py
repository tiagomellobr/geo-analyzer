"""Rate limit local da API, por IP de origem (CA-015.9).

Janela deslizante em memoria: o app e self-hosted e de um usuario so, e uma
tabela no banco (ou um Redis) para contar requisicoes de um script local seria
infraestrutura demais para o problema. A consequencia esta documentada: com dois
processos web o limite vale por processo.
"""

from __future__ import annotations

import time
from collections import defaultdict, deque
from dataclasses import dataclass

WINDOW_SECS = 60.0
"""A janela da CA-015.9: requisicoes por minuto."""

UNKNOWN_CLIENT = "desconhecido"
"""Chave usada quando a requisicao nao tem IP (teste ASGI, socket unix)."""

RATE_LIMITED_MESSAGE = "limite de {limit} requisicoes por minuto excedido"


@dataclass(frozen=True, slots=True)
class RateVerdict:
    """Resultado da consulta ao limite."""

    allowed: bool
    retry_after_secs: int = 0
    """Segundos ate a requisicao mais antiga sair da janela. >= 1 quando barrado."""


class SlidingWindowLimiter:
    """Conta as requisicoes dos ultimos 60s por cliente.

    Guarda os instantes, e nao um contador com reset: um contador por minuto de
    relogio deixaria passar o dobro do limite na virada (120 no fim de um minuto
    e 120 no comeco do seguinte), que e exatamente o que a janela deslizante da
    CA-015.9 existe para impedir.
    """

    def __init__(self, *, limit: int, window_secs: float = WINDOW_SECS) -> None:
        self._limit = max(0, limit)
        self._window = window_secs
        self._hits: dict[str, deque[float]] = defaultdict(deque)

    @property
    def limit(self) -> int:
        return self._limit

    def check(self, client: str, *, now: float | None = None) -> RateVerdict:
        """Registra uma requisicao do cliente e diz se ela passa.

        `limit=0` desliga o limite em vez de barrar tudo: uma configuracao
        absurda nao pode deixar a API inacessivel sem explicacao — mesma regra
        do `MAX_PAGES_PER_JOB=0`, que conclui o job com aviso.
        """
        if self._limit <= 0:
            return RateVerdict(allowed=True)
        instant = time.monotonic() if now is None else now
        hits = self._hits[client]
        corte = instant - self._window
        while hits and hits[0] <= corte:
            hits.popleft()
        if len(hits) >= self._limit:
            espera = max(1, int(hits[0] + self._window - instant) + 1)
            return RateVerdict(allowed=False, retry_after_secs=espera)
        hits.append(instant)
        return RateVerdict(allowed=True)

    def forget(self, client: str) -> None:
        """Esquece o historico de um cliente. Existe para o teste."""
        self._hits.pop(client, None)
