"""T-022.7 — comparacao antes/depois e controle de ruido (Eq. 4, CA-022.6).

O criterio literal: uma variante **identica** produz ganho rotulado como ruido
("dentro da margem de variação"). Sem o piso de significancia, a temperatura
0,7 faria toda reescrita parecer vitoria ou derrota ao acaso.
"""

from __future__ import annotations

import pytest

from geo_analyzer.domain.metrics.comparison import (
    WITHIN_NOISE_LABEL,
    VariantLabel,
    aggregate,
    relative_gain,
)


def test_aggregate_vazio_e_unitario() -> None:
    vazio = aggregate([])
    assert (vazio.mean, vazio.stdev, vazio.samples) == (0.0, 0.0, 0)

    uma = aggregate([0.4])
    assert (uma.mean, uma.stdev, uma.samples) == (0.4, 0.0, 1)
    assert not uma.has_spread


def test_aggregate_desvio_populacional() -> None:
    """As N respostas sao a populacao medida: desvio populacional, nao amostral."""
    agg = aggregate([1.0, 2.0, 3.0])

    assert agg.mean == pytest.approx(2.0)
    assert agg.stdev == pytest.approx(0.816496580927726)
    assert agg.has_spread


def test_varies_distingue_amostra_unica_de_respostas_que_concordam() -> None:
    """`± 0,0%` em toda linha e ruido visual; `varies` e o que a tela consulta."""
    assert not aggregate([0.4]).varies
    assert not aggregate([0.4, 0.4, 0.4]).varies
    assert aggregate([0.4, 0.5]).varies


def test_ganho_real_se_destaca_do_ruido() -> None:
    """Delta muito maior que o desvio: ganho significativo, sem rotulo."""
    ganho = relative_gain(
        before=aggregate([0.20, 0.21, 0.19]),
        after=aggregate([0.30, 0.31, 0.29]),
    )

    assert ganho.percent == pytest.approx(50.0)
    assert not ganho.within_noise
    assert ganho.label is None


def test_variante_identica_produz_ganho_rotulado_como_ruido() -> None:
    """CA-022.6: a rodada `identity` nao deveria mudar nada — e nao muda."""
    antes = aggregate([0.200, 0.210, 0.190])
    controle = aggregate([0.205, 0.195, 0.202])

    ganho = relative_gain(before=antes, after=controle)

    assert ganho.within_noise
    assert ganho.label == WITHIN_NOISE_LABEL == "dentro da margem de variação"


def test_piso_de_ruido_e_o_maior_desvio_entre_as_rodadas() -> None:
    """Sem controle, o piso e o maior desvio — nunca o menor (otimista)."""
    ganho = relative_gain(
        before=aggregate([0.20, 0.20, 0.20]),  # estavel
        after=aggregate([0.21, 0.25, 0.17]),  # dispersa: desvio 0,0327
    )

    assert ganho.noise == pytest.approx(0.032659863237109)
    # delta 0,01 < desvio 0,0327: a dispersao da propria rodada engole o ganho.
    assert ganho.within_noise


def test_ruido_do_controle_substitui_o_das_rodadas() -> None:
    """Com a rodada `identity` medida, e ela o piso de significancia."""
    ganho = relative_gain(
        before=aggregate([0.20, 0.20]),
        after=aggregate([0.23, 0.23]),
        control_noise=0.05,
    )

    assert ganho.noise == 0.05
    assert ganho.within_noise  # delta 0,03 < ruido medido 0,05


def test_base_zero_nao_vira_ganho_infinito() -> None:
    """Original sem citacao: nao ha ganho relativo sobre nada."""
    ganho = relative_gain(before=aggregate([0.0, 0.0]), after=aggregate([0.3, 0.3]))

    assert ganho.percent is None
    assert ganho.before == 0.0 and ganho.after == pytest.approx(0.3)


def test_variant_label_identifica_o_controle() -> None:
    assert VariantLabel.IDENTITY.is_control
    assert not VariantLabel.ORIGINAL.is_control
    assert not VariantLabel.VARIANT.is_control
