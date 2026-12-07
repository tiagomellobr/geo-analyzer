"""T-001.1 — PageContent derivado e classificacao de badge."""

from __future__ import annotations

import pytest

from geo_analyzer.domain.entities.criterion import CriterionName, CriterionResult
from geo_analyzer.domain.entities.page import Badge, Heading
from tests.builders import external, internal, page_content


class TestBadge:
    @pytest.mark.parametrize(
        ("score", "esperado"),
        [
            (0, Badge.RED),
            (49, Badge.RED),
            (49.9, Badge.RED),
            (50, Badge.YELLOW),
            (79, Badge.YELLOW),
            (79.9, Badge.YELLOW),
            (80, Badge.GREEN),
            (100, Badge.GREEN),
        ],
    )
    def test_bordas_da_classificacao(self, score: float, esperado: Badge) -> None:
        """CA-001.5 — verde 80-100, amarelo 50-79, vermelho 0-49."""
        assert Badge.from_score(score) is esperado


class TestPageContent:
    def test_palavras_e_contagem(self) -> None:
        content = page_content(text="Uma frase com cinco palavras.")
        assert content.word_count == 5

    def test_sentencas_separadas_por_pontuacao(self) -> None:
        content = page_content(text="Primeira frase. Segunda frase! Terceira? Quarta.")
        assert len(content.sentences) == 4

    def test_sentenca_sem_pontuacao_final_conta(self) -> None:
        assert len(page_content(text="Sem ponto final").sentences) == 1

    def test_texto_vazio_nao_quebra(self) -> None:
        content = page_content(text="   ", paragraphs=[])
        assert content.word_count == 0
        assert content.sentences == ()

    def test_links_externos_e_internos(self) -> None:
        content = page_content(
            links=[
                external("https://nih.gov/estudo"),
                internal("/outra-pagina"),
                external("https://blog.com/post"),
            ]
        )
        assert len(content.external_links) == 2
        assert len(content.internal_links) == 1

    def test_headings_por_nivel(self) -> None:
        content = page_content(
            headings=[Heading(1, "Titulo"), Heading(2, "Secao"), Heading(2, "Outra")]
        )
        assert len(content.headings_at(1)) == 1
        assert len(content.headings_at(2)) == 2
        assert content.headings_at(3) == ()

    def test_imutavel(self) -> None:
        content = page_content()
        with pytest.raises(AttributeError):
            content.text = "outro"  # type: ignore[misc]


class TestCriterionResult:
    def test_score_fora_da_faixa_e_rejeitado(self) -> None:
        for invalido in (-1.0, 101.0):
            with pytest.raises(ValueError, match="0 e 100"):
                CriterionResult(
                    name=CriterionName.CITE_SOURCES,
                    score=invalido,
                    passed=False,
                    details="x",
                )

    def test_severidade_e_o_complemento_do_score(self) -> None:
        """Usado pelo anti-padrao keyword_stuffing (CA-001.5)."""
        limpo = CriterionResult(
            name=CriterionName.KEYWORD_STUFFING, score=100.0, passed=True, details="x"
        )
        poluido = CriterionResult(
            name=CriterionName.KEYWORD_STUFFING, score=0.0, passed=False, details="x"
        )
        assert limpo.severity == pytest.approx(0.0)
        assert poluido.severity == pytest.approx(1.0)
