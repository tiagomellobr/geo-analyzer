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
from geo_analyzer.infrastructure.db.models import JobRow, LlmCacheEntry
from geo_analyzer.infrastructure.db.repositories import SqlJobRepository
from geo_analyzer.infrastructure.maintenance.cleanup import (
    CleanupReport,
    cleanup_discovered_urls,
    cleanup_llm_cache,
    run_cleanup,
)
from geo_analyzer.infrastructure.pdf.cache import PdfCache
from geo_analyzer.settings import Settings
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
    assert "cleanup: removed 1 llm_cache, 1 pdf_cache, 2 discovered_urls" in caplog.text
    assert not vencido.exists()
    assert cache.path_for("fresco", detail=False).exists()
