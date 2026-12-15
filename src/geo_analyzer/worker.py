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

Enquanto processa, o worker renova o lease do job a cada
`JOB_HEARTBEAT_INTERVAL_SECS` (CA-011.3). Parar de renovar e como ele avisa que
morreu: vencido o prazo, outro worker devolve o job para a fila
(`requeue_expired`). Se a renovacao encontrar outro `lock_token`, o job ja foi
reassumido e este worker aborta o processamento sem tocar no job — continuar
escreveria por cima do trabalho do novo dono.

Encerramento gracioso: o worker para de assumir jobs, espera os que estao em
andamento por ate `SHUTDOWN_GRACE_SECS` e devolve para a fila os que nao
terminaram. O proximo worker os retoma sem baixar de novo as paginas ja
gravadas (CA-014.3).

O mesmo processo roda o agendador da CA-007.4: um laco paralelo que, a cada
`SCHEDULER_INTERVAL_SECS`, enfileira um job para cada agendamento vencido. A
primeira verificacao acontece na subida, e nao cinco minutos depois, porque e
exatamente ela que recupera o horario perdido enquanto o app esteve desligado.

Job que esgota `MAX_JOB_ATTEMPTS` nao volta para a fila: o claim o reprova com
a razao escrita (CA-011.5). Sem isso, um job que derruba o worker o derrubaria
para sempre, uma retomada depois da outra.

Antes de processar, o worker toma um slot de crawl do dominio do job
(`MAX_CONCURRENT_CRAWLS_PER_DOMAIN`, SPEC-012). Sem slot livre, o job espera em
`queued_domain_limit` por `DOMAIN_RETRY_SECS` e o consumidor segue para o
proximo da fila; com slot, ele e renovado junto com o lease e devolvido em
qualquer saida — conclusao, falha, cancelamento ou encerramento (CA-012.3).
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
from geo_analyzer.domain.entities.job import JOB_LEASE_SECS, Job
from geo_analyzer.domain.entities.simulation import SIMULATION_LEASE_SECS
from geo_analyzer.domain.ports.repositories import (
    DomainLocks,
    JobRepository,
    SimulationRepository,
    WorkerHeartbeats,
)
from geo_analyzer.infrastructure.maintenance.cleanup import CleanupReport, MaintenanceScheduler
from geo_analyzer.observability import tracing
from geo_analyzer.settings import Settings, load_settings

logger = logging.getLogger("geo_analyzer.worker")  # __name__ vira "__main__" com -m

POLL_INTERVAL_SECS = 2.0
"""Fila vazia: espera isto antes de olhar de novo (ou menos, se acordado)."""
HEARTBEAT_INTERVAL_SECS = 30.0
"""Intervalo do sinal de vida; o worker vira `stale` apos 60s sem sinal."""
JOB_HEARTBEAT_INTERVAL_SECS = 30.0
"""Intervalo de renovacao do lease do job em andamento (CA-011.3).

Bem menor que `JOB_LEASE_SECS`: uma renovacao perdida por indisponibilidade
momentanea do banco nao pode custar o job, e com 30s para 5 min de lease sao
precisas nove falhas seguidas para isso acontecer.
"""
LEASE_REAP_INTERVAL_SECS = 60.0
"""Intervalo entre varreduras por job de worker morto (CA-011.3)."""
SHUTDOWN_GRACE_SECS = 5.0
"""Tempo que um job em andamento tem para terminar quando o worker para."""
SCHEDULER_INTERVAL_SECS = 300.0
"""Intervalo entre verificacoes de agendamento (CA-007.4: a cada 5 minutos)."""
DOMAIN_RETRY_SECS = 30.0
"""Espera do job que nao conseguiu slot de crawl no dominio (SPEC-012).

Curta de proposito: o slot se solta no fim de *outro* job, e nao em um horario
conhecido, entao o que esta esperando precisa reperguntar. Trinta segundos
custam duas consultas por minuto por job em espera e nao atrasam de forma
perceptivel uma analise que leva minutos.
"""
SIMULATION_LEASE_RENEW_NOTE = SIMULATION_LEASE_SECS
"""Prazo do lease de uma simulacao, renovado pelo mesmo tique de 30s do job.

Referenciado aqui so para deixar explicito que a fila de simulacoes usa o prazo
da SPEC-022 (15 min), e nao o do job: quem grava o vencimento e o repositorio,
com o relogio do banco.
"""

