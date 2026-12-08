"""T-005.8 — fila e heartbeats no PostgreSQL real.

O que nenhum dublê cobre: o `FOR UPDATE SKIP LOCKED` com conexoes
concorrentes e a idade do heartbeat medida pelo relogio do banco.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import delete, text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from geo_analyzer.domain.entities.job import Job, JobStatus
from geo_analyzer.infrastructure.db.engine import create_session_factory
from geo_analyzer.infrastructure.db.models import JobRow, WorkerHeartbeatRow
from geo_analyzer.infrastructure.db.repositories import SqlJobRepository, SqlWorkerHeartbeats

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
