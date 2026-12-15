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
from geo_analyzer.domain.entities.simulation import SimulationStatus
from geo_analyzer.worker import DeliveryPump, ScheduleTicker, Worker
from tests.doubles import (
    InMemoryDomainLocks,
    InMemoryJobRepository,
    InMemorySimulationRepository,
    InMemoryWorkerHeartbeats,
    simulation_fixture,
)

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
    domain_locks: InMemoryDomainLocks | None = None,
    dispatcher: DeliveryPump | None = None,
    **kwargs: float,
) -> Worker:
    options: dict[str, float] = {
        "concurrency": 1,
        "poll_interval": 0.01,
        "heartbeat_interval": 30.0,
        "job_heartbeat_interval": 30.0,
        "lease_reap_interval": 30.0,
        "shutdown_grace": 1.0,
        "scheduler_interval": 30.0,
        "webhook_flush_interval": 30.0,
    }
    options.update(kwargs)
    max_attempts = options.pop("max_attempts", None)
    return Worker(
        jobs=jobs,
        runner=runner,
        heartbeats=heartbeats or InMemoryWorkerHeartbeats(),
        worker_id="teste:1:abc",
        concurrency=int(options.pop("concurrency")),
        max_attempts=int(max_attempts) if max_attempts is not None else None,
        domain_locks=domain_locks,
        max_crawls_per_domain=int(options.pop("max_crawls_per_domain", 1)),
        scheduler=scheduler,
        dispatcher=dispatcher,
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

    async def instavel(*, max_attempts: int | None = None) -> Job | None:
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


# ------------------------------------------------------- lease do job (CA-011.3)


async def test_assumir_grava_o_lease_do_job() -> None:
    jobs = InMemoryJobRepository()
    await _enqueue(jobs, 1)
    runner = GatedRunner(jobs)

    worker = _worker(jobs, runner)
    task = asyncio.create_task(worker.run())
    await _until(lambda: runner.running == 1)

    assumido = jobs.jobs["j0"]
    assert assumido.lock_token is not None
    assert assumido.locked_until is not None
    assert assumido.lease_expired(now=datetime.now(UTC)) is False

    runner.gate.set()
    await _until(lambda: jobs.jobs["j0"].status is JobStatus.COMPLETED)
    worker.stop()
    await asyncio.wait_for(task, timeout=TIMEOUT)


async def test_heartbeat_do_job_renova_o_lease_enquanto_ele_roda() -> None:
    jobs = InMemoryJobRepository()
    await _enqueue(jobs, 1)
    runner = GatedRunner(jobs)
    worker = _worker(jobs, runner, job_heartbeat_interval=0.01)

    task = asyncio.create_task(worker.run())
    await _until(lambda: len(jobs.renewals) >= 3)

    assert set(jobs.renewals) == {"j0"}
    runner.gate.set()
    worker.stop()
    await asyncio.wait_for(task, timeout=TIMEOUT)


async def test_lease_e_solto_ao_fim_do_processamento() -> None:
    """Sem soltar, a segunda metade do job esperaria o lease vencer para rodar."""
    jobs = InMemoryJobRepository()
    await jobs.add(Job(id="j0", url="https://site.com/", created_at=BASE))
    runner = GatedRunner(jobs)
    runner.gate.set()

    assert await _worker(jobs, runner).process_next() is True

    assert jobs.jobs["j0"].lock_token is None
    assert jobs.jobs["j0"].locked_until is None


async def test_token_divergente_aborta_o_processamento_sem_tocar_no_job() -> None:
    """CA-011.3: o job agora e de outro worker; mexer nele atrapalharia o dono."""
    jobs = InMemoryJobRepository()
    await _enqueue(jobs, 1)
    runner = GatedRunner(jobs)  # gate nunca abre: so o lease perdido o interrompe
    worker = _worker(jobs, runner, job_heartbeat_interval=0.01)

    task = asyncio.create_task(worker.run())
    await _until(lambda: runner.running == 1)
    # outro worker reassume: o token muda no banco
    roubado = replace(jobs.jobs["j0"], lock_token="de-outro-worker")
    jobs.jobs["j0"] = roubado

    await _until(lambda: runner.cancelled == ["j0"])
    worker.stop()
    await asyncio.wait_for(task, timeout=TIMEOUT)

    atual = jobs.jobs["j0"]
    assert atual.lock_token == "de-outro-worker", "o lease do novo dono ficou intacto"
    assert atual.status is JobStatus.DISCOVERING, "nao foi devolvido para a fila"
    assert worker.in_flight == set()


async def test_lease_perdido_nao_para_o_worker() -> None:
    """Abortado um job, o consumidor segue para o proximo da fila."""
    jobs = InMemoryJobRepository()
    await _enqueue(jobs, 2)
    runner = GatedRunner(jobs)
    worker = _worker(jobs, runner, job_heartbeat_interval=0.01)

    task = asyncio.create_task(worker.run())
    await _until(lambda: runner.running == 1)
    jobs.jobs["j0"] = replace(jobs.jobs["j0"], lock_token="de-outro-worker")
    await _until(lambda: runner.started == ["j0", "j1"])

    runner.gate.set()
    await _until(lambda: jobs.jobs["j1"].status is JobStatus.COMPLETED)
    worker.stop()
    await asyncio.wait_for(task, timeout=TIMEOUT)


async def test_falha_ao_renovar_o_lease_nao_aborta_o_job() -> None:
    """Banco fora por um instante nao pode custar o job: a proxima tenta de novo."""
    jobs = InMemoryJobRepository()
    await _enqueue(jobs, 1)
    runner = GatedRunner(jobs)
    falhas = 0

    async def instavel(job_id: str, *, token: str) -> bool:
        nonlocal falhas
        falhas += 1
        raise ConnectionError("banco fora")

    jobs.renew_lease = instavel  # type: ignore[method-assign]
    worker = _worker(jobs, runner, job_heartbeat_interval=0.01)

    task = asyncio.create_task(worker.run())
    await _until(lambda: falhas >= 3)

    assert runner.cancelled == []
    assert runner.running == 1
    runner.gate.set()
    await _until(lambda: jobs.jobs["j0"].status is JobStatus.COMPLETED)
    worker.stop()
    await asyncio.wait_for(task, timeout=TIMEOUT)


# ------------------------------------------- reassuncao de worker morto (CA-011.3)


async def test_varredura_devolve_para_a_fila_o_job_de_worker_morto() -> None:
    jobs = InMemoryJobRepository()
    abandonado = Job(
        id="morto",
        url="https://site.com/",
        status=JobStatus.ANALYZING,
        pages_list=("https://site.com/a",),
        attempts=1,
        created_at=BASE,
        lock_token="worker-que-morreu",
        locked_until=datetime.now(UTC) - timedelta(minutes=1),
    )
    await jobs.add(abandonado)
    runner = GatedRunner(jobs)
    runner.gate.set()
    worker = _worker(jobs, runner)

    assert await worker.reap_expired_leases() == 1

    devolvido = jobs.jobs["morto"]
    assert devolvido.status is JobStatus.SELECTING, "a escolha do usuario continua valendo"
    assert devolvido.lock_token is None
    assert await worker.process_next() is True
    assert jobs.jobs["morto"].attempts == 2


async def test_varredura_nao_toca_em_job_de_worker_vivo() -> None:
    jobs = InMemoryJobRepository()
    await _enqueue(jobs, 1)
    runner = GatedRunner(jobs)
    worker = _worker(jobs, runner)

    task = asyncio.create_task(worker.run())
    await _until(lambda: runner.running == 1)

    assert await worker.reap_expired_leases() == 0
    assert jobs.jobs["j0"].status is JobStatus.DISCOVERING

    runner.gate.set()
    await _until(lambda: jobs.jobs["j0"].status is JobStatus.COMPLETED)
    worker.stop()
    await asyncio.wait_for(task, timeout=TIMEOUT)


async def test_a_subida_retoma_job_interrompido_por_queda_de_maquina() -> None:
    """CA-011.5: ninguem chegou a devolver o job; so o lease vencido o liberta."""
    jobs = InMemoryJobRepository()
    await jobs.add(
        Job(
            id="orfao",
            url="https://site.com/",
            status=JobStatus.DISCOVERING,
            attempts=1,
            created_at=BASE,
            lock_token="worker-que-morreu",
            locked_until=datetime.now(UTC) - timedelta(minutes=10),
        )
    )
    runner = GatedRunner(jobs)
    runner.gate.set()

    await _worker(jobs, runner).announce()

    assert jobs.jobs["orfao"].status is JobStatus.PENDING


async def test_laco_repete_a_varredura_no_intervalo() -> None:
    jobs = InMemoryJobRepository()
    varreduras = 0
    original = jobs.requeue_expired

    async def contando() -> int:
        nonlocal varreduras
        varreduras += 1
        return await original()

    jobs.requeue_expired = contando  # type: ignore[method-assign]
    worker = _worker(jobs, GatedRunner(jobs), lease_reap_interval=0.01)

    task = asyncio.create_task(worker.run())
    await _until(lambda: varreduras >= 3)
    worker.stop()
    await asyncio.wait_for(task, timeout=TIMEOUT)

    parado = varreduras
    await asyncio.sleep(0.05)
    assert varreduras == parado, "o encerramento para o laco"


async def test_falha_na_varredura_nao_derruba_o_worker() -> None:
    jobs = InMemoryJobRepository()
    await _enqueue(jobs, 1)
    runner = GatedRunner(jobs)
    runner.gate.set()

    async def quebrada() -> int:
        raise ConnectionError("banco fora")

    jobs.requeue_expired = quebrada  # type: ignore[method-assign]
    worker = _worker(jobs, runner, lease_reap_interval=0.01)

    task = asyncio.create_task(worker.run())
    await _until(lambda: runner.started == ["j0"])
    worker.stop()
    await asyncio.wait_for(task, timeout=TIMEOUT)


# ------------------------------------------- limite de tentativas (CA-011.5)


async def test_job_que_esgotou_as_tentativas_e_reprovado_e_nao_assumido() -> None:
    jobs = InMemoryJobRepository()
    await jobs.add(Job(id="insistente", url="https://site.com/", attempts=3, created_at=BASE))
    runner = GatedRunner(jobs)
    runner.gate.set()

    assert await _worker(jobs, runner, max_attempts=3).process_next() is False

    reprovado = jobs.jobs["insistente"]
    assert reprovado.status is JobStatus.FAILED
    assert reprovado.error_message is not None
    assert "MAX_JOB_ATTEMPTS" in reprovado.error_message
    assert runner.started == [], "nenhum worker o assumiu de novo"


async def test_job_esgotado_nao_segura_a_fila_atras_dele() -> None:
    """Parar no esgotado deixaria o worker dormindo com jobs bons esperando."""
    jobs = InMemoryJobRepository()
    await jobs.add(Job(id="insistente", url="https://a.com/", attempts=3, created_at=BASE))
    await jobs.add(Job(id="bom", url="https://b.com/", created_at=BASE + timedelta(seconds=1)))
    runner = GatedRunner(jobs)
    runner.gate.set()

    assert await _worker(jobs, runner, max_attempts=3).process_next() is True

    assert runner.started == ["bom"]
    assert jobs.jobs["insistente"].status is JobStatus.FAILED
    assert jobs.jobs["bom"].status is JobStatus.COMPLETED


async def test_sem_limite_configurado_o_job_e_sempre_reassumido() -> None:
    jobs = InMemoryJobRepository()
    await jobs.add(Job(id="veterano", url="https://a.com/", attempts=99, created_at=BASE))
    runner = GatedRunner(jobs)
    runner.gate.set()

    assert await _worker(jobs, runner).process_next() is True

    assert jobs.jobs["veterano"].attempts == 100
    assert jobs.jobs["veterano"].status is JobStatus.COMPLETED


async def test_lease_recusado_por_job_ja_concluido_nao_e_reassuncao() -> None:
    """O job solta o proprio lease ao concluir; isso nao e perda do job.

    Entre a conclusao e o fim da task do runner, a renovacao seguinte e recusada
    — e abortar ali cancelaria a finalizacao e anunciaria uma reassuncao que
    ninguem fez.
    """
    jobs = InMemoryJobRepository()
    await _enqueue(jobs, 1)

    class ConcluiEDemora:
        """Conclui o job (soltando o lease) e so depois termina de arrumar a casa."""

        def __init__(self) -> None:
            self.cancelled: list[str] = []
            self.finalizou = asyncio.Event()

        async def run(self, job_id: str) -> None:
            job = await jobs.get(job_id)
            assert job is not None
            await jobs.save(replace(job, status=JobStatus.COMPLETED).lease_released())
            try:
                await asyncio.sleep(0.2)  # limpeza do fetcher, no job real
                self.finalizou.set()
            except asyncio.CancelledError:
                self.cancelled.append(job_id)
                raise

    runner = ConcluiEDemora()
    worker = _worker(jobs, runner, job_heartbeat_interval=0.01)  # type: ignore[arg-type]

    assert await worker.process_next() is True

    assert runner.finalizou.is_set()
    assert runner.cancelled == []
    assert jobs.jobs["j0"].status is JobStatus.COMPLETED


# ------------------------------------------------- SPEC-012: slots de crawl


async def _one(jobs: InMemoryJobRepository, job_id: str, url: str) -> None:
    await jobs.add(Job(id=job_id, url=url, created_at=BASE))


async def test_sem_slot_no_dominio_o_job_espera_em_queued_domain_limit() -> None:
    """CA-012.1 — o excedente do dominio nao crawleia: ele espera."""
    jobs = InMemoryJobRepository()
    locks = InMemoryDomainLocks()
    await locks.acquire("site.com", job_id="outro", slots=1, ttl_secs=300)
    await _one(jobs, "j1", "https://site.com/")
    runner = GatedRunner(jobs)
    runner.gate.set()

    # True: o consumidor tratou o job e segue para o proximo, em vez de dormir.
    assert await _worker(jobs, runner, domain_locks=locks, domain_retry_secs=30).process_next()

    esperando = jobs.jobs["j1"]
    assert esperando.status is JobStatus.QUEUED_DOMAIN_LIMIT
    assert runner.started == []
    assert esperando.locked_until is not None
    assert esperando.locked_until > datetime.now(UTC)
    assert esperando.lock_token is None
    assert esperando.domain_wait_message == "Aguardando slot de crawl para site.com..."


async def test_espera_por_slot_nao_gasta_tentativa() -> None:
    """CA-011.5 x CA-012.1: dominio ocupado nao pode reprovar job que nao rodou."""
    jobs = InMemoryJobRepository()
    locks = InMemoryDomainLocks()
    await locks.acquire("site.com", job_id="outro", slots=1, ttl_secs=300)
    await _one(jobs, "j1", "https://site.com/")
    worker = _worker(jobs, GatedRunner(jobs), domain_locks=locks, max_attempts=3)

    for _ in range(5):
        await worker.process_next()
        jobs.jobs["j1"] = replace(jobs.jobs["j1"], locked_until=None)

    assert jobs.jobs["j1"].attempts == 0
    assert jobs.jobs["j1"].status is JobStatus.QUEUED_DOMAIN_LIMIT


async def test_dois_jobs_do_mesmo_dominio_nao_crawleiam_juntos() -> None:
    """CA-012.1 — com o default 1, o segundo job do dominio espera o primeiro."""
    jobs = InMemoryJobRepository()
    locks = InMemoryDomainLocks()
    await jobs.add(Job(id="j1", url="https://site.com/a", created_at=BASE))
    await jobs.add(Job(id="j2", url="https://site.com/b", created_at=BASE + timedelta(seconds=1)))
    runner = GatedRunner(jobs)
    worker = _worker(jobs, runner, domain_locks=locks, concurrency=2)

    primeiro = asyncio.create_task(worker.process_next())
    await _until(lambda: runner.started == ["j1"])
    assert await worker.process_next() is True  # j2: sem slot

    assert jobs.jobs["j2"].status is JobStatus.QUEUED_DOMAIN_LIMIT
    assert runner.peak == 1
    runner.gate.set()
    await primeiro
    # CA-012.3: terminado o primeiro, o slot volta e o segundo pode entrar.
    assert await locks.holders("site.com") == []


async def test_dominios_diferentes_nao_esperam_um_pelo_outro() -> None:
    jobs = InMemoryJobRepository()
    locks = InMemoryDomainLocks()
    await locks.acquire("outro.com", job_id="alheio", slots=1, ttl_secs=300)
    await _one(jobs, "j1", "https://site.com/")
    runner = GatedRunner(jobs)
    runner.gate.set()

    assert await _worker(jobs, runner, domain_locks=locks).process_next() is True

    assert runner.started == ["j1"]
    assert jobs.jobs["j1"].status is JobStatus.COMPLETED


async def test_limite_maior_que_um_libera_o_segundo_job() -> None:
    """CA-012.1 — `MAX_CONCURRENT_CRAWLS_PER_DOMAIN=2` deixa dois jobs juntos."""
    jobs = InMemoryJobRepository()
    locks = InMemoryDomainLocks()
    await jobs.add(Job(id="j1", url="https://site.com/a", created_at=BASE))
    await jobs.add(Job(id="j2", url="https://site.com/b", created_at=BASE + timedelta(seconds=1)))
    await jobs.add(Job(id="j3", url="https://site.com/c", created_at=BASE + timedelta(seconds=2)))
    runner = GatedRunner(jobs)
    worker = _worker(jobs, runner, domain_locks=locks, concurrency=3, max_crawls_per_domain=2)

    tarefas = [asyncio.create_task(worker.process_next()) for _ in range(2)]
    await _until(lambda: len(runner.started) == 2)
    assert await worker.process_next() is True  # j3 nao cabe

    assert runner.peak == 2
    assert jobs.jobs["j3"].status is JobStatus.QUEUED_DOMAIN_LIMIT
    runner.gate.set()
    await asyncio.gather(*tarefas)


async def test_slot_e_devolvido_quando_o_job_falha() -> None:
    """CA-012.3 — falha tambem libera o slot; so o vencimento seria tarde demais."""
    jobs = InMemoryJobRepository()
    locks = InMemoryDomainLocks()
    await _one(jobs, "j1", "https://site.com/")

    class Explode:
        async def run(self, job_id: str) -> None:
            raise RuntimeError("falhou no meio do crawl")

    worker = _worker(jobs, Explode(), domain_locks=locks)  # type: ignore[arg-type]
    with pytest.raises(RuntimeError):
        await worker.process_next()

    assert await locks.holders("site.com") == []
    assert locks.releases == [("site.com", "j1")]


async def test_slot_e_devolvido_quando_o_worker_encerra() -> None:
    """CA-012.3 — encerramento gracioso nao deixa o dominio travado."""
    jobs = InMemoryJobRepository()
    locks = InMemoryDomainLocks()
    await _one(jobs, "j1", "https://site.com/")
    runner = GatedRunner(jobs)
    worker = _worker(jobs, runner, domain_locks=locks, shutdown_grace=0.05)

    laco = asyncio.create_task(worker.run())
    await _until(lambda: runner.started == ["j1"])
    worker.stop()
    await asyncio.wait_for(laco, timeout=TIMEOUT)

    assert await locks.holders("site.com") == []
    assert jobs.jobs["j1"].status is JobStatus.PENDING


async def test_slot_vencido_e_tomado_pelo_proximo_job() -> None:
    """CA-012.3 — sem vencimento, um worker morto travaria o dominio para sempre."""
    jobs = InMemoryJobRepository()
    locks = InMemoryDomainLocks()
    await locks.acquire("site.com", job_id="worker-morto", slots=1, ttl_secs=300)
    locks.expire("site.com")
    await _one(jobs, "j1", "https://site.com/")
    runner = GatedRunner(jobs)
    runner.gate.set()

    assert await _worker(jobs, runner, domain_locks=locks).process_next() is True

    assert runner.started == ["j1"]


async def test_segunda_passada_do_mesmo_job_nao_espera_por_si_mesma() -> None:
    """CA-006.3 x CA-012.1: o job que ja detem o slot o retoma, nao o disputa."""
    jobs = InMemoryJobRepository()
    locks = InMemoryDomainLocks()
    await locks.acquire("site.com", job_id="j1", slots=1, ttl_secs=300)
    await _one(jobs, "j1", "https://site.com/")
    runner = GatedRunner(jobs)
    runner.gate.set()

    assert await _worker(jobs, runner, domain_locks=locks).process_next() is True

    assert runner.started == ["j1"]


async def test_heartbeat_renova_o_slot_junto_com_o_lease() -> None:
    """CA-012.3 — crawl mais longo que o prazo do slot continua dono dele."""
    jobs = InMemoryJobRepository()
    locks = InMemoryDomainLocks()
    await _one(jobs, "j1", "https://site.com/")
    runner = GatedRunner(jobs)
    worker = _worker(jobs, runner, domain_locks=locks, job_heartbeat_interval=0.01)

    tarefa = asyncio.create_task(worker.process_next())
    await _until(lambda: jobs.renewals.count("j1") >= 2)
    vencimento = max(until for (dominio, _), (_, until) in locks.slots.items() if dominio)
    await _until(lambda: jobs.renewals.count("j1") >= 4)

    assert max(until for _, (_, until) in locks.slots.items()) > vencimento
    runner.gate.set()
    await tarefa


async def test_sem_repositorio_de_locks_o_limite_fica_desligado() -> None:
    """Instalacao sem a tabela (ou teste antigo) continua processando a fila."""
    jobs = InMemoryJobRepository()
    await _one(jobs, "j1", "https://site.com/")
    runner = GatedRunner(jobs)
    runner.gate.set()

    assert await _worker(jobs, runner, domain_locks=None).process_next() is True

    assert runner.started == ["j1"]


# ------------------------------------------------------- SPEC-016: webhooks


class SpyPump:
    """Conta as varreduras da fila de entregas; pode falhar sob demanda."""

    def __init__(self, *, explode: bool = False) -> None:
        self.flushes = 0
        self._explode = explode

    async def flush(self) -> int:
        self.flushes += 1
        if self._explode:
            raise RuntimeError("banco fora")
        return 1


async def test_sem_dispatcher_a_varredura_de_webhooks_nao_faz_nada() -> None:
    jobs = InMemoryJobRepository()
    worker = _worker(jobs, GatedRunner(jobs))
    assert await worker.flush_webhooks() == 0


async def test_varredura_entrega_o_que_esta_vencido() -> None:
    jobs = InMemoryJobRepository()
    pump = SpyPump()
    worker = _worker(jobs, GatedRunner(jobs), dispatcher=pump)

    assert await worker.flush_webhooks() == 1
    assert pump.flushes == 1


async def test_o_laco_varre_na_subida_e_nao_so_depois_do_intervalo() -> None:
    """CA-016.4: e a varredura da subida que retoma o reenvio marcado antes do restart."""
    jobs = InMemoryJobRepository()
    pump = SpyPump()
    worker = _worker(jobs, GatedRunner(jobs), dispatcher=pump, webhook_flush_interval=3600.0)

    task = asyncio.create_task(worker.run())
    await _until(lambda: pump.flushes >= 1)
    worker.stop()
    await asyncio.wait_for(task, timeout=TIMEOUT)

    assert pump.flushes == 1


async def test_o_laco_repete_a_varredura_no_intervalo() -> None:
    jobs = InMemoryJobRepository()
    pump = SpyPump()
    worker = _worker(jobs, GatedRunner(jobs), dispatcher=pump, webhook_flush_interval=0.01)

    task = asyncio.create_task(worker.run())
    await _until(lambda: pump.flushes >= 3)
    worker.stop()
    await asyncio.wait_for(task, timeout=TIMEOUT)


async def test_encerramento_para_o_laco_de_webhooks() -> None:
    jobs = InMemoryJobRepository()
    pump = SpyPump()
    worker = _worker(jobs, GatedRunner(jobs), dispatcher=pump, webhook_flush_interval=0.01)

    task = asyncio.create_task(worker.run())
    await _until(lambda: pump.flushes >= 1)
    worker.stop()
    await asyncio.wait_for(task, timeout=TIMEOUT)

    parado = pump.flushes
    await asyncio.sleep(0.05)
    assert pump.flushes == parado


async def test_falha_na_entrega_nao_derruba_o_worker() -> None:
    """Notificacao e efeito colateral: ela nao pode parar a fila de jobs."""
    jobs = InMemoryJobRepository()
    runner = GatedRunner(jobs)
    pump = SpyPump(explode=True)
    worker = _worker(jobs, runner, dispatcher=pump, webhook_flush_interval=0.01)
    await _enqueue(jobs, 1)

    task = asyncio.create_task(worker.run())
    await _until(lambda: pump.flushes >= 2 and bool(runner.started))
    runner.gate.set()
    worker.stop()
    await asyncio.wait_for(task, timeout=TIMEOUT)

    assert runner.started, "o consumo da fila seguiu apesar da falha na entrega"


# --------------------------------------------------------------- simulacoes (SPEC-022)


class GatedSimulationRunner:
    """Conclui a rodada quando `gate` abre; registra as simulacoes assumidas."""

    def __init__(self, simulations: InMemorySimulationRepository) -> None:
        self._simulations = simulations
        self.gate = asyncio.Event()
        self.started: list[str] = []
        self.cancelled: list[str] = []
        self.running = 0

    async def run(self, simulation_id: str) -> None:
        self.started.append(simulation_id)
        self.running += 1
        try:
            await self.gate.wait()
            simulacao = await self._simulations.get(simulation_id)
            assert simulacao is not None
            await self._simulations.save(replace(simulacao, status=SimulationStatus.COMPLETED))
        except asyncio.CancelledError:
            self.cancelled.append(simulation_id)
            raise
        finally:
            self.running -= 1


def _worker_com_simulacoes(
    jobs: InMemoryJobRepository,
    simulations: InMemorySimulationRepository,
    runner: GatedSimulationRunner,
    **kwargs: float,
) -> Worker:
    return Worker(
        jobs=jobs,
        runner=GatedRunner(jobs),
        heartbeats=InMemoryWorkerHeartbeats(),
        worker_id="teste:1:sim",
        concurrency=1,
        poll_interval=kwargs.get("poll_interval", 0.01),
        heartbeat_interval=30.0,
        job_heartbeat_interval=kwargs.get("job_heartbeat_interval", 30.0),
        lease_reap_interval=kwargs.get("lease_reap_interval", 30.0),
        shutdown_grace=kwargs.get("shutdown_grace", 1.0),
        scheduler_interval=30.0,
        webhook_flush_interval=30.0,
        simulations=simulations,
        simulation_runner=runner,
    )


async def _enfileirar_simulacao(
    simulations: InMemorySimulationRepository, simulation_id: str = "sim1"
) -> None:
    await simulations.add(simulation_fixture(simulation_id=simulation_id))
    atual = await simulations.get(simulation_id)
    assert atual is not None
    await simulations.save(atual.confirmed(now=BASE))


async def test_fila_de_simulacoes_vazia_nao_processa_nada() -> None:
    simulations = InMemorySimulationRepository()
    runner = GatedSimulationRunner(simulations)

    assert (
        await _worker_com_simulacoes(
            InMemoryJobRepository(), simulations, runner
        ).process_next_simulation()
        is False
    )
    assert runner.started == []


async def test_worker_sem_a_fila_de_simulacoes_nao_processa_nada() -> None:
    """`simulations=None` desliga o laco: instalações antigas seguem iguais."""
    assert (
        await _worker(
            InMemoryJobRepository(), GatedRunner(InMemoryJobRepository())
        ).process_next_simulation()
        is False
    )


async def test_assume_a_simulacao_com_lease_e_o_solta_no_fim() -> None:
    """T-022.6: a simulacao roda como job na fila, com lease proprio."""
    simulations = InMemorySimulationRepository()
    await _enfileirar_simulacao(simulations)
    runner = GatedSimulationRunner(simulations)
    runner.gate.set()

    assert (
        await _worker_com_simulacoes(
            InMemoryJobRepository(), simulations, runner
        ).process_next_simulation()
        is True
    )

    simulacao = await simulations.get("sim1")
    assert simulacao is not None
    assert simulacao.status is SimulationStatus.COMPLETED
    assert simulacao.attempts == 1
    assert simulacao.lock_token is None


async def test_heartbeat_da_simulacao_renova_o_lease_enquanto_ela_roda() -> None:
    """15 min de lease, renovado pelo mesmo tique do job (SPEC-022)."""
    simulations = InMemorySimulationRepository()
    await _enfileirar_simulacao(simulations)
    runner = GatedSimulationRunner(simulations)
    worker = _worker_com_simulacoes(
        InMemoryJobRepository(), simulations, runner, job_heartbeat_interval=0.01
    )

    task = asyncio.create_task(worker.process_next_simulation())
    await _until(lambda: runner.running == 1)
    renovado = (await simulations.get("sim1")).locked_until  # type: ignore[union-attr]
    await _until(
        lambda: (
            (s := simulations.simulations["sim1"]).locked_until != renovado
            and s.lock_token is not None
        )
    )
    runner.gate.set()
    await asyncio.wait_for(task, timeout=TIMEOUT)

    assert runner.cancelled == []


async def test_simulacao_interrompida_no_encerramento_volta_para_a_fila() -> None:
    """Shutdown com a rodada em voo: ela ressurge para o proximo worker."""
    simulations = InMemorySimulationRepository()
    await _enfileirar_simulacao(simulations)
    runner = GatedSimulationRunner(simulations)  # gate nunca abre
    worker = _worker_com_simulacoes(
        InMemoryJobRepository(), simulations, runner, shutdown_grace=0.05
    )

    task = asyncio.create_task(worker.run())
    await _until(lambda: runner.running == 1)
    worker.stop()
    await asyncio.wait_for(task, timeout=TIMEOUT)

    assert runner.cancelled == ["sim1"]
    simulacao = await simulations.get("sim1")
    assert simulacao is not None
    assert simulacao.status is SimulationStatus.PENDING


async def test_varredura_devolve_para_a_fila_a_simulacao_de_worker_morto() -> None:
    """O lease vencido devolve a simulacao: queda de maquina nao a perde."""
    simulations = InMemorySimulationRepository()
    await _enfileirar_simulacao(simulations)
    assumida = await simulations.claim_next_pending(max_attempts=3)
    assert assumida is not None
    # Forca o vencimento no dublê.
    simulations.simulations["sim1"] = replace(
        assumida, locked_until=datetime.now(UTC) - timedelta(seconds=1)
    )

    worker = _worker_com_simulacoes(
        InMemoryJobRepository(), simulations, GatedSimulationRunner(simulations)
    )
    assert await worker.reap_expired_simulation_leases() == 1

    simulacao = await simulations.get("sim1")
    assert simulacao is not None
    assert simulacao.status is SimulationStatus.PENDING
    assert simulacao.lock_token is None


async def test_o_laco_da_subida_varre_simulacoes_de_worker_morto() -> None:
    """`announce` retoma o que uma queda de maquina deixou `running`."""
    simulations = InMemorySimulationRepository()
    await _enfileirar_simulacao(simulations)
    assumida = await simulations.claim_next_pending(max_attempts=3)
    assert assumida is not None
    simulations.simulations["sim1"] = replace(
        assumida, locked_until=datetime.now(UTC) - timedelta(seconds=1)
    )

    worker = _worker_com_simulacoes(
        InMemoryJobRepository(), simulations, GatedSimulationRunner(simulations)
    )
    await worker.announce()

    assert (await simulations.get("sim1")).status is SimulationStatus.PENDING  # type: ignore[union-attr]


async def test_simulacao_que_esgotou_as_tentativas_e_reprovada_e_nao_assumida() -> None:
    """Mesma regra de esgotamento da fila de jobs (CA-011.5)."""
    simulations = InMemorySimulationRepository()
    await _enfileirar_simulacao(simulations)
    await simulations.save(replace(await simulations.get("sim1"), attempts=3))  # type: ignore[arg-type]
    runner = GatedSimulationRunner(simulations)
    worker = _worker_com_simulacoes(InMemoryJobRepository(), simulations, runner)
    worker._max_attempts = 3

    assert await worker.process_next_simulation() is False
    assert runner.started == []
    simulacao = await simulations.get("sim1")
    assert simulacao is not None
    assert simulacao.status is SimulationStatus.FAILED
