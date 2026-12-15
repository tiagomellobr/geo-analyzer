"""Conversao de entidades em payload de tool.

Fica fora dos modulos de tool porque mais de uma precisa das mesmas views: o
job aparece em `geo_start_site_analysis`, `geo_get_job`, `geo_get_job_results` e
`geo_benchmark`, e quatro conversoes equivalentes divergiriam no primeiro campo
novo.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import datetime

from geo_analyzer.domain.criteria.catalog import CATALOG
from geo_analyzer.domain.entities.criterion import CriterionKind, CriterionName, CriterionResult
from geo_analyzer.domain.entities.job import Job
from geo_analyzer.domain.entities.page import Page
from geo_analyzer.interface.mcp.analysis import HEURISTIC_SOURCE, criterion_view, impact_of
from geo_analyzer.interface.mcp.schemas import JobView, PageResultView


def job_view(job: Job) -> JobView:
    """Os campos da CA-015.3, mais o alerta de regressao ja em texto.

    O alerta vai resolvido porque o agente nao tem como interpretar a nota: ele
    precisa da frase "caiu N pontos em relacao a execucao anterior", nao dos
    tres numeros para subtrair.
    """
    return JobView(
        job_id=job.id,
        url=job.url,
        status=job.status.value,
        total_pages=job.total_pages,
        processed_pages=job.processed_pages,
        created_at=_moment(job.created_at),
        finished_at=_moment(job.finished_at),
        warning_message=job.warning_message,
        error_message=job.error_message,
        regression_note=_regression(job),
    )


def page_result_view(
    page: Page,
    results: Mapping[CriterionName, CriterionResult],
    *,
    with_criteria: bool,
    profile_weights: Mapping[CriterionName, float] | None = None,
) -> PageResultView:
    """Uma pagina do resultado de um job.

    `with_criteria=False` devolve so o score e **quais** criterios reprovaram:
    e o suficiente para o agente escolher o que corrigir, e cabe em uma fracao
    do contexto que a lista inteira ocuparia em um site de 100 paginas.
    """
    reprovados = [
        name.value
        for name, result in results.items()
        if not result.passed and CATALOG[name].kind is not CriterionKind.INFORMATIVE
    ]
    views = []
    if with_criteria:
        weights = profile_weights or {}
        views = [
            criterion_view(result, weight=weights.get(name), source=HEURISTIC_SOURCE)
            for name, result in results.items()
        ]
        views.sort(key=lambda view: (-impact_of(view), view.name))
    return PageResultView(
        url=page.url,
        geo_score=round(page.geo_score, 1) if page.geo_score is not None else None,
        word_count=page.word_count,
        badge=page.badge.value if page.badge is not None else None,
        llm_summary=page.llm_summary,
        failed_criteria=sorted(reprovados),
        criteria=views,
    )


def failed_any(results: Mapping[CriterionName, CriterionResult]) -> bool:
    """A pagina reprovou em algum criterio que conta para o GEO Score?"""
    return any(
        not result.passed and CATALOG[name].kind is not CriterionKind.INFORMATIVE
        for name, result in results.items()
    )


def host_of(raw: str) -> str:
    """Host de uma URL ou de um host ja digitado, em minusculas.

    O filtro de site da API aceita os dois formatos (CA-015.4) e aqui vale o
    mesmo: exigir um dos dois seria pegadinha para quem monta a chamada a partir
    da URL que ja tem na mao.
    """
    from urllib.parse import urlsplit

    texto = raw.strip()
    if not texto:
        return ""
    parsed = urlsplit(texto if "//" in texto else f"//{texto}")
    return (parsed.hostname or texto).lower()


def urls_of(pages: Sequence[Page]) -> tuple[str, ...]:
    return tuple(page.url for page in pages)


def _moment(value: datetime | None) -> str | None:
    return value.isoformat() if value is not None else None


def _regression(job: Job) -> str | None:
    note = job.regression_note
    if note is None:
        return None
    return (
        f"queda de {note.drop:.1f} pontos no score medio em relacao a execucao "
        f"anterior ({note.previous_score:.1f} -> {note.current_score:.1f})"
    )
