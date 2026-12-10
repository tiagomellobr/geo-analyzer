"""T-007.2 — `build_history`. Funcao pura: sem HTTP e sem banco.

Criterio da task: delta correto entre execucoes consecutivas, inclusive com
apenas uma execucao (delta vazio).
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from geo_analyzer.application.queries.history import build_history
from geo_analyzer.domain.entities.job import Job, JobStatus
from geo_analyzer.domain.entities.page import Badge

SITE = "https://site.com/"
BASE = datetime(2026, 12, 1, 9, 0, tzinfo=UTC)


def _job(indice: int, *, status: JobStatus = JobStatus.COMPLETED, **extra: object) -> Job:
    return Job(
        id=f"j{indice}",
        url=SITE,
        status=status,
        created_at=BASE + timedelta(days=indice),
        **extra,  # type: ignore[arg-type]
    )


class TestDelta:
    def test_uma_execucao_nao_tem_delta(self) -> None:
        view = build_history(SITE, [_job(1)], {"j1": 70.0})
        assert view.entries[0].delta is None
        assert view.entries[0].previous_job_id is None

    def test_delta_entre_execucoes_consecutivas(self) -> None:
        view = build_history(
            SITE,
            [_job(1), _job(2), _job(3)],
            {"j1": 60.0, "j2": 70.0, "j3": 65.0},
        )
        # A tabela vem da mais recente para a mais antiga.
        assert [entrada.job.id for entrada in view.entries] == ["j3", "j2", "j1"]
        assert view.entries[0].delta == pytest.approx(-5.0)
        assert view.entries[1].delta == pytest.approx(10.0)
        assert view.entries[2].delta is None

    def test_delta_tem_a_direcao_do_tempo_mesmo_com_entrada_desordenada(self) -> None:
        """A ordem de entrada e a do banco (mais recente primeiro): nao pode
        inverter o sinal da coluna inteira."""
        view = build_history(
            SITE, [_job(3), _job(1), _job(2)], {"j1": 50.0, "j2": 60.0, "j3": 80.0}
        )
        assert view.entries[0].delta == pytest.approx(20.0)
        assert view.entries[1].delta == pytest.approx(10.0)

    def test_delta_aponta_com_quem_comparou(self) -> None:
        view = build_history(SITE, [_job(1), _job(2)], {"j1": 60.0, "j2": 70.0})
        assert view.entries[0].previous_job_id == "j1"

    def test_execucao_sem_score_nao_quebra_a_cadeia(self) -> None:
        """Job que falhou no download aparece na tabela e a execucao seguinte
        compara com a ultima que teve score, nao com o buraco."""
        view = build_history(
            SITE,
            [_job(1), _job(2, status=JobStatus.FAILED), _job(3)],
            {"j1": 60.0, "j3": 50.0},
        )
        por_id = {entrada.job.id: entrada for entrada in view.entries}
        assert por_id["j2"].average_score is None
        assert por_id["j2"].delta is None
        assert por_id["j3"].delta == pytest.approx(-10.0)
        assert por_id["j3"].previous_job_id == "j1"

    def test_melhora_e_regressao_sao_explicitas(self) -> None:
        view = build_history(SITE, [_job(1), _job(2)], {"j1": 60.0, "j2": 40.0})
        assert view.entries[0].regressed is True
        assert view.entries[0].improved is False


class TestSerieDaSparkline:
    def test_vai_da_mais_antiga_para_a_mais_recente(self) -> None:
        view = build_history(SITE, [_job(2), _job(1)], {"j1": 10.0, "j2": 90.0})
        assert view.scores == (10.0, 90.0)

    def test_so_entram_execucoes_com_score(self) -> None:
        view = build_history(
            SITE,
            [_job(1), _job(2, status=JobStatus.FAILED)],
            {"j1": 10.0},
        )
        assert view.scores == (10.0,)
        assert view.runs == 2
        assert view.scored_runs == 1


class TestResumo:
    def test_melhor_pior_e_atual(self) -> None:
        view = build_history(
            SITE,
            [_job(1), _job(2), _job(3)],
            {"j1": 40.0, "j2": 90.0, "j3": 55.0},
        )
        assert view.latest_score == pytest.approx(55.0)
        assert view.best_score == pytest.approx(90.0)
        assert view.worst_score == pytest.approx(40.0)

    def test_badge_vem_do_score_medio(self) -> None:
        view = build_history(SITE, [_job(1)], {"j1": 85.0})
        assert view.entries[0].badge is Badge.GREEN

    def test_sem_execucoes_a_view_e_vazia_e_nao_quebra(self) -> None:
        view = build_history(SITE, [], {})
        assert view.entries == ()
        assert view.runs == 0
        assert view.scores == ()
        assert view.latest_score is None

    def test_job_sem_created_at_vai_para_o_fim_sem_derrubar_a_ordenacao(self) -> None:
        sem_data = Job(id="novo", url=SITE, status=JobStatus.COMPLETED)
        view = build_history(SITE, [sem_data, _job(1)], {"j1": 50.0, "novo": 80.0})
        assert view.entries[0].job.id == "novo"
        assert view.scores == (50.0, 80.0)


class TestBaselineDeCompletados:
    """CA-007.1 tem de concordar com CA-007.2 sobre o mesmo job.

    A comparacao so olha job `completed`. Se o historico pontuasse a media
    parcial de um job interrompido, as duas telas dariam deltas diferentes — e
    de sinais opostos — para a mesma execucao.
    """

    def test_job_nao_concluido_nao_pontua_mesmo_com_paginas_gravadas(self) -> None:
        view = build_history(
            SITE,
            [_job(1), _job(2, status=JobStatus.CRAWLING)],
            {"j1": 60.0, "j2": 90.0},
        )
        parcial = view.entries[0]
        assert parcial.job.id == "j2"
        assert parcial.average_score is None
        assert parcial.delta is None
        assert parcial.previous_job_id is None
        assert view.scores == (60.0,)

    def test_delta_pula_o_job_interrompido_e_usa_o_ultimo_concluido(self) -> None:
        view = build_history(
            SITE,
            [_job(1), _job(2, status=JobStatus.FAILED), _job(3)],
            {"j1": 60.0, "j2": 90.0, "j3": 58.0},
        )
        atual = view.entries[0]
        assert atual.job.id == "j3"
        assert atual.delta == pytest.approx(-2.0)
        assert atual.previous_job_id == "j1"


class TestPerfilDePeso:
    def test_latest_profile_e_o_da_execucao_concluida_mais_recente(self) -> None:
        view = build_history(
            SITE,
            [
                _job(1, weight_profile="geral"),
                _job(2, weight_profile="factual"),
                _job(3, status=JobStatus.CRAWLING, weight_profile="geral"),
            ],
            {"j1": 60.0, "j2": 70.0},
        )
        assert view.latest_profile == "factual"

    def test_sem_execucao_pontuada_nao_ha_perfil_a_repetir(self) -> None:
        view = build_history(SITE, [_job(1, status=JobStatus.FAILED)], {})
        assert view.latest_profile is None
        assert view.mixed_profiles is False

    def test_perfis_diferentes_marcam_a_serie_como_misturada(self) -> None:
        view = build_history(
            SITE,
            [_job(1, weight_profile="geral"), _job(2, weight_profile="factual")],
            {"j1": 60.0, "j2": 70.0},
        )
        assert view.profiles == ("factual", "geral")
        assert view.mixed_profiles is True

    def test_mesmo_perfil_nao_marca_nada(self) -> None:
        view = build_history(
            SITE,
            [_job(1, weight_profile="geral"), _job(2, weight_profile="geral")],
            {"j1": 60.0, "j2": 70.0},
        )
        assert view.profiles == ("geral",)
        assert view.mixed_profiles is False


class TestTruncamento:
    def test_bater_no_limite_marca_a_view_como_truncada(self) -> None:
        view = build_history(SITE, [_job(1), _job(2)], {"j1": 60.0}, limit=2)
        assert view.truncated is True

    def test_abaixo_do_limite_nao_e_truncada(self) -> None:
        view = build_history(SITE, [_job(1)], {"j1": 60.0}, limit=2)
        assert view.truncated is False

    def test_sem_limite_nunca_e_truncada(self) -> None:
        view = build_history(SITE, [_job(1), _job(2)], {"j1": 60.0})
        assert view.truncated is False
