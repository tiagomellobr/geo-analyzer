"""View model do dashboard de um job (T-001.15, CA-001.7).

Funcao pura: recebe o job e todas as paginas, devolve o que a tela precisa. Por
ser pura, a regra mais facil de quebrar da CA-001.7 fica testavel sem HTTP:
**contadores globais e top 5 nao mudam quando o filtro muda**, porque sao
calculados antes de filtrar.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field

from geo_analyzer.domain.entities.annotation import RecStatus
from geo_analyzer.domain.entities.job import Job
from geo_analyzer.domain.entities.page import Badge, Page
from geo_analyzer.domain.entities.regression import RegressionNote
from geo_analyzer.domain.entities.skipped_url import SkippedUrl

PAGE_SIZE = 25
TOP_OPPORTUNITIES = 5

BADGE_FILTERS = ("all", "green", "yellow", "red", "error")
DEFAULT_FILTER = "all"
SORTS = ("score_desc", "score_asc", "url")
DEFAULT_SORT = "score_desc"


@dataclass(frozen=True, slots=True)
class DashboardView:
    """Tudo que a tela do dashboard mostra, ja resolvido."""

    job: Job
    pages: tuple[Page, ...]
    """Pagina atual da tabela, ja filtrada e ordenada."""

    total_pages: int
    analyzed_count: int
    critical_count: int
    error_count: int
    average_score: float | None
    top_opportunities: tuple[Page, ...]
    badge_filter: str
    sort: str
    page: int
    page_count: int
    filtered_count: int
    skipped: tuple[SkippedUrl, ...] = ()
    """URLs ignoradas na descoberta, com o motivo (CA-003.3)."""
    previous_job_id: str | None = None
    """Execucao anterior do mesmo site, quando ha uma: o botao "Comparar" da
    CA-007.2 so aparece com ela."""
    rec_status_counts: Mapping[RecStatus, int] = field(default_factory=dict)
    """Quantas recomendacoes **marcadas** estao em cada status (CA-010.2).

    So o que tem registro: recomendacao sem marca nenhuma esta pendente, mas
    contar as pendentes exigiria recalcular o plano de cada pagina do job, e o
    dashboard nao carrega os resultados por criterio. O bloco da tela diz
    exatamente isso, em vez de mostrar um total que pareceria o universo
    inteiro de recomendacoes.
    """

    @property
    def is_filtered(self) -> bool:
        return self.badge_filter != DEFAULT_FILTER

    @property
    def marked_recommendations(self) -> int:
        """Quantas recomendacoes do job tem status registrado."""
        return sum(self.rec_status_counts.values())

    @property
    def regression(self) -> RegressionNote | None:
        """Alerta da CA-007.3 gravado no job, se houve regressao."""
        return self.job.regression_note


def build_dashboard(
    job: Job,
    pages: Sequence[Page],
    *,
    badge_filter: str = DEFAULT_FILTER,
    sort: str = DEFAULT_SORT,
    page: int = 1,
    skipped: Sequence[SkippedUrl] = (),
    previous_job_id: str | None = None,
    rec_status_counts: Mapping[RecStatus, int] | None = None,
) -> DashboardView:
    """Monta a view. Filtro e ordenacao desconhecidos caem no default."""
    badge_filter = badge_filter if badge_filter in BADGE_FILTERS else DEFAULT_FILTER
    sort = sort if sort in SORTS else DEFAULT_SORT

    analyzed = [p for p in pages if p.analyzed]
    scores = [p.geo_score for p in analyzed if p.geo_score is not None]

    selected = _sorted(_filtered(pages, badge_filter), sort)
    page_count = max(1, -(-len(selected) // PAGE_SIZE))
    page = page if 1 <= page <= page_count else 1
    start = (page - 1) * PAGE_SIZE

    return DashboardView(
        job=job,
        pages=tuple(selected[start : start + PAGE_SIZE]),
        total_pages=len(pages),
        analyzed_count=len(analyzed),
        critical_count=sum(1 for p in pages if p.badge is Badge.RED),
        error_count=sum(1 for p in pages if p.fetch_error),
        average_score=(sum(scores) / len(scores)) if scores else None,
        top_opportunities=_top_opportunities(analyzed),
        badge_filter=badge_filter,
        sort=sort,
        page=page,
        page_count=page_count,
        filtered_count=len(selected),
        skipped=tuple(skipped),
        previous_job_id=previous_job_id,
        rec_status_counts=dict(rec_status_counts or {}),
    )


def _filtered(pages: Sequence[Page], badge_filter: str) -> list[Page]:
    if badge_filter == DEFAULT_FILTER:
        return list(pages)
    if badge_filter == "error":
        return [p for p in pages if p.fetch_error]
    return [p for p in pages if p.badge is not None and p.badge.value == badge_filter]


def _sorted(pages: list[Page], sort: str) -> list[Page]:
    if sort == "url":
        return sorted(pages, key=lambda p: p.url)
    # score: pagina sem score (falha no download) sempre no fim
    reverse = sort == "score_desc"
    return sorted(
        pages,
        key=lambda p: (
            p.geo_score is None,
            -(p.geo_score or 0.0) if reverse else (p.geo_score or 0.0),
        ),
    )


def _top_opportunities(analyzed: Sequence[Page]) -> tuple[Page, ...]:
    """As paginas com maior espaco de melhoria: menor score primeiro."""
    ordered = sorted(analyzed, key=lambda p: (p.geo_score or 0.0, p.url))
    return tuple(ordered[:TOP_OPPORTUNITIES])