DEAD_WORKER_RETENTION_SECS = 24 * 3600.0
"""Registro de worker morto ha mais que isto e apagado na subida de outro."""
CLEANUP_TICK_INTERVAL_SECS = 300.0
"""Intervalo entre tiques do agendador de limpeza (T-021.5).

O tique nao limpa nada por si: ele pergunta ao `MaintenanceScheduler` o que
venceu. Cinco minutos e o passo mais curto que ainda honra a rotina horaria sem
atraso perceptivel, e custa uma comparacao de relogio quando nada vence.
"""
WEBHOOK_FLUSH_INTERVAL_SECS = 15.0
"""Intervalo entre varreduras da fila de entregas de webhook (CA-016.4).

Curto porque a entrega e uma notificacao: um evento que sai quinze segundos
depois do job ainda e util, e um que sai cinco minutos depois ja nao e. O custo
e uma consulta indexada por `next_retry_at` a cada tique, que nao encontra nada
quando nao ha o que enviar.
"""


class JobRunner(Protocol):
    async def run(self, job_id: str) -> None: ...


class SimulationJobRunner(Protocol):
    """O que o laco de simulacoes precisa saber fazer (`SimulationRunner`)."""

    async def run(self, simulation_id: str) -> None: ...


class ScheduleTicker(Protocol):
    """O que o laco do agendador precisa saber fazer (`RunDueSchedulesUseCase`)."""

    async def execute(self) -> Sequence[Job]: ...


class DeliveryPump(Protocol):
    """O que o laco de webhooks precisa saber fazer (`WebhookDispatcher`)."""

    async def flush(self) -> int: ...


class MaintenanceTicker(Protocol):
    """O que o laco de limpeza precisa saber fazer (`MaintenanceScheduler`)."""

    async def tick(self) -> CleanupReport: ...


