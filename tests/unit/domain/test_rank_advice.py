"""T-008.6 — aviso de posicao no ranking (CA-008.4)."""

from __future__ import annotations

import pytest

from geo_analyzer.domain.entities.criterion import CriterionName
from geo_analyzer.domain.rank_advice import (
    RANK_TABLE,
    RankAdviceKind,
    advise,
    parse_rank,
    rank_options,
    valid_rank,
)


class TestFaixas:
    @pytest.mark.parametrize("rank", [1, 2])
    def test_topo_recebe_aviso_de_perda(self, rank: int) -> None:
        """CA-008.4 — rank 1-2: as otimizacoes reduziram a visibilidade."""
        aviso = advise(rank)
        assert aviso.kind is RankAdviceKind.LOSS
        assert "30,3%" in aviso.message
        assert "22,9%" in aviso.message
        assert "20,6%" in aviso.message
        assert "+115,1%" in aviso.message

    @pytest.mark.parametrize("rank", [4, 5])
    def test_fim_da_pagina_recebe_ganho_esperado(self, rank: int) -> None:
        aviso = advise(rank)
        assert aviso.kind is RankAdviceKind.GAIN
        assert "+115,1%" in aviso.message
        assert "+99,7%" in aviso.message
        assert "+97,9%" in aviso.message

    def test_rank_tres_fica_entre_as_pontas(self) -> None:
        aviso = advise(3)
        assert aviso.kind is RankAdviceKind.NEUTRAL

    def test_desconhecido_mostra_a_tabela_completa(self) -> None:
        """CA-008.4 — sem rank, a tabela inteira e nenhuma recomendacao de faixa."""
        aviso = advise(None)
        assert aviso.kind is RankAdviceKind.UNKNOWN
        assert aviso.table == RANK_TABLE
        assert not aviso.known

    def test_faixa_conhecida_nao_repete_a_tabela(self) -> None:
        assert advise(1).table == ()

    def test_rank_fora_da_faixa_vira_desconhecido(self) -> None:
        assert advise(9).kind is RankAdviceKind.UNKNOWN

    def test_aviso_e_informativo(self) -> None:
        """CA-008.4 — nunca bloqueia nem oculta recomendacoes."""
        assert "não oculta" in advise(1).disclaimer


class TestTabelaDoPaper:
    def test_tres_metodos_com_efeito_por_rank(self) -> None:
        assert [effect.criterion for effect in RANK_TABLE] == [
            CriterionName.CITE_SOURCES,
            CriterionName.QUOTATION_ADDITION,
            CriterionName.STATISTICS_ADDITION,
        ]

    def test_numeros_da_tabela_2(self) -> None:
        cite, quotation, statistics = RANK_TABLE
        assert (cite.rank_1, cite.rank_5) == (-30.3, 115.1)
        assert (quotation.rank_1, quotation.rank_5) == (-22.9, 99.7)
        assert (statistics.rank_1, statistics.rank_5) == (-20.6, 97.9)


class TestEntradaDoFormulario:
    @pytest.mark.parametrize(("raw", "esperado"), [("1", 1), ("5", 5), (" 3 ", 3)])
    def test_rank_valido(self, raw: str, esperado: int) -> None:
        assert parse_rank(raw) == esperado

    @pytest.mark.parametrize("raw", ["", "   ", "abc", "0", "6", "-1", None])
    def test_entrada_invalida_vira_desconhecido(self, raw: str | None) -> None:
        assert parse_rank(raw) is None

    def test_valid_rank(self) -> None:
        assert valid_rank(None)
        assert valid_rank(1)
        assert not valid_rank(0)
        assert not valid_rank(6)

    def test_opcoes_comecam_por_desconhecido(self) -> None:
        opcoes = list(rank_options())
        assert opcoes[0] == ("", "desconhecido")
        assert len(opcoes) == 6
