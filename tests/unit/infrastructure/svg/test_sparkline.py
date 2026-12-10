"""T-007.3 — sparkline SVG montada no servidor (CA-007.1).

Criterio da task: SVG valido para 1, 2 e N pontos, sem dependencia de JS. A
validade e verificada parseando o markup com o `xml.etree`, nao por `in`: um
atributo sem fechar passaria num teste de substring e quebraria no navegador.
"""

from __future__ import annotations

from xml.etree import ElementTree

import pytest

from geo_analyzer.domain.entities.page import Badge
from geo_analyzer.infrastructure.svg.sparkline import (
    BADGE_COLORS,
    EMPTY_LABEL,
    render_sparkline,
)

SVG_NS = "{http://www.w3.org/2000/svg}"


def _parse(markup: str) -> ElementTree.Element:
    return ElementTree.fromstring(markup)


def _circles(markup: str) -> list[ElementTree.Element]:
    return list(_parse(markup).iter(f"{SVG_NS}circle"))


def _polylines(markup: str) -> list[ElementTree.Element]:
    return list(_parse(markup).iter(f"{SVG_NS}polyline"))


class TestMarkupValido:
    @pytest.mark.parametrize("quantidade", [1, 2, 3, 10, 50])
    def test_svg_parseavel_para_qualquer_quantidade_de_pontos(self, quantidade: int) -> None:
        scores = [float(50 + n % 40) for n in range(quantidade)]
        raiz = _parse(render_sparkline(scores))
        assert raiz.tag == f"{SVG_NS}svg"
        assert raiz.get("viewBox") == "0 0 240 48"

    def test_nao_referencia_javascript(self) -> None:
        """Restricao tecnica da SPEC-007: sem Chart.js e sem script."""
        markup = render_sparkline([10.0, 90.0])
        assert "<script" not in markup
        assert "chart" not in markup.lower()

    def test_tem_rotulo_acessivel(self) -> None:
        raiz = _parse(render_sparkline([42.0]))
        assert raiz.get("role") == "img"
        assert raiz.get("aria-label")
        assert raiz.find(f"{SVG_NS}title") is not None

    def test_rotulo_do_chamador_e_escapado(self) -> None:
        markup = render_sparkline([42.0], label='site "a" & <b>')
        assert "<b>" not in markup
        assert _parse(markup).get("aria-label") == 'site "a" & <b>'


class TestPontos:
    def test_um_ponto_nao_desenha_linha(self) -> None:
        markup = render_sparkline([70.0])
        assert len(_circles(markup)) == 1
        assert _polylines(markup) == []

    def test_um_ponto_fica_no_centro_horizontal(self) -> None:
        assert _circles(render_sparkline([70.0]))[0].get("cx") == "120"

    def test_dois_pontos_desenham_uma_linha_de_ponta_a_ponta(self) -> None:
        markup = render_sparkline([0.0, 100.0])
        pontos = _polylines(markup)[0].get("points") or ""
        assert len(pontos.split()) == 2
        assert len(_circles(markup)) == 2

    def test_n_pontos_geram_n_circulos_e_n_vertices(self) -> None:
        scores = [10.0, 40.0, 55.0, 90.0, 20.0]
        markup = render_sparkline(scores)
        assert len(_circles(markup)) == len(scores)
        assert len((_polylines(markup)[0].get("points") or "").split()) == len(scores)

    def test_score_maior_fica_mais_alto(self) -> None:
        """Eixo y do SVG cresce para baixo: score alto = `cy` menor."""
        baixo, alto = _circles(render_sparkline([10.0, 95.0]))
        assert float(alto.get("cy") or 0) < float(baixo.get("cy") or 0)

    def test_scores_iguais_nao_dividem_por_zero(self) -> None:
        """O dominio e fixo 0-100, entao serie constante e uma linha reta."""
        circulos = _circles(render_sparkline([60.0, 60.0, 60.0]))
        assert len({circulo.get("cy") for circulo in circulos}) == 1

    def test_escala_fixa_mantem_a_mesma_altura_entre_series(self) -> None:
        """Um score 80 esta na mesma altura, venha de que serie vier."""
        sozinho = _circles(render_sparkline([80.0, 80.0]))[0].get("cy")
        acompanhado = _circles(render_sparkline([80.0, 20.0]))[0].get("cy")
        assert sozinho == acompanhado

    @pytest.mark.parametrize("score", [-50.0, 150.0])
    def test_score_fora_da_faixa_e_recortado_dentro_da_area(self, score: float) -> None:
        circulo = _circles(render_sparkline([score, 50.0]))[0]
        assert 0.0 <= float(circulo.get("cy") or -1) <= 48.0


class TestCores:
    @pytest.mark.parametrize(
        ("score", "badge"),
        [(95.0, Badge.GREEN), (65.0, Badge.YELLOW), (20.0, Badge.RED)],
    )
    def test_ponto_recebe_a_cor_do_badge_do_proprio_score(self, score: float, badge: Badge) -> None:
        assert _circles(render_sparkline([score]))[0].get("fill") == BADGE_COLORS[badge]

    def test_cada_ponto_tem_a_cor_do_seu_score(self) -> None:
        cores = [circulo.get("fill") for circulo in _circles(render_sparkline([20.0, 95.0]))]
        assert cores == [BADGE_COLORS[Badge.RED], BADGE_COLORS[Badge.GREEN]]


class TestSerieVazia:
    def test_devolve_svg_com_texto_em_vez_de_string_vazia(self) -> None:
        markup = render_sparkline([])
        raiz = _parse(markup)
        assert raiz.tag == f"{SVG_NS}svg"
        assert _circles(markup) == []
        texto = raiz.find(f"{SVG_NS}text")
        assert texto is not None
        assert texto.text == EMPTY_LABEL
