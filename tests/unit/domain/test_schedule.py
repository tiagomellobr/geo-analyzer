"""T-007.6 — `ScheduledAnalysis` e `Frequency`. Sem banco, sem relogio real.

O que importa aqui e a regra de reagendamento da CA-007.4: o proximo horario
sai do instante em que a execucao aconteceu, nao do horario perdido. E isso que
impede o app desligado por tres dias de disparar tres analises na volta.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from geo_analyzer.domain.entities.schedule import (
    Frequency,
    ScheduledAnalysis,
    add_months,
    parse_frequency,
)
from geo_analyzer.domain.errors import UnknownFrequency

BASE = datetime(2026, 12, 10, 3, 0, tzinfo=UTC)


def _agendamento(**overrides: object) -> ScheduledAnalysis:
    valores: dict[str, object] = {
        "id": "s1",
        "site_url": "https://site.com/",
        "frequency": Frequency.DAILY,
        "next_run_at": BASE,
    }
    valores.update(overrides)
    return ScheduledAnalysis(**valores)  # type: ignore[arg-type]


class TestFrequency:
    def test_diaria_soma_um_dia(self) -> None:
        assert Frequency.DAILY.advance(BASE) == BASE + timedelta(days=1)

    def test_semanal_soma_sete_dias(self) -> None:
        assert Frequency.WEEKLY.advance(BASE) == BASE + timedelta(days=7)

    def test_mensal_soma_um_mes_de_calendario(self) -> None:
        """Nao 30 dias: 10/12 vira 10/01, e o dia do mes nao escorrega."""
        assert Frequency.MONTHLY.advance(BASE) == datetime(2027, 1, 10, 3, 0, tzinfo=UTC)

    def test_mensal_limita_o_dia_ao_ultimo_do_mes_destino(self) -> None:
        trinta_e_um = datetime(2027, 1, 31, 8, 30, tzinfo=UTC)
        assert Frequency.MONTHLY.advance(trinta_e_um) == datetime(2027, 2, 28, 8, 30, tzinfo=UTC)

    def test_mensal_atravessa_o_ano(self) -> None:
        dezembro = datetime(2026, 12, 15, 0, 0, tzinfo=UTC)
        assert Frequency.MONTHLY.advance(dezembro).year == 2027

    def test_add_months_respeita_ano_bissexto(self) -> None:
        assert add_months(datetime(2028, 1, 31, tzinfo=UTC), 1).day == 29

    def test_todas_as_frequencias_tem_rotulo(self) -> None:
        assert {item.label for item in Frequency} == {"diaria", "semanal", "mensal"}


class TestParseFrequency:
    @pytest.mark.parametrize("raw", ["daily", "WEEKLY", " monthly "])
    def test_aceita_valor_valido_sem_ligar_para_caixa_ou_espaco(self, raw: str) -> None:
        assert isinstance(parse_frequency(raw), Frequency)

    @pytest.mark.parametrize("raw", ["hourly", "", "sempre"])
    def test_rejeita_valor_invalido(self, raw: str) -> None:
        """O `<select>` nao garante nada: o POST pode vir de um script."""
        with pytest.raises(UnknownFrequency, match="daily, weekly, monthly"):
            parse_frequency(raw)


class TestVencimento:
    def test_vence_no_horario_exato(self) -> None:
        assert _agendamento().is_due(BASE) is True

    def test_nao_vence_antes(self) -> None:
        assert _agendamento().is_due(BASE - timedelta(seconds=1)) is False

    def test_pausado_nunca_vence(self) -> None:
        vencido = _agendamento(active=False, next_run_at=BASE - timedelta(days=3))
        assert vencido.is_due(BASE) is False


class TestReagendamento:
    def test_conta_do_instante_da_execucao_e_nao_do_horario_perdido(self) -> None:
        """CA-007.4: app desligado por 3 dias roda uma vez e vai para a frente."""
        atrasado = _agendamento(next_run_at=BASE - timedelta(days=3))
        depois = atrasado.after_run(BASE)
        assert depois.next_run_at == BASE + timedelta(days=1)
        assert depois.last_run_at == BASE

    def test_horario_perdido_nao_acumula_execucoes(self) -> None:
        """Depois de uma execucao, o agendamento nao esta mais vencido."""
        atrasado = _agendamento(next_run_at=BASE - timedelta(days=3))
        assert atrasado.after_run(BASE).is_due(BASE) is False

    def test_nao_muda_o_original(self) -> None:
        agendamento = _agendamento()
        agendamento.after_run(BASE)
        assert agendamento.last_run_at is None


class TestPausaERetomada:
    def test_pausar_desliga_sem_mexer_no_horario(self) -> None:
        pausado = _agendamento().toggled(now=BASE)
        assert pausado.active is False
        assert pausado.next_run_at == BASE

    def test_retomar_com_horario_vencido_reagenda_para_a_frente(self) -> None:
        """Retomar nao e pedir analise agora: a pausa foi explicita."""
        pausado = _agendamento(active=False, next_run_at=BASE - timedelta(days=10))
        retomado = pausado.toggled(now=BASE)
        assert retomado.active is True
        assert retomado.next_run_at == BASE + timedelta(days=1)
        assert retomado.is_due(BASE) is False

    def test_retomar_com_horario_futuro_preserva_o_horario(self) -> None:
        futuro = BASE + timedelta(hours=5)
        pausado = _agendamento(active=False, next_run_at=futuro)
        assert pausado.toggled(now=BASE).next_run_at == futuro
