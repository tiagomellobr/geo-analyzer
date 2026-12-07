"""Entrypoint do worker (processo separado).

Fase 0: esqueleto. O laco de consumo da fila entra na Fase 11 (SPEC-011).
"""

from __future__ import annotations

import asyncio

from geo_analyzer.settings import get_settings


async def worker_loop() -> None:
    """Laco principal do worker. Implementacao real: T-011.4."""
    settings = get_settings()
    print(
        f"worker: esqueleto ativo (WORKER_CONCURRENCY={settings.WORKER_CONCURRENCY}). "
        "Laco de fila sera implementado na Fase 11 (SPEC-011)."
    )


def main() -> None:
    asyncio.run(worker_loop())


if __name__ == "__main__":
    main()
