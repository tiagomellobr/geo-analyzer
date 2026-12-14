"""T-001.15 — view model do dashboard (CA-001.7).

Logica pura: filtro, ordenacao, paginacao e contadores. O ponto sensivel da
CA-001.7 e que contador global e top 5 sao calculados **antes** do filtro.
"""

from __future__ import annotations

import pytest

from geo_analyzer.application.queries.dashboard import PAGE_SIZE, build_dashboard
from geo_analyzer.domain.entities.job import Job, JobStatus
from geo_analyzer.domain.entities.page import Badge, Page
from geo_analyzer.domain.entities.skipped_url import SkippedUrl, SkipReason

JOB = Job(id="j1", url="https://site.com/", status=JobStatus.COMPLETED, total_pages=6)


def _page(slug: str, score: float | None, *, error: str | None = None) -> Page:
    return Page(
        id=slug,
        job_id="j1",
        url=f"https://site.com/{slug}",
        title=f"Pagina {slug}",
        word_count=300,
        geo_score=score,
        badge=Badge.from_score(score) if score is not None else None,
        fetch_error=error,
    )


PAGINAS = [
    _page("verde", 92.0),
    _page("amarela", 61.0),
    _page("vermelha", 22.0),
    _page("vermelha2", 35.0),
    _page("verde2", 88.0),
    _page("erro", None, error="HTTP 500"),
]


def test_contadores_sao_globais() -> None:
    view = build_dashboard(JOB, PAGINAS)

    assert view.total_pages == 6
    assert view.analyzed_count == 5
    assert view.critical_count == 2
    assert view.error_count == 1
    assert view.average_score == pytest.approx((92 + 61 + 22 + 35 + 88) / 5)


def test_filtro_nao_altera_contadores_globais() -> None:
    """CA-001.7, o ponto explicito: filtrar nao mexe em total nem em critical."""
    sem_filtro = build_dashboard(JOB, PAGINAS)
    com_filtro = build_dashboard(JOB, PAGINAS, badge_filter="green")

    assert com_filtro.total_pages == sem_filtro.total_pages
    assert com_filtro.critical_count == sem_filtro.critical_count
    assert com_filtro.average_score == sem_filtro.average_score
    assert [page.id for page in com_filtro.pages] == ["verde", "verde2"]
    assert com_filtro.filtered_count == 2


def test_top_oportunidades_vem_antes_do_filtro() -> None:
    view = build_dashboard(JOB, PAGINAS, badge_filter="green")

    assert [page.id for page in view.top_opportunities] == [
        "vermelha",
        "vermelha2",
        "amarela",
        "verde2",
        "verde",
    ]


def test_top_oportunidades_ignora_pagina_com_erro() -> None:
    view = build_dashboard(JOB, [_page("erro", None, error="HTTP 500"), _page("ok", 40.0)])

    assert [page.id for page in view.top_opportunities] == ["ok"]


def test_filtro_de_erro() -> None:
    view = build_dashboard(JOB, PAGINAS, badge_filter="error")

    assert [page.id for page in view.pages] == ["erro"]


def test_ordenacao_default_e_score_desc_com_erro_no_fim() -> None:
    view = build_dashboard(JOB, PAGINAS)

    assert [page.id for page in view.pages] == [
        "verde",
        "verde2",
        "amarela",
        "vermelha2",
        "vermelha",
        "erro",
    ]


def test_ordenacao_crescente() -> None:
    view = build_dashboard(JOB, PAGINAS, sort="score_asc")

    assert [page.id for page in view.pages][:2] == ["vermelha", "vermelha2"]


def test_ordenacao_por_url() -> None:
    view = build_dashboard(JOB, PAGINAS, sort="url")

    assert [page.url for page in view.pages] == sorted(page.url for page in PAGINAS)


def test_filtro_e_ordenacao_invalidos_caem_no_default() -> None:
    view = build_dashboard(JOB, PAGINAS, badge_filter="roxo", sort="aleatorio")

    assert view.badge_filter == "all"
    assert view.sort == "score_desc"
    assert len(view.pages) == 6


def test_paginacao_de_25_preserva_filtro_e_ordenacao() -> None:
    muitas = [_page(f"p{i:03d}", float(i % 100)) for i in range(60)]
    view = build_dashboard(JOB, muitas, page=2, sort="url")

    assert view.page == 2
    assert view.page_count == 3
    assert len(view.pages) == PAGE_SIZE
    assert view.pages[0].url == muitas[PAGE_SIZE].url
    assert view.sort == "url"


def test_pagina_fora_do_intervalo_e_corrigida() -> None:
    view = build_dashboard(JOB, PAGINAS, page=99)

    assert view.page == 1
    assert len(view.pages) == 6


def test_job_sem_pagina_alguma() -> None:
    view = build_dashboard(JOB, [])

    assert view.pages == ()
    assert view.average_score is None
    assert view.top_opportunities == ()
    assert view.page_count == 1


def test_ignoradas_chegam_a_view_e_nao_contam_como_pagina() -> None:
    """CA-003.3: URL ignorada aparece com o motivo, fora dos contadores."""
    ignorada = SkippedUrl(url="https://site.com/privado", reason=SkipReason.ROBOTS_DISALLOW)

    view = build_dashboard(JOB, PAGINAS, skipped=[ignorada])

    assert view.skipped == (ignorada,)
    assert view.total_pages == len(PAGINAS)


def test_rotulo_de_motivo_e_legivel() -> None:
    assert SkipReason.ROBOTS_DISALLOW.label == "bloqueada pelo robots.txt"
    assert SkipReason.OFF_SITE.label == "fora do domínio analisado"


# ------------------------------------------------- status das recomendacoes (CA-010.2)


def test_contagem_de_status_entra_na_view() -> None:
    """CA-010.2: o dashboard exibe a contagem agregada por status."""
    from geo_analyzer.domain.entities.annotation import RecStatus

    view = build_dashboard(
        JOB,
        [_page("p1", 80.0)],
        rec_status_counts={RecStatus.DONE: 2, RecStatus.IN_PROGRESS: 1},
    )

    assert view.rec_status_counts[RecStatus.DONE] == 2
    assert view.marked_recommendations == 3


def test_sem_nenhuma_marca_a_contagem_fica_vazia() -> None:
    """Job em que ninguem mexeu nao mostra o bloco — zero nao e informacao aqui."""
    view = build_dashboard(JOB, [_page("p1", 80.0)])

    assert view.rec_status_counts == {}
    assert view.marked_recommendations == 0
