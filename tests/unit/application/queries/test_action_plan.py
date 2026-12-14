"""T-008.1/T-008.5/T-008.6 — view model do plano de acao (SPEC-008)."""

from __future__ import annotations

import pytest

from geo_analyzer.application.queries.action_plan import (
    NO_KEY_TOOLTIP,
    NON_ADDITIVE_NOTICE,
    build_action_plan,
)
from geo_analyzer.domain.entities.criterion import CriterionName
from geo_analyzer.domain.entities.page import Badge, Page
from geo_analyzer.domain.entities.rewrite import RewriteSuggestion
from geo_analyzer.domain.rank_advice import RankAdviceKind
from tests.builders import results


def _page(**overrides: object) -> Page:
    data: dict[str, object] = {
        "id": "p1",
        "job_id": "j1",
        "url": "https://exemplo.com/artigo",
        "title": "Artigo",
        "word_count": 800,
        "geo_score": 42.0,
        "badge": Badge.RED,
    }
    data.update(overrides)
    return Page(**data)  # type: ignore[arg-type]


def _suggestion(target: CriterionName, **overrides: object) -> RewriteSuggestion:
    data: dict[str, object] = {
        "id": f"s-{target.value}",
        "page_id": "p1",
        "target": target,
        "before": "antes",
        "after": "depois",
    }
    data.update(overrides)
    return RewriteSuggestion(**data)  # type: ignore[arg-type]


class TestPlano:
    def test_recomendacoes_ordenadas_por_impacto(self) -> None:
        view = build_action_plan(
            _page(),
            results(statistics_addition=0.0, cite_sources=60.0),
            profile="geral",
        )
        assert view.has_plan
        assert view.top is not None
        assert view.top.name is CriterionName.QUOTATION_ADDITION
        impactos = [item.impact for item in view.recommendations]
        assert impactos == sorted(impactos, reverse=True)

    def test_informativos_em_bloco_separado(self) -> None:
        """CA-008.1 — SEO classico nunca se mistura ao plano GEO."""
        scores = results(cite_sources=0.0, content_structure=30.0, schema_markup=0.0)
        view = build_action_plan(_page(), scores, profile="geral")
        assert {item.name for item in view.informative} == {
            CriterionName.CONTENT_STRUCTURE,
            CriterionName.SCHEMA_MARKUP,
        }
        assert CriterionName.CONTENT_STRUCTURE not in {r.name for r in view.recommendations}

    def test_score_potencial_e_recalculo_com_ressalva(self) -> None:
        """CA-008.3 — rotulado estimativa, com a ressalva da secao 5.3."""
        view = build_action_plan(_page(), results(cite_sources=0.0), profile="geral")
        assert view.potential.value > view.current.value
        assert view.gain == pytest.approx(view.potential.value - view.current.value)
        assert view.potential.value <= 100.0
        assert view.notice == NON_ADDITIVE_NOTICE
        assert "5.3" in view.notice

    def test_score_atual_vem_do_recalculo_e_nao_do_banco(self) -> None:
        """`pages.geo_score` desta pagina e 42; os criterios dizem outra coisa."""
        view = build_action_plan(_page(), results(cite_sources=100.0), profile="geral")
        assert view.current.value == pytest.approx(15.0)

    def test_perfil_do_job_e_usado(self) -> None:
        scores = results(cite_sources=0.0)
        view = build_action_plan(_page(), scores, profile="factual")
        assert view.profile == "factual"
        assert view.current.profile == "factual"


class TestAvisoDeRank:
    def test_rank_do_banco_decide_a_faixa(self) -> None:
        view = build_action_plan(_page(current_rank=1), results(), profile="geral")
        assert view.rank_advice.kind is RankAdviceKind.LOSS

    def test_sem_rank_mostra_a_tabela(self) -> None:
        view = build_action_plan(_page(), results(), profile="geral")
        assert view.rank_advice.kind is RankAdviceKind.UNKNOWN
        assert view.rank_advice.table


class TestSugestoes:
    def test_agrupadas_por_criterio(self) -> None:
        view = build_action_plan(
            _page(),
            results(),
            profile="geral",
            suggestions=[
                _suggestion(CriterionName.CITE_SOURCES),
                _suggestion(CriterionName.CITE_SOURCES, id="s2"),
                _suggestion(CriterionName.STATISTICS_ADDITION),
            ],
        )
        assert [grupo.target for grupo in view.suggestions] == [
            CriterionName.CITE_SOURCES,
            CriterionName.STATISTICS_ADDITION,
        ]
        assert len(view.suggestions[0].items) == 2
        assert view.suggestions[0].label

    def test_placeholder_sinalizado_no_grupo(self) -> None:
        view = build_action_plan(
            _page(),
            results(),
            profile="geral",
            suggestions=[_suggestion(CriterionName.CITE_SOURCES, has_placeholder=True)],
        )
        assert view.suggestions[0].has_placeholder

    def test_botao_desabilitado_sem_chave(self) -> None:
        """CA-008.2 — sem OPENROUTER_API_KEY o botao vem com tooltip."""
        view = build_action_plan(_page(), results(), profile="geral", llm_enabled=False)
        assert not view.llm_enabled
        assert view.rewrite_tooltip == NO_KEY_TOOLTIP

    def test_com_chave_nao_ha_tooltip(self) -> None:
        view = build_action_plan(_page(), results(), profile="geral", llm_enabled=True)
        assert view.llm_enabled
        assert view.rewrite_tooltip is None
