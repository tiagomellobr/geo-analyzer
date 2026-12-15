"""T-022.5 (parte de dominio) — truncamento 1-5 e calibracao (CA-022.5).

O paper registra na §3.4 que as notas G-Eval sao mal calibradas: antes de
comparar Subjective Impression com PAWC, a media das rubricas vai para a media
e a variancia do PAWC da rodada. A nota bruta 1-5 nunca e descartada.
"""

from __future__ import annotations

import pytest

from geo_analyzer.domain.metrics.subjective import calibrate_to, clamp_rubric


def test_clamp_trunca_fora_da_faixa() -> None:
    """CA-022.5: nota fora de 1-5 e truncada, nao recusada."""
    assert clamp_rubric(0.0) == 1.0
    assert clamp_rubric(-3.0) == 1.0
    assert clamp_rubric(9.0) == 5.0
    assert clamp_rubric(3.5) == 3.5


def test_calibracao_leva_para_a_media_e_o_desvio_da_referencia() -> None:
    """Notas [2, 4] na referencia [0.2, 0.8] viram exatamente (0.2, 0.8)."""
    calibradas = calibrate_to([2.0, 4.0], [0.2, 0.8])

    assert calibradas == pytest.approx((0.2, 0.8))


def test_notas_empatadas_recebem_a_media_da_referencia() -> None:
    """Juiz que nao distinguiu as fontes nao inventa diferenca."""
    calibradas = calibrate_to([3.0, 3.0, 3.0], [0.1, 0.5, 0.9])

    assert calibradas == pytest.approx((0.5, 0.5, 0.5))


def test_referencia_sem_variancia_devolve_a_media_dela() -> None:
    calibradas = calibrate_to([2.0, 4.0], [0.25, 0.25])

    assert calibradas == pytest.approx((0.25, 0.25))


def test_listas_vazias() -> None:
    assert calibrate_to([], [0.5]) == ()
    assert calibrate_to([2.0, 4.0], []) == pytest.approx((2.0, 4.0))
