"""CA-016.2 — o que cada evento diz sobre o job que acabou.

Sem rede e sem banco: o `sink` e uma lista e as paginas vem do dublê. O que se
verifica e o corpo literal da CA e a escolha do evento a partir do estado final.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from geo_analyzer.application.use_cases.notify_webhooks import NotifyJobWebhooksUseCase
from geo_analyzer.domain.entities.job import Job, JobStatus
from geo_analyzer.domain.entities.page import Badge, Page
from geo_analyzer.domain.entities.regression import RegressionNote
from geo_analyzer.domain.entities.webhook import WebhookEvent
from tests.doubles import InMemoryPageRepository

FIM = datetime(2026, 12, 14, 11, 30, tzinfo=UTC)
SITE = "https://exemplo.com/"


class SpySink:
    """Guarda os eventos enfileirados, na ordem."""

    def __init__(self) -> None:
        self.events: list[tuple[WebhookEvent, dict[str, Any]]] = []

    async def enqueue_event(self, event: WebhookEvent, payload: Any) -> int:
        self.events.append((event, dict(payload)))
        return 1


class BrokenPages(InMemoryPageRepository):
    """Repositorio cuja media falha, para checar que o evento sai mesmo assim."""

    async def average_scores(self, job_ids: Any) -> dict[str, float]:
        raise RuntimeError("banco fora")


def _job(**ajustes: object) -> Job:
    base: dict[str, object] = {
        "id": "j1",
        "url": SITE,
        "status": JobStatus.COMPLETED,
        "total_pages": 31,
        "processed_pages": 31,
        "finished_at": FIM,
    }
    base.update(ajustes)
    return Job(**base)  # type: ignore[arg-type]


async def _pages_with_scores(*scores: float) -> InMemoryPageRepository:
    pages = InMemoryPageRepository()
    for index, score in enumerate(scores):
        await pages.add(
            Page(
                id=f"p{index}",
                job_id="j1",
                url=f"{SITE}{index}",
                word_count=400,
                geo_score=score,
                badge=Badge.from_score(score),
            ),
            [],
        )
    return pages


# ------------------------------------------------------------------ conclusao


async def test_job_concluido_enfileira_o_corpo_da_ca() -> None:
    sink = SpySink()
    pages = await _pages_with_scores(70.0, 74.8)

    enviados = await NotifyJobWebhooksUseCase(sink=sink, pages=pages).execute(_job())

    assert enviados == (WebhookEvent.JOB_COMPLETED,)
    event, payload = sink.events[0]
    assert event is WebhookEvent.JOB_COMPLETED
    assert payload == {
        "event": "job.completed",
        "job_id": "j1",
        "url": SITE,
        "geo_score_avg": 72.4,
        "total_pages": 31,
        "timestamp": FIM.isoformat(),
    }


async def test_job_sem_pagina_analisada_sai_sem_media() -> None:
    """Mesma regra da CA-007.1: download que falhou nao e media zero."""
    sink = SpySink()
    _, payload = await _single_event(sink, _job(), InMemoryPageRepository())
    assert payload["geo_score_avg"] is None


async def test_falha_ao_calcular_a_media_nao_impede_o_evento() -> None:
    sink = SpySink()
    _, payload = await _single_event(sink, _job(), BrokenPages())
    assert payload["geo_score_avg"] is None
    assert payload["event"] == "job.completed"


# ------------------------------------------------------------------ falha


async def test_job_falho_enfileira_job_failed_com_o_motivo() -> None:
    sink = SpySink()
    job = _job(status=JobStatus.FAILED, error_message="sitemap inacessivel")

    event, payload = await _single_event(sink, job, InMemoryPageRepository())

    assert event is WebhookEvent.JOB_FAILED
    assert payload["error_message"] == "sitemap inacessivel"


async def test_job_cancelado_nao_gera_evento() -> None:
    """A CA-016.1 oferece concluido e falhou; quem cancelou ja sabe que cancelou."""
    sink = SpySink()
    job = _job(status=JobStatus.CANCELLED)

    assert (
        await NotifyJobWebhooksUseCase(sink=sink, pages=InMemoryPageRepository()).execute(job) == ()
    )
    assert sink.events == []


async def test_job_ainda_ativo_nao_gera_evento() -> None:
    sink = SpySink()
    job = _job(status=JobStatus.ANALYZING, finished_at=None)

    assert (
        await NotifyJobWebhooksUseCase(sink=sink, pages=InMemoryPageRepository()).execute(job) == ()
    )
    assert sink.events == []


# ------------------------------------------------------------------ regressao


async def test_regressao_sai_como_evento_proprio_ao_lado_da_conclusao() -> None:
    """CA-007.3 + CA-016.1: dois fatos distintos, dois eventos."""
    sink = SpySink()
    pages = await _pages_with_scores(60.0)
    job = _job(
        regression_note=RegressionNote(
            previous_job_id="j0",
            previous_score=72.0,
            current_score=60.0,
            detected_at=FIM,
        )
    )

    enviados = await NotifyJobWebhooksUseCase(sink=sink, pages=pages).execute(job)

    assert enviados == (WebhookEvent.JOB_COMPLETED, WebhookEvent.REGRESSION_DETECTED)
    _, payload = sink.events[1]
    assert payload == {
        "event": "regression.detected",
        "job_id": "j1",
        "url": SITE,
        "previous_job_id": "j0",
        "previous_score": 72.0,
        "current_score": 60.0,
        "drop": 12.0,
        "timestamp": FIM.isoformat(),
    }


async def test_alerta_de_regressao_vem_do_job_e_nao_e_recalculado() -> None:
    """O alerta foi gravado quando a comparacao era possivel (nota da Fase 7)."""
    sink = SpySink()
    pages = InMemoryPageRepository()
    job = _job(
        status=JobStatus.FAILED,
        regression_note=RegressionNote(
            previous_job_id="j0", previous_score=80.0, current_score=50.0
        ),
    )

    enviados = await NotifyJobWebhooksUseCase(sink=sink, pages=pages).execute(job)

    assert enviados == (WebhookEvent.JOB_FAILED, WebhookEvent.REGRESSION_DETECTED)
    assert sink.events[1][1]["drop"] == 30.0


async def _single_event(
    sink: SpySink, job: Job, pages: InMemoryPageRepository
) -> tuple[WebhookEvent, dict[str, Any]]:
    await NotifyJobWebhooksUseCase(sink=sink, pages=pages).execute(job)
    assert len(sink.events) == 1
    return sink.events[0]
