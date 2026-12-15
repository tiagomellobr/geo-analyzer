"""T-022.6/T-022.9 (leitura) — o relatorio da simulacao (CA-022.4 a CA-022.9).

A tela nao faz conta: media, desvio, calibracao da §3.4 e o ganho da Eq. 4 com
o rotulo de ruido sao montados aqui, sobre o que o repositorio devolveu.
"""

from __future__ import annotations

import pytest

from geo_analyzer.application.queries.simulation import build_simulation_report
from geo_analyzer.domain.entities.simulation import (
    PAWC_METRIC,
    WORD_COUNT_METRIC,
    SimulationRun,
    SimulationScore,
    SimulationStatus,
    SubjectiveMetric,
    content_fingerprint,
    honesty_notice,
)
from geo_analyzer.domain.metrics.comparison import WITHIN_NOISE_LABEL, VariantLabel
from tests.doubles import simulation_fixture, source_fixture


def _run(simulation_id: str, variant: VariantLabel, index: int) -> SimulationRun:
    return SimulationRun(
        id=f"{simulation_id}-{variant.value}-{index}",
        simulation_id=simulation_id,
        variant_label=variant,
        answer_index=index,
        raw_answer="resposta",
    )


def _score(run_id: str, source_idx: int, metric: str, value: float) -> SimulationScore:
    return SimulationScore(run_id=run_id, source_idx=source_idx, metric=metric, value=value)


def _montar(
    pawc_por_rodada: dict[VariantLabel, list[tuple[float, float]]],
    *,
    rubricas: dict[int, list[float]] | None = None,
):
    """Fontes 0 (alvo) e 1, com PAWC por rodada: lista de (fonte0, fonte1)."""
    simulacao = simulation_fixture(
        status=SimulationStatus.COMPLETED,
        subjective_metrics=tuple(SubjectiveMetric) if rubricas else (),
    )
    fontes = {
        variant: [source_fixture("sim1", 0, is_target=True), source_fixture("sim1", 1)]
        for variant in pawc_por_rodada
    }
    runs: list[SimulationRun] = []
    scores: dict[str, list[SimulationScore]] = {}
    for variant, respostas in pawc_por_rodada.items():
        for index, (de0, de1) in enumerate(respostas):
            run = _run("sim1", variant, index)
            runs.append(run)
            notas = [
                _score(run.id, 0, PAWC_METRIC, de0),
                _score(run.id, 1, PAWC_METRIC, de1),
                _score(run.id, 0, WORD_COUNT_METRIC, de0),
                _score(run.id, 1, WORD_COUNT_METRIC, de1),
            ]
            if rubricas and index == 0 and variant is VariantLabel.ORIGINAL:
                for idx, valores in rubricas.items():
                    notas += [
                        _score(run.id, idx, metric.value, value)
                        for metric, value in zip(SubjectiveMetric, valores, strict=True)
                    ]
            scores[run.id] = notas
    return simulacao, fontes, runs, scores


def test_relatorio_agrega_media_e_desvio_por_fonte() -> None:
    """CA-022.2: o desvio-padrao do PAWC entre as respostas aparece por fonte."""
    simulacao, fontes, runs, scores = _montar(
        {VariantLabel.ORIGINAL: [(0.20, 0.80), (0.40, 0.60), (0.30, 0.70)]}
    )

    report = build_simulation_report(simulacao, fontes, runs, scores, max_source_chars=4000)

    original = report.original
    assert original is not None
    alvo = original.target
    assert alvo is not None and alvo.is_target
    assert alvo.pawc.mean == pytest.approx(0.30)
    assert alvo.pawc.stdev == pytest.approx(0.081649658092773)
    assert original.noise == pytest.approx(alvo.pawc.stdev)
    assert alvo.word_count.mean == pytest.approx(0.30)
    assert alvo.cited


