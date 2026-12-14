"""T-008.4b — guarda anti-fabricacao das sugestoes de reescrita (CA-008.5)."""

from __future__ import annotations

import pytest

from geo_analyzer.domain.fabrication import (
    FabricationKind,
    is_verbatim,
    validate_no_fabrication,
)

ORIGINAL = (
    "A adocao de energia solar cresceu no pais. Segundo o relatorio anual, "
    "32,8% das residencias instalaram paineis em 2023. O diretor afirmou que "
    '"a curva de custo caiu mais rapido que o previsto". Detalhes em '
    "https://exemplo.gov.br/relatorio."
)


class TestDadoInventado:
    def test_percentual_ausente_do_original_e_recusado(self) -> None:
        """CA-008.5 — "73% dos especialistas" ausente do original -> rejeitada."""
        check = validate_no_fabrication(ORIGINAL, "73% dos especialistas concordam.")
        assert not check.ok
        assert check.fabrications[0].kind is FabricationKind.PERCENT
        assert "73%" in check.reason

    def test_percentual_presente_no_original_passa(self) -> None:
        check = validate_no_fabrication(ORIGINAL, "Ja sao 32,8% das residencias.")
        assert check.ok

    def test_percentual_reformatado_passa(self) -> None:
        """`32.8 %` e `32,8%` sao o mesmo dado: formato nao e fabricacao."""
        assert validate_no_fabrication(ORIGINAL, "Sao 32.8 % das casas.").ok

    def test_ano_ausente_e_recusado(self) -> None:
        check = validate_no_fabrication(ORIGINAL, "O levantamento de 2019 mostrou o mesmo.")
        assert not check.ok
        assert check.fabrications[0].kind is FabricationKind.YEAR

    def test_ano_presente_passa(self) -> None:
        assert validate_no_fabrication(ORIGINAL, "Em 2023 o numero subiu.").ok

    def test_citacao_ausente_e_recusada(self) -> None:
        check = validate_no_fabrication(ORIGINAL, 'O ministro disse: "a meta sera batida".')
        assert not check.ok
        assert check.fabrications[0].kind is FabricationKind.QUOTE

    @pytest.mark.parametrize(
        "sugestao",
        [
            "O ministro disse \u201ca meta sera batida\u201d.",
            "O ministro disse \u00aba meta sera batida\u00bb.",
        ],
    )
    def test_aspas_curvas_e_guillemets_tambem_contam(self, sugestao: str) -> None:
        check = validate_no_fabrication(ORIGINAL, sugestao)
        assert not check.ok
        assert check.fabrications[0].kind is FabricationKind.QUOTE

    def test_apostrofo_nao_e_citacao(self) -> None:
        """Em portugues o apostrofo e letra interna: `d'agua` nao e fala atribuida."""
        original = "A planta d'agua cresce rapido no vaso da varanda."
        assert validate_no_fabrication(original, "A planta d'agua cresce e o solo nao's seca.").ok

    def test_aspas_simples_sao_enfase_nao_citacao(self) -> None:
        """Recusar enfase diria ao usuario que o modelo inventou dado sem ter inventado."""
        assert validate_no_fabrication(ORIGINAL, "A adocao e 'consistente' no periodo.").ok

    def test_citacao_presente_passa(self) -> None:
        sugestao = 'Como resumiu o diretor, "a curva de custo caiu mais rapido que o previsto".'
        assert validate_no_fabrication(ORIGINAL, sugestao).ok

    def test_url_ausente_e_recusada(self) -> None:
        check = validate_no_fabrication(ORIGINAL, "Veja em https://inventado.example.com/fonte")
        assert not check.ok
        assert check.fabrications[0].kind is FabricationKind.URL

    def test_url_presente_passa(self) -> None:
        assert validate_no_fabrication(ORIGINAL, "Fonte: https://exemplo.gov.br/relatorio.").ok

    def test_acumula_todas_as_fabricacoes(self) -> None:
        check = validate_no_fabrication(
            ORIGINAL,
            'Em 1998, 91% dos tecnicos afirmaram que "o setor estagnou", veja '
            "https://falso.example.com.",
        )
        tipos = {item.kind for item in check.fabrications}
        assert tipos == {
            FabricationKind.PERCENT,
            FabricationKind.YEAR,
            FabricationKind.QUOTE,
            FabricationKind.URL,
        }

    def test_nao_repete_o_mesmo_valor(self) -> None:
        check = validate_no_fabrication(ORIGINAL, "73% hoje e 73% amanha.")
        assert len(check.fabrications) == 1


class TestPlaceholders:
    def test_placeholder_marcado_e_aceito(self) -> None:
        """CA-008.5 — sem estatistica no original, so placeholder marcado."""
        sugestao = (
            "A adocao cresceu [INSERIR ESTATISTICA COM FONTE: % de residencias "
            "com paineis em 2024], o que sustenta a tendencia."
        )
        check = validate_no_fabrication("A adocao cresceu muito.", sugestao)
        assert check.ok
        assert check.has_placeholder

    def test_dado_dentro_do_placeholder_nao_e_avaliado(self) -> None:
        sugestao = "Cresceu [INSERIR DADO: algo como 73% em 2019, com fonte]."
        assert validate_no_fabrication("Cresceu.", sugestao).ok

    def test_dado_fora_do_placeholder_ainda_e_recusado(self) -> None:
        sugestao = "Cresceu 73% [INSERIR FONTE DA ESTATISTICA]."
        check = validate_no_fabrication("Cresceu.", sugestao)
        assert not check.ok
        assert check.has_placeholder

    def test_sugestao_sem_placeholder_nao_marca_a_flag(self) -> None:
        check = validate_no_fabrication("Cresceu.", "A adocao cresceu de forma consistente.")
        assert check.ok
        assert not check.has_placeholder

    def test_placeholder_vazio_tambem_conta(self) -> None:
        check = validate_no_fabrication("Cresceu.", "Cresceu [].")
        assert check.ok
        assert check.has_placeholder


class TestTrechoCopiado:
    def test_trecho_do_original_e_verbatim(self) -> None:
        assert is_verbatim(ORIGINAL, "A adocao de energia solar cresceu no pais.")

    def test_quebra_de_linha_e_caixa_nao_invalidam(self) -> None:
        assert is_verbatim(ORIGINAL, "a adocao de energia\n  solar cresceu no pais.")

    def test_trecho_parafraseado_nao_e_verbatim(self) -> None:
        assert not is_verbatim(ORIGINAL, "A energia solar avancou bastante no Brasil.")

    def test_trecho_vazio_nao_e_verbatim(self) -> None:
        assert not is_verbatim(ORIGINAL, "   ")


class TestPaginaSemDadoNenhum:
    def test_sugestoes_so_com_placeholder(self) -> None:
        """CA-008.5 (teste de aceitacao) — pagina sem estatistica e sem fonte.

        Uma sugestao com placeholder marcado passa; a mesma ideia com numero e
        URL inventados e recusada.
        """
        original = "Falamos sobre jardinagem urbana e canteiros em varandas."
        boa = (
            "Falamos sobre jardinagem urbana e canteiros em varandas, pratica que "
            "vem crescendo [INSERIR ESTATISTICA COM FONTE] segundo "
            "[INSERIR FONTE: instituto de pesquisa reconhecido]."
        )
        ruim = (
            "Falamos sobre jardinagem urbana, pratica que cresceu 47% desde 2018, "
            "segundo https://instituto-inventado.example.com."
        )
        assert validate_no_fabrication(original, boa).ok
        assert not validate_no_fabrication(original, ruim).ok
