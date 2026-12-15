"""CA-024.3 — criterio nao mensuravel sai do calculo em vez de valer zero."""

from __future__ import annotations

import pytest

from geo_analyzer.domain.criteria.profiles import weights_for
from geo_analyzer.domain.criteria.score import (
    calculate_geo_score,
    effective_weights,
)
from geo_analyzer.domain.entities.criterion import CriterionName
from geo_analyzer.domain.recommendations import build_recommendations
from tests.builders import all_scored_at, results

CITE = CriterionName.CITE_SOURCES


class TestPesosEfetivos:
    def test_sem_ignorados_sao_os_pesos_do_perfil(self) -> None:
        assert dict(effective_weights("geral")) == dict(weights_for("geral"))

    def test_criterio_ignorado_some_e_os_outros_dividem_o_peso_dele(self) -> None:
        pesos = effective_weights("geral", ignored=frozenset({CITE}))

        assert CITE not in pesos
        assert sum(pesos.values()) == pytest.approx(1.0)

    def test_a_proporcao_entre_os_demais_nao_muda(self) -> None:
        """Redistribuir nao e reponderar: so a escala muda."""
        base = weights_for("geral")
        pesos = effective_weights("geral", ignored=frozenset({CITE}))
        razao_base = base[CriterionName.QUOTATION_ADDITION] / base[CriterionName.UNIQUE_WORDS]
        razao = pesos[CriterionName.QUOTATION_ADDITION] / pesos[CriterionName.UNIQUE_WORDS]

        assert razao == pytest.approx(razao_base)


class TestScore:
    def test_criterio_ignorado_nao_rebaixa_o_score(self) -> None:
        """Um texto puro sem link nao vale menos: o criterio nao foi medido."""
        medido = {name: result for name, result in all_scored_at(100.0).items() if name != CITE}

        com_zero = calculate_geo_score(medido, "geral")
        ignorando = calculate_geo_score(medido, "geral", ignored=frozenset({CITE}))

        assert com_zero.value == pytest.approx(85.0, abs=0.5)
        assert ignorando.value == pytest.approx(100.0)

    def test_ignorar_tudo_nao_explode(self) -> None:
        todos = frozenset(weights_for("geral"))
        score = calculate_geo_score(all_scored_at(100.0), "geral", ignored=todos)

        assert score.value == 0.0
        assert dict(score.weights_used) == {}

    def test_os_pesos_usados_sao_os_efetivos(self) -> None:
        score = calculate_geo_score(all_scored_at(50.0), "geral", ignored=frozenset({CITE}))

        assert CITE not in score.weights_used
        assert sum(score.weights_used.values()) == pytest.approx(1.0)


class TestRecomendacoes:
    def test_criterio_ignorado_nao_vira_recomendacao(self) -> None:
        plano = build_recommendations(
            results(cite_sources=0.0, quotation_addition=20.0),
            profile="geral",
            ignored=frozenset({CITE}),
        )

        assert CITE not in {item.name for item in plano}
        assert CriterionName.QUOTATION_ADDITION in {item.name for item in plano}

    def test_sem_ignorados_o_criterio_zerado_continua_na_lista(self) -> None:
        plano = build_recommendations(
            results(cite_sources=0.0, quotation_addition=20.0), profile="geral"
        )

        assert CITE in {item.name for item in plano}

    def test_o_par_tensionado_fora_do_calculo_nao_suprime_ninguem(self) -> None:
        """Sem os dois lados na mesa, nao ha trade-off a arbitrar (CA-008.6)."""
        plano = build_recommendations(
            results(easy_to_understand=10.0, technical_terms=10.0),
            profile="geral",
            ignored=frozenset({CriterionName.TECHNICAL_TERMS}),
        )
        nomes = {item.name for item in plano}

        assert CriterionName.EASY_TO_UNDERSTAND in nomes
        assert CriterionName.TECHNICAL_TERMS not in nomes
        assert all(item.alternative is None for item in plano)
