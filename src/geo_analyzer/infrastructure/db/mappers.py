"""Conversao DBO <-> entidade de dominio (T-001.11).

Fica isolada para que o dominio nunca veja um objeto do SQLAlchemy e o banco
nunca veja uma entidade. Toda traducao de enum (`JobStatus`, `Badge`,
`CriterionName`) acontece aqui.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from geo_analyzer.domain.entities.activity import ActivityAction, ActivityEntity, ActivityEntry
from geo_analyzer.domain.entities.annotation import PageNote, RecommendationStatus, RecStatus
from geo_analyzer.domain.entities.benchmark import Benchmark, BenchmarkCompetitor
from geo_analyzer.domain.entities.criterion import CriterionName, CriterionResult
from geo_analyzer.domain.entities.job import Job, JobStatus
from geo_analyzer.domain.entities.page import Badge, Page
from geo_analyzer.domain.entities.regression import RegressionNote
from geo_analyzer.domain.entities.rewrite import RewriteSuggestion
from geo_analyzer.domain.entities.schedule import Frequency, ScheduledAnalysis
from geo_analyzer.domain.entities.simulation import (
    Simulation,
    SimulationRun,
    SimulationScore,
    SimulationSource,
    SimulationStatus,
    SubjectiveMetric,
)
from geo_analyzer.domain.entities.skipped_url import SkippedUrl, SkipReason
from geo_analyzer.domain.entities.webhook import (
    Webhook,
    WebhookDelivery,
    WebhookEvent,
    WebhookStatus,
    events_to_values,
)
from geo_analyzer.domain.metrics.comparison import VariantLabel
from geo_analyzer.infrastructure.db.models import (
    ActivityLogRow,
    BenchmarkCompetitorRow,
    BenchmarkRow,
    CriterionResultRow,
    JobRow,
    JobSkippedUrlRow,
    PageNoteRow,
    PageRow,
    RecommendationStatusRow,
    RewriteSuggestionRow,
    ScheduledAnalysisRow,
    SimulationRow,
    SimulationRunRow,
    SimulationScoreRow,
    SimulationSourceRow,
    WebhookDeliveryRow,
    WebhookRow,
)


def job_to_entity(row: JobRow) -> Job:
    return Job(
        id=row.id,
        url=row.url,
        status=JobStatus(row.status),
        weight_profile=row.weight_profile,
        auto_select=row.auto_select,
        pages_list=tuple(row.pages_list) if row.pages_list is not None else None,
        total_pages=row.total_pages,
        processed_pages=row.processed_pages,
        attempts=row.attempts,
        locked_until=row.locked_until,
        lock_token=row.lock_token,
        created_at=row.created_at,
        updated_at=row.updated_at,
        finished_at=row.finished_at,
        cancelled_at=row.cancelled_at,
        warning_message=row.warning_message,
        error_message=row.error_message,
        regression_note=regression_to_entity(row.regression_note),
    )


def job_to_row(job: Job) -> JobRow:
    row = JobRow(id=job.id, url=job.url, status=job.status.value)
    apply_job_to_row(job, row)
    return row


def apply_job_to_row(job: Job, row: JobRow) -> JobRow:
    """Copia o estado da entidade para a linha, preservando `id` e `created_at`.

    **Nao** copia o lease (`locked_until`/`lock_token`): ele e escrito so pelas
    instrucoes da fila (`claim_next_ready`, `renew_lease`, `requeue_expired`).
    O caso de uso segura uma entidade lida no inicio do processamento e a grava
    varias vezes ao longo do job; copiar o lease dela de volta desfaria todos os
    heartbeats dados desde a leitura e empurraria `locked_until` para o passado,
    entregando a outro worker um job que esta sendo processado agora.
    """
    row.url = job.url
    row.status = job.status.value
    row.weight_profile = job.weight_profile
    row.auto_select = job.auto_select
    row.pages_list = list(job.pages_list) if job.pages_list is not None else None
    row.total_pages = job.total_pages
    row.processed_pages = job.processed_pages
    row.attempts = job.attempts
    row.updated_at = job.updated_at
    row.finished_at = job.finished_at
    row.cancelled_at = job.cancelled_at
    row.warning_message = job.warning_message
    row.error_message = job.error_message
    row.regression_note = regression_to_json(job.regression_note)
    if job.created_at is not None:
        row.created_at = job.created_at
    return row


def apply_lease_to_row(job: Job, row: JobRow) -> JobRow:
    """Grava o lease da entidade na linha (CA-011.3).

    Existe separado de `apply_job_to_row` justamente para que escrever o lease
    seja sempre uma decisao explicita de quem opera a fila.
    """
    row.locked_until = job.locked_until
    row.lock_token = job.lock_token
    return row


def page_to_entity(row: PageRow) -> Page:
    return Page(
        id=row.id,
        job_id=row.job_id,
        url=row.url,
        title=row.title,
        word_count=row.word_count,
        geo_score=row.geo_score,
        badge=Badge(row.badge) if row.badge else None,
        fetch_error=row.fetch_error,
        llm_summary=row.llm_summary,
        current_rank=row.current_rank,
    )


def page_to_row(page: Page) -> PageRow:
    return PageRow(
        id=page.id,
        job_id=page.job_id,
        url=page.url,
        title=page.title,
        word_count=page.word_count,
        geo_score=page.geo_score,
        badge=page.badge.value if page.badge else None,
        fetch_error=page.fetch_error,
        llm_summary=page.llm_summary,
        current_rank=page.current_rank,
    )


def rewrite_to_entity(row: RewriteSuggestionRow) -> RewriteSuggestion:
    return RewriteSuggestion(
        id=row.id,
        page_id=row.page_id,
        target=CriterionName(row.target),
        before=row.before,
        after=row.after,
        has_placeholder=row.has_placeholder,
        created_at=row.created_at,
    )


def rewrite_to_row(suggestion: RewriteSuggestion) -> RewriteSuggestionRow:
    return RewriteSuggestionRow(
        id=suggestion.id,
        page_id=suggestion.page_id,
        target=suggestion.target.value,
        before=suggestion.before,
        after=suggestion.after,
        has_placeholder=suggestion.has_placeholder,
    )


def criterion_to_entity(row: CriterionResultRow) -> CriterionResult:
    return CriterionResult(
        name=CriterionName(row.criterion),
        score=row.score,
        passed=row.passed,
        details=row.details,
        evidence=tuple(row.evidence or ()),
    )


def criterion_to_row(page_id: str, result: CriterionResult) -> CriterionResultRow:
    return CriterionResultRow(
        page_id=page_id,
        criterion=result.name.value,
        score=result.score,
        passed=result.passed,
        details=result.details,
        evidence=list(result.evidence),
    )


def skipped_to_entity(row: JobSkippedUrlRow) -> SkippedUrl:
    return SkippedUrl(url=row.url, reason=SkipReason(row.reason))


def regression_to_json(note: RegressionNote | None) -> dict[str, Any] | None:
    """Serializa o alerta da CA-007.3 para `jobs.regression_note`.

    O instante vai em ISO-8601: JSONB nao tem tipo de data, e gravar o
    `datetime` cru quebraria no driver.
    """
    if note is None:
        return None
    return {
        "previous_job_id": note.previous_job_id,
        "previous_score": note.previous_score,
        "current_score": note.current_score,
        "detected_at": note.detected_at.isoformat() if note.detected_at else None,
    }


def regression_to_entity(raw: dict[str, Any] | None) -> RegressionNote | None:
    """Le o alerta gravado. JSON de formato inesperado vira None.

    Um campo a menos em uma nota antiga nao pode derrubar o dashboard: o pior
    caso aceitavel e o banner nao aparecer.
    """
    if not raw:
        return None
    try:
        detected = raw.get("detected_at")
        return RegressionNote(
            previous_job_id=str(raw["previous_job_id"]),
            previous_score=float(raw["previous_score"]),
            current_score=float(raw["current_score"]),
            detected_at=datetime.fromisoformat(detected) if detected else None,
        )
    except (KeyError, TypeError, ValueError):
        return None


def schedule_to_entity(row: ScheduledAnalysisRow) -> ScheduledAnalysis:
    return ScheduledAnalysis(
        id=row.id,
        site_url=row.site_url,
        frequency=Frequency(row.frequency),
        next_run_at=row.next_run_at,
        active=row.active,
        auto_select=row.auto_select,
        created_at=row.created_at,
        last_run_at=row.last_run_at,
    )


def schedule_to_row(schedule: ScheduledAnalysis) -> ScheduledAnalysisRow:
    row = ScheduledAnalysisRow(id=schedule.id, site_url=schedule.site_url)
    apply_schedule_to_row(schedule, row)
    return row


def apply_schedule_to_row(
    schedule: ScheduledAnalysis, row: ScheduledAnalysisRow
) -> ScheduledAnalysisRow:
    """Copia o estado da entidade para a linha, preservando `id` e `site_url`."""
    row.frequency = schedule.frequency.value
    row.next_run_at = schedule.next_run_at
    row.active = schedule.active
    row.auto_select = schedule.auto_select
    row.last_run_at = schedule.last_run_at
    if schedule.created_at is not None:
        row.created_at = schedule.created_at
    return row


def benchmark_to_entity(row: BenchmarkRow) -> Benchmark:
    return Benchmark(
        id=row.id,
        name=row.name,
        reference_url=row.reference_url,
        reference_job_id=row.reference_job_id,
        created_at=row.created_at,
    )


def benchmark_to_row(benchmark: Benchmark) -> BenchmarkRow:
    row = BenchmarkRow(
        id=benchmark.id,
        name=benchmark.name,
        reference_url=benchmark.reference_url,
        reference_job_id=benchmark.reference_job_id,
    )
    if benchmark.created_at is not None:
        row.created_at = benchmark.created_at
    return row


def competitor_to_entity(row: BenchmarkCompetitorRow) -> BenchmarkCompetitor:
    return BenchmarkCompetitor(
        id=row.id,
        benchmark_id=row.benchmark_id,
        url=row.url,
        job_id=row.job_id,
        created_at=row.created_at,
    )


def competitor_to_row(competitor: BenchmarkCompetitor) -> BenchmarkCompetitorRow:
    row = BenchmarkCompetitorRow(
        id=competitor.id,
        benchmark_id=competitor.benchmark_id,
        url=competitor.url,
        job_id=competitor.job_id,
    )
    if competitor.created_at is not None:
        row.created_at = competitor.created_at
    return row


def note_to_entity(row: PageNoteRow) -> PageNote:
    return PageNote(id=row.id, page_id=row.page_id, body=row.body, created_at=row.created_at)


def note_to_row(note: PageNote) -> PageNoteRow:
    row = PageNoteRow(id=note.id, page_id=note.page_id, body=note.body)
    if note.created_at is not None:
        row.created_at = note.created_at
    return row


def rec_status_to_entity(row: RecommendationStatusRow) -> RecommendationStatus:
    return RecommendationStatus(
        page_id=row.page_id,
        criterion=CriterionName(row.criterion),
        status=RecStatus(row.status),
        updated_at=row.updated_at,
    )


def activity_to_entity(row: ActivityLogRow) -> ActivityEntry:
    return ActivityEntry(
        id=row.id,
        action=ActivityAction(row.action),
        entity=ActivityEntity(row.entity),
        entity_id=row.entity_id,
        details=dict(row.details or {}),
        created_at=row.created_at,
    )


def activity_to_row(entry: ActivityEntry) -> ActivityLogRow:
    row = ActivityLogRow(
        id=entry.id,
        action=entry.action.value,
        entity=entry.entity.value,
        entity_id=entry.entity_id,
        details=dict(entry.details),
    )
    if entry.created_at is not None:
        row.created_at = entry.created_at
    return row


def webhook_to_entity(row: WebhookRow) -> Webhook:
    """DBO -> entidade. Evento desconhecido na coluna e descartado.

    A lista e dado gravado, e uma versao futura pode ter escrito um evento que
    esta versao nao conhece (ou o contrario, depois de um downgrade). Levantar
    aqui tornaria a tela de webhooks inacessivel por causa de uma linha; o
    descarte deixa o endpoint assinando o que ainda existe.
    """
    return Webhook(
        id=row.id,
        url=row.url,
        events=tuple(_known_events(row.events)),
        secret=row.secret,
        active=row.active,
        status=WebhookStatus(row.status),
        failure_count=row.failure_count,
        created_at=row.created_at,
    )


def webhook_to_row(webhook: Webhook) -> WebhookRow:
    return WebhookRow(
        id=webhook.id,
        url=webhook.url,
        events=events_to_values(webhook.events),
        secret=webhook.secret,
        active=webhook.active,
        status=webhook.status.value,
        failure_count=webhook.failure_count,
    )


def apply_webhook_to_row(webhook: Webhook, row: WebhookRow) -> WebhookRow:
    """Copia para a linha o que o usuario e as entregas mudam.

    `url`, `secret` e `created_at` ficam de fora: trocar a URL de um webhook e
    cadastrar outro endpoint (o segredo ja combinado nao vale para ele), e o
    segredo e exibido uma unica vez (CA-016.1) — regrava-lo nao teria como ser
    comunicado a quem valida a assinatura.
    """
    row.events = events_to_values(webhook.events)
    row.active = webhook.active
    row.status = webhook.status.value
    row.failure_count = webhook.failure_count
    return row


def delivery_to_entity(row: WebhookDeliveryRow) -> WebhookDelivery:
    return WebhookDelivery(
        id=row.id,
        webhook_id=row.webhook_id,
        event=WebhookEvent(row.event),
        payload=dict(row.payload or {}),
        status_code=row.status_code,
        response_ms=row.response_ms,
        error=row.error,
        attempt=row.attempt,
        next_retry_at=row.next_retry_at,
        created_at=row.created_at,
    )


def delivery_to_row(delivery: WebhookDelivery) -> WebhookDeliveryRow:
    return WebhookDeliveryRow(
        id=delivery.id,
        webhook_id=delivery.webhook_id,
        event=delivery.event.value,
        payload=dict(delivery.payload),
        status_code=delivery.status_code,
        response_ms=delivery.response_ms,
        error=delivery.error,
        attempt=delivery.attempt,
        next_retry_at=delivery.next_retry_at,
    )


def apply_delivery_to_row(delivery: WebhookDelivery, row: WebhookDeliveryRow) -> WebhookDeliveryRow:
    """Copia o resultado do envio. `event`, `payload` e `created_at` nao mudam."""
    row.status_code = delivery.status_code
    row.response_ms = delivery.response_ms
    row.error = delivery.error
    row.attempt = delivery.attempt
    row.next_retry_at = delivery.next_retry_at
    return row


def _known_events(raw: list[str] | None) -> list[WebhookEvent]:
    known: list[WebhookEvent] = []
    for value in raw or []:
        try:
            known.append(WebhookEvent(value))
        except ValueError:
            continue
    return known


def simulation_to_entity(row: SimulationRow) -> Simulation:
    return Simulation(
        id=row.id,
        query=row.query,
        model=row.model,
        judge_model=row.judge_model,
        temperature=row.temperature,
        num_answers=row.num_answers,
        weight_profile=row.weight_profile,
        subjective_metrics=_known_metrics(row.subjective_metrics),
        status=SimulationStatus(row.status),
        pending_variant=VariantLabel(row.pending_variant),
        processed_answers=row.processed_answers,
        total_answers=row.total_answers,
        attempts=row.attempts,
        locked_until=row.locked_until,
        lock_token=row.lock_token,
        cache_key=row.cache_key,
        error_message=row.error_message,
        created_at=row.created_at,
        started_at=row.started_at,
        finished_at=row.finished_at,
    )


def simulation_to_row(simulation: Simulation) -> SimulationRow:
    return SimulationRow(
        id=simulation.id,
        query=simulation.query,
        model=simulation.model,
        judge_model=simulation.judge_model,
        temperature=simulation.temperature,
        num_answers=simulation.num_answers,
        weight_profile=simulation.weight_profile,
        subjective_metrics=[metric.value for metric in simulation.subjective_metrics],
        status=simulation.status.value,
        pending_variant=simulation.pending_variant.value,
        processed_answers=simulation.processed_answers,
        total_answers=simulation.total_answers,
        attempts=simulation.attempts,
        cache_key=simulation.cache_key,
        error_message=simulation.error_message,
        started_at=simulation.started_at,
        finished_at=simulation.finished_at,
    )


def apply_simulation_to_row(simulation: Simulation, row: SimulationRow) -> SimulationRow:
    """Copia o estado da simulacao para a linha.

    `locked_until` e `lock_token` ficam de fora pela mesma razao do `save` dos
    jobs: quem escreve o lease sao as instrucoes da fila, e copiar aqui um lease
    lido antes do ultimo heartbeat o empurraria para o passado no meio da
    execucao. `query`, `model`, `temperature` e `num_answers` tambem nao mudam —
    eles definem *qual* medicao e esta, e alterar um deles seria outra simulacao.
    """
    row.status = simulation.status.value
    row.pending_variant = simulation.pending_variant.value
    row.processed_answers = simulation.processed_answers
    row.total_answers = simulation.total_answers
    row.attempts = simulation.attempts
    row.cache_key = simulation.cache_key
    row.error_message = simulation.error_message
    row.started_at = simulation.started_at
    row.finished_at = simulation.finished_at
    return row


def simulation_source_to_entity(row: SimulationSourceRow) -> SimulationSource:
    return SimulationSource(
        id=row.id,
        simulation_id=row.simulation_id,
        idx=row.idx,
        url=row.url,
        content=row.content,
        content_hash=row.content_hash,
        is_target=row.is_target,
        variant_label=VariantLabel(row.variant_label),
        fetch_error=row.fetch_error,
        created_at=row.created_at,
    )


def simulation_source_to_row(source: SimulationSource) -> SimulationSourceRow:
    return SimulationSourceRow(
        id=source.id,
        simulation_id=source.simulation_id,
        idx=source.idx,
        url=source.url,
        content=source.content,
        content_hash=source.content_hash,
        is_target=source.is_target,
        variant_label=source.variant_label.value,
        fetch_error=source.fetch_error,
    )


def apply_source_to_row(source: SimulationSource, row: SimulationSourceRow) -> SimulationSourceRow:
    """Atualiza a fonte daquele slot: o conteudo baixado e o erro de busca.

    `idx`, `variant_label` e `simulation_id` sao a identidade do slot e nao
    mudam; a URL muda quando o usuario troca a fonte alvo da variante por outra.
    """
    row.url = source.url
    row.content = source.content
    row.content_hash = source.content_hash
    row.is_target = source.is_target
    row.fetch_error = source.fetch_error
    return row


def simulation_run_to_entity(row: SimulationRunRow) -> SimulationRun:
    return SimulationRun(
        id=row.id,
        simulation_id=row.simulation_id,
        variant_label=VariantLabel(row.variant_label),
        answer_index=row.answer_index,
        raw_answer=row.raw_answer,
        hallucinated=tuple(int(value) for value in row.hallucinated or []),
        created_at=row.created_at,
    )


def simulation_run_to_row(run: SimulationRun) -> SimulationRunRow:
    return SimulationRunRow(
        id=run.id,
        simulation_id=run.simulation_id,
        variant_label=run.variant_label.value,
        answer_index=run.answer_index,
        raw_answer=run.raw_answer,
        hallucinated=list(run.hallucinated),
    )


def simulation_score_to_entity(row: SimulationScoreRow) -> SimulationScore:
    return SimulationScore(
        id=row.id,
        run_id=row.simulation_run_id,
        source_idx=row.source_idx,
        metric=row.metric,
        value=row.value,
    )


def simulation_score_to_row(score: SimulationScoreRow | SimulationScore) -> SimulationScoreRow:
    if isinstance(score, SimulationScoreRow):  # pragma: no cover - conveniencia de tipo
        return score
    return SimulationScoreRow(
        id=score.id or None,
        simulation_run_id=score.run_id,
        source_idx=score.source_idx,
        metric=score.metric,
        value=score.value,
    )


def _known_metrics(raw: list[str] | None) -> tuple[SubjectiveMetric, ...]:
    """Rubricas reconhecidas da linha, na ordem gravada.

    Valor desconhecido e ignorado em vez de levantar: uma rubrica removida do
    produto nao pode impedir a leitura de uma simulacao antiga que a usou.
    """
    known: list[SubjectiveMetric] = []
    for value in raw or []:
        try:
            known.append(SubjectiveMetric(value))
        except ValueError:
            continue
    return tuple(known)
