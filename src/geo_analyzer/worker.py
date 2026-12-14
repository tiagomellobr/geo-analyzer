"""Worker: consome a fila de jobs no PostgreSQL (CA-005.3).

Roda de dois jeitos, com o mesmo codigo:

- **embutido** (`RUN_EMBEDDED_WORKER=true`, default): task asyncio dentro do
  processo web, iniciada e encerrada pelo lifespan do FastAPI (`make dev`);
- **separado** (`RUN_EMBEDDED_WORKER=false`): processo proprio,
  `python -m geo_analyzer.worker` (`make worker`), encerrado por SIGINT/SIGTERM.

A rota `POST /analyze` so grava o job como `pending`; quem o processa e o
worker, que o assume com `claim_next_ready` (`FOR UPDATE SKIP LOCKED`), de
modo que dois workers nunca pegam o mesmo job. A mesma fila serve as duas
metades de um job com selecao manual: `pending` para descobrir e `selecting`
com `pages_list` gravado para analisar (CA-006.3).

Encerramento gracioso: o worker para de assumir jobs, espera os que estao em
andamento por ate `SHUTDOWN_GRACE_SECS` e devolve para a fila os que nao
terminaram. O proximo worker os retoma sem baixar de novo as paginas ja
gravadas (CA-014.3).

O mesmo processo roda o agendador da CA-007.4: um laco paralelo que, a cada
`SCHEDULER_INTERVAL_SECS`, enfileira um job para cada agendamento vencido. A
primeira verificacao acontece na subida, e nao cinco minutos depois, porque e
exatamente ela que recupera o horario perdido enquanto o app esteve desligado.

Lease por job, reassuncao de job de worker morto e limite de tentativas sao a
Fase 11 (SPEC-011).
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import os
import signal
import socket
import uuid
from collections.abc import Awaitable, Callable, Sequence
from typing import Protocol

from geo_analyzer.application.use_cases.schedules import RunDueSchedulesUseCase
from geo_analyzer.bootstrap import configure_logging, log_config, open_runtime
from geo_analyzer.domain.entities.job import Job
from geo_analyzer.domain.ports.repositories import JobRepository, WorkerHeartbeats
from geo_analyzer.settings import Settings, load_settings

logger = logging.getLogger("geo_analyzer.worker")  # __name__ vira "__main__" com -m

POLL_INTERVAL_SECS = 2.0
"""Fila vazia: espera isto antes de olhar de novo (ou menos, se acordado)."""
HEARTBEAT_INTERVAL_SECS = 30.0
"""Intervalo do sinal de vida; o worker vira `stale` apos 60s sem sinal."""
SHUTDOWN_GRACE_SECS = 5.0
"""Tempo que um job em andamento tem para terminar quando o worker para."""
SCHEDULER_INTERVAL_SECS = 300.0
"""Intervalo entre verificacoes de agendamento (CA-007.4: a cada 5 minutos)."""
DEAD_WORKER_RETENTION_SECS = 24 * 3600.0
"""Registro de worker morto ha mais que isto e apagado na subida de outro."""


class JobRunner(Protocol):
    async def run(self, job_id: str) -> None: ...


class ScheduleTicker(Protocol):
    """O que o laco do agendador precisa saber fazer (`RunDueSchedulesUseCase`)."""

    async def execute(self) -> Sequence[Job]: ...


class Worker:
    """Laco de consumo da fila com `concurrency` tarefas paralelas."""

    def __init__(
        self,
        *,
        jobs: JobRepository,
        runner: JobRunner,
        heartbeats: WorkerHeartbeats,
        concurrency: int,
        scheduler: ScheduleTicker | None = None,
        worker_id: str | None = None,
        poll_interval: float = POLL_INTERVAL_SECS,
        heartbeat_interval: float = HEARTBEAT_INTERVAL_SECS,
        shutdown_grace: float = SHUTDOWN_GRACE_SECS,
        scheduler_interval: float = SCHEDULER_INTERVAL_SECS,
    ) -> None:
        self._jobs = jobs
        self._runner = runner
        self._heartbeats = heartbeats
        self._scheduler = scheduler
        self._scheduler_interval = scheduler_interval
        self._concurrency = max(1, concurrency)
        self.worker_id = worker_id or default_worker_id()
        self._poll_interval = poll_interval
        self._heartbeat_interval = heartbeat_interval
        self._shutdown_grace = shutdown_grace
        self._stopping = asyncio.Event()
        self._wake = asyncio.Event()
        self.in_flight: set[str] = set()
        self._announced = False

    # ------------------------------------------------------------- controle

    def notify(self) -> None:
        """Ha job novo na fila: acorda quem esta ocioso, sem esperar o poll."""
        self._wake.set()

    def stop(self) -> None:
        """Pede o encerramento gracioso. Idempotente; seguro em handler de sinal."""
        self._stopping.set()
        self._wake.set()

    @property
    def stopping(self) -> bool:
        return self._stopping.is_set()

    # ------------------------------------------------------------- laco

    async def run(self) -> None:
        """Consome a fila ate `stop()`. Nunca levanta por falha de um job ou do banco."""
        if not self._announced:
            await self.announce()
        background = [asyncio.create_task(self._heartbeat_loop(), name="worker-heartbeat")]
        if self._scheduler is not None:
            background.append(asyncio.create_task(self._scheduler_loop(), name="worker-scheduler"))
        consumers = [
            asyncio.create_task(self._consume(), name=f"worker-consumer-{n}")
            for n in range(self._concurrency)
        ]
        try:
            await self._stopping.wait()
        finally:
            self.stop()
            await self._drain(consumers)
            for task in background:
                task.cancel()
            await asyncio.gather(*background, return_exceptions=True)
            await self._safely(self._heartbeats.remove(self.worker_id))
            logger.info("worker %s: encerrado", self.worker_id)

    async def announce(self) -> None:
        """Primeiro sinal de vida, antes de consumir.

        O lifespan chama antes de o app atender: o primeiro `/healthz` ja ve o
        worker embutido como `ok`, sem corrida com a task do laco.
        """
        logger.info(
            "worker %s: iniciado (WORKER_CONCURRENCY=%s)", self.worker_id, self._concurrency
        )
        await self._safely(self._heartbeats.prune(older_than_secs=DEAD_WORKER_RETENTION_SECS))
        await self._safely(self._heartbeats.beat(self.worker_id))
        self._announced = True

    async def process_next(self) -> bool:
        """Assume e processa um job. False com a fila vazia."""
        job = await self._jobs.claim_next_ready()
        if job is None:
            return False
        self.in_flight.add(job.id)
        logger.info("worker %s: assumiu o job %s (%s)", self.worker_id, job.id, job.url)
        try:
            await self._runner.run(job.id)
        except asyncio.CancelledError:
            if await self._safely(self._jobs.return_to_queue(job.id)):
                logger.warning(
                    "worker %s: job %s interrompido pelo encerramento e devolvido para a fila",
                    self.worker_id,
                    job.id,
                )
            raise
        finally:
            self.in_flight.discard(job.id)
        return True

    async def _consume(self) -> None:
        while not self._stopping.is_set():
            try:
                processed = await self.process_next()
            except Exception:  # noqa: BLE001 - banco fora nao derruba o worker
                logger.exception("worker %s: falha ao consultar a fila", self.worker_id)
                processed = False
            if not processed:
                await self._idle()

    async def _idle(self) -> None:
        with contextlib.suppress(TimeoutError):
            await asyncio.wait_for(self._wake.wait(), timeout=self._poll_interval)
        if not self._stopping.is_set():
            self._wake.clear()

    async def _drain(self, consumers: list[asyncio.Task[None]]) -> None:
        """Espera os jobs em andamento; o que passar do prazo volta para a fila."""
        _, late = await asyncio.wait(consumers, timeout=self._shutdown_grace)
        for task in late:
            task.cancel()
        await asyncio.gather(*consumers, return_exceptions=True)

    async def tick_schedules(self) -> int:
        """Enfileira as reanalises vencidas agora; devolve quantas (CA-007.4).

        Publico para que o teste exerca uma verificacao sem esperar o laco, e
        nunca levanta: o agendador e uma conveniencia e nao pode derrubar o
        worker que processa a fila.
        """
        if self._scheduler is None:
            return 0
        created = await self._safely(self._scheduler.execute()) or ()
        if created:
            self.notify()
        return len(created)

    async def _scheduler_loop(self) -> None:
        """Verifica os agendamentos na subida e a cada `scheduler_interval`.

        A verificacao na subida e o nucleo da recuperacao da CA-007.4: o app
        desligado por tres dias volta, encontra o horario vencido e roda uma
        vez, sem esperar o primeiro intervalo e sem acumular as execucoes
        perdidas (quem garante a unica execucao e o reagendamento dentro de
        `claim_due`).
        """
        while not self._stopping.is_set():
            await self.tick_schedules()
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(self._stopping.wait(), timeout=self._scheduler_interval)

    async def _heartbeat_loop(self) -> None:
        while True:
            await asyncio.sleep(self._heartbeat_interval)
            await self._safely(self._heartbeats.beat(self.worker_id))

    async def _safely[T](self, operation: Awaitable[T]) -> T | None:
        try:
            return await operation
        except Exception:  # noqa: BLE001 - heartbeat/limpeza nunca derrubam o worker
            logger.exception("worker %s: operacao auxiliar falhou", self.worker_id)
            return None


def default_worker_id() -> str:
    """`host:pid:sufixo` — unico por processo, legivel no banco."""
    return f"{socket.gethostname()}:{os.getpid()}:{uuid.uuid4().hex[:6]}"


# --------------------------------------------------------------- processo separado


async def serve(settings: Settings, *, install_signals: Callable[[Worker], None]) -> None:
    async with open_runtime(settings) as runtime:
        worker = Worker(
            jobs=runtime.jobs,
            runner=runtime.runner,
            heartbeats=runtime.heartbeats,
            concurrency=settings.WORKER_CONCURRENCY,
            scheduler=RunDueSchedulesUseCase(
                schedules=runtime.schedules,
                jobs=runtime.jobs,
                weight_profile=settings.WEIGHT_PROFILE,
                activity=runtime.activity,
            ),
        )
        install_signals(worker)
        await worker.run()


def _install_signal_handlers(worker: Worker) -> None:
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        loop.add_signal_handler(sig, worker.stop)


def main() -> None:
    settings = load_settings()
    configure_logging(settings)
    log_config(settings, process="worker")
    if settings.RUN_EMBEDDED_WORKER:
        logger.info(
            "RUN_EMBEDDED_WORKER=true: o processo web tambem processa jobs; "
            "este worker separado soma capacidade a ele"
        )
    asyncio.run(serve(settings, install_signals=_install_signal_handlers))


if __name__ == "__main__":
    main()
