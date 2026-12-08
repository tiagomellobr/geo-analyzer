"""T-004.4 — gerador de PDF com ReportLab (CA-004.2).

Criterio da task: o PDF abre sem erro, contem acentos corretos e o numero
esperado de paginas. O texto e lido de volta com `pypdf`, que decodifica pelo
mapa Unicode da fonte embutida: se a DejaVu nao estivesse registrada, os acentos
nao voltariam iguais.
"""

from __future__ import annotations

import io
from datetime import UTC, datetime

from pypdf import PdfReader

from geo_analyzer.application.queries.report import build_report
from geo_analyzer.domain.criteria.score import PROXY_LABEL
from geo_analyzer.domain.entities.criterion import CriterionName, CriterionResult
from geo_analyzer.domain.entities.job import Job, JobStatus
from geo_analyzer.domain.entities.page import Badge, Page
from geo_analyzer.infrastructure.pdf.report import FONTS_DIR, render_job_report

AGORA = datetime(2026, 12, 7, 12, 0, tzinfo=UTC)
JOB = Job(
    id="j1",
    url="https://pão-de-queijo.com.br/",
    status=JobStatus.COMPLETED,
    created_at=datetime(2026, 12, 7, 9, 0, tzinfo=UTC),
    finished_at=datetime(2026, 12, 7, 9, 5, tzinfo=UTC),
    warning_message="Atenção: sitemap inválido",
)
PAGINAS = (
    Page(
        id="p1",
        job_id="j1",
        url="https://pão-de-queijo.com.br/receita",
        title="Receita de pão de queijo: introdução",
        word_count=640,
        geo_score=82.5,
        badge=Badge.GREEN,
        llm_summary="Ótima página: cita fontes e usa estatísticas. Ação: incluir citações.",
    ),
    Page(
        id="p2",
        job_id="j1",
        url="https://pão-de-queijo.com.br/historia",
        title="História",
        word_count=210,
        geo_score=35.0,
        badge=Badge.RED,
    ),
    Page(id="p3", job_id="j1", url="https://pão-de-queijo.com.br/x", fetch_error="HTTP 500"),
)
RESULTADOS = {
    "p1": {
        CriterionName.CITE_SOURCES: CriterionResult(
            name=CriterionName.CITE_SOURCES,
            score=80.0,
            passed=True,
            details="3 fontes externas <confiáveis> & citadas",
        )
    }
}


def _pdf(*, detail: bool, pages: tuple[Page, ...] = PAGINAS) -> PdfReader:
    report = build_report(JOB, pages, RESULTADOS, detail=detail, generated_at=AGORA)
    data = render_job_report(report)
    assert data.startswith(b"%PDF-")
    return PdfReader(io.BytesIO(data))


def _texto(reader: PdfReader) -> str:
    return "\n".join(page.extract_text() for page in reader.pages)


def test_sem_detail_tem_capa_e_tabela() -> None:
    reader = _pdf(detail=False)

    assert len(reader.pages) == 2


def test_com_detail_tem_uma_secao_por_pagina() -> None:
    reader = _pdf(detail=True)

    assert len(reader.pages) == 2 + len(PAGINAS)


def test_acentos_saem_corretos() -> None:
    texto = _texto(_pdf(detail=True))

    for trecho in (
        "Relatório GEO",
        "https://pão-de-queijo.com.br/",
        "Receita de pão de queijo: introdução",
        "Atenção: sitemap inválido",
        "Ótima página: cita fontes e usa estatísticas. Ação: incluir citações.",
        "Critérios do estudo GEO",
    ):
        assert trecho in texto, trecho


def test_capa_tem_data_score_medio_e_badge() -> None:
    capa = _pdf(detail=False).pages[0].extract_text()

    assert "07/12/2026 09:05 UTC" in capa
    assert "58.8" in capa  # (82.5 + 35) / 2
    assert "Regular" in capa


def test_rotulo_de_proxy_em_todo_pdf() -> None:
    """CA-001.5b: nenhum export sai sem o rotulo."""
    reader = _pdf(detail=True)

    assert all(PROXY_LABEL in page.extract_text() for page in reader.pages)


def test_resumo_da_ia_e_detalhes_na_secao() -> None:
    texto = _texto(_pdf(detail=True))

    assert "Resumo da IA" in texto
    assert "3 fontes externas <confiáveis> & citadas" in texto  # escapado, nao interpretado
    assert "Falha no download: HTTP 500" in texto


def test_sem_resumo_nao_ha_card_de_ia() -> None:
    sem_resumo = tuple(page for page in PAGINAS if page.llm_summary is None)

    assert "Resumo da IA" not in _texto(_pdf(detail=True, pages=sem_resumo))


def test_job_vazio_gera_pdf_valido() -> None:
    reader = _pdf(detail=True, pages=())

    assert len(reader.pages) == 2
    assert "Nenhuma página neste job." in _texto(reader)


def test_fonte_dejavu_versionada_no_pacote_e_embutida() -> None:
    assert (FONTS_DIR / "DejaVuSans.ttf").is_file()
    assert (FONTS_DIR / "DejaVuSans-Bold.ttf").is_file()
    assert (FONTS_DIR / "LICENSE").is_file()

    fontes = {
        str(font["/BaseFont"])
        for page in _pdf(detail=False).pages
        for font in page["/Resources"]["/Font"].values()
    }
    # todas as fontes sao a DejaVu embutida: nenhuma Helvetica sem acentos nem embutimento
    assert fontes
    assert all(nome.split("+")[-1] in {"DejaVuSans", "DejaVuSans-Bold"} for nome in fontes), fontes