def test_ganho_da_eq4_entre_original_e_variante() -> None:
    """CA-022.6: o ganho compara a **fonte alvo** nas duas rodadas."""
    simulacao, fontes, runs, scores = _montar(
        {
            VariantLabel.ORIGINAL: [(0.20, 0.80), (0.22, 0.78)],
            VariantLabel.VARIANT: [(0.50, 0.50), (0.52, 0.48)],
        }
    )

    report = build_simulation_report(simulacao, fontes, runs, scores, max_source_chars=4000)

    assert report.gain is not None
    assert report.gain.before == pytest.approx(0.21)
    assert report.gain.after == pytest.approx(0.51)
    assert report.gain.percent == pytest.approx((0.51 - 0.21) / 0.21 * 100)
    assert not report.gain.within_noise


def test_variante_identica_gera_ganho_dentro_da_margem() -> None:
    """CA-022.6 literal: variante identica produz ganho rotulado como ruido."""
    simulacao, fontes, runs, scores = _montar(
        {
            VariantLabel.ORIGINAL: [(0.30, 0.70), (0.31, 0.69)],
            VariantLabel.VARIANT: [(0.30, 0.70), (0.30, 0.70)],
        }
    )

    report = build_simulation_report(simulacao, fontes, runs, scores, max_source_chars=4000)

    assert report.gain is not None
    assert report.gain.within_noise
    assert report.gain.label == WITHIN_NOISE_LABEL


def test_controle_identity_medido_entra_no_piso_de_ruido() -> None:
    """CA-022.6: com a rodada `identity`, o piso e o ruido que ela mediu."""
    simulacao, fontes, runs, scores = _montar(
        {
            VariantLabel.ORIGINAL: [(0.30, 0.70), (0.30, 0.70)],
            VariantLabel.VARIANT: [(0.32, 0.68), (0.32, 0.68)],
            VariantLabel.IDENTITY: [(0.35, 0.65), (0.33, 0.67)],
        }
    )

    report = build_simulation_report(simulacao, fontes, runs, scores, max_source_chars=4000)

    # O controle "ganhou" 0,04 sem mudar nada: o ganho real de 0,02 e ruido.
    assert report.control is not None
    assert report.control_noise == pytest.approx(0.04, abs=1e-9)
    assert report.gain is not None and report.gain.within_noise


def test_calibracao_das_rubricas_para_a_escala_do_pawc() -> None:
    """CA-022.5 / §3.4: a media 1-5 e preservada **e** calibrada."""
    simulacao, fontes, runs, scores = _montar(
        {VariantLabel.ORIGINAL: [(0.20, 0.80), (0.20, 0.80)]},
        rubricas={0: [2.0] * 7, 1: [4.0] * 7},
    )

    report = build_simulation_report(simulacao, fontes, runs, scores, max_source_chars=4000)

    original = report.original
    assert original is not None
    alvo, concorrente = original.sources
    # Brutas preservadas: o humano confere contra o texto da rubrica.
    assert alvo.rubric_mean == pytest.approx(2.0)
    assert concorrente.rubric_mean == pytest.approx(4.0)
    # Calibradas: media e desvio do PAWC da rodada (0,2 e 0,8 -> media 0,5, desvio 0,3).
    assert alvo.calibrated_mean == pytest.approx(0.2)
    assert concorrente.calibrated_mean == pytest.approx(0.8)
    # Fonte sem nota nao entra na calibracao nem ganha valor inventado.
    assert alvo.rubrics[SubjectiveMetric.RELEVANCE] == pytest.approx(2.0)


def test_rotulo_de_honestidade_e_o_estimativa_sempre_presentes() -> None:
    """CA-022.8: todo resultado informa que a engine e simulada."""
    simulacao, fontes, runs, scores = _montar({VariantLabel.ORIGINAL: [(1.0, 0.0)]})

    report = build_simulation_report(simulacao, fontes, runs, scores, max_source_chars=4000)

    assert report.notice == honesty_notice("engine/teste")
    assert report.estimate.total_calls == simulacao.calls_per_round(num_sources=2)


