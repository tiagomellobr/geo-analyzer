"""Export de um job em CSV e JSON (T-001.17, CA-001.9).

Funcoes puras: recebem entidades, devolvem texto. Nao conhecem FastAPI nem
banco, o que permite testar o formato sem subir o app.

CA-001.5b e obrigatoria aqui: nenhum export sai sem o rotulo de proxy. No CSV
ele vai como comentario na primeira linha; no JSON, como `score_type`,
`paper_metric` e `score_disclaimer`.
"""

from __future__ import annotations

import csv
import io
import json
from collections.abc import Mapping, Sequence

from geo_analyzer.domain.criteria.catalog import (
    antipattern_names,
    informative_names,
    scored_names,
)
from geo_analyzer.domain.criteria.score import PROXY_LABEL, SCORE_TYPE
from geo_analyzer.domain.entities.criterion import CriterionName, CriterionResult
from geo_analyzer.domain.entities.job import Job
from geo_analyzer.domain.entities.page import Page
from geo_analyzer.domain.entities.skipped_url import SkippedUrl

ResultsByPage = Mapping[str, Mapping[CriterionName, CriterionResult]]

BASE_COLUMNS = ("url", "title", "word_count", "geo_score", "badge", "fetch_error")
SUMMARY_COLUMN = "llm_summary"
"""Coluna adicional da CA-004.1. Vai depois dos criterios, no fim da linha, para
que as colunas existentes nao mudem de posicao para quem le o CSV por indice."""


def criterion_columns() -> tuple[CriterionName, ...]:
    """Ordem estavel das colunas de criterio: pontuaveis, anti-padrao, informativos."""
    return (*scored_names(), *antipattern_names(), *informative_names())


def build_csv(
    job: Job,
    pages: Sequence[Page],
    results: ResultsByPage,
    skipped: Sequence[SkippedUrl] = (),
) -> str:
    """CSV com cabecalho e uma linha por pagina.

    URLs ignoradas (CA-003.3) vao como comentarios `# skipped,<motivo>,<url>` no
    fim: a tabela segue com uma linha por pagina e um leitor de CSV que pula
    comentarios continua lendo so as paginas.
    """
    buffer = io.StringIO()
    buffer.write(f"# GEO Analyzer — {job.url} — GEO Score: {PROXY_LABEL}\n")

    columns = criterion_columns()
    writer = csv.writer(buffer)
    writer.writerow([*BASE_COLUMNS, *(name.value for name in columns), SUMMARY_COLUMN])

    for page in pages:
        page_results = results.get(page.id, {})
        writer.writerow(
            [
                page.url,
                page.title or "",
                page.word_count,
                "" if page.geo_score is None else f"{page.geo_score:.1f}",
                page.badge.value if page.badge else "",
                page.fetch_error or "",
                *(
                    "" if name not in page_results else f"{page_results[name].score:.1f}"
                    for name in columns
                ),
                page.llm_summary or "",
            ]
        )
    for item in skipped:
        buffer.write(f"# skipped,{item.reason.value},{item.url}\n")
    return buffer.getvalue()


def build_json(
    job: Job,
    pages: Sequence[Page],
    results: ResultsByPage,
    skipped: Sequence[SkippedUrl] = (),
) -> str:
    """JSON `{job, pages: [...], skipped_urls: [...]}` + declaracao de proxy.

    `skipped_urls` lista as URLs ignoradas na descoberta com o motivo (CA-003.3).
    """
    payload = {
        "score_type": SCORE_TYPE,
        "paper_metric": None,
        "score_disclaimer": PROXY_LABEL,
        "job": {
            "id": job.id,
            "url": job.url,
            "status": job.status.value,
            "weight_profile": job.weight_profile,
            "total_pages": job.total_pages,
            "processed_pages": job.processed_pages,
            "created_at": job.created_at.isoformat() if job.created_at else None,
            "finished_at": job.finished_at.isoformat() if job.finished_at else None,
            "warning_message": job.warning_message,
            "error_message": job.error_message,
        },
        "pages": [
            {
                "url": page.url,
                "title": page.title,
                "word_count": page.word_count,
                "geo_score": page.geo_score,
                "badge": page.badge.value if page.badge else None,
                "fetch_error": page.fetch_error,
                "llm_summary": page.llm_summary,
                "criteria": {
                    name.value: {
                        "score": result.score,
                        "passed": result.passed,
                        "details": result.details,
                        "evidence": list(result.evidence),
                    }
                    for name, result in results.get(page.id, {}).items()
                },
            }
            for page in pages
        ],
        "skipped_urls": [{"url": item.url, "reason": item.reason.value} for item in skipped],
    }
    return json.dumps(payload, ensure_ascii=False, indent=2)
