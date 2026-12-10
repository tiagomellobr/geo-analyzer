"""T-005.8 — worker que consome a fila (CA-005.3).

Sem banco: fila e heartbeats sao dublês em memoria; o runner e um dublê que
segura o job ate o teste liberar, para observar concorrencia e encerramento.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from dataclasses import replace
from datetime import UTC, datetime, timedelta

import pytest

from geo_analyzer.domain.entities.job import Job, JobStatus
from geo_analyzer.worker import ScheduleTicker, Worker
from tests.doubles import InMemoryJobRepository, InMemoryWorkerHeartbeats

BASE = datetime(2026, 12, 7, 12, 0, tzinfo=UTC)
TIMEOUT = 3.0


class GatedRunner:
    """Conclui o job quando `gate` abre; registra pico de jobs simultaneos."""

    def __init__(self, jobs: InMemoryJobRepository) -> None:
        self._jobs = jobs
        self.gate = asyncio.Event()
        self.started: list[str] = []
        self.cancelled: list[str] = []
        self.running = 0
        self.peak = 0

    async def run(self, job_id: str) -> None:
        self.started.append(job_id)
        self.running += 1
        self.peak = max(self.peak, self.running)
        try:
            await self.gate.wait()
            job = await self._jobs.get(job_id)
            assert job is not None
            await self._jobs.save(replace(job, status=JobStatus.COMPLETED))
        except asyncio.CancelledError:
            self.cancelled.append(job_id)
            raise
        finally:
            self.running -= 1


async def _enqueue(jobs: InMemoryJobRepository, count: int) -> list[str]:
    ids = [f"j{n}" for n in range(count)]
    for n, job_id in enumerate(ids):
        await jobs.add(
            Job(id=job_id, url=f"https://site.com/{n}", created_at=BASE + timedelta(seconds=n))
        )
    return ids


async def _until(condition: Callable[[], bool]) -> None:
    async def wait() -> None:
        while not condition():
            await asyncio.sleep(0.005)

    await asyncio.wait_for(wait(), timeout=TIMEOUT)


def _worker(
    jobs: InMemoryJobRepository,
    runner: GatedRunner,
    heartbeats: InMemoryWorkerHeartbeats | None = None,
    scheduler: ScheduleTicker | None = None,
    **kwargs: float,
) -> Worker:
    options: dict[str, float] = {
        "concurrency": 1,
        "poll_interval": 0.01,
        "heartbeat_interval": 30.0,
        "shutdown_grace": 1.0,
        "scheduler_interval": 30.0,
    }
    options.update(kwargs)
    return Worker(
        jobs=jobs,
        runner=runner,
        heartbeats=heartbeats or InMemoryWorkerHeartbeats(),
        worker_id="teste:1:abc",
        concurrency=int(options.pop("concurrency")),
        scheduler=scheduler,
        **options,
    )


# ------------------------------------------------------------------ fila


async def test_fila_vazia_nao_processa_nada() -> None:
    jobs = InMemoryJobRepository()
    runner = GatedRunner(jobs)

    assert await _worker(jobs, runner).process_next() is False
    assert runner.started == []


async def test_assume_o_mais_antigo_e_conta_a_tentativa() -> None:
    jobs = InMemoryJobRepository()
    await jobs.add(Job(id="novo", url="https://a.com/", created_at=BASE + timedelta(minutes=1)))
    await jobs.add(Job(id="velho", url="https://b.com/", created_at=BASE))
    runner = GatedRunner(jobs)
    runner.gate.set()

    assert await _worker(jobs, runner).process_next() is True

    assert runner.started == ["velho"]
    assert jobs.jobs["velho"].attempts == 1
    assert jobs.jobs["velho"].status is JobStatus.COMPLETED
    assert jobs.jobs["novo"].status is JobStatus.PENDING


async def test_job_ja_assumido_nao_e_pego_de_novo() -> None:
    """Dois workers na mesma fila: cada job vai para um so."""
    jobs = InMemoryJobRepository()
    await _enqueue(jobs, 1)

    primeiro = await jobs.claim_next_ready()
    segundo = await jobs.claim_next_ready()

    assert primeiro is not None
    assert segundo is None


# ----------------------------------------------------------- concorrencia


@pytest.mark.parametrize(("concorrencia", "esperado"), [(4, 4), (2, 2), (1, 1)])
async def test_worker_concurrency_limita_jobs_simultaneos(concorrencia: int, esperado: int) -> None:
    """CA-011.4 / WORKER_CONCURRENCY: N tarefas por processo."""
    jobs = InMemoryJobRepository()
    ids = await _enqueue(jobs, 4)
    runner = GatedRunner(jobs)
    worker = _worker(jobs, runner, concurrency=concorrencia)

    task = asyncio.create_task(worker.run())
    await _until(lambda: runner.running == esperado)
    await asyncio.sleep(0.05)  # da tempo de um consumidor a mais aparecer, se houvesse
    assert runner.peak == esperado

    runner.gate.set()
    await _until(lambda: all(jobs.jobs[i].status is JobStatus.COMPLETED for i in ids))
    worker.stop()
    await asyncio.wait_for(task, timeout=TIMEOUT)
    assert sorted(runner.started) == ids


async def test_notify_acorda_o_worker_ocioso_sem_esperar_o_poll() -> None:
    """A rota acorda o worker embutido: o job nao espera o intervalo de poll."""
    jobs = InMemoryJobRepository()
    runner = GatedRunner(jobs)
    runner.gate.set()
    worker = _worker(jobs, runner, poll_interval=60.0)

    task = asyncio.create_task(worker.run())
    await asyncio.sleep(0.05)  # worker ja esta ocioso, dormindo 60s
    await _enqueue(jobs, 1)
    worker.notify()

    await _until(lambda: runner.started == ["j0"])
    worker.stop()
    await asyncio.wait_for(task, timeout=TIMEOUT)


async def test_falha_ao_consultar_a_fila_nao_derruba_o_worker() -> None:
    jobs = InMemoryJobRepository()
    await _enqueue(jobs, 1)
    runner = GatedRunner(jobs)
    runner.gate.set()
    original = jobs.claim_next_ready
    falhas = 0

    async def instavel() -> Job | None:
        nonlocal falhas
        if falhas < 2:
            falhas += 1
            raise ConnectionError("banco fora")
        return await original()

    jobs.claim_next_ready = instavel  # type: ignore[method-assign]
    worker = _worker(jobs, runner)

    task = asyncio.create_task(worker.run())
    await _until(lambda: runner.started == ["j0"])
    worker.stop()
    await asyncio.wait_for(task, timeout=TIMEOUT)
    assert falhas == 2


# ------------------------------------------------------------ encerramento


async def test_stop_espera_o_job_que_termina_dentro_do_prazo() -> None:
    jobs = InMemoryJobRepository()
    await _enqueue(jobs, 1)
    runner = GatedRunner(jobs)
    worker = _worker(jobs, runner, shutdown_grace=2.0)

    task = asyncio.create_task(worker.run())
    await _until(lambda: runner.running == 1)
    worker.stop()
    await asyncio.sleep(0.05)
    runner.gate.set()  # termina dentro do prazo
    await asyncio.wait_for(task, timeout=TIMEOUT)

    assert jobs.jobs["j0"].status is JobStatus.COMPLETED
    assert runner.cancelled == []


async def test_job_que_passa_do_prazo_volta_para_a_fila() -> None:
    """Encerramento gracioso: o job interrompido e retomado pelo proximo worker."""
    jobs = InMemoryJobRepository()
    await _enqueue(jobs, 1)
    runner = GatedRunner(jobs)  # gate nunca abre
    worker = _worker(jobs, runner, shutdown_grace=0.05)

    task = asyncio.create_task(worker.run())
    await _until(lambda: runner.running == 1)
    worker.stop()
    await asyncio.wait_for(task, timeout=TIMEOUT)

    assert runner.cancelled == ["j0"]
    assert jobs.jobs["j0"].status is JobStatus.PENDING
    assert worker.in_flight == set()

    # o proximo worker o retoma
    seguinte = GatedRunner(jobs)
    seguinte.gate.set()
    assert await _worker(jobs, seguinte).process_next() is True
    assert jobs.jobs["j0"].status is JobStatus.COMPLETED
    assert jobs.jobs["j0"].attempts == 2


async def test_stop_e_idempotente_e_para_worker_ocioso_na_hora() -> None:
    jobs = InMemoryJobRepository()
    worker = _worker(jobs, GatedRunner(jobs), poll_interval=60.0)

    task = asyncio.create_task(worker.run())
    await asyncio.sleep(0.02)
    worker.stop()
    worker.stop()
    await asyncio.wait_for(task, timeout=1.0)
    assert worker.stopping


async def test_cancelar_a_task_do_worker_tambem_encerra_limpo() -> None:
    """Lifespan derrubado a forca: a task cancelada ainda devolve o job e se despede."""
    jobs = InMemoryJobRepository()
    await _enqueue(jobs, 1)
    runner = GatedRunner(jobs)
    heartbeats = InMemoryWorkerHeartbeats()
    worker = _worker(jobs, runner, heartbeats, shutdown_grace=0.05)

    task = asyncio.create_task(worker.run())
    await _until(lambda: runner.running == 1)
    task.cancel()
    await asyncio.gather(task, return_exceptions=True)

    assert jobs.jobs["j0"].status is JobStatus.PENDING
    assert heartbeats.seen == {}


# --------------------------------------------------------------- heartbeat


async def test_heartbeat_ao_anunciar_periodico_e_removido_no_fim() -> None:
    jobs = InMemoryJobRepository()
    heartbeats = InMemoryWorkerHeartbeats()
    worker = _worker(jobs, GatedRunner(jobs), heartbeats, heartbeat_interval=0.01)

    await worker.announce()
    assert heartbeats.seen == {"teste:1:abc": 0.0}

    task = asyncio.create_task(worker.run())
    await _until(lambda: len(heartbeats.beats) >= 3)
    worker.stop()
    await asyncio.wait_for(task, timeout=TIMEOUT)

    assert set(heartbeats.beats) == {"teste:1:abc"}
    assert heartbeats.seen == {}, "encerramento limpo apaga o proprio registro"


async def test_anunciar_apaga_registros_de_workers_mortos_ha_um_dia() -> None:
    jobs = InMemoryJobRepository()
    heartbeats = InMemoryWorkerHeartbeats()
    heartbeats.seen["morto"] = 0.0
    heartbeats.now = 2 * 24 * 3600.0

    await _worker(jobs, GatedRunner(jobs), heartbeats).announce()

    assert "morto" not in heartbeats.seen
    assert "teste:1:abc" in heartbeats.seen


async def test_falha_no_heartbeat_nao_derruba_o_worker() -> None:
    jobs = InMemoryJobRepository()
    await _enqueue(jobs, 1)
    runner = GatedRunner(jobs)
    runner.gate.set()
    heartbeats = InMemoryWorkerHeartbeats()

    async def quebrado(worker_id: str) -> None:
        raise ConnectionError("banco fora")

    heartbeats.beat = quebrado  # type: ignore[method-assign]
    worker = _worker(jobs, runner, heartbeats, heartbeat_interval=0.01)

    task = asyncio.create_task(worker.run())
    await _until(lambda: runner.started == ["j0"])
    worker.stop()
    await asyncio.wait_for(task, timeout=TIMEOUT)


# ------------------------------------------------------------------ agendador (CA-007.4)


class SpyScheduler:
    """`ScheduleTicker` que conta verificacoes e devolve jobs combinados."""

    def __init__(self, *, created: list[Job] | None = None, falha: bool = False) -> None:
        self.ticks = 0
        self._created = created or []
        self._falha = falha

    async def execute(self) -> list[Job]:
        self.ticks += 1
        if self._falha:
            raise ConnectionError("banco fora")
        return self._created


async def test_sem_agendador_a_verificacao_nao_faz_nada() -> None:
    jobs = InMemoryJobRepository()
    assert await _worker(jobs, GatedRunner(jobs)).tick_schedules() == 0


async def test_verificacao_enfileira_as_reanalises_vencidas() -> None:
    jobs = InMemoryJobRepository()
    agendado = Job(id="agendado", url="https://site.com/", created_at=BASE)
    scheduler = SpyScheduler(created=[agendado])

    assert await _worker(jobs, GatedRunner(jobs), scheduler=scheduler).tick_schedules() == 1
    assert scheduler.ticks == 1


async def test_job_criado_pelo_agendador_acorda_quem_esta_ocioso() -> None:
    """Sem o `notify`, a reanalise esperaria o proximo poll da fila."""
    jobs = InMemoryJobRepository()
    runner = GatedRunner(jobs)
    runner.gate.set()
    await _enqueue(jobs, 1)
    scheduler = SpyScheduler(created=[Job(id="agendado", url="https://site.com/")])
    worker = _worker(jobs, runner, scheduler=scheduler, poll_interval=30.0)

    await worker.tick_schedules()

    assert await worker.process_next() is True


async def test_falha_do_agendador_nao_derruba_o_worker() -> None:
    """O agendador e conveniencia; a fila e o trabalho."""
    jobs = InMemoryJobRepository()
    await _enqueue(jobs, 1)
    runner = GatedRunner(jobs)
    runner.gate.set()
    scheduler = SpyScheduler(falha=True)
    worker = _worker(jobs, runner, scheduler=scheduler, scheduler_interval=0.01)

    task = asyncio.create_task(worker.run())
    await _until(lambda: runner.started == ["j0"])
    await _until(lambda: scheduler.ticks >= 1)
    worker.stop()
    await asyncio.wait_for(task, timeout=TIMEOUT)


async def test_o_laco_verifica_na_subida_e_nao_so_depois_do_intervalo() -> None:
    """CA-007.4: e a verificacao da subida que recupera o horario perdido."""
    jobs = InMemoryJobRepository()
    runner = GatedRunner(jobs)
    scheduler = SpyScheduler()
    worker = _worker(jobs, runner, scheduler=scheduler, scheduler_interval=3600.0)

    task = asyncio.create_task(worker.run())
    await _until(lambda: scheduler.ticks >= 1)
    worker.stop()
    await asyncio.wait_for(task, timeout=TIMEOUT)

    assert scheduler.ticks == 1


async def test_o_laco_repete_a_verificacao_no_intervalo() -> None:
    jobs = InMemoryJobRepository()
    runner = GatedRunner(jobs)
    scheduler = SpyScheduler()
    worker = _worker(jobs, runner, scheduler=scheduler, scheduler_interval=0.01)

    task = asyncio.create_task(worker.run())
    await _until(lambda: scheduler.ticks >= 3)
    worker.stop()
    await asyncio.wait_for(task, timeout=TIMEOUT)


async def test_encerramento_para_o_laco_do_agendador() -> None:
    jobs = InMemoryJobRepository()
    runner = GatedRunner(jobs)
    scheduler = SpyScheduler()
    worker = _worker(jobs, runner, scheduler=scheduler, scheduler_interval=0.01)

    task = asyncio.create_task(worker.run())
    await _until(lambda: scheduler.ticks >= 1)
    worker.stop()
    await asyncio.wait_for(task, timeout=TIMEOUT)

    parado = scheduler.ticks
    await asyncio.sleep(0.05)
    assert scheduler.ticks == parado
