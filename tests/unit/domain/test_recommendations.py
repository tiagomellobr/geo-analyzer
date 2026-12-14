"""T-008.1, T-008.5 e T-008.7 — plano de acao priorizado, score potencial e
criterios tensionados (CA-008.1, CA-008.3, CA-008.6)."""

from __future__ import annotations

import pytest

from geo_analyzer.domain.criteria.profiles import weights_for
from geo_analyzer.domain.criteria.score import calculate_geo_score
from geo_analyzer.domain.entities.criterion import CriterionName, CriterionResult
from geo_analyzer.domain.recommendations import (
    TARGET_SCORE,
    RecommendationKind,
    build_recommendations,
    estimate_potential_score,
)
from tests.builders import all_scored_at, results


def _com_stuffing(score: float, **scores: float) -> dict[CriterionName, CriterionResult]:
    base = results(**scores)
    base[CriterionName.KEYWORD_STUFFING] = CriterionResult(
        name=CriterionName.KEYWORD_STUFFING,
        score=score,
        passed=score >= 75.0,
        details="fixture de stuffing",
    )
    return base


class TestPriorizacao:
    def test_ordena_por_peso_vezes_gap(self) -> None:
        """CA-008.1 — impacto = peso do criterio x (100 - score)."""
        plano = build_recommendations(
            results(
                quotation_addition=90.0,  # 0,23 x 10 = 2,30
                statistics_addition=0.0,  # 0,18 x 100 = 18,00
                cite_sources=50.0,  # 0,15 x 50 = 7,50
                fluency_optimization=100.0,  # no alvo: fora da lista
                technical_terms=100.0,
                easy_to_understand=100.0,
                authoritative_tone=100.0,
                unique_words=100.0,
            )
        )
        assert [item.name for item in plano] == [
            CriterionName.STATISTICS_ADDITION,
            CriterionName.CITE_SOURCES,
            CriterionName.QUOTATION_ADDITION,
        ]
        assert plano[0].impact == pytest.approx(18.0)
        assert plano[1].impact == pytest.approx(7.5)
        assert plano[2].impact == pytest.approx(2.3)

    def test_criterio_no_alvo_sai_da_lista(self) -> None:
        assert build_recommendations(all_scored_at(100.0)) == ()

    def test_criterio_ausente_conta_como_zero(self) -> None:
        """Mesma regra do score: a pagina nao demonstrou o atributo.

        Sao 7 e nao 8 porque o par tensionado da CA-008.6 tambem esta em zero:
        um dos dois lados fica de fora, como alternativa do outro.
        """
        plano = build_recommendations({})
        assert len(plano) == 7
        assert plano[0].name is CriterionName.QUOTATION_ADDITION
        assert plano[0].score == 0.0

    def test_perfil_muda_a_ordem(self) -> None:
        """CA-001.5c — o peso do perfil ativo e que entra na conta."""
        scores = all_scored_at(100.0)
        scores.update(results(cite_sources=0.0, statistics_addition=0.0))
        geral = build_recommendations(scores, profile="geral")
        factual = build_recommendations(scores, profile="factual")
        # peso base: statistics 0,18 > cite_sources 0,15; o perfil factual
        # reforca cite_sources em 30% e inverte a ordem.
        assert geral[0].name is CriterionName.STATISTICS_ADDITION
        assert factual[0].name is CriterionName.CITE_SOURCES

    def test_informativos_nunca_entram(self) -> None:
        """CA-008.1 — SEO classico nao se mistura ao plano GEO."""
        scores = results(content_structure=0.0, metadata_quality=0.0, schema_markup=0.0)
        nomes = {item.name for item in build_recommendations(scores)}
        assert CriterionName.CONTENT_STRUCTURE not in nomes
        assert CriterionName.METADATA_QUALITY not in nomes
        assert CriterionName.SCHEMA_MARKUP not in nomes

    def test_esforco_vem_do_catalogo(self) -> None:
        plano = build_recommendations(results(cite_sources=0.0))
        cite = next(item for item in plano if item.name is CriterionName.CITE_SOURCES)
        assert cite.effort == "baixo"

    def test_delta_do_paper_em_cada_recomendacao(self) -> None:
        """CA-008.1 — "Quotation Addition: +42,6% no estudo"."""
        plano = build_recommendations(results(quotation_addition=0.0))
        quotation = next(item for item in plano if item.name is CriterionName.QUOTATION_ADDITION)
        assert quotation.paper_delta == pytest.approx(42.6)
        assert "+42.6%" in quotation.paper_note

    def test_ressalva_do_tom_autoritativo(self) -> None:
        """CA-008.1 — significancia contestada pelo proprio estudo."""
        plano = build_recommendations(results(authoritative_tone=0.0))
        tom = next(item for item in plano if item.name is CriterionName.AUTHORITATIVE_TONE)
        assert tom.has_caveat
        assert "no significant improvement" in tom.paper_note

    def test_vocabulario_unico_marcado_como_baixo_retorno(self) -> None:
        """CA-008.1 — "+6,2%: classificado como nao-performante no estudo"."""
        plano = build_recommendations(results(unique_words=0.0))
        unico = next(item for item in plano if item.name is CriterionName.UNIQUE_WORDS)
        assert unico.low_return
        assert unico.has_caveat

    def test_demais_criterios_nao_tem_ressalva(self) -> None:
        plano = build_recommendations(results(cite_sources=0.0, quotation_addition=0.0))
        for item in plano:
            if item.name in {CriterionName.CITE_SOURCES, CriterionName.QUOTATION_ADDITION}:
                assert not item.has_caveat
                assert not item.low_return


