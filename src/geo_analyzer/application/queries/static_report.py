"""View model do relatorio estatico de um job (CA-010.3).

Funcao pura, par das outras queries: recebe o job, as paginas, os resultados por
criterio, as anotacoes e os status gravados, e devolve o documento inteiro ja
resolvido — resumo, tabela de paginas, recomendacoes priorizadas, status e
anotacoes. Serve as duas saidas da CA-010.3, a tela e o HTML autocontido, que
por isso mostram exatamente os mesmos numeros.

Duas regras herdadas de fases anteriores valem aqui e estao garantidas nesta
funcao:

- **pagina que nao foi analisada nao tem plano** (mesma regra da CA-008.1 em
  `build_action_plan`): criterio ausente conta como zero nas funcoes puras, e um
  plano montado sobre isso recomendaria citacoes para um texto que o app nunca
  leu;
- **recomendacao sem marca esta pendente** (`DEFAULT_STATUS`): a ausencia de
  linha em `recommendation_status` significa "ninguem mexeu nisto ainda", nao
  "status desconhecido".
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime

from geo_analyzer.domain.entities.annotation import (
    DEFAULT_STATUS,
    PageNote,
    RecommendationStatus,
    RecStatus,
)
from geo_analyzer.domain.entities.criterion import CriterionName, CriterionResult
from geo_analyzer.domain.entities.job import Job
from geo_analyzer.domain.entities.page import Badge, Page
from geo_analyzer.domain.entities.skipped_url import SkippedUrl
from geo_analyzer.domain.recommendations import Recommendation, build_recommendations

ResultsByPage = Mapping[str, Mapping[CriterionName, CriterionResult]]
NotesByPage = Mapping[str, Sequence[PageNote]]
StatusByPage = Mapping[str, Mapping[CriterionName, RecommendationStatus]]

STATUS_ORDER: tuple[RecStatus, ...] = (
    RecStatus.PENDING,
    RecStatus.IN_PROGRESS,
    RecStatus.DONE,
)
"""Ordem em que os tres status aparecem na tela e no relatorio: do que falta
fazer para o que ja foi feito."""


@dataclass(frozen=True, slots=True)
class ReportRecommendation:
    """Uma recomendacao priorizada, com o status operacional ao lado."""

    criterion: CriterionName
    label: str
    score: float
    impact: float
    details: str
    removal: bool
    status: RecStatus

    @property
    def is_done(self) -> bool:
        return self.status.is_done


@dataclass(frozen=True, slots=True)
class ReportPageSection:
    """Uma pagina no relatorio: numeros, plano com status e anotacoes."""

    page: Page
    recommendations: tuple[ReportRecommendation, ...]
    notes: tuple[PageNote, ...]

    @property
    def heading(self) -> str:
        return self.page.title or self.page.url

    @property
    def has_content(self) -> bool:
        """Tem alguma coisa alem da linha da tabela: plano ou anotacao."""
        return bool(self.recommendations or self.notes)

    @property
    def done_count(self) -> int:
        return sum(1 for item in self.recommendations if item.is_done)


@dataclass(frozen=True, slots=True)
class StaticReportView:
    """O relatorio completo da CA-010.3, sem nada a consultar."""

    job: Job
    generated_at: datetime
    pages: tuple[ReportPageSection, ...]
    total_pages: int
    analyzed_count: int
    error_count: int
    average_score: float | None
    average_badge: Badge | None
    status_counts: Mapping[RecStatus, int]
    note_count: int
    skipped: tuple[SkippedUrl, ...] = ()

    @property
    def analyzed_at(self) -> datetime | None:
        """Fim do job, ou criacao se ainda nao terminou: a "data" do relatorio."""
        return self.job.finished_at or self.job.created_at

    @property
    def recommendation_count(self) -> int:
        return sum(len(section.recommendations) for section in self.pages)

    @property
    def sections_with_content(self) -> tuple[ReportPageSection, ...]:
        """Paginas que tem plano ou anotacao: as demais ja estao na tabela."""
        return tuple(section for section in self.pages if section.has_content)


def build_static_report(
    job: Job,
    pages: Sequence[Page],
    results: ResultsByPage,
    *,
    generated_at: datetime,
    notes: NotesByPage | None = None,
    statuses: StatusByPage | None = None,
    skipped: Sequence[SkippedUrl] = (),
) -> StaticReportView:
    """Monta a view. Paginas por score decrescente; falhas de download no fim.

    Mesma ordem do PDF da CA-004.2: quem le os dois documentos lado a lado nao
    deveria ter de reconciliar duas ordens para as mesmas paginas.
    """
    notes = notes or {}
    statuses = statuses or {}

    analyzed = [page for page in pages if page.analyzed]
    scores = [page.geo_score for page in analyzed if page.geo_score is not None]
    average = sum(scores) / len(scores) if scores else None

    ordered = sorted(
        pages,
        key=lambda page: (page.geo_score is None, -(page.geo_score or 0.0), page.url),
    )
    sections = tuple(
        _section(
            page,
            results.get(page.id, {}),
            profile=job.weight_profile,
            notes=notes.get(page.id, ()),
            statuses=statuses.get(page.id, {}),
        )
        for page in ordered
    )
    return StaticReportView(
        job=job,
        generated_at=generated_at,
        pages=sections,
        total_pages=len(pages),
        analyzed_count=len(analyzed),
        error_count=sum(1 for page in pages if page.fetch_error),
        average_score=average,
        average_badge=Badge.from_score(average) if average is not None else None,
        status_counts=_counts(sections),
        note_count=sum(len(section.notes) for section in sections),
        skipped=tuple(skipped),
    )


def _section(
    page: Page,
    results: Mapping[CriterionName, CriterionResult],
    *,
    profile: str,
    notes: Sequence[PageNote],
    statuses: Mapping[CriterionName, RecommendationStatus],
) -> ReportPageSection:
    """Monta a secao de uma pagina. Sem analise, o plano fica vazio.

    A anotacao continua aparecendo: ela e do operador, nao da analise, e uma
    nota sobre uma pagina que nao baixou ("o servidor deles bloqueia o nosso
    IP") e exatamente o tipo de contexto que a CA-010.1 existe para guardar.
    """
    recommendations = build_recommendations(results, profile=profile) if page.analyzed else ()
    return ReportPageSection(
        page=page,
        recommendations=tuple(_recommendation(item, statuses) for item in recommendations),
        notes=tuple(notes),
    )


def _recommendation(
    item: Recommendation, statuses: Mapping[CriterionName, RecommendationStatus]
) -> ReportRecommendation:
    return ReportRecommendation(
        criterion=item.name,
        label=item.label,
        score=item.score,
        impact=item.impact,
        details=item.details,
        removal=item.removal,
        status=status_of(statuses, item.name),
    )


def status_of(
    statuses: Mapping[CriterionName, RecommendationStatus], name: CriterionName
) -> RecStatus:
    """O status gravado do criterio, ou `pendente` quando nao ha registro.

    Usada tambem pelo detalhe da pagina: o `select` de cada recomendacao vem
    marcado no status atual, e "sem linha" tem de aparecer como `pendente` nos
    dois lugares, nao como campo vazio em um e `pendente` no outro.
    """
    found = statuses.get(name)
    return found.status if found is not None else DEFAULT_STATUS


def _counts(sections: Sequence[ReportPageSection]) -> dict[RecStatus, int]:
    """Quantas recomendacoes do relatorio estao em cada status.

    Contado sobre o plano recalculado, e nao sobre a tabela de status: aqui o
    relatorio ja tem em maos todas as recomendacoes que existem, entao as
    pendentes sem marca nenhuma tambem entram — e sao elas que importam em um
    documento que diz o que falta fazer.
    """
    counts = dict.fromkeys(STATUS_ORDER, 0)
    for section in sections:
        for item in section.recommendations:
            counts[item.status] += 1
    return counts
