"""T-018.4 e T-020.1 — `SqlSystemStats` contra o PostgreSQL de verdade.

As contagens da CA-018.4 e os blocos da CA-020.1 nascem de SQL, e SQL so se
verifica rodando: `older_than_secs` virando intervalo, `now()` do banco e a
condicao de "pronto para a fila" sao exatamente o tipo de coisa que um duble em
memoria aprovaria errada.

Requer banco (`make db-up`); sem ele a fixture `db_engine` pula tudo.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import delete, text, update
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from geo_analyzer.domain.entities.job import Job, JobStatus
from geo_analyzer.domain.entities.page import Badge, Page
from geo_analyzer.infrastructure.db.engine import create_session_factory
from geo_analyzer.infrastructure.db.models import JobRow, PageRow, WorkerHeartbeatRow
from geo_analyzer.infrastructure.db.repositories import (
    SqlJobRepository,
    SqlPageRepository,
    SqlSystemStats,
    SqlWorkerHeartbeats,
)

pytestmark = pytest.mark.db

SITE = "https://stats-test.exemplo/"
AGORA = datetime(2026, 2, 1, 10, 0, tzinfo=UTC)


@pytest.fixture
async def factory(db_engine: AsyncEngine) -> AsyncIterator[async_sessionmaker[AsyncSession]]:
    """Banco limpo do que *este* arquivo cria, antes e depois."""
    session_factory = create_session_factory(db_engine)

    async def limpar() -> None:
        async with session_factory() as session:
            await session.execute(delete(JobRow).where(JobRow.url.like("https://stats-test%")))
            await session.execute(
                delete(WorkerHeartbeatRow).where(WorkerHeartbeatRow.worker_id.like("stats-test%"))
            )
            await session.commit()

    await limpar()
    yield session_factory
    await limpar()


async def _add(factory: async_sessionmaker[AsyncSession], job_id: str, **kwargs: object) -> Job:
    kwargs.setdefault("created_at", AGORA)
    job = Job(id=job_id, url=f"{SITE}{job_id}", **kwargs)  # type: ignore[arg-type]
    return await SqlJobRepository(factory).add(job)


async def _envelhecer(
    factory: async_sessionmaker[AsyncSession], job_id: str, *, segundos: int
) -> None:
    """Empurra `updated_at` para o passado, medido pelo relogio do banco."""
    async with factory() as session:
        await session.execute(
            update(JobRow)
            .where(JobRow.id == job_id)
            .values(updated_at=text(f"now() - interval '{segundos} seconds'"))
        )
        await session.commit()


class TestContagens:
    """CA-018.4 — os numeros que a coleta de metricas reconsulta."""

    async def test_jobs_por_status(self, factory: async_sessionmaker[AsyncSession]) -> None:
        await _add(factory, "a", status=JobStatus.COMPLETED)
        await _add(factory, "b", status=JobStatus.COMPLETED)
        await _add(factory, "c", status=JobStatus.FAILED)

        contagem = await SqlSystemStats(factory).jobs_by_status()

        assert contagem.get("completed", 0) >= 2
        assert contagem.get("failed", 0) >= 1

    async def test_janela_since_filtra_por_created_at(
        self, factory: async_sessionmaker[AsyncSession]
    ) -> None:
        agora = datetime.now(UTC)
        stats = SqlSystemStats(factory)
        # O banco de teste e compartilhado com os outros arquivos: o que
        # importa e a variacao, nao o total absoluto.
        antes = (await stats.jobs_by_status(since=agora - timedelta(hours=24))).get("completed", 0)
        await _add(factory, "recente", status=JobStatus.COMPLETED, created_at=agora)
        await _add(
            factory, "antigo", status=JobStatus.COMPLETED, created_at=agora - timedelta(days=3)
        )

        janela = await stats.jobs_by_status(since=agora - timedelta(hours=24))

        assert janela.get("completed", 0) - antes == 1, "so o job de dentro da janela conta"

    async def test_fila_usa_a_mesma_condicao_do_claim(
        self, factory: async_sessionmaker[AsyncSession]
    ) -> None:
        """Pronto = `pending`, `queued_domain_limit` ou `selecting` com selecao."""
        await _add(factory, "pendente", status=JobStatus.PENDING)
        await _add(factory, "esperando-usuario", status=JobStatus.SELECTING)
        await _add(
            factory,
            "selecionado",
            status=JobStatus.SELECTING,
            pages_list=(f"{SITE}x",),
            total_pages=1,
        )
        await _add(factory, "rodando", status=JobStatus.CRAWLING)

        stats = SqlSystemStats(factory)
        antes = await stats.count_ready()

        assert antes == 2, "o `selecting` sem selecao espera o usuario, nao a fila"

        # O que o worker assume sai da contagem na hora.
        assert await SqlJobRepository(factory).claim_next_ready() is not None
        assert await stats.count_ready() == antes - 1

    async def test_conta_paginas(self, factory: async_sessionmaker[AsyncSession]) -> None:
        await _add(factory, "com-paginas", status=JobStatus.COMPLETED)
        pages = SqlPageRepository(factory)
        async with factory() as session:
            await session.execute(delete(PageRow).where(PageRow.url.like("https://stats-test%")))
            await session.commit()
        await pages.add(
            Page(
                id="pg-stats-1",
                job_id="com-paginas",
                url=f"{SITE}a",
                geo_score=70.0,
                badge=Badge.YELLOW,
            ),
            [],
        )

        assert await SqlSystemStats(factory).count_pages() >= 1


class TestPainel:
    """CA-020.1, CA-020.3 e CA-020.4 — o que o `/system` mostra."""

    async def test_latencia_do_banco_e_um_numero_positivo(
        self, factory: async_sessionmaker[AsyncSession]
    ) -> None:
        assert await SqlSystemStats(factory).db_latency_ms() > 0.0

    async def test_versao_do_postgres_e_so_o_numero(
        self, factory: async_sessionmaker[AsyncSession]
    ) -> None:
        versao = await SqlSystemStats(factory).postgres_version()
        assert versao[0].isdigit(), versao

    async def test_lista_workers_com_a_idade_do_sinal(
        self, factory: async_sessionmaker[AsyncSession]
    ) -> None:
        await SqlWorkerHeartbeats(factory).beat("stats-test-worker-1")

        workers = await SqlSystemStats(factory).list_workers()

        meu = next(w for w in workers if w.worker_id == "stats-test-worker-1")
        assert 0.0 <= meu.age_secs < 60.0

    async def test_job_preso_e_o_que_nao_muda_ha_mais_de_uma_hora(
        self, factory: async_sessionmaker[AsyncSession]
    ) -> None:
        await _add(factory, "preso", status=JobStatus.CRAWLING)
        await _add(factory, "ativo", status=JobStatus.ANALYZING)
        await _envelhecer(factory, "preso", segundos=7200)
        await _envelhecer(factory, "ativo", segundos=60)

        presos = await SqlSystemStats(factory).list_stuck(older_than_secs=3600.0)

        assert [job.id for job in presos] == ["preso"]

    async def test_job_terminado_nunca_e_preso(
        self, factory: async_sessionmaker[AsyncSession]
    ) -> None:
        """`completed` ha um ano nao esta preso: nao ha worker nenhum com ele."""
        await _add(factory, "velho-ok", status=JobStatus.COMPLETED)
        await _envelhecer(factory, "velho-ok", segundos=90000)

        presos = await SqlSystemStats(factory).list_stuck(older_than_secs=3600.0)

        assert [job.id for job in presos] == []

    async def test_ultimas_falhas_vem_com_a_mensagem_e_em_ordem(
        self, factory: async_sessionmaker[AsyncSession]
    ) -> None:
        await _add(factory, "falha-antiga", status=JobStatus.FAILED, error_message="primeira")
        await _add(factory, "falha-nova", status=JobStatus.FAILED, error_message="segunda")
        await _envelhecer(factory, "falha-antiga", segundos=600)

        falhas = await SqlSystemStats(factory).list_failed(limit=10)

        meus = [job for job in falhas if job.url.startswith(SITE)]
        assert [job.id for job in meus] == ["falha-nova", "falha-antiga"]
        assert meus[0].error_message == "segunda"

    async def test_limite_de_falhas_e_respeitado(
        self, factory: async_sessionmaker[AsyncSession]
    ) -> None:
        for n in range(4):
            await _add(factory, f"falha-{n}", status=JobStatus.FAILED, error_message="x")

        assert len(await SqlSystemStats(factory).list_failed(limit=2)) == 2
