"""Estado do worker a partir do ultimo heartbeat (CA-005.3, CA-005.7).

Funcao pura: quem le o banco passa a idade do sinal mais recente.
"""

from __future__ import annotations

from enum import StrEnum

STALE_AFTER_SECS = 60.0
"""Sem heartbeat ha mais que isto, o worker e dado como parado (CA-005.3)."""


class WorkerHealth(StrEnum):
    OK = "ok"
    """Algum worker deu sinal nos ultimos 60s."""
    STALE = "stale"
    """Houve worker, mas o sinal mais recente tem mais de 60s: ele morreu sem
    se despedir (encerramento limpo apaga o proprio registro)."""
    ABSENT = "absent"
    """Nenhum worker registrado."""
    UNKNOWN = "unknown"
    """Nao foi possivel consultar: o banco esta inacessivel."""


def classify_worker(seconds_since_last_beat: float | None) -> WorkerHealth:
    if seconds_since_last_beat is None:
        return WorkerHealth.ABSENT
    if seconds_since_last_beat <= STALE_AFTER_SECS:
        return WorkerHealth.OK
    return WorkerHealth.STALE
