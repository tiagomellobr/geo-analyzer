"""T-005.6 — estado do worker a partir do heartbeat (CA-005.7)."""

from __future__ import annotations

import pytest

from geo_analyzer.application.queries.worker_health import (
    STALE_AFTER_SECS,
    WorkerHealth,
    classify_worker,
)


def test_sem_heartbeat_e_absent() -> None:
    assert classify_worker(None) is WorkerHealth.ABSENT


@pytest.mark.parametrize("idade", [0.0, 30.0, STALE_AFTER_SECS])
def test_heartbeat_dos_ultimos_60s_e_ok(idade: float) -> None:
    assert classify_worker(idade) is WorkerHealth.OK


@pytest.mark.parametrize("idade", [STALE_AFTER_SECS + 0.1, 3600.0])
def test_heartbeat_mais_velho_que_60s_e_stale(idade: float) -> None:
    assert classify_worker(idade) is WorkerHealth.STALE


def test_valores_do_contrato_do_healthz() -> None:
    assert {h.value for h in WorkerHealth} == {"ok", "stale", "absent", "unknown"}
