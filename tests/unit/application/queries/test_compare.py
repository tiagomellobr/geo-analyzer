"""T-007.4 — `build_comparison`. Funcao pura: sem HTTP e sem banco.

Criterio da task: CA-007.2 com conjuntos de paginas divergentes entre os dois
jobs — o caso normal, nao a excecao: entre duas execucoes o site publica,
remove, e o usuario muda a selecao de paginas (CA-006.3).
"""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime, timedelta

import pytest

from geo_analyzer.application.queries.compare import (
    ChangeKind,
    ComparisonView,
    PageChange,
    average_score,
    build_comparison,
    same_profile,
)
from geo_analyzer.domain.entities.job import Job, JobStatus
from geo_analyzer.domain.entities.page import Badge, Page

SITE = "https://site.com/"
BASE = datetime(2026, 12, 1, 9, 0, tzinfo=UTC)


def _job(indice: int) -> Job:
    return Job(
        id=f"j{indice}",
        url=SITE,
        status=JobStatus.COMPLETED,
        created_at=BASE + timedelta(days=indice),
    )


def _page(job_id: str, caminho: str, score: float | None, *, erro: str | None = None) -> Page:
    return Page(
        id=f"{job_id}-{caminho}",
        job_id=job_id,
        url=f"{SITE}{caminho}",
        geo_score=score,
        badge=Badge.from_score(score) if score is not None else None,
        fetch_error=erro,
    )


ANTERIOR = _job(1)
ATUAL = _job(2)


def _por_url(view: ComparisonView, caminho: str) -> PageChange:
    for change in view.changes:
        if change.url == f"{SITE}{caminho}":
            return change
    raise AssertionError(f"{caminho} ausente da tabela")


class TestConjuntosDivergentes:
    def test_classifica_nova_removida_e_alterada(self) -> None:
        view = build_comparison(
            ATUAL,
            ANTERIOR,
            [_page("j2", "a", 70.0), _page("j2", "nova", 80.0)],
            [_page("j1", "a", 60.0), _page("j1", "velha", 50.0)],
        )
        assert _por_url(view, "a").kind is ChangeKind.CHANGED
        assert _por_url(view, "nova").kind is ChangeKind.NEW
        assert _por_url(view, "velha").kind is ChangeKind.REMOVED
        assert (view.new_count, view.removed_count, view.changed_count) == (1, 1, 1)

    def test_url_nova_nao_tem_delta(self) -> None:
        """Sem medida anterior nao existe variacao — e nao e melhora de 80 pontos."""
        view = build_comparison(ATUAL, ANTERIOR, [_page("j2", "nova", 80.0)], [])
        assert _por_url(view, "nova").delta is None
        assert view.improved == ()

    def test_url_removida_nao_conta_como_regressao(self) -> None:
        view = build_comparison(ATUAL, ANTERIOR, [], [_page("j1", "velha", 90.0)])
        assert view.regressed == ()

    def test_falha_de_download_vira_sem_medida_e_nao_regressao(self) -> None:
        """Erro de rede nao e queda de qualidade (CA-007.2)."""
        view = build_comparison(
            ATUAL,
            ANTERIOR,
            [_page("j2", "a", None, erro="HTTP 500")],
            [_page("j1", "a", 90.0)],
        )
        change = _por_url(view, "a")
        assert change.kind is ChangeKind.UNMEASURED
        assert change.delta is None
        assert view.regressed == ()

    def test_nenhuma_url_em_comum_nao_quebra(self) -> None:
        view = build_comparison(ATUAL, ANTERIOR, [_page("j2", "x", 10.0)], [_page("j1", "y", 90.0)])
        assert view.changed_count == 0
        assert len(view.changes) == 2
        assert view.average_delta == pytest.approx(-80.0)


