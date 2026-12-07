"""T-001.5 e T-001.5b — GEO Score ponderado, penalidade e perfis de peso."""

from __future__ import annotations

import pytest

from geo_analyzer.domain.criteria.catalog import CATALOG, CriterionKind, scored_names
from geo_analyzer.domain.criteria.profiles import BOOST_FACTOR, PROFILE_BOOSTS, weights_for
from geo_analyzer.domain.criteria.score import (
    STUFFING_PENALTY_FACTOR,
    calculate_geo_score,
)
from geo_analyzer.domain.entities.criterion import CriterionName, CriterionResult
from geo_analyzer.domain.entities.page import Badge
from tests.builders import all_scored_at, results

PESOS_DO_PAPER = {
    CriterionName.QUOTATION_ADDITION: 0.23,
    CriterionName.STATISTICS_ADDITION: 0.18,
    CriterionName.FLUENCY_OPTIMIZATION: 0.16,
    CriterionName.CITE_SOURCES: 0.15,
    CriterionName.TECHNICAL_TERMS: 0.10,
    CriterionName.EASY_TO_UNDERSTAND: 0.08,
    CriterionName.AUTHORITATIVE_TONE: 0.07,
    CriterionName.UNIQUE_WORDS: 0.03,
}


class TestCatalogo:
    def test_oito_criterios_pontuaveis(self) -> None:
        assert len(scored_names()) == 8

    def test_pesos_sao_os_derivados_do_pawc(self) -> None:
        """CA-001.5 — peso_i = delta_PAWC_i / 182,1."""
        for name, peso in PESOS_DO_PAPER.items():
            assert CATALOG[name].weight == pytest.approx(peso)

    def test_pesos_somam_um(self) -> None:
        total = sum(CATALOG[name].weight for name in scored_names())
        assert total == pytest.approx(1.0)

    def test_ordem_dos_pesos_reflete_o_ranking_do_paper(self) -> None:
        ordenado = sorted(scored_names(), key=lambda n: CATALOG[n].weight, reverse=True)
        assert ordenado == list(PESOS_DO_PAPER)

    def test_deltas_do_paper_registrados(self) -> None:
        assert CATALOG[CriterionName.QUOTATION_ADDITION].paper_delta == pytest.approx(42.6)
        assert CATALOG[CriterionName.KEYWORD_STUFFING].paper_delta == pytest.approx(-8.7)
        assert CATALOG[CriterionName.CONTENT_STRUCTURE].paper_delta is None

    def test_anti_padrao_e_informativos_nao_tem_peso(self) -> None:
        for name, spec in CATALOG.items():
            if spec.kind is not CriterionKind.SCORED:
                assert spec.weight == 0.0, name

    def test_quatro_informativos_rotulados_como_fora_do_estudo(self) -> None:
        """CA-001.4 — heuristicas de SEO classico nao avaliadas pelo paper."""
        informativos = [n for n, s in CATALOG.items() if s.kind is CriterionKind.INFORMATIVE]
        assert set(informativos) == {
            CriterionName.CONTENT_STRUCTURE,
            CriterionName.METADATA_QUALITY,
            CriterionName.SCHEMA_MARKUP,
            CriterionName.CONTENT_DEPTH,
        }
        for name in informativos:
            assert CATALOG[name].paper_delta is None
            assert "nao avaliad" in CATALOG[name].paper_note.lower()

    def test_catalogo_cobre_treze_criterios(self) -> None:
        assert len(CATALOG) == 13
        assert set(CATALOG) == set(CriterionName)


