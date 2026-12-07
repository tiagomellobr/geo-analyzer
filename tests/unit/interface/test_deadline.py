"""Prazo duro das sondas (`/healthz` em 2s mesmo com o banco travado)."""

from __future__ import annotations

import asyncio
import time

import pytest

from geo_analyzer.interface.deadline import within


async def test_devolve_o_resultado_dentro_do_prazo() -> None:
    async def rapido() -> str:
        return "ok"

    assert await within(rapido(), seconds=1.0) == "ok"


async def test_propaga_a_excecao_da_sonda() -> None:
    async def quebra() -> None:
        raise ConnectionError("banco fora")

    with pytest.raises(ConnectionError):
        await within(quebra(), seconds=1.0)


async def test_estoura_no_prazo_mesmo_se_o_cancelamento_demora() -> None:
    """O caso do asyncpg com banco travado: cancelar leva mais que o prazo."""
    cancelada = asyncio.Event()

    async def teimosa() -> None:
        try:
            await asyncio.sleep(3600)
        except asyncio.CancelledError:
            await asyncio.sleep(0.5)  # limpeza lenta
            cancelada.set()
            raise

    inicio = time.perf_counter()
    with pytest.raises(TimeoutError):
        await within(teimosa(), seconds=0.1)
    decorrido = time.perf_counter() - inicio

    assert decorrido < 0.3
    await asyncio.wait_for(cancelada.wait(), timeout=2.0)
