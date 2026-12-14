"""Notificacao de webhooks ao fim de um job (CA-016.2).

Traduz o estado final de um job nos eventos que a CA-016.1 oferece e monta o
corpo de cada um. Fica na camada de aplicacao, e nao no dispatcher, porque o
que um evento diz e regra do produto: o dispatcher sabe assinar, reenviar e
suspender, mas nao sabe o que e um "GEO Score medio".

Nunca levanta e nunca reprova o job — vale a mesma regra do resumo de IA da
Fase 4 e do alerta de regressao da Fase 7: um aviso que nao saiu nao transforma
uma analise concluida em falha.
"""

from __future__ import annotations

import logging
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from typing import Any, Protocol

from geo_analyzer.domain.entities.job import Job, JobStatus
from geo_analyzer.domain.entities.webhook import WebhookEvent
from geo_analyzer.domain.ports.repositories import PageRepository

logger = logging.getLogger(__name__)

STATUS_EVENTS: Mapping[JobStatus, WebhookEvent] = {
    JobStatus.COMPLETED: WebhookEvent.JOB_COMPLETED,
    JobStatus.FAILED: WebhookEvent.JOB_FAILED,
}
"""Job cancelado fica de fora: a CA-016.1 oferece `job.completed` e
`job.failed`, e quem cancelou pela UI ja sabe que cancelou."""


class EventSink(Protocol):
    """O que o caso de uso precisa do dispatcher (`WebhookDispatcher`)."""

    async def enqueue_event(self, event: WebhookEvent, payload: Mapping[str, Any]) -> int: ...


class NotifyJobWebhooksUseCase:
    """Enfileira os eventos de um job que acabou de terminar."""

    def __init__(self, *, sink: EventSink, pages: PageRepository) -> None:
        self._sink = sink
        self._pages = pages

    async def execute(self, job: Job) -> Sequence[WebhookEvent]:
        """Eventos enfileirados para este job, na ordem em que sairam.

        `regression.detected` acompanha `job.completed` quando o job gravou o
        alerta da CA-007.3 — sao dois fatos distintos, e um endpoint que so
        quer saber de regressao nao deveria precisar assinar toda conclusao.
        O alerta vem do proprio job, ja gravado: nenhuma conta e refeita aqui.
        """
        if not job.status.is_terminal:
            return ()
        enviados: list[WebhookEvent] = []
        try:
            principal = STATUS_EVENTS.get(job.status)
            if principal is not None:
                await self._sink.enqueue_event(principal, await self._job_payload(job, principal))
                enviados.append(principal)
            if job.regression_note is not None:
                evento = WebhookEvent.REGRESSION_DETECTED
                await self._sink.enqueue_event(evento, self._regression_payload(job))
                enviados.append(evento)
        except Exception:
            logger.exception("falha ao notificar os webhooks do job %s", job.id)
            return tuple(enviados)
        return tuple(enviados)

    async def _job_payload(self, job: Job, event: WebhookEvent) -> dict[str, Any]:
        """Corpo literal da CA-016.2, mais o motivo quando o job falhou."""
        payload: dict[str, Any] = {
            "event": event.value,
            "job_id": job.id,
            "url": job.url,
            "geo_score_avg": await self._average(job),
            "total_pages": job.total_pages,
            "timestamp": _timestamp(job),
        }
        if event is WebhookEvent.JOB_FAILED:
            payload["error_message"] = job.error_message
        return payload

    def _regression_payload(self, job: Job) -> dict[str, Any]:
        note = job.regression_note
        assert note is not None  # noqa: S101 - garantido por quem chama
        return {
            "event": WebhookEvent.REGRESSION_DETECTED.value,
            "job_id": job.id,
            "url": job.url,
            "previous_job_id": note.previous_job_id,
            "previous_score": round(note.previous_score, 1),
            "current_score": round(note.current_score, 1),
            "drop": round(note.drop, 1),
            "timestamp": _timestamp(job),
        }

    async def _average(self, job: Job) -> float | None:
        """GEO Score medio das paginas analisadas, ou None.

        None quando nenhuma pagina pode ser analisada — e o mesmo criterio de
        `average_scores` (CA-007.1): um job em que todos os downloads falharam
        nao tem media zero, nao tem media nenhuma. Falha da consulta tambem
        devolve None: o evento sai sem o numero, em vez de nao sair.
        """
        try:
            medias = await self._pages.average_scores([job.id])
        except Exception:
            logger.exception("falha ao calcular o score medio do job %s", job.id)
            return None
        media = medias.get(job.id)
        return round(media, 1) if media is not None else None


def _timestamp(job: Job) -> str:
    """Quando o job terminou, em ISO-8601. Sem `finished_at`, agora."""
    moment = job.finished_at or datetime.now(UTC)
    return moment.isoformat()
