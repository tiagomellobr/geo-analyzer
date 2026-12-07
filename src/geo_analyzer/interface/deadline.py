"""Prazo duro para sondas da borda HTTP (`/healthz`, banner de worker).

`asyncio.wait_for` cancela a operacao no prazo, mas so devolve depois que o
cancelamento termina. Com o banco travado (nao recusando, so sem responder), o
asyncpg leva segundos para desistir da consulta, e um `/healthz` com timeout de
2s respondia em 4s. Aqui o prazo vale para quem espera: a sonda e cancelada e
termina em segundo plano.
"""

from __future__ import annotations

import asyncio
from collections.abc import Coroutine
from typing import Any

_orphans: set[asyncio.Task[Any]] = set()
"""Sondas canceladas ainda terminando; a referencia evita coleta prematura."""


def _settle(task: asyncio.Task[Any]) -> None:
    _orphans.discard(task)
    if not task.cancelled():
        task.exception()  # consome: nada de "exception was never retrieved"


async def within[T](probe: Coroutine[Any, Any, T], *, seconds: float) -> T:
    """Resultado de `probe`, ou `TimeoutError` em no maximo `seconds`."""
    task = asyncio.ensure_future(probe)
    done, _ = await asyncio.wait({task}, timeout=seconds)
    if task in done:
        return task.result()
    task.cancel()
    _orphans.add(task)
    task.add_done_callback(_settle)
    raise TimeoutError(f"sem resposta em {seconds}s")