class TestScore:
    def test_tudo_zero_da_zero(self) -> None:
        assert calculate_geo_score(all_scored_at(0)).value == pytest.approx(0.0)

    def test_tudo_cem_sem_stuffing_da_cem(self) -> None:
        score = calculate_geo_score(all_scored_at(100))
        assert score.value == pytest.approx(100.0)
        assert score.badge is Badge.GREEN

    def test_tudo_cem_com_stuffing_maximo_da_noventa_e_um(self) -> None:
        """CA-001.5 — penalidade maxima de 9%."""
        base = all_scored_at(100)
        base[CriterionName.KEYWORD_STUFFING] = CriterionResult(
            name=CriterionName.KEYWORD_STUFFING, score=0.0, passed=False, details="stuffing"
        )
        score = calculate_geo_score(base)
        assert score.value == pytest.approx(91.0)
        assert score.stuffing_severity == pytest.approx(1.0)

    def test_penalidade_e_proporcional_a_severidade(self) -> None:
        base = all_scored_at(100)
        base[CriterionName.KEYWORD_STUFFING] = CriterionResult(
            name=CriterionName.KEYWORD_STUFFING, score=50.0, passed=False, details="meio"
        )
        esperado = 100 * (1 - STUFFING_PENALTY_FACTOR * 0.5)
        assert calculate_geo_score(base).value == pytest.approx(esperado)

    def test_informativos_nao_afetam_o_score(self) -> None:
        """CA-001.4 — alterar criterio informativo nao muda o GEO Score."""
        base = all_scored_at(60)
        antes = calculate_geo_score(base).value

        for name in (
            CriterionName.CONTENT_STRUCTURE,
            CriterionName.METADATA_QUALITY,
            CriterionName.SCHEMA_MARKUP,
            CriterionName.CONTENT_DEPTH,
        ):
            base[name] = CriterionResult(name=name, score=100.0, passed=True, details="x")

        assert calculate_geo_score(base).value == pytest.approx(antes)

    def test_criterio_de_maior_peso_move_mais_o_score(self) -> None:
        so_quotation = all_scored_at(0)
        so_quotation[CriterionName.QUOTATION_ADDITION] = CriterionResult(
            name=CriterionName.QUOTATION_ADDITION, score=100.0, passed=True, details="x"
        )
        so_unique = all_scored_at(0)
        so_unique[CriterionName.UNIQUE_WORDS] = CriterionResult(
            name=CriterionName.UNIQUE_WORDS, score=100.0, passed=True, details="x"
        )

        assert calculate_geo_score(so_quotation).value == pytest.approx(23.0)
        assert calculate_geo_score(so_unique).value == pytest.approx(3.0)

    def test_criterio_ausente_conta_como_zero(self) -> None:
        parcial = results(quotation_addition=100)
        assert calculate_geo_score(parcial).value == pytest.approx(23.0)

    def test_score_expoe_os_pesos_usados(self) -> None:
        score = calculate_geo_score(all_scored_at(50), profile="factual")
        assert score.profile == "factual"
        assert sum(score.weights_used.values()) == pytest.approx(1.0)

    def test_perfil_desconhecido_e_rejeitado(self) -> None:
        with pytest.raises(ValueError, match="perfil"):
            calculate_geo_score(all_scored_at(50), profile="inexistente")


class TestPerfis:
    def test_perfil_geral_usa_os_pesos_puros(self) -> None:
        assert weights_for("geral") == pytest.approx(PESOS_DO_PAPER)  # type: ignore[arg-type]

    @pytest.mark.parametrize("perfil", sorted(PROFILE_BOOSTS))
    def test_todo_perfil_soma_um(self, perfil: str) -> None:
        """CA-001.5c — renormalizado para somar exatamente 1,0."""
        assert sum(weights_for(perfil).values()) == pytest.approx(1.0)

    @pytest.mark.parametrize("perfil", sorted(PROFILE_BOOSTS))
    def test_todo_perfil_cobre_os_oito_pontuaveis(self, perfil: str) -> None:
        assert set(weights_for(perfil)) == set(scored_names())

    def test_perfil_factual_eleva_cite_sources_acima_de_fluency(self) -> None:
        """Paper §5.1 — Cite Sources e o melhor metodo para perguntas factuais."""
        pesos = weights_for("factual")
        assert pesos[CriterionName.CITE_SOURCES] > pesos[CriterionName.FLUENCY_OPTIMIZATION]

    def test_perfil_juridico_governo_reforca_estatisticas(self) -> None:
        """Paper §5.1 — Law & Government se beneficia de Statistics Addition."""
        pesos = weights_for("juridico_governo")
        base = weights_for("geral")
        assert pesos[CriterionName.STATISTICS_ADDITION] > base[CriterionName.STATISTICS_ADDITION]

    def test_perfil_sociedade_historia_reforca_citacoes_diretas(self) -> None:
        pesos = weights_for("sociedade_historia")
        base = weights_for("geral")
        assert pesos[CriterionName.QUOTATION_ADDITION] > base[CriterionName.QUOTATION_ADDITION]

    def test_perfil_opiniao_debate_reforca_tom_autoritativo(self) -> None:
        pesos = weights_for("opiniao_debate")
        base = weights_for("geral")
        assert pesos[CriterionName.AUTHORITATIVE_TONE] > base[CriterionName.AUTHORITATIVE_TONE]

    def test_fator_de_reforco_e_1_3(self) -> None:
        assert BOOST_FACTOR == pytest.approx(1.3)

    def test_criterio_nao_reforcado_tem_peso_reduzido_pela_renormalizacao(self) -> None:
        base = weights_for("geral")
        factual = weights_for("factual")
        assert factual[CriterionName.UNIQUE_WORDS] < base[CriterionName.UNIQUE_WORDS]