class TestTopCinco:
    def test_melhoras_vem_em_ordem_decrescente_e_no_maximo_cinco(self) -> None:
        atuais = [_page("j2", f"p{n}", 50.0 + n) for n in range(1, 8)]
        anteriores = [_page("j1", f"p{n}", 50.0) for n in range(1, 8)]
        view = build_comparison(ATUAL, ANTERIOR, atuais, anteriores)
        assert len(view.improved) == 5
        deltas = [change.delta for change in view.improved]
        assert deltas == sorted(deltas, reverse=True)
        assert deltas[0] == pytest.approx(7.0)

    def test_regressoes_vem_da_maior_queda_para_a_menor(self) -> None:
        atuais = [_page("j2", f"p{n}", 50.0 - n) for n in range(1, 8)]
        anteriores = [_page("j1", f"p{n}", 50.0) for n in range(1, 8)]
        view = build_comparison(ATUAL, ANTERIOR, atuais, anteriores)
        assert len(view.regressed) == 5
        assert view.regressed[0].delta == pytest.approx(-7.0)

    def test_pagina_estavel_nao_entra_em_nenhuma_das_duas_listas(self) -> None:
        view = build_comparison(ATUAL, ANTERIOR, [_page("j2", "a", 70.0)], [_page("j1", "a", 70.0)])
        assert view.improved == ()
        assert view.regressed == ()
        assert _por_url(view, "a").kind is ChangeKind.CHANGED


class TestTabelaCompleta:
    def test_alteradas_primeiro_pela_maior_variacao_em_modulo(self) -> None:
        view = build_comparison(
            ATUAL,
            ANTERIOR,
            [_page("j2", "pouco", 71.0), _page("j2", "muito", 30.0), _page("j2", "nova", 80.0)],
            [_page("j1", "pouco", 70.0), _page("j1", "muito", 90.0)],
        )
        assert [change.url.rsplit("/", 1)[-1] for change in view.changes] == [
            "muito",
            "pouco",
            "nova",
        ]

    def test_leva_o_id_da_pagina_atual_para_o_link_do_detalhe(self) -> None:
        view = build_comparison(ATUAL, ANTERIOR, [_page("j2", "a", 70.0)], [])
        assert _por_url(view, "a").current_page_id == "j2-a"

    def test_url_removida_nao_tem_id_de_pagina_atual(self) -> None:
        view = build_comparison(ATUAL, ANTERIOR, [], [_page("j1", "a", 70.0)])
        assert _por_url(view, "a").current_page_id is None


class TestMedias:
    def test_media_ignora_pagina_com_erro(self) -> None:
        paginas = [_page("j2", "a", 80.0), _page("j2", "b", None, erro="timeout")]
        assert average_score(paginas) == pytest.approx(80.0)

    def test_sem_pagina_analisada_a_media_e_nula(self) -> None:
        assert average_score([_page("j2", "a", None, erro="timeout")]) is None

    def test_variacao_do_score_medio(self) -> None:
        view = build_comparison(
            ATUAL,
            ANTERIOR,
            [_page("j2", "a", 60.0), _page("j2", "b", 80.0)],
            [_page("j1", "a", 50.0), _page("j1", "b", 50.0)],
        )
        assert view.current_average == pytest.approx(70.0)
        assert view.previous_average == pytest.approx(50.0)
        assert view.average_delta == pytest.approx(20.0)

    def test_sem_media_em_um_dos_lados_nao_ha_variacao(self) -> None:
        view = build_comparison(ATUAL, ANTERIOR, [], [_page("j1", "a", 50.0)])
        assert view.average_delta is None


class TestPerfilDePeso:
    """Score de perfis diferentes nao e comparavel: a amplitude medida entre os
    perfis passa de 6 pontos, acima do `REGRESSION_THRESHOLD` default."""

    def test_mesmo_perfil_e_comparavel(self) -> None:
        view = build_comparison(ATUAL, ANTERIOR, [], [])
        assert same_profile(ATUAL, ANTERIOR) is True
        assert view.comparable is True

    def test_perfil_diferente_marca_a_comparacao_como_nao_comparavel(self) -> None:
        atual = replace(ATUAL, weight_profile="factual")
        view = build_comparison(atual, ANTERIOR, [], [])
        assert same_profile(atual, ANTERIOR) is False
        assert view.comparable is False

    def test_nao_comparavel_nao_apaga_os_numeros_so_marca(self) -> None:
        atual = replace(ATUAL, weight_profile="factual")
        view = build_comparison(
            atual,
            ANTERIOR,
            [_page(atual.id, "a", 70.0)],
            [_page(ANTERIOR.id, "a", 60.0)],
        )
        assert view.comparable is False
        assert view.average_delta == pytest.approx(10.0)
