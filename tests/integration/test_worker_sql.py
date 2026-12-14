"""T-005.8 — fila e heartbeats no PostgreSQL real.

O que nenhum dublê cobre: o `FOR UPDATE SKIP LOCKED` com conexoes
concorrentes e a idade do heartbeat medida pelo relogio do banco.
"""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import replace
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import delete, text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from geo_analyzer.domain.entities.job import JOB_LEASE_SECS, Job, JobStatus
from geo_analyzer.infrastructure.db.engine import create_session_factory
from geo_analyzer.infrastructure.db.models import JobRow, WorkerHeartbeatRow
from geo_analyzer.infrastructure.db.repositories import SqlJobRepository, SqlWorkerHeartbeats
from geo_analyzer.worker import Worker
from tests.doubles import InMemoryWorkerHeartbeats

pytestmark = pytest.mark.db

SITE = "https://fila-test.exemplo/"
BASE = datetime(2026, 1, 1, 9, 0, tzinfo=UTC)


@pytest.fixture
async def session_factory(
    db_engine: AsyncEngine,
) -> AsyncIterator[async_sessionmaker[AsyncSession]]:
    factory = create_session_factory(db_engine)

    async def limpar() -> None:
        async with factory() as session, session.begin():
            await session.execute(delete(JobRow))
            await session.execute(delete(WorkerHeartbeatRow))

    await limpar()
    yield factory
    await limpar()


async def _enqueue(repo: SqlJobRepository, count: int) -> list[str]:
    ids = [f"fila-{n:02d}" for n in range(count)]
    for n, job_id in enumerate(ids):
        await repo.add(Job(id=job_id, url=f"{SITE}{n}", created_at=BASE + timedelta(seconds=n)))
    return ids


async def _awaiting_selection(repo: SqlJobRepository, job_id: str, *, at: datetime) -> None:
    """Job parado em `selecting`, com URLs descobertas e sem selecao (CA-006.3)."""
    await repo.add(Job(id=job_id, url=f"{SITE}{job_id}", status=JobStatus.SELECTING, created_at=at))
    await repo.add_discovered(job_id, [f"{SITE}{job_id}/a", f"{SITE}{job_id}/b"])


# ------------------------------------------------------------------ fila