def test_rodada_diz_quantas_respostas_faltaram() -> None:
    """Geracao que falha nao derruba a rodada, mas a tela nao pode esconder isso.

    Sem o esperado ao lado do que veio, uma rodada de 1 resposta em 5 pareceria
    igual as outras, e o desvio-padrao dela seria lido com a mesma base.
    """
    simulacao, fontes, runs, scores = _montar({VariantLabel.ORIGINAL: [(1.0, 0.0)]})

    report = build_simulation_report(simulacao, fontes, runs, scores, max_source_chars=4000)

    rodada = report.original
    assert rodada is not None
    assert rodada.answers == 1
    assert rodada.expected_answers == simulacao.num_answers
    assert rodada.missing_answers == simulacao.num_answers - 1


def test_calibracao_so_e_informativa_com_tres_fontes_julgadas() -> None:
    """CA-022.5: com 2 fontes o reescalonamento devolve o proprio PAWC."""
    sem_rubricas, fontes, runs, scores = _montar({VariantLabel.ORIGINAL: [(0.7, 0.3)]})
    report = build_simulation_report(sem_rubricas, fontes, runs, scores, max_source_chars=4000)
    assert report.original is not None
    assert report.original.judged_sources == 0
    assert not report.original.calibration_is_informative

    com_rubricas, fontes, runs, scores = _montar(
        {VariantLabel.ORIGINAL: [(0.7, 0.3)]},
        rubricas={0: [5.0] * 7, 1: [3.0] * 7},
    )
    duas = build_simulation_report(com_rubricas, fontes, runs, scores, max_source_chars=4000)
    assert duas.original is not None
    assert duas.original.judged_sources == 2
    assert not duas.original.calibration_is_informative


def test_hash_de_cada_fonte_vai_para_o_relatorio() -> None:
    """CA-022.8: o relatorio registra o hash das fontes, nao so o banco.

    Sem ele na leitura, duas medicoes da mesma URL em semanas diferentes ficam
    indistinguiveis de duas medicoes da mesma pagina.
    """
    simulacao = simulation_fixture(status=SimulationStatus.COMPLETED)
    fontes = {
        VariantLabel.ORIGINAL: [
            source_fixture("sim1", 0, is_target=True, content="conteudo do alvo"),
            source_fixture("sim1", 1, content="conteudo do concorrente"),
        ]
    }
    run = _run("sim1", VariantLabel.ORIGINAL, 0)
    scores = {run.id: [_score(run.id, 0, PAWC_METRIC, 1.0), _score(run.id, 1, PAWC_METRIC, 0.0)]}

    report = build_simulation_report(simulacao, fontes, [run], scores, max_source_chars=4000)

    rodada = report.original
    assert rodada is not None
    assert [source.content_hash for source in rodada.sources] == [
        content_fingerprint("conteudo do alvo"),
        content_fingerprint("conteudo do concorrente"),
    ]


def test_fonte_sem_conteudo_fica_com_hash_vazio() -> None:
    """Fonte que nao baixou nao ganha hash inventado (CA-022.1)."""
    simulacao = simulation_fixture(status=SimulationStatus.COMPLETED)
    fontes = {
        VariantLabel.ORIGINAL: [
            source_fixture("sim1", 0, is_target=True, fetch_error="404"),
            source_fixture("sim1", 1, content="conteudo"),
        ]
    }
    run = _run("sim1", VariantLabel.ORIGINAL, 0)
    scores = {run.id: [_score(run.id, 1, PAWC_METRIC, 1.0)]}

    report = build_simulation_report(simulacao, fontes, [run], scores, max_source_chars=4000)

    rodada = report.original
    assert rodada is not None
    assert rodada.sources[0].content_hash == ""
    assert rodada.sources[0].fetch_error == "404"


def test_alucinacoes_somadas_por_rodada() -> None:
    simulacao, fontes, runs, scores = _montar({VariantLabel.ORIGINAL: [(1.0, 0.0)]})
    runs[0] = SimulationRun(
        id=runs[0].id,
        simulation_id="sim1",
        variant_label=VariantLabel.ORIGINAL,
        answer_index=0,
        raw_answer="resposta",
        hallucinated=(0, 9),
    )

    report = build_simulation_report(simulacao, fontes, runs, scores, max_source_chars=4000)

    assert report.hallucinations == 2
