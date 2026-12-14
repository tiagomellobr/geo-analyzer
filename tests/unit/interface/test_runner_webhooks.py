"""CA-016.2 — o runner avisa os webhooks quando o job termina.

Sem rede: o job entra com `pages_list` vazio, entao a analise conclui sem baixar
nada. O que se verifica e o ponto de acoplamento — e o runner, e nao o caso de
uso da analise, que dispara a notificacao, e ela acontece **depois** do estado
final estar gravado.
"""

from __future__ import annotations

from typing import Any

from geo_analyzer.application.use_cases.notify_webhooks import NotifyJobWebhooksUseCase
from geo_analyzer.domain.entities.job import Job, JobStatus
from geo_analyzer.domain.entities.webhook import WebhookEvent
from geo_analyzer.interface.runner import AnalysisRunner
from geo_analyzer.settings import Settings
from tests.doubles import InMemoryJobRepository, InMemoryPageRepository

SITE = "https://exemplo.com/"


class SpySink:
    def __init__(self, jobs: InMemoryJobRepository) -> None:
        self._jobs = jobs
        self.events: list[tuple[WebhookEvent, dict[str, Any]]] = []
        self.status_ao_avisar: list[JobStatus] = []

    async def enqueue_event(self, event: WebhookEvent, payload: Any) -> int:
        self.events.append((event, dict(payload)))
        job = await self._jobs.get(payload["job_id"])
        assert job is not None
        self.status_ao_avisar.append(job.status)
        return 1


def _settings() -> Settings:
    return Settings(
        DATABASE_URL="postgresql+asyncpg://geo:geo@127.0.0.1:5433/geo_test",
        _env_file=None,  # type: ignore[call-arg]
    )


def _runner(
    jobs: InMemoryJobRepository,
    pages: InMemoryPageRepository,
    sink: SpySink | None,
) -> AnalysisRunner:
    return AnalysisRunner(
        settings=_settings(),
        jobs=jobs,
        pages=pages,
        notify=(NotifyJobWebhooksUseCase(sink=sink, pages=pages) if sink is not None else None),
    )


async def _run_empty_job(
    jobs: InMemoryJobRepository, pages: InMemoryPageRepository, sink: SpySink | None
) -> None:
    """Job com selecao vazia: conclui sem tocar a rede."""
    await jobs.add(
        Job(id="j1", url=SITE, status=JobStatus.SELECTING, pages_list=(), auto_select=True)
    )
    await _runner(jobs, pages, sink).run("j1")


async def test_job_concluido_avisa_os_webhooks() -> None:
    jobs = InMemoryJobRepository()
    pages = InMemoryPageRepository()
    sink = SpySink(jobs)

    await _run_empty_job(jobs, pages, sink)

    assert jobs.jobs["j1"].status is JobStatus.COMPLETED
    assert [event for event, _ in sink.events] == [WebhookEvent.JOB_COMPLETED]
    assert sink.events[0][1]["url"] == SITE


async def test_o_aviso_sai_depois_do_estado_final_gravado() -> None:
    """Avisar antes publicaria um `job.completed` de um job ainda em `analyzing`."""
    jobs = InMemoryJobRepository()
    sink = SpySink(jobs)

    await _run_empty_job(jobs, InMemoryPageRepository(), sink)

    assert sink.status_ao_avisar == [JobStatus.COMPLETED]


async def test_sem_dispatcher_o_job_roda_igual() -> None:
    """Nenhum webhook configurado nao e um caso especial do runner."""
    jobs = InMemoryJobRepository()

    await _run_empty_job(jobs, InMemoryPageRepository(), None)

    assert jobs.jobs["j1"].status is JobStatus.COMPLETED


class BrokenSink:
    """Dispatcher que explode: o job nao pode mudar de estado por causa disso."""

    async def enqueue_event(self, event: WebhookEvent, payload: Any) -> int:
        raise RuntimeError("banco fora")


async def test_falha_ao_avisar_nao_reprova_o_job() -> None:
    """Mesma regra do resumo de IA (Fase 4) e do alerta de regressao (Fase 7)."""
    jobs = InMemoryJobRepository()
    pages = InMemoryPageRepository()
    await jobs.add(
        Job(id="j1", url=SITE, status=JobStatus.SELECTING, pages_list=(), auto_select=True)
    )

    runner = AnalysisRunner(
        settings=_settings(),
        jobs=jobs,
        pages=pages,
        notify=NotifyJobWebhooksUseCase(sink=BrokenSink(), pages=pages),
    )
    await runner.run("j1")

    assert jobs.jobs["j1"].status is JobStatus.COMPLETED
    assert jobs.jobs["j1"].error_message is None