async def test_claim_assume_o_mais_antigo(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    repo = SqlJobRepository(session_factory)
    await _enqueue(repo, 2)

    assumido = await repo.claim_next_ready()

    assert assumido is not None
    assert assumido.id == "fila-00"
    assert assumido.status is JobStatus.DISCOVERING
    assert assumido.attempts == 1
    gravado = await repo.get("fila-00")
    assert gravado is not None
    assert gravado.status is JobStatus.DISCOVERING
    assert gravado.attempts == 1


async def test_claim_com_fila_vazia_devolve_none(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    assert await SqlJobRepository(session_factory).claim_next_ready() is None


async def test_claims_concorrentes_nunca_pegam_o_mesmo_job(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """20 claims simultaneos sobre 10 jobs: 10 assumidos, cada um uma vez."""
    repo = SqlJobRepository(session_factory)
    ids = await _enqueue(repo, 10)

    resultados = await asyncio.gather(*(repo.claim_next_ready() for _ in range(20)))

    assumidos = [job.id for job in resultados if job is not None]
    assert sorted(assumidos) == ids
    assert len(assumidos) == len(set(assumidos))
    for job_id in ids:
        job = await repo.get(job_id)
        assert job is not None
        assert job.attempts == 1


async def test_job_assumido_por_transacao_aberta_e_pulado(
    session_factory: async_sessionmaker[AsyncSession], db_engine: AsyncEngine
) -> None:
    """SKIP LOCKED: linha travada por outro worker nao bloqueia nem e assumida."""
    repo = SqlJobRepository(session_factory)
    await _enqueue(repo, 2)

    async with db_engine.connect() as outra:
        trans = await outra.begin()
        await outra.execute(text("SELECT id FROM jobs WHERE id = 'fila-00' FOR UPDATE"))

        assumido = await asyncio.wait_for(repo.claim_next_ready(), timeout=2.0)

        await trans.rollback()

    assert assumido is not None
    assert assumido.id == "fila-01"


async def test_return_to_queue_devolve_job_em_andamento(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    repo = SqlJobRepository(session_factory)
    await _enqueue(repo, 1)
    await repo.claim_next_ready()

    assert await repo.return_to_queue("fila-00") is True

    job = await repo.get("fila-00")
    assert job is not None
    assert job.status is JobStatus.PENDING
    reassumido = await repo.claim_next_ready()
    assert reassumido is not None
    assert reassumido.attempts == 2


async def test_return_to_queue_nao_ressuscita_job_terminado(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    repo = SqlJobRepository(session_factory)
    await repo.add(Job(id="feito", url=SITE, status=JobStatus.COMPLETED, created_at=BASE))

    assert await repo.return_to_queue("feito") is False
    assert await repo.return_to_queue("inexistente") is False
    job = await repo.get("feito")
    assert job is not None
    assert job.status is JobStatus.COMPLETED


# --------------------------------------------------------------- heartbeat


async def test_heartbeat_mede_idade_pelo_relogio_do_banco(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    heartbeats = SqlWorkerHeartbeats(session_factory)
    assert await heartbeats.seconds_since_last_beat() is None

    await heartbeats.beat("w1")
    await heartbeats.beat("w1")  # upsert, nao duplica

    idade = await heartbeats.seconds_since_last_beat()
    assert idade is not None
    assert 0.0 <= idade < 5.0

    await heartbeats.remove("w1")
    assert await heartbeats.seconds_since_last_beat() is None


async def test_idade_e_do_worker_mais_recente(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    heartbeats = SqlWorkerHeartbeats(session_factory)
    async with session_factory() as session, session.begin():
        await session.execute(
            text(
                "INSERT INTO worker_heartbeats (worker_id, last_seen_at) VALUES "
                "('velho', now() - interval '10 minutes'), ('novo', now() - interval '90 seconds')"
            )
        )

    idade = await heartbeats.seconds_since_last_beat()

    assert idade is not None
    assert 89.0 <= idade < 100.0


async def test_prune_apaga_so_os_mortos_ha_mais_tempo(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    heartbeats = SqlWorkerHeartbeats(session_factory)
    async with session_factory() as session, session.begin():
        await session.execute(
            text(
                "INSERT INTO worker_heartbeats (worker_id, last_seen_at) VALUES "
                "('antigo', now() - interval '2 days'), ('recente', now())"
            )
        )

    removidos = await heartbeats.prune(older_than_secs=24 * 3600)

    assert removidos == 1
    async with session_factory() as session:
        restantes = (await session.execute(text("SELECT worker_id FROM worker_heartbeats"))).all()
    assert [r[0] for r in restantes] == ["recente"]


# ------------------------------------------------- fila dos prontos (SPEC-006)


async def test_selecting_sem_selecao_nao_entra_na_fila(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """CA-006.3: o job espera o usuario, nao um worker."""
    repo = SqlJobRepository(session_factory)
    await _awaiting_selection(repo, "fila-sel", at=BASE)

    assert await repo.claim_next_ready() is None

    job = await repo.get("fila-sel")
    assert job is not None
    assert job.status is JobStatus.SELECTING
    assert job.attempts == 0


async def test_selecting_com_selecao_e_assumido_para_analise(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """A selecao enviada coloca o job na fila; o claim o move para `crawling`."""
    repo = SqlJobRepository(session_factory)
    await _awaiting_selection(repo, "fila-sel", at=BASE)
    parado = await repo.get("fila-sel")
    assert parado is not None
    await repo.save(parado.with_selection([f"{SITE}fila-sel/b"], limit=100))

    assumido = await repo.claim_next_ready()

    assert assumido is not None
    assert assumido.id == "fila-sel"
    assert assumido.status is JobStatus.CRAWLING
    assert assumido.attempts == 1
    assert assumido.pages_list == (f"{SITE}fila-sel/b",)
    assert await repo.claim_next_ready() is None, "saiu da fila no mesmo commit"


async def test_claim_respeita_a_ordem_entre_as_duas_filas(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """Um job pronto para analise e um pending: o mais antigo vem primeiro."""
    repo = SqlJobRepository(session_factory)
    await _awaiting_selection(repo, "fila-sel", at=BASE)
    parado = await repo.get("fila-sel")
    assert parado is not None
    await repo.save(parado.with_selection([f"{SITE}fila-sel/a"], limit=100))
    await repo.add(Job(id="fila-novo", url=f"{SITE}novo", created_at=BASE + timedelta(seconds=30)))

    primeiro = await repo.claim_next_ready()
    segundo = await repo.claim_next_ready()

    assert primeiro is not None and segundo is not None
    assert (primeiro.id, primeiro.status) == ("fila-sel", JobStatus.CRAWLING)
    assert (segundo.id, segundo.status) == ("fila-novo", JobStatus.DISCOVERING)


async def test_claims_concorrentes_nao_pegam_duas_vezes_o_job_com_selecao(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """A segunda metade do job tambem e exclusiva: o status muda no claim."""
    repo = SqlJobRepository(session_factory)
    for n in range(5):
        job_id = f"fila-sel{n}"
        await _awaiting_selection(repo, job_id, at=BASE + timedelta(seconds=n))
        parado = await repo.get(job_id)
        assert parado is not None
        await repo.save(parado.with_selection([f"{SITE}{job_id}/a"], limit=100))

    resultados = await asyncio.gather(*(repo.claim_next_ready() for _ in range(10)))

    assumidos = [job.id for job in resultados if job is not None]
    assert sorted(assumidos) == [f"fila-sel{n}" for n in range(5)]
    assert len(assumidos) == len(set(assumidos))


async def test_interrupcao_na_analise_devolve_para_a_fila_dos_prontos(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """Encerrar o worker no meio da analise nao perde a escolha do usuario."""
    repo = SqlJobRepository(session_factory)
    await _awaiting_selection(repo, "fila-sel", at=BASE)
    parado = await repo.get("fila-sel")
    assert parado is not None
    await repo.save(parado.with_selection([f"{SITE}fila-sel/a"], limit=100))
    await repo.claim_next_ready()

    assert await repo.return_to_queue("fila-sel") is True

    devolvido = await repo.get("fila-sel")
    assert devolvido is not None
    assert devolvido.status is JobStatus.SELECTING
    assert devolvido.pages_list == (f"{SITE}fila-sel/a",)
    reassumido = await repo.claim_next_ready()
    assert reassumido is not None
    assert reassumido.status is JobStatus.CRAWLING
    assert reassumido.attempts == 2


# ----------------------------------------------------- lease do job (SPEC-011)


async def _expire_lease(
    session_factory: async_sessionmaker[AsyncSession], job_id: str, *, atras: str = "1 minute"
) -> None:
    """Empurra `locked_until` para o passado, como faria um worker que morreu."""
    async with session_factory() as session, session.begin():
        await session.execute(
            text(
                f"UPDATE jobs SET locked_until = now() - interval '{atras}' WHERE id = :id"  # noqa: S608
            ),
            {"id": job_id},
        )


async def test_claim_grava_o_lease_com_o_relogio_do_banco(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    repo = SqlJobRepository(session_factory)
    await _enqueue(repo, 1)

    assumido = await repo.claim_next_ready()

    assert assumido is not None
    assert assumido.lock_token is not None
    assert assumido.locked_until is not None
    # O vencimento vem do relogio do banco, nao do `created_at` combinado no teste.
    restante = (assumido.locked_until - datetime.now(UTC)).total_seconds()
    assert JOB_LEASE_SECS - 60 < restante <= JOB_LEASE_SECS
    gravado = await repo.get("fila-00")
    assert gravado is not None
    assert gravado.lock_token == assumido.lock_token


async def test_cada_assuncao_tem_o_proprio_token(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """Token por assuncao, nao por job: e ele que distingue dono atual de antigo."""
    repo = SqlJobRepository(session_factory)
    await _enqueue(repo, 1)
    primeiro = await repo.claim_next_ready()
    await repo.return_to_queue("fila-00")

    segundo = await repo.claim_next_ready()

    assert primeiro is not None and segundo is not None
    assert primeiro.lock_token != segundo.lock_token


async def test_job_com_lease_em_vigor_nao_entra_na_fila(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """CA-011.2: lease no futuro = worker vivo com o job nas maos."""
    repo = SqlJobRepository(session_factory)
    await repo.add(Job(id="preso", url=SITE, created_at=BASE))
    async with session_factory() as session, session.begin():
        await session.execute(
            text(
                "UPDATE jobs SET locked_until = now() + interval '5 minutes', "
                "lock_token = gen_random_uuid() WHERE id = 'preso'"
            )
        )

    assert await repo.claim_next_ready() is None


async def test_job_pending_com_lease_vencido_volta_para_a_fila(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """Lease vencido nao segura o job, mesmo sem o laco de varredura passar."""
    repo = SqlJobRepository(session_factory)
    await repo.add(Job(id="largado", url=SITE, created_at=BASE))
    async with session_factory() as session, session.begin():
        await session.execute(
            text(
                "UPDATE jobs SET locked_until = now() - interval '1 minute', "
                "lock_token = gen_random_uuid() WHERE id = 'largado'"
            )
        )

    assumido = await repo.claim_next_ready()

    assert assumido is not None
    assert assumido.id == "largado"


async def test_renovar_o_lease_estende_o_prazo(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    repo = SqlJobRepository(session_factory)
    await _enqueue(repo, 1)
    assumido = await repo.claim_next_ready()
    assert assumido is not None and assumido.lock_token is not None
    await _expire_lease(session_factory, "fila-00")

    assert await repo.renew_lease("fila-00", token=assumido.lock_token) is True

    renovado = await repo.get("fila-00")
    assert renovado is not None and renovado.locked_until is not None
    assert renovado.locked_until > datetime.now(UTC)
    assert renovado.lock_token == assumido.lock_token


async def test_renovar_com_token_divergente_falha(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """CA-011.3: o job ja e de outro worker; quem perdeu tem de abortar."""
    repo = SqlJobRepository(session_factory)
    await _enqueue(repo, 1)
    antigo = await repo.claim_next_ready()
    assert antigo is not None and antigo.lock_token is not None
    await _expire_lease(session_factory, "fila-00")
    await repo.return_to_queue("fila-00")
    novo = await repo.claim_next_ready()
    assert novo is not None and novo.lock_token is not None

    assert await repo.renew_lease("fila-00", token=antigo.lock_token) is False
    assert await repo.renew_lease("fila-00", token=novo.lock_token) is True
    assert await repo.renew_lease("inexistente", token=novo.lock_token) is False


async def test_soltar_o_lease_libera_o_job_sem_mexer_no_status(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    repo = SqlJobRepository(session_factory)
    await _enqueue(repo, 1)
    assumido = await repo.claim_next_ready()
    assert assumido is not None and assumido.lock_token is not None

    assert await repo.release_lease("fila-00", token=assumido.lock_token) is True

    solto = await repo.get("fila-00")
    assert solto is not None
    assert solto.lock_token is None
    assert solto.locked_until is None
    assert solto.status is JobStatus.DISCOVERING
    assert await repo.release_lease("fila-00", token=assumido.lock_token) is False


async def test_soltar_com_token_divergente_nao_destrava_o_job_de_outro(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    repo = SqlJobRepository(session_factory)
    await _enqueue(repo, 1)
    assumido = await repo.claim_next_ready()
    assert assumido is not None

    assert await repo.release_lease("fila-00", token=str(uuid.uuid4())) is False

    ainda_preso = await repo.get("fila-00")
    assert ainda_preso is not None
    assert ainda_preso.lock_token == assumido.lock_token


async def test_save_durante_o_processamento_nao_desfaz_o_heartbeat(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """A regra do mapper, verificada no banco: `save` nao escreve o lease.

    O caso de uso guarda a entidade lida no inicio do job e a grava a cada
    pagina. Se o `save` copiasse o lease dela, cada gravacao desfaria todos os
    heartbeats dados desde a leitura e entregaria a outro worker um job que esta
    sendo processado agora.
    """
    repo = SqlJobRepository(session_factory)
    await _enqueue(repo, 1)
    assumido = await repo.claim_next_ready()
    assert assumido is not None and assumido.lock_token is not None
    assert await repo.renew_lease("fila-00", token=assumido.lock_token) is True
    renovado = await repo.get("fila-00")
    assert renovado is not None and renovado.locked_until is not None

    # a entidade em maos e a do claim, com o `locked_until` antigo
    await repo.save(replace(assumido, processed_pages=1))

    depois = await repo.get("fila-00")
    assert depois is not None and depois.locked_until is not None
    assert depois.locked_until == renovado.locked_until
    assert depois.lock_token == assumido.lock_token
    assert depois.processed_pages == 1


async def test_job_terminado_solta_o_lease_no_banco(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    repo = SqlJobRepository(session_factory)
    await _enqueue(repo, 1)
    assumido = await repo.claim_next_ready()
    assert assumido is not None

    await repo.save(
        assumido.transition_to(JobStatus.FAILED, now=datetime.now(UTC), error_message="x")
    )

    feito = await repo.get("fila-00")
    assert feito is not None
    assert feito.lock_token is None
    assert feito.locked_until is None


# --------------------------------- reassuncao de job de worker morto (CA-011.3)


async def test_varredura_devolve_para_a_fila_o_job_de_lease_vencido(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    repo = SqlJobRepository(session_factory)
    await _enqueue(repo, 1)
    await repo.claim_next_ready()
    await _expire_lease(session_factory, "fila-00", atras="6 minutes")

    assert await repo.requeue_expired() == 1

    devolvido = await repo.get("fila-00")
    assert devolvido is not None
    assert devolvido.status is JobStatus.PENDING
    assert devolvido.lock_token is None
    assert devolvido.locked_until is None
    reassumido = await repo.claim_next_ready()
    assert reassumido is not None
    assert reassumido.attempts == 2


async def test_varredura_preserva_a_selecao_do_usuario(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """Job morto na analise volta para `selecting`, nao para o inicio (CA-014.3)."""
    repo = SqlJobRepository(session_factory)
    await _awaiting_selection(repo, "fila-sel", at=BASE)
    parado = await repo.get("fila-sel")
    assert parado is not None
    await repo.save(parado.with_selection([f"{SITE}fila-sel/a"], limit=100))
    assumido = await repo.claim_next_ready()
    assert assumido is not None
    await repo.save(assumido.transition_to(JobStatus.ANALYZING, now=datetime.now(UTC)))
    await _expire_lease(session_factory, "fila-sel")

    assert await repo.requeue_expired() == 1

    devolvido = await repo.get("fila-sel")
    assert devolvido is not None
    assert devolvido.status is JobStatus.SELECTING
    assert devolvido.pages_list == (f"{SITE}fila-sel/a",)
    assert devolvido.ready_for_analysis is True


async def test_varredura_nao_toca_em_lease_em_vigor_nem_em_job_sem_lease(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    repo = SqlJobRepository(session_factory)
    await _enqueue(repo, 2)
    vivo = await repo.claim_next_ready()  # lease em vigor
    assert vivo is not None

    assert await repo.requeue_expired() == 0

    ainda_rodando = await repo.get("fila-00")
    assert ainda_rodando is not None
    assert ainda_rodando.status is JobStatus.DISCOVERING
    na_fila = await repo.get("fila-01")
    assert na_fila is not None
    assert na_fila.status is JobStatus.PENDING


async def test_varredura_ignora_job_terminado_com_lease_velho(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """Job `completed` nao volta para a fila nem que o lease tenha ficado para tras."""
    repo = SqlJobRepository(session_factory)
    await repo.add(Job(id="feito", url=SITE, status=JobStatus.COMPLETED, created_at=BASE))
    async with session_factory() as session, session.begin():
        await session.execute(
            text(
                "UPDATE jobs SET locked_until = now() - interval '1 hour', "
                "lock_token = gen_random_uuid() WHERE id = 'feito'"
            )
        )

    assert await repo.requeue_expired() == 0

    job = await repo.get("feito")
    assert job is not None
    assert job.status is JobStatus.COMPLETED


# ------------------------------------------- limite de tentativas (CA-011.5)


async def test_claim_reprova_o_job_que_esgotou_as_tentativas(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    repo = SqlJobRepository(session_factory)
    await repo.add(Job(id="insistente", url=SITE, attempts=3, created_at=BASE))

    assert await repo.claim_next_ready(max_attempts=3) is None

    reprovado = await repo.get("insistente")
    assert reprovado is not None
    assert reprovado.status is JobStatus.FAILED
    assert reprovado.error_message is not None
    assert "MAX_JOB_ATTEMPTS" in reprovado.error_message
    assert reprovado.finished_at is not None
    assert reprovado.attempts == 3, "reprovar nao conta mais uma tentativa"


async def test_claim_segue_a_fila_depois_de_reprovar(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """Dois esgotados na frente nao impedem o terceiro job de ser assumido."""
    repo = SqlJobRepository(session_factory)
    await repo.add(Job(id="esgotado-a", url=SITE, attempts=3, created_at=BASE))
    await repo.add(
        Job(id="esgotado-b", url=SITE, attempts=5, created_at=BASE + timedelta(seconds=1))
    )
    await repo.add(Job(id="bom", url=SITE, created_at=BASE + timedelta(seconds=2)))

    assumido = await repo.claim_next_ready(max_attempts=3)

    assert assumido is not None
    assert assumido.id == "bom"
    for job_id in ("esgotado-a", "esgotado-b"):
        reprovado = await repo.get(job_id)
        assert reprovado is not None
        assert reprovado.status is JobStatus.FAILED


async def test_sem_max_attempts_o_job_e_sempre_reassumido(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    repo = SqlJobRepository(session_factory)
    await repo.add(Job(id="veterano", url=SITE, attempts=99, created_at=BASE))

    assumido = await repo.claim_next_ready()

    assert assumido is not None
    assert assumido.attempts == 100


# ------------------------------- worker real sobre a fila real (CA-011.3)


class _HangingRunner:
    """Segura o job ate ser cancelado; registra inicio e cancelamento."""

    def __init__(self) -> None:
        self.started = asyncio.Event()
        self.cancelled: list[str] = []

    async def run(self, job_id: str) -> None:
        self.started.set()
        try:
            await asyncio.sleep(3600)
        except asyncio.CancelledError:
            self.cancelled.append(job_id)
            raise


def _worker(repo: SqlJobRepository, runner: _HangingRunner, **kwargs: float) -> Worker:
    return Worker(
        jobs=repo,
        runner=runner,
        heartbeats=InMemoryWorkerHeartbeats(),
        concurrency=1,
        poll_interval=0.01,
        heartbeat_interval=30.0,
        shutdown_grace=0.1,
        scheduler_interval=30.0,
        **kwargs,
    )


async def _wait(condition: Callable[[], Awaitable[bool]]) -> None:
    async def loop() -> None:
        while not await condition():
            await asyncio.sleep(0.02)

    await asyncio.wait_for(loop(), timeout=5.0)


async def test_worker_renova_o_lease_do_job_enquanto_ele_roda(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """CA-011.3: o heartbeat de job empurra `locked_until` para a frente."""
    repo = SqlJobRepository(session_factory)
    await _enqueue(repo, 1)
    runner = _HangingRunner()
    worker = _worker(repo, runner, job_heartbeat_interval=0.05, lease_reap_interval=30.0)

    task = asyncio.create_task(worker.run())
    try:
        await asyncio.wait_for(runner.started.wait(), timeout=5.0)
        assumido = await repo.get("fila-00")
        assert assumido is not None and assumido.locked_until is not None

        async def renovado() -> bool:
            atual = await repo.get("fila-00")
            assert atual is not None and atual.locked_until is not None
            return atual.locked_until > (assumido.locked_until or atual.locked_until)

        await _wait(renovado)
    finally:
        worker.stop()
        await asyncio.wait_for(task, timeout=5.0)


async def test_outro_worker_reassume_o_job_e_o_primeiro_aborta(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """A historia inteira da CA-011.3 contra o PostgreSQL.

    O worker A assume e para de dar sinal; vencido o lease, a varredura devolve
    o job para a fila e outro worker o assume; o A descobre pelo token
    divergente e aborta sem tocar no job — que agora e de outro.
    """
    repo = SqlJobRepository(session_factory)
    await _enqueue(repo, 1)
    runner_a = _HangingRunner()
    worker_a = _worker(repo, runner_a, job_heartbeat_interval=0.05, lease_reap_interval=30.0)

    task_a = asyncio.create_task(worker_a.run())
    try:
        await asyncio.wait_for(runner_a.started.wait(), timeout=5.0)
        do_a = await repo.get("fila-00")
        assert do_a is not None
        # o worker A "morre": para de renovar e o lease fica para tras
        await _expire_lease(session_factory, "fila-00", atras="6 minutes")

        assert await repo.requeue_expired() == 1
        do_b = await repo.claim_next_ready()
        assert do_b is not None
        assert do_b.lock_token != do_a.lock_token

        async def abortou() -> bool:
            return runner_a.cancelled == ["fila-00"]

        await _wait(abortou)
    finally:
        worker_a.stop()
        await asyncio.wait_for(task_a, timeout=5.0)

    final = await repo.get("fila-00")
    assert final is not None
    assert final.lock_token == do_b.lock_token, "o lease do novo dono ficou intacto"
    assert final.status is JobStatus.DISCOVERING, "o A nao devolveu para a fila o job do outro"
    assert final.attempts == 2