class Worker:
    """Laco de consumo da fila com `concurrency` tarefas paralelas."""

    def __init__(
        self,
        *,
        jobs: JobRepository,
        runner: JobRunner,
        heartbeats: WorkerHeartbeats,
        concurrency: int,
        max_attempts: int | None = None,
        domain_locks: DomainLocks | None = None,
        simulations: SimulationRepository | None = None,
        simulation_runner: SimulationJobRunner | None = None,
        max_crawls_per_domain: int = 1,
        domain_retry_secs: float = DOMAIN_RETRY_SECS,
        scheduler: ScheduleTicker | None = None,
        dispatcher: DeliveryPump | None = None,
        maintenance: MaintenanceTicker | None = None,
        worker_id: str | None = None,
        poll_interval: float = POLL_INTERVAL_SECS,
        heartbeat_interval: float = HEARTBEAT_INTERVAL_SECS,
        job_heartbeat_interval: float = JOB_HEARTBEAT_INTERVAL_SECS,
        lease_reap_interval: float = LEASE_REAP_INTERVAL_SECS,
        shutdown_grace: float = SHUTDOWN_GRACE_SECS,
        scheduler_interval: float = SCHEDULER_INTERVAL_SECS,
        webhook_flush_interval: float = WEBHOOK_FLUSH_INTERVAL_SECS,
        cleanup_interval: float = CLEANUP_TICK_INTERVAL_SECS,
    ) -> None:
        self._jobs = jobs
        self._runner = runner
        self._heartbeats = heartbeats
        self._scheduler = scheduler
        self._scheduler_interval = scheduler_interval
        self._dispatcher = dispatcher
        """Entregas de webhook (SPEC-016); None desliga o laco."""
        self._webhook_flush_interval = webhook_flush_interval
        self._maintenance = maintenance
        """Rotinas de limpeza da SPEC-021; None desliga o laco."""
        self._cleanup_interval = cleanup_interval
        self._concurrency = max(1, concurrency)
        self._max_attempts = max_attempts
        """`MAX_JOB_ATTEMPTS`; None desliga o limite (CA-011.5)."""
        self._domain_locks = domain_locks
        """Slots de crawl por dominio; None desliga o limite (SPEC-012)."""
        self._simulations = simulations
        self._simulation_runner = simulation_runner
        """Fila das simulacoes de visibilidade (SPEC-022); None desliga o laco."""
        self._max_crawls_per_domain = max(1, max_crawls_per_domain)
        self._domain_retry_secs = domain_retry_secs
        self.worker_id = worker_id or default_worker_id()
        self._poll_interval = poll_interval
        self._heartbeat_interval = heartbeat_interval
        self._job_heartbeat_interval = job_heartbeat_interval
        self._lease_reap_interval = lease_reap_interval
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
        background = [
            asyncio.create_task(self._heartbeat_loop(), name="worker-heartbeat"),
            asyncio.create_task(self._lease_reaper_loop(), name="worker-lease-reaper"),
        ]
        if self._scheduler is not None:
            background.append(asyncio.create_task(self._scheduler_loop(), name="worker-scheduler"))
        if self._dispatcher is not None:
            background.append(asyncio.create_task(self._webhook_loop(), name="worker-webhooks"))
        if self._maintenance is not None:
            background.append(asyncio.create_task(self._cleanup_loop(), name="worker-cleanup"))
        consumers = [
            asyncio.create_task(self._consume(), name=f"worker-consumer-{n}")
            for n in range(self._concurrency)
        ]
        if self._simulations is not None and self._simulation_runner is not None:
            # Um consumidor so, qualquer que seja `WORKER_CONCURRENCY`: uma
            # simulacao sao dezenas de chamadas de LLM em serie (SPEC-022), e
            # duas em paralelo estourariam o rate limit da chave do usuario sem
            # entregar resultado mais cedo.
            consumers.append(
                asyncio.create_task(self._consume_simulations(), name="worker-simulations")
            )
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
        # Na subida, antes de consumir: e esta varredura que retoma o job
        # interrompido por uma queda de maquina, em que ninguem chegou a
        # devolve-lo para a fila (CA-011.5).
        await self.reap_expired_leases()
        await self.reap_expired_simulation_leases()
        self._announced = True

    async def process_next(self) -> bool:
        """Assume e processa um job. False com a fila vazia.

        O processamento roda em uma task propria para que o heartbeat do job
        possa aborta-lo: perdido o lease, quem manda no job e outro worker, e
        este tem de parar na hora em vez de terminar e gravar por cima.
        """
        job = await self._jobs.claim_next_ready(max_attempts=self._max_attempts)
        if job is None:
            return False
        self.in_flight.add(job.id)
        logger.info("worker %s: assumiu o job %s (%s)", self.worker_id, job.id, job.url)
        if not await self._hold_domain_slot(job):
            # Dominio no limite: o job volta a esperar (CA-012.1) e este
            # consumidor segue para o proximo da fila em vez de ficar parado.
            # O `wait_for_domain_slot` tambem solta o lease: enquanto espera, o
            # job nao esta nas maos de worker nenhum.
            await self._safely(
                self._jobs.wait_for_domain_slot(job.id, retry_after_secs=self._domain_retry_secs)
            )
            logger.info(
                "worker %s: job %s aguardando slot de crawl para %s",
                self.worker_id,
                job.id,
                job.domain,
            )
            self.in_flight.discard(job.id)
            return True
        lost = asyncio.Event()
        work = asyncio.create_task(self._runner.run(job.id), name=f"job-{job.id}")
        lease = asyncio.create_task(self._keep_lease(job, work, lost), name=f"lease-{job.id}")
        try:
            await work
        except asyncio.CancelledError:
            work.cancel()
            await asyncio.gather(work, return_exceptions=True)
            if lost.is_set():
                # Job reassumido por outro worker: nao se devolve para a fila
                # nem se propaga o cancelamento. Mexer nele agora atrapalharia
                # quem o esta processando, e o consumidor segue para o proximo.
                logger.warning(
                    "worker %s: job %s foi reassumido por outro worker; abortado aqui",
                    self.worker_id,
                    job.id,
                )
                return True
            if await self._safely(self._jobs.return_to_queue(job.id)):
                logger.warning(
                    "worker %s: job %s interrompido pelo encerramento e devolvido para a fila",
                    self.worker_id,
                    job.id,
                )
            raise
        finally:
            lease.cancel()
            await asyncio.gather(lease, return_exceptions=True)
            # CA-012.3: o slot do dominio e devolvido em qualquer saida —
            # conclusao, falha, cancelamento ou encerramento do worker. Antes do
            # lease do job, porque e o lock que outro job esta esperando.
            await self._release_domain_slot(job)
            if job.lock_token is not None:
                # Depois de cancelar a renovacao, nunca antes: solto primeiro, o
                # heartbeat seguinte regravaria o lease de um job que este
                # worker ja largou.
                await self._safely(self._jobs.release_lease(job.id, token=job.lock_token))
            self.in_flight.discard(job.id)
        return True

    async def process_next_simulation(self) -> bool:
        """Assume e roda a proxima simulacao. False com a fila vazia (SPEC-022).

        Mesmo desenho do `process_next`: a execucao roda em task propria para
        que o heartbeat possa aborta-la quando o lease passar para outro worker,
        e o encerramento devolve a simulacao para a fila. O que nao existe aqui
        e slot de dominio — a simulacao baixa no maximo cinco paginas e o que
        ela consome de verdade sao chamadas de LLM.
        """
        if self._simulations is None or self._simulation_runner is None:
            return False
        simulation = await self._simulations.claim_next_pending(max_attempts=self._max_attempts)
        if simulation is None:
            return False
        logger.info(
            "worker %s: assumiu a simulacao %s (%s)",
            self.worker_id,
            simulation.id,
            simulation.pending_variant.value,
        )
        lost = asyncio.Event()
        work = asyncio.create_task(
            self._simulation_runner.run(simulation.id), name=f"simulation-{simulation.id}"
        )
        lease = asyncio.create_task(
            self._keep_simulation_lease(simulation.id, simulation.lock_token, work, lost),
            name=f"simulation-lease-{simulation.id}",
        )
        try:
            await work
        except asyncio.CancelledError:
            work.cancel()
            await asyncio.gather(work, return_exceptions=True)
            if lost.is_set():
                logger.warning(
                    "worker %s: simulacao %s foi reassumida por outro worker; abortada aqui",
                    self.worker_id,
                    simulation.id,
                )
                return True
            if await self._safely(self._simulations.return_to_queue(simulation.id)):
                logger.warning(
                    "worker %s: simulacao %s interrompida pelo encerramento e devolvida",
                    self.worker_id,
                    simulation.id,
                )
            raise
        finally:
            lease.cancel()
            await asyncio.gather(lease, return_exceptions=True)
            if simulation.lock_token is not None:
                await self._safely(
                    self._simulations.release_lease(simulation.id, token=simulation.lock_token)
                )
        return True

    async def reap_expired_simulation_leases(self) -> int:
        """Devolve a fila as simulacoes de worker morto; quantas voltaram."""
        if self._simulations is None:
            return 0
        requeued = await self._safely(self._simulations.requeue_expired()) or 0
        if requeued:
            logger.warning(
                "worker %s: %s simulacao(oes) com lease vencido devolvidas para a fila",
                self.worker_id,
                requeued,
            )
            self.notify()
        return requeued

    async def _keep_simulation_lease(
        self,
        simulation_id: str,
        token: str | None,
        work: asyncio.Task[None],
        lost: asyncio.Event,
    ) -> None:
        """Renova o lease da simulacao; aborta se ele passou para outro worker."""
        if token is None or self._simulations is None:
            return
        while True:
            await asyncio.sleep(self._job_heartbeat_interval)
            try:
                alive = await self._simulations.renew_lease(simulation_id, token=token)
            except Exception:  # noqa: BLE001 - banco fora nao tira a simulacao do worker
                logger.exception(
                    "worker %s: falha ao renovar o lease da simulacao %s",
                    self.worker_id,
                    simulation_id,
                )
                continue
            if alive:
                continue
            if work.done():
                return
            # Lease recusado tambem acontece quando a simulacao **concluiu**
            # entre duas renovacoes: ao terminar ela solta o proprio lease.
            # Abortar ai cancelaria a finalizacao e anunciaria uma reassuncao
            # que nao houve.
            terminada = await self._safely(self._simulations.get(simulation_id))
            if terminada is not None and terminada.status.is_terminal:
                return
            lost.set()
            work.cancel()
            return

    async def _consume_simulations(self) -> None:
        while not self._stopping.is_set():
            try:
                processed = await self.process_next_simulation()
            except Exception:  # noqa: BLE001 - banco fora nao derruba o worker
                logger.exception(
                    "worker %s: falha ao consultar a fila de simulacoes", self.worker_id
                )
                processed = False
            if not processed:
                await self._idle()

    async def _hold_domain_slot(self, job: Job) -> bool:
        """Toma um slot de crawl do dominio do job (CA-012.1).

        True quando o limite esta desligado ou o job nao tem host: sem slot a
        tomar, nao ha fila de dominio. Falha de banco conta como "sem slot" — o
        job espera 30s e tenta de novo, que e mais seguro do que crawlear sem
        saber quantos workers estao no mesmo site.
        """
        if self._domain_locks is None or not job.domain:
            return True
        return bool(
            await self._safely(
                self._domain_locks.acquire(
                    job.domain,
                    job_id=job.id,
                    slots=self._max_crawls_per_domain,
                    ttl_secs=JOB_LEASE_SECS,
                )
            )
        )

    async def _release_domain_slot(self, job: Job) -> None:
        if self._domain_locks is None or not job.domain:
            return
        await self._safely(self._domain_locks.release(job.domain, job_id=job.id))

    async def _keep_lease(self, job: Job, work: asyncio.Task[None], lost: asyncio.Event) -> None:
        """Renova o lease do job enquanto ele roda; aborta se o perdeu (CA-011.3).

        Falha de banco nao aborta nada: a renovacao seguinte tenta de novo, e so
        o silencio ate o fim do prazo entrega o job a outro worker. O que aborta
        e a resposta clara de que o lease agora e de outra assuncao.
        """
        if job.lock_token is None:
            return
        while True:
            await asyncio.sleep(self._job_heartbeat_interval)
            # O slot do dominio vence junto com o lease do job e e renovado
            # pelo mesmo tique (CA-012.3): um crawl mais longo que o prazo
            # continua dono do slot, e o worker que morre para de renovar os
            # dois de uma vez.
            if self._domain_locks is not None and job.domain:
                await self._safely(
                    self._domain_locks.renew(job.domain, job_id=job.id, ttl_secs=JOB_LEASE_SECS)
                )
            try:
                alive = await self._jobs.renew_lease(job.id, token=job.lock_token)
            except Exception:  # noqa: BLE001 - banco fora nao tira o job do worker
                logger.exception(
                    "worker %s: falha ao renovar o lease do job %s", self.worker_id, job.id
                )
                continue
            if alive:
                continue
            # Lease recusado tem duas causas, e so uma delas e perda do job: o
            # job pode ter *concluido* entre a ultima renovacao e esta, e ao
            # concluir ele solta o proprio lease. Abortar ai cancelaria a
            # finalizacao do job e anunciaria uma reassuncao que nao houve.
            if work.done():
                return
            terminado = await self._safely(self._jobs.get(job.id))
            if terminado is not None and terminado.status.is_terminal:
                return
            lost.set()
            work.cancel()
            return

    async def reap_expired_leases(self) -> int:
        """Devolve para a fila os jobs de workers mortos; quantos voltaram.

        Publico para que o teste exerca uma varredura sem esperar o laco. Nunca
        levanta: a varredura e manutencao da fila e nao pode derrubar o worker.
        """
        requeued = await self._safely(self._jobs.requeue_expired()) or 0
        if requeued:
            logger.warning(
                "worker %s: %s job(s) com lease vencido devolvidos para a fila",
                self.worker_id,
                requeued,
            )
            self.notify()
        return requeued

    async def _lease_reaper_loop(self) -> None:
        while not self._stopping.is_set():
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(self._stopping.wait(), timeout=self._lease_reap_interval)
            if self._stopping.is_set():
                return
            await self.reap_expired_leases()
            await self.reap_expired_simulation_leases()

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

    async def flush_webhooks(self) -> int:
        """Envia as entregas de webhook vencidas; quantas foram tentadas.

        Publico para que o teste exerca uma varredura sem esperar o laco, e
        nunca levanta: notificacao e efeito colateral e nao pode derrubar o
        worker que processa a fila.
        """
        if self._dispatcher is None:
            return 0
        return await self._safely(self._dispatcher.flush()) or 0

    async def run_cleanup(self) -> CleanupReport:
        """Roda as rotinas de limpeza vencidas agora; o que saiu (CA-021.5).

        Publico para que o teste exerca uma passada sem esperar o laco, e nunca
        levanta: a limpeza e manutencao e nao pode derrubar o worker que
        processa a fila.
        """
        if self._maintenance is None:
            return CleanupReport()
        report = await self._safely(self._maintenance.tick()) or CleanupReport()
        if report.total:
            logger.info(report.summary())
        return report

    async def _cleanup_loop(self) -> None:
        """Verifica as rotinas vencidas na subida e a cada `cleanup_interval`.

        Na subida pelo mesmo motivo do agendador: um app que fica dias
        desligado volta com meses de cache vencido na tabela, e esperar o
        primeiro intervalo so adiaria a limpeza que ele mais precisa.
        """
        while not self._stopping.is_set():
            await self.run_cleanup()
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(self._stopping.wait(), timeout=self._cleanup_interval)

    async def _webhook_loop(self) -> None:
        """Varre a fila de entregas na subida e a cada `webhook_flush_interval`.

        A varredura na subida e o que faz os reenvios da CA-016.4 sobreviverem a
        um restart: a entrega marcada para daqui a 30 minutos esta no banco, e
        nao em um `asyncio.sleep` que morreu com o processo anterior.
        """
        while not self._stopping.is_set():
            await self.flush_webhooks()
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(self._stopping.wait(), timeout=self._webhook_flush_interval)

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
        tracing.configure_tracing(settings, engine=runtime.engine)
        worker = Worker(
            jobs=runtime.jobs,
            runner=runtime.runner,
            heartbeats=runtime.heartbeats,
            concurrency=settings.WORKER_CONCURRENCY,
            max_attempts=settings.MAX_JOB_ATTEMPTS,
            domain_locks=runtime.domain_locks,
            max_crawls_per_domain=settings.MAX_CONCURRENT_CRAWLS_PER_DOMAIN,
            scheduler=RunDueSchedulesUseCase(
                schedules=runtime.schedules,
                jobs=runtime.jobs,
                weight_profile=settings.WEIGHT_PROFILE,
                activity=runtime.activity,
            ),
            dispatcher=runtime.dispatcher,
            maintenance=MaintenanceScheduler(runtime.session_factory, settings=settings),
            simulations=runtime.simulations,
            simulation_runner=runtime.simulation_runner,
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
