"""T-010.4 — view model do relatorio estatico (CA-010.3). Funcao pura, sem banco."""

from __future__ import annotations

from datetime import UTC, datetime

from geo_analyzer.application.queries.static_report import (
    STATUS_ORDER,
    build_static_report,
    status_of,
)
from geo_analyzer.domain.entities.annotation import PageNote, RecommendationStatus, RecStatus
from geo_analyzer.domain.entities.criterion import CriterionName
from geo_analyzer.domain.entities.job import Job, JobStatus
from geo_analyzer.domain.entities.page import Badge, Page
from geo_analyzer.domain.entities.skipped_url import SkippedUrl, SkipReason
from tests.builders import all_scored_at, results

AGORA = datetime(2026, 12, 14, 12, 0, tzinfo=UTC)
JOB = Job(
    id="j1",
    url="https://site.com/",
    status=JobStatus.COMPLETED,
    created_at=datetime(2026, 12, 14, 9, 0, tzinfo=UTC),
    finished_at=datetime(2026, 12, 14, 9, 30, tzinfo=UTC),
)
BOA = Page(id="p1", job_id="j1", url="https://site.com/boa", geo_score=90.0, badge=Badge.GREEN)
FRACA = Page(id="p2", job_id="j1", url="https://site.com/fraca", geo_score=30.0, badge=Badge.RED)
QUEBRADA = Page(id="p3", job_id="j1", url="https://site.com/off", fetch_error="HTTP 500")


def test_resumo_traz_os_numeros_do_job() -> None:
    view = build_static_report(
        JOB,
        (BOA, FRACA, QUEBRADA),
        {"p1": all_scored_at(90.0), "p2": all_scored_at(30.0)},
        generated_at=AGORA,
        skipped=(SkippedUrl(url="https://site.com/x", reason=SkipReason.ROBOTS_DISALLOW),),
    )

    assert view.total_pages == 3
    assert view.analyzed_count == 2
    assert view.error_count == 1
    assert view.average_score == 60.0
    assert view.average_badge is Badge.YELLOW
    assert view.analyzed_at == JOB.finished_at
    assert len(view.skipped) == 1


def test_paginas_por_score_decrescente_com_falha_no_fim() -> None:
    """Mesma ordem do PDF da CA-004.2: dois documentos, uma ordem so."""
    view = build_static_report(
        JOB,
        (FRACA, QUEBRADA, BOA),
        {"p1": all_scored_at(90.0), "p2": all_scored_at(30.0)},
        generated_at=AGORA,
    )

    assert [section.page.id for section in view.pages] == ["p1", "p2", "p3"]


def test_pagina_sem_analise_nao_ganha_plano() -> None:
    """Mesma regra da CA-008.1: criterio ausente contaria como zero.

    Um plano montado sobre isso recomendaria citacoes para um texto que o app
    nunca leu.
    """
    view = build_static_report(JOB, (QUEBRADA,), {}, generated_at=AGORA)

    (secao,) = view.pages
    assert secao.recommendations == ()


def test_anotacao_aparece_mesmo_em_pagina_sem_analise() -> None:
    """A nota e do operador, nao da analise: "o servidor deles bloqueia nosso IP"."""
    view = build_static_report(
        JOB,
        (QUEBRADA,),
        {},
        generated_at=AGORA,
        notes={"p3": (PageNote(id="n1", page_id="p3", body="bloqueia nosso IP"),)},
    )

    (secao,) = view.pages
    assert [nota.body for nota in secao.notes] == ["bloqueia nosso IP"]
    assert secao.has_content
    assert view.note_count == 1


def test_status_gravado_aparece_na_recomendacao() -> None:
    view = build_static_report(
        JOB,
        (FRACA,),
        {"p2": results(cite_sources=10.0, unique_words=10.0)},
        generated_at=AGORA,
        statuses={
            "p2": {
                CriterionName.CITE_SOURCES: RecommendationStatus(
                    page_id="p2",
                    criterion=CriterionName.CITE_SOURCES,
                    status=RecStatus.DONE,
                )
            }
        },
    )

    (secao,) = view.pages
    por_criterio = {item.criterion: item.status for item in secao.recommendations}
    assert por_criterio[CriterionName.CITE_SOURCES] is RecStatus.DONE
    assert secao.done_count == 1


def test_recomendacao_sem_marca_conta_como_pendente() -> None:
    """A ausencia de linha significa "ninguem mexeu nisto", que e `pendente`."""
    view = build_static_report(JOB, (FRACA,), {"p2": all_scored_at(30.0)}, generated_at=AGORA)

    (secao,) = view.pages
    assert secao.recommendations
    assert all(item.status is RecStatus.PENDING for item in secao.recommendations)
    assert view.status_counts[RecStatus.PENDING] == len(secao.recommendations)
    assert view.status_counts[RecStatus.DONE] == 0


def test_contagem_cobre_os_tres_status_mesmo_zerados() -> None:
    """O relatorio mostra as tres colunas sempre: zero tambem e informacao."""
    view = build_static_report(JOB, (BOA,), {"p1": all_scored_at(90.0)}, generated_at=AGORA)

    assert set(view.status_counts) == set(STATUS_ORDER)


def test_secoes_com_conteudo_filtram_paginas_sem_nada() -> None:
    """Pagina no alvo e sem anotacao ja esta na tabela; repeti-la nao informa."""
    view = build_static_report(
        JOB,
        (BOA, FRACA),
        {"p1": all_scored_at(100.0), "p2": all_scored_at(30.0)},
        generated_at=AGORA,
    )

    assert [secao.page.id for secao in view.sections_with_content] == ["p2"]
    assert view.recommendation_count == len(view.pages[1].recommendations)


def test_status_of_sem_registro_devolve_pendente() -> None:
    assert status_of({}, CriterionName.CITE_SOURCES) is RecStatus.PENDING