class TestAntiPadrao:
    def test_stuffing_detectado_vira_remocao(self) -> None:
        """CA-008.1 — stuffing aparece como remocao, nunca como adicao."""
        plano = build_recommendations(_com_stuffing(40.0, **{"cite_sources": 80.0}))
        stuffing = next(item for item in plano if item.name is CriterionName.KEYWORD_STUFFING)
        assert stuffing.kind is RecommendationKind.REMOVE
        assert stuffing.removal
        assert "Remova" in stuffing.details

    def test_stuffing_ausente_nao_gera_recomendacao(self) -> None:
        plano = build_recommendations(_com_stuffing(100.0, **{"cite_sources": 0.0}))
        assert CriterionName.KEYWORD_STUFFING not in {item.name for item in plano}

    def test_stuffing_leve_abaixo_do_corte_nao_gera_recomendacao(self) -> None:
        """Severidade 0,20 fica abaixo de `SEVERITY_FAIL_THRESHOLD`."""
        plano = build_recommendations(_com_stuffing(80.0, **{"cite_sources": 0.0}))
        assert CriterionName.KEYWORD_STUFFING not in {item.name for item in plano}

    def test_impacto_do_stuffing_e_a_penalidade_devolvida(self) -> None:
        scores = _com_stuffing(0.0, **{name.value: 100.0 for name in weights_for("geral")})
        plano = build_recommendations(scores)
        stuffing = next(item for item in plano if item.name is CriterionName.KEYWORD_STUFFING)
        # somatorio ponderado 100, severidade 1,0, fator 0,09 -> 9 pontos
        assert stuffing.impact == pytest.approx(9.0)


class TestCriteriosTensionados:
    def test_nao_recomenda_os_dois_para_elevacao_maxima(self) -> None:
        """CA-008.6 — com ambos baixos no perfil geral, vence `technical_terms`."""
        plano = build_recommendations(results(easy_to_understand=10.0, technical_terms=20.0))
        nomes = [item.name for item in plano]
        assert CriterionName.TECHNICAL_TERMS in nomes
        assert CriterionName.EASY_TO_UNDERSTAND not in nomes

    def test_o_perdedor_vira_alternativa_com_trade_off(self) -> None:
        plano = build_recommendations(results(easy_to_understand=10.0, technical_terms=20.0))
        tecnico = next(item for item in plano if item.name is CriterionName.TECHNICAL_TERMS)
        assert tecnico.alternative is not None
        assert tecnico.alternative.name is CriterionName.EASY_TO_UNDERSTAND
        assert "direções opostas" in tecnico.alternative.trade_off

    def test_apenas_um_baixo_nao_suprime_nada(self) -> None:
        """Um ja alto nao cria contradicao: elevar o que falta e compativel."""
        plano = build_recommendations(results(easy_to_understand=10.0, technical_terms=90.0))
        nomes = [item.name for item in plano]
        assert CriterionName.EASY_TO_UNDERSTAND in nomes
        assert CriterionName.TECHNICAL_TERMS in nomes
        for item in plano:
            assert item.alternative is None


class TestScorePotencial:
    def test_igual_ao_recalculo_completo(self) -> None:
        """CA-008.3 — recalculo, nunca soma de ganhos isolados."""
        scores = results(
            quotation_addition=20.0,
            statistics_addition=30.0,
            fluency_optimization=40.0,
            cite_sources=10.0,
            technical_terms=60.0,
            easy_to_understand=70.0,
            authoritative_tone=50.0,
            unique_words=80.0,
        )
        plano = build_recommendations(scores)
        elevados = dict(scores)
        for item in plano:
            elevados[item.name] = CriterionResult(
                name=item.name, score=TARGET_SCORE, passed=True, details="x"
            )
        esperado = calculate_geo_score(elevados, "geral")
        assert estimate_potential_score(scores, plano).value == pytest.approx(esperado.value)

    def test_teto_em_cem(self) -> None:
        potencial = estimate_potential_score(results(), build_recommendations(results()))
        assert potencial.value <= 100.0

    def test_nao_e_a_soma_dos_impactos_com_stuffing_remanescente(self) -> None:
        """A penalidade **multiplica** o somatorio: somar ganhos erraria o numero.

        Stuffing em 80 fica abaixo do corte de recomendacao (severidade 0,20 <
        0,25), entao a penalidade continua valendo no cenario potencial — e e
        exatamente ai que somar os impactos deixa de bater com o recalculo.
        """
        scores = _com_stuffing(80.0, **{"cite_sources": 50.0, "quotation_addition": 50.0})
        plano = build_recommendations(scores)
        atual = calculate_geo_score(scores, "geral")
        potencial = estimate_potential_score(scores, plano)
        soma_ingenua = atual.value + sum(item.impact for item in plano)
        assert potencial.value > atual.value
        assert soma_ingenua != pytest.approx(potencial.value)

    def test_remocao_do_stuffing_entra_no_recalculo(self) -> None:
        scores = _com_stuffing(0.0, **{name.value: 100.0 for name in weights_for("geral")})
        plano = build_recommendations(scores)
        assert calculate_geo_score(scores, "geral").value == pytest.approx(91.0)
        assert estimate_potential_score(scores, plano).value == pytest.approx(100.0)

    def test_respeita_o_perfil(self) -> None:
        scores = results(cite_sources=0.0)
        plano = build_recommendations(scores, profile="factual")
        potencial = estimate_potential_score(scores, plano, profile="factual")
        assert potencial.profile == "factual"
