"""T-007.5 — `detect_regression`, a regra da CA-007.3 como funcao pura."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest

from geo_analyzer.domain.entities.regression import RegressionNote, detect_regression

AGORA = datetime(2026, 12, 10, 12, 0, tzinfo=UTC)


def _detectar(
    *, anterior: float | None, atual: float | None, limite: float = 5.0
) -> RegressionNote | None:
    return detect_regression(
        previous_job_id="anterior",
        previous_score=anterior,
        current_score=atual,
        threshold=limite,
        now=AGORA,
    )


class TestDeteccao:
    def test_queda_igual_ao_limite_alerta(self) -> None:
        """ "Queda >= REGRESSION_THRESHOLD": o limite entra, nao fica de fora."""
        nota = _detectar(anterior=80.0, atual=75.0)
        assert nota is not None
        assert nota.drop == pytest.approx(5.0)

    def test_queda_acima_do_limite_alerta(self) -> None:
        assert _detectar(anterior=80.0, atual=60.0) is not None

    def test_queda_menor_que_o_limite_nao_alerta(self) -> None:
        assert _detectar(anterior=80.0, atual=76.0) is None

    def test_melhora_nunca_alerta(self) -> None:
        assert _detectar(anterior=60.0, atual=90.0) is None

    def test_limite_zero_desliga_o_alerta(self) -> None:
        assert _detectar(anterior=90.0, atual=10.0, limite=0) is None

    @pytest.mark.parametrize(
        ("anterior", "atual"),
        [(None, 10.0), (90.0, None), (None, None)],
    )
    def test_sem_um_dos_scores_nao_ha_comparacao(
        self, anterior: float | None, atual: float | None
    ) -> None:
        """Job em que nada pudo ser analisado nao e regressao de conteudo."""
        assert _detectar(anterior=anterior, atual=atual) is None


class TestNota:
    def test_guarda_com_quem_comparou_e_quando(self) -> None:
        nota = _detectar(anterior=70.0, atual=50.0)
        assert nota is not None
        assert nota.previous_job_id == "anterior"
        assert nota.detected_at == AGORA

    def test_drop_conta_os_pontos_perdidos(self) -> None:
        nota = _detectar(anterior=70.0, atual=50.0)
        assert nota is not None
        assert nota.drop == pytest.approx(20.0)
