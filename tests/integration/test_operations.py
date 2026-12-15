"""T-005.3 — os comandos por tras dos alvos do Makefile.

`make migrate`/`make reset-db` -> `geo_analyzer.dbcheck`; `make run` ->
`geo_analyzer.server`; `make cleanup` -> `maintenance.cleanup`.
"""

from __future__ import annotations

import os
import time
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from geo_analyzer import dbcheck, server
from geo_analyzer.domain.entities.job import Job, JobStatus
from geo_analyzer.infrastructure.db.engine import create_session_factory
from geo_analyzer.infrastructure.db.models import (
    DomainLockRow,
    IdempotencyKeyRow,
    JobRow,
    LlmCacheEntry,
    WebhookDeliveryRow,
    WebhookRow,
)
from geo_analyzer.infrastructure.db.repositories import SqlJobRepository
from geo_analyzer.infrastructure.maintenance.cleanup import (
    INTERVALS,
    CleanupReport,
    MaintenanceScheduler,
    cleanup_discovered_urls,
    cleanup_domain_locks,
    cleanup_idempotency_keys,
    cleanup_llm_cache,
    cleanup_webhook_deliveries,
    run_cleanup,
)
from geo_analyzer.infrastructure.pdf.cache import PdfCache
from geo_analyzer.settings import Settings
from geo_analyzer.worker import Worker
from tests.builders import settings_with

# ---------------------------------------------------------------- dbcheck


def test_dbcheck_banco_inacessivel_explica_sem_mostrar_a_senha(settings: Settings) -> None:
    fora = settings_with(
        settings, DATABASE_URL="postgresql+asyncpg://geo:senha-secreta@127.0.0.1:1/geo"
    )

    erro = dbcheck.check(fora)

    assert erro is not None
    assert "banco inacessivel em postgresql+asyncpg://geo:***@127.0.0.1:1/geo" in erro
    assert "make db-up" in erro
    assert "senha-secreta" not in erro


