"""T-001.2 — as portas sao contratos satisfeitos sem tocar infraestrutura."""

from __future__ import annotations

import pytest

from geo_analyzer.domain.criteria import ALL_CRITERIA
from geo_analyzer.domain.ports import (
    Criterion,
    DiscoveredUrls,
    FetchedPage,
    LlmEvaluation,
)
from tests.builders import page_content


class TestPortaCriterion:
    def test_todos_os_criterios_satisfazem_a_porta(self) -> None:
        for criterion in ALL_CRITERIA:
            assert isinstance(criterion, Criterion)

    def test_dublê_simples_satisfaz_a_porta(self) -> None:
        """Mostra que um caso de uso pode ser testado com dublê, sem infraestrutura."""

        class CriterioFalso:
            name = ALL_CRITERIA[0].name

            def evaluate(self, content: object) -> object:
                return None

        assert isinstance(CriterioFalso(), Criterion)


class TestFetchedPage:
    def test_ok_quando_ha_conteudo(self) -> None:
        pagina = FetchedPage(url="https://e.com", content=page_content(), status_code=200)
        assert pagina.ok is True

    def test_nao_ok_quando_houve_erro(self) -> None:
        pagina = FetchedPage(url="https://e.com", content=None, error="timeout")
        assert pagina.ok is False


class TestDiscoveredUrls:
    def test_aviso_de_sitemap_e_opcional(self) -> None:
        """CA-003.2 — sitemap invalido vira aviso, nao erro."""
        descoberta = DiscoveredUrls(urls=("https://e.com/a",), warning="sitemap invalido")
        assert descoberta.warning
        assert descoberta.urls


class TestLlmEvaluation:
    def test_score_fora_da_faixa_e_rejeitado(self) -> None:
        with pytest.raises(ValueError, match="0 e 100"):
            LlmEvaluation(score=120.0, recommendation="x")

    def test_score_valido_passa(self) -> None:
        assert LlmEvaluation(score=72.5, recommendation="ok").score == pytest.approx(72.5)