def test_dbcheck_main_sai_com_1_e_mensagem(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("DATABASE_URL", "postgresql+asyncpg://geo:x@127.0.0.1:1/geo")

    with pytest.raises(SystemExit) as exc:
        dbcheck.main()

    assert exc.value.code == 1
    assert "ERRO: banco inacessivel" in capsys.readouterr().err


@pytest.mark.db
def test_dbcheck_com_banco_no_ar_passa(settings: Settings) -> None:
    assert dbcheck.check(settings) is None


# ----------------------------------------------------------------- server


def test_make_run_usa_app_host_e_app_port(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    chamadas: list[dict[str, object]] = []
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("DATABASE_URL", "postgresql+asyncpg://geo:x@db/geo")
    monkeypatch.setenv("APP_HOST", "0.0.0.0")
    monkeypatch.setenv("APP_PORT", "9123")
    monkeypatch.setattr(
        server.uvicorn, "run", lambda app, **kwargs: chamadas.append({"app": app, **kwargs})
    )

    server.main()

    assert chamadas == [
        {
            "app": "geo_analyzer.main:app",
            "host": "0.0.0.0",
            "port": 9123,
            "log_level": "info",
            "proxy_headers": True,
        }
    ]


# ---------------------------------------------------------------- cleanup


@pytest.fixture
async def session_factory(
    db_engine: AsyncEngine,
) -> AsyncIterator[async_sessionmaker[AsyncSession]]:
    factory = create_session_factory(db_engine)

    async def limpar() -> None:
        async with factory() as session, session.begin():
            await session.execute(delete(LlmCacheEntry))
            await session.execute(delete(JobRow).where(JobRow.url.like("https://ops-test%")))

    await limpar()
    yield factory
    await limpar()


async def _job_com_descobertas(
    factory: async_sessionmaker[AsyncSession],
    job_id: str,
    *,
    status: JobStatus,
    finished_at: datetime | None,
    urls: int = 2,
) -> None:
    """Job com `urls` URLs descobertas e a selecao gravada."""
    repo = SqlJobRepository(factory)
    escolhida = f"https://ops-test.exemplo/{job_id}/0"
    await repo.add(
        Job(
            id=job_id,
            url=f"https://ops-test.exemplo/{job_id}",
            status=status,
            pages_list=(escolhida,),
            total_pages=1,
            finished_at=finished_at,
            created_at=datetime.now(UTC),
        )
    )
    await repo.add_discovered(
        job_id, [f"https://ops-test.exemplo/{job_id}/{n}" for n in range(urls)]
    )


async def _cache_entry(
    factory: async_sessionmaker[AsyncSession], key: str, created_at: datetime
) -> None:
    async with factory() as session, session.begin():
        session.add(
            LlmCacheEntry(
                url_hash=key,
                criterion="c",
                model="m",
                prompt_hash="p",
                response={"ok": True},
                created_at=created_at,
            )
        )


@pytest.mark.db
async def test_cleanup_llm_cache_remove_so_o_vencido(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """CA-021.1: mais velho que `LLM_CACHE_TTL_DAYS` sai; o recente fica."""
    agora = datetime.now(UTC)
    await _cache_entry(session_factory, "velho", agora - timedelta(days=91))
    await _cache_entry(session_factory, "recente", agora - timedelta(days=89))

    removidos = await cleanup_llm_cache(session_factory, ttl_days=90, now=agora)

    assert removidos == 1
    async with session_factory() as session:
        restantes = (await session.execute(select(LlmCacheEntry.url_hash))).scalars().all()
    assert restantes == ["recente"]


@pytest.mark.db
async def test_cleanup_ttl_zero_nao_apaga_nada(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    await _cache_entry(session_factory, "velho", datetime.now(UTC) - timedelta(days=900))

    assert await cleanup_llm_cache(session_factory, ttl_days=0) == 0
    async with session_factory() as session:
        total = (await session.execute(select(func.count()).select_from(LlmCacheEntry))).scalar()
    assert total == 1


@pytest.mark.db
async def test_cleanup_descobertas_remove_so_de_job_terminado_e_antigo(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """CA-021.4: job terminado ha mais de `DISCOVERED_URLS_TTL_DAYS` perde a lista."""
    agora = datetime.now(UTC)
    await _job_com_descobertas(
        session_factory,
        "antigo",
        status=JobStatus.COMPLETED,
        finished_at=agora - timedelta(days=31),
    )
    await _job_com_descobertas(
        session_factory,
        "recente",
        status=JobStatus.COMPLETED,
        finished_at=agora - timedelta(days=29),
    )
    await _job_com_descobertas(
        session_factory, "esperando", status=JobStatus.SELECTING, finished_at=None
    )

    removidas = await cleanup_discovered_urls(session_factory, ttl_days=30, now=agora)

    repo = SqlJobRepository(session_factory)
    assert removidas == 2
    assert list(await repo.list_discovered("antigo")) == []
    assert len(await repo.list_discovered("recente")) == 2
    assert len(await repo.list_discovered("esperando")) == 2, (
        "a lista do job que espera selecao e a propria tela de selecao"
    )


@pytest.mark.db
async def test_cleanup_descobertas_preserva_a_selecao(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """CA-021.4 e CA-021.6: `jobs.pages_list` fica; dashboard e export seguem inteiros."""
    agora = datetime.now(UTC)
    await _job_com_descobertas(
        session_factory,
        "antigo",
        status=JobStatus.COMPLETED,
        finished_at=agora - timedelta(days=90),
    )

    await cleanup_discovered_urls(session_factory, ttl_days=30, now=agora)

    job = await SqlJobRepository(session_factory).get("antigo")
    assert job is not None
    assert job.pages_list == ("https://ops-test.exemplo/antigo/0",)
    assert job.total_pages == 1


@pytest.mark.db
async def test_cleanup_descobertas_ttl_zero_nao_apaga_nada(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    await _job_com_descobertas(
        session_factory,
        "antigo",
        status=JobStatus.COMPLETED,
        finished_at=datetime.now(UTC) - timedelta(days=900),
    )

    assert await cleanup_discovered_urls(session_factory, ttl_days=0) == 0
    assert len(await SqlJobRepository(session_factory).list_discovered("antigo")) == 2


@pytest.mark.db
async def test_make_cleanup_roda_tudo_e_loga_a_contagem(
    settings: Settings,
    session_factory: async_sessionmaker[AsyncSession],
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """CA-021.5 e CA-021.7: execucao manual, uma linha com o que saiu."""
    caplog.set_level("INFO")
    await _cache_entry(session_factory, "velho", datetime.now(UTC) - timedelta(days=100))
    pdfs = tmp_path / "pdf"
    cache = PdfCache(pdfs)
    cache.put("vencido", detail=False, data=b"%PDF")
    cache.put("fresco", detail=False, data=b"%PDF")
    vencido = cache.path_for("vencido", detail=False)
    antigo = time.time() - 3600
    os.utime(vencido, (antigo, antigo))

    await _job_com_descobertas(
        session_factory,
        "antigo",
        status=JobStatus.COMPLETED,
        finished_at=datetime.now(UTC) - timedelta(days=100),
    )

    relatorio = await run_cleanup(settings_with(settings, PDF_CACHE_DIR=str(pdfs)))

    assert relatorio == CleanupReport(llm_cache=1, pdf_cache=1, discovered_urls=2)
    assert (
        "cleanup: removed 1 llm_cache, 1 pdf_cache, 2 discovered_urls, "
        "0 webhook_deliveries, 0 idempotency_keys, 0 domain_locks" in caplog.text
    )
    assert not vencido.exists()
    assert cache.path_for("fresco", detail=False).exists()


# ------------------------------------------------- cleanup das Fases 12, 13 e 14


@pytest.fixture
async def factory_limpa(
    db_engine: AsyncEngine,
) -> AsyncIterator[async_sessionmaker[AsyncSession]]:
    """Fabrica com as tabelas das rotinas novas vazias, antes e depois."""
    factory = create_session_factory(db_engine)

    async def limpar() -> None:
        async with factory() as session, session.begin():
            await session.execute(delete(WebhookRow).where(WebhookRow.url.like("https://ops-wh%")))
            await session.execute(
                delete(IdempotencyKeyRow).where(IdempotencyKeyRow.key.like("ops-test%"))
            )
            await session.execute(
                delete(DomainLockRow).where(DomainLockRow.domain.like("ops-test%"))
            )

    await limpar()
    yield factory
    await limpar()


async def _webhook(factory: async_sessionmaker[AsyncSession], webhook_id: str) -> None:
    async with factory() as session, session.begin():
        session.add(
            WebhookRow(
                id=webhook_id,
                url=f"https://ops-wh.exemplo/{webhook_id}",
                events=["job.completed"],
                secret="segredo",
            )
        )


async def _delivery(
    factory: async_sessionmaker[AsyncSession],
    delivery_id: str,
    *,
    webhook_id: str,
    created_at: datetime,
    next_retry_at: datetime | None = None,
) -> None:
    async with factory() as session, session.begin():
        session.add(
            WebhookDeliveryRow(
                id=delivery_id,
                webhook_id=webhook_id,
                event="job.completed",
                payload={"ok": True},
                created_at=created_at,
                next_retry_at=next_retry_at,
            )
        )


async def _idempotency(
    factory: async_sessionmaker[AsyncSession], key: str, *, created_at: datetime
) -> None:
    async with factory() as session, session.begin():
        session.add(IdempotencyKeyRow(key=key, job_id="algum-job", created_at=created_at))


async def _lock(
    factory: async_sessionmaker[AsyncSession], domain: str, *, expires_at: datetime
) -> None:
    async with factory() as session, session.begin():
        session.add(DomainLockRow(domain=domain, slot=0, job_id="algum-job", expires_at=expires_at))


@pytest.mark.db
async def test_cleanup_entregas_de_webhook_remove_so_as_de_mais_de_30_dias(
    factory_limpa: async_sessionmaker[AsyncSession],
) -> None:
    """CA-021.2."""
    agora = datetime.now(UTC)
    await _webhook(factory_limpa, "wh-1")
    await _delivery(
        factory_limpa, "d-velha", webhook_id="wh-1", created_at=agora - timedelta(days=31)
    )
    await _delivery(
        factory_limpa, "d-nova", webhook_id="wh-1", created_at=agora - timedelta(days=29)
    )

    removidas = await cleanup_webhook_deliveries(factory_limpa, now=agora)

    assert removidas == 1
    async with factory_limpa() as session:
        restantes = (await session.execute(select(WebhookDeliveryRow.id))).scalars().all()
    assert restantes == ["d-nova"]


@pytest.mark.db
async def test_cleanup_entregas_nao_apaga_o_webhook_cadastrado(
    factory_limpa: async_sessionmaker[AsyncSession],
) -> None:
    """CA-021.6: o endpoint e configuracao do usuario e nao expira."""
    agora = datetime.now(UTC)
    await _webhook(factory_limpa, "wh-1")
    await _delivery(
        factory_limpa, "d-velha", webhook_id="wh-1", created_at=agora - timedelta(days=90)
    )

    await cleanup_webhook_deliveries(factory_limpa, now=agora)

    async with factory_limpa() as session:
        assert (await session.execute(select(WebhookRow.id))).scalars().all() == ["wh-1"]


@pytest.mark.db
async def test_cleanup_entregas_leva_tambem_a_que_tinha_reenvio_marcado(
    factory_limpa: async_sessionmaker[AsyncSession],
) -> None:
    """Reenvio marcado ha mais de 30 dias ja nao vai acontecer."""
    agora = datetime.now(UTC)
    await _webhook(factory_limpa, "wh-1")
    await _delivery(
        factory_limpa,
        "d-presa",
        webhook_id="wh-1",
        created_at=agora - timedelta(days=40),
        next_retry_at=agora - timedelta(days=39),
    )

    assert await cleanup_webhook_deliveries(factory_limpa, now=agora) == 1


@pytest.mark.db
async def test_cleanup_chaves_de_idempotencia_remove_as_de_mais_de_24h(
    factory_limpa: async_sessionmaker[AsyncSession],
) -> None:
    """CA-021.3."""
    agora = datetime.now(UTC)
    await _idempotency(factory_limpa, "ops-test-velha", created_at=agora - timedelta(hours=25))
    await _idempotency(factory_limpa, "ops-test-nova", created_at=agora - timedelta(hours=23))

    removidas = await cleanup_idempotency_keys(factory_limpa, now=agora)

    assert removidas == 1
    async with factory_limpa() as session:
        restantes = (await session.execute(select(IdempotencyKeyRow.key))).scalars().all()
    assert "ops-test-nova" in restantes
    assert "ops-test-velha" not in restantes


@pytest.mark.db
async def test_cleanup_locks_de_dominio_remove_so_os_vencidos(
    factory_limpa: async_sessionmaker[AsyncSession],
) -> None:
    """CA-021.8."""
    agora = datetime.now(UTC)
    await _lock(factory_limpa, "ops-test-vencido.exemplo", expires_at=agora - timedelta(minutes=5))
    await _lock(factory_limpa, "ops-test-vivo.exemplo", expires_at=agora + timedelta(minutes=5))

    removidos = await cleanup_domain_locks(factory_limpa)

    assert removidos == 1
    async with factory_limpa() as session:
        restantes = (await session.execute(select(DomainLockRow.domain))).scalars().all()
    assert "ops-test-vivo.exemplo" in restantes
    assert "ops-test-vencido.exemplo" not in restantes


@pytest.mark.db
async def test_cada_rotina_loga_a_propria_contagem(
    factory_limpa: async_sessionmaker[AsyncSession],
    caplog: pytest.LogCaptureFixture,
) -> None:
    """CA-021.5: uma linha `info` por rotina, com quantas linhas sairam."""
    caplog.set_level("INFO")
    agora = datetime.now(UTC)
    await _idempotency(factory_limpa, "ops-test-velha", created_at=agora - timedelta(hours=30))

    await cleanup_idempotency_keys(factory_limpa, now=agora)
    await cleanup_domain_locks(factory_limpa)

    assert "cleanup: removed 1 idempotency_keys" in caplog.text
    assert "cleanup: removed 0 domain_locks" in caplog.text


@pytest.mark.db
async def test_make_cleanup_roda_as_cinco_rotinas(
    settings: Settings,
    factory_limpa: async_sessionmaker[AsyncSession],
    session_factory: async_sessionmaker[AsyncSession],
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """CA-021.7: o alvo manual cobre toda rotina da SPEC-021."""
    caplog.set_level("INFO")
    agora = datetime.now(UTC)
    await _cache_entry(session_factory, "velho", agora - timedelta(days=100))
    await _webhook(factory_limpa, "wh-1")
    await _delivery(
        factory_limpa, "d-velha", webhook_id="wh-1", created_at=agora - timedelta(days=60)
    )
    await _idempotency(factory_limpa, "ops-test-velha", created_at=agora - timedelta(hours=30))
    await _lock(factory_limpa, "ops-test-vencido.exemplo", expires_at=agora - timedelta(hours=1))

    relatorio = await run_cleanup(settings_with(settings, PDF_CACHE_DIR=str(tmp_path / "pdf")))

    assert relatorio.llm_cache == 1
    assert relatorio.webhook_deliveries == 1
    assert relatorio.idempotency_keys == 1
    assert relatorio.domain_locks == 1
    assert "webhook_deliveries" in relatorio.summary()


@pytest.mark.db
async def test_nenhuma_rotina_toca_dado_do_usuario(
    settings: Settings,
    factory_limpa: async_sessionmaker[AsyncSession],
    session_factory: async_sessionmaker[AsyncSession],
    tmp_path: Path,
) -> None:
    """CA-021.6 verificado de verdade: o job sobrevive a tudo."""
    agora = datetime.now(UTC)
    await _job_com_descobertas(
        session_factory,
        "sobrevivente",
        status=JobStatus.COMPLETED,
        finished_at=agora - timedelta(days=400),
    )

    await run_cleanup(settings_with(settings, PDF_CACHE_DIR=str(tmp_path / "pdf")))

    job = await SqlJobRepository(session_factory).get("sobrevivente")
    assert job is not None
    assert job.status is JobStatus.COMPLETED
    assert job.pages_list == ("https://ops-test.exemplo/sobrevivente/0",)


# ------------------------------------------------- agendamento das rotinas (T-021.5)


class RelogioFalso:
    """Relogio monotonico controlado pelo teste."""

    def __init__(self) -> None:
        self.agora = 0.0

    def __call__(self) -> float:
        return self.agora

    def avanca(self, segundos: float) -> None:
        self.agora += segundos


@pytest.mark.db
async def test_scheduler_roda_tudo_na_primeira_passada(
    settings: Settings,
    factory_limpa: async_sessionmaker[AsyncSession],
) -> None:
    """Nada rodou ainda: tudo esta vencido, e e isso que recupera um app parado."""
    relogio = RelogioFalso()
    scheduler = MaintenanceScheduler(factory_limpa, settings=settings, clock=relogio)

    for nome in INTERVALS:
        assert scheduler.due(nome) is True

    await scheduler.tick()

    assert all(scheduler.due(nome) is False for nome in INTERVALS)


@pytest.mark.db
async def test_scheduler_respeita_o_intervalo_de_cada_rotina(
    settings: Settings,
    factory_limpa: async_sessionmaker[AsyncSession],
) -> None:
    """T-021.5: horaria para idempotencia, diaria e semanal para o resto."""
    relogio = RelogioFalso()
    scheduler = MaintenanceScheduler(factory_limpa, settings=settings, clock=relogio)
    await scheduler.tick()

    relogio.avanca(3600.0)
    assert scheduler.due("idempotency_keys") is True
    assert scheduler.due("webhook_deliveries") is False
    assert scheduler.due("llm_cache") is False

    relogio.avanca(24 * 3600.0)
    assert scheduler.due("webhook_deliveries") is True
    assert scheduler.due("domain_locks") is True
    assert scheduler.due("discovered_urls") is True
    assert scheduler.due("llm_cache") is False

    relogio.avanca(7 * 24 * 3600.0)
    assert scheduler.due("llm_cache") is True


@pytest.mark.db
async def test_scheduler_so_executa_o_que_venceu(
    settings: Settings,
    factory_limpa: async_sessionmaker[AsyncSession],
) -> None:
    agora = datetime.now(UTC)
    relogio = RelogioFalso()
    scheduler = MaintenanceScheduler(factory_limpa, settings=settings, clock=relogio)
    await scheduler.tick()

    await _idempotency(factory_limpa, "ops-test-velha", created_at=agora - timedelta(hours=30))
    await _lock(factory_limpa, "ops-test-vencido.exemplo", expires_at=agora - timedelta(hours=1))
    relogio.avanca(3600.0)

    relatorio = await scheduler.tick()

    assert relatorio.idempotency_keys == 1
    assert relatorio.domain_locks == 0, "a rotina diaria ainda nao venceu"


@pytest.mark.db
async def test_falha_de_uma_rotina_nao_derruba_o_tique_nem_marca_como_feita(
    settings: Settings,
    factory_limpa: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Limpeza e manutencao: nao pode derrubar o worker que processa a fila."""
    from geo_analyzer.infrastructure.maintenance import cleanup as cleanup_module

    async def explode(*args: object, **kwargs: object) -> int:
        raise RuntimeError("banco fora")

    monkeypatch.setattr(cleanup_module, "cleanup_domain_locks", explode)
    scheduler = MaintenanceScheduler(factory_limpa, settings=settings, clock=RelogioFalso())

    relatorio = await scheduler.tick()

    assert relatorio.domain_locks == 0
    assert scheduler.due("domain_locks") is True, "a rotina que falhou e tentada de novo"


async def test_worker_sem_manutencao_nao_quebra(settings: Settings) -> None:
    """`maintenance=None` desliga o laco, como nos testes que nao o exercem."""
    from tests.doubles import InMemoryJobRepository, InMemoryWorkerHeartbeats

    class RunnerFalso:
        async def run(self, job_id: str) -> None:
            return None

    worker = Worker(
        jobs=InMemoryJobRepository(),
        runner=RunnerFalso(),
        heartbeats=InMemoryWorkerHeartbeats(),
        concurrency=1,
    )

    assert (await worker.run_cleanup()).total == 0
