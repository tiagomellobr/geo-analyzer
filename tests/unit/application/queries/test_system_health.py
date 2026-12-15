"""T-020.1 a T-020.4 — o painel de saude como consulta pura (SPEC-020)."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest

from geo_analyzer.application.queries.system_health import (
    LLM_OFF,
    LLM_OK,
    LLM_UNAVAILABLE,
    LLM_UNKNOWN,
    STUCK_AFTER_SECS,
    JobsWindow,
    build_system_report,
    describe_llm,
    summarize_window,
    worst_health,
)
from geo_analyzer.application.queries.worker_health import WorkerHealth
from geo_analyzer.domain.entities.job import Job, JobStatus
from geo_analyzer.domain.ports.stats import WorkerBeat

AGORA = datetime(2026, 12, 14, 12, 0, tzinfo=UTC)


def _job(job_id: str = "job-1", **kwargs: Any) -> Job:
    base: dict[str, Any] = {
        "id": job_id,
        "url": "https://exemplo.com",
        "status": JobStatus.FAILED,
        "created_at": AGORA,
    }
    base.update(kwargs)
    return Job(**base)


class StatsDuble:
    def __init__(self, **valores: Any) -> None:
        self.valores = valores
        self.since: datetime | None = None
        self.stuck_pedido: float | None = None
        self.limite_falhas: int | None = None

    async def db_latency_ms(self) -> float:
        erro = self.valores.get("erro")
        if erro is not None:
            raise erro
        return float(self.valores.get("latency", 2.0))

    async def jobs_by_status(self, *, since: datetime | None = None) -> Mapping[str, int]:
        self.since = since
        return self.valores.get("jobs", {})

    async def count_ready(self) -> int:
        return int(self.valores.get("ready", 0))

    async def count_pages(self) -> int:
        return int(self.valores.get("pages", 0))

    async def list_workers(self) -> Sequence[WorkerBeat]:
        return self.valores.get("workers", ())

    async def list_stuck(self, *, older_than_secs: float) -> Sequence[Job]:
        self.stuck_pedido = older_than_secs
        return self.valores.get("stuck", ())

    async def list_failed(self, *, limit: int) -> Sequence[Job]:
        self.limite_falhas = limit
        return self.valores.get("failed", ())

    async def postgres_version(self) -> str:
        return self.valores.get("pg", "16.4")


async def _report(stats: Any, **kwargs: Any) -> Any:
    base: dict[str, Any] = {
        "llm": describe_llm(configured=False, model="m", available=None, checked=False),
        "app_version": "0.1.0",
        "python_version": "3.12.7",
        "config": {"DATABASE_URL": "postgresql+asyncpg://geo:***@h/db"},
        "now": AGORA,
    }
    base.update(kwargs)
    return await build_system_report(stats, **base)


class TestJanelaDe24h:
    """CA-020.1 — total, desfechos e taxa de erro."""

    def test_resume_a_contagem_por_status(self) -> None:
        janela = summarize_window({"completed": 8, "failed": 2, "cancelled": 1, "crawling": 3})

        assert janela.total == 14
        assert (janela.completed, janela.failed, janela.cancelled) == (8, 2, 1)
        assert janela.running == 3

    def test_taxa_de_erro_e_sobre_o_que_terminou(self) -> None:
        """Contar os em andamento faria a taxa cair sozinha enquanto a fila cresce."""
        janela = JobsWindow(total=20, completed=8, failed=2, cancelled=0)
        assert janela.error_rate == pytest.approx(20.0)

    def test_sem_nada_terminado_a_taxa_e_zero_e_nao_divide_por_zero(self) -> None:
        assert JobsWindow(total=5).error_rate == 0.0

    async def test_a_janela_pedida_ao_banco_e_de_24h(self) -> None:
        stats = StatsDuble()
        await _report(stats)
        assert stats.since == AGORA - timedelta(hours=24)


class TestEstadoDoLlm:
    """CA-020.1 — chave configurada? modelo respondeu?"""

    def test_sem_chave_e_modo_heuristico(self) -> None:
        estado = describe_llm(configured=False, model="m", available=None, checked=True)
        assert estado.detail == LLM_OFF
        assert estado.healthy is False

    def test_com_chave_e_modelo_disponivel_esta_saudavel(self) -> None:
        estado = describe_llm(configured=True, model="m", available=True, checked=True)
        assert estado.detail == LLM_OK
        assert estado.healthy is True

    def test_modelo_indisponivel_e_dito_com_todas_as_letras(self) -> None:
        estado = describe_llm(configured=True, model="m", available=False, checked=True)
        assert estado.detail == LLM_UNAVAILABLE
        assert estado.healthy is False

    def test_verificacao_inconclusiva_nao_vira_erro(self) -> None:
        estado = describe_llm(configured=True, model="m", available=None, checked=True)
        assert estado.detail == LLM_UNKNOWN


class TestWorkers:
    """CA-020.1 — workers com heartbeat recente."""

    def test_sem_worker_registrado(self) -> None:
        assert worst_health(()) is WorkerHealth.ABSENT

    def test_manda_o_sinal_mais_recente(self) -> None:
        """Um registro velho ao lado de um vivo nao torna o sistema doente."""
        workers = (
            WorkerBeat(worker_id="morto", last_seen_at=AGORA, age_secs=4000.0),
            WorkerBeat(worker_id="vivo", last_seen_at=AGORA, age_secs=3.0),
        )
        assert worst_health(workers) is WorkerHealth.OK

    def test_so_sinal_velho_e_stale(self) -> None:
        workers = (WorkerBeat(worker_id="morto", last_seen_at=AGORA, age_secs=4000.0),)
        assert worst_health(workers) is WorkerHealth.STALE


class TestJobsPresos:
    """CA-020.3 — `crawling`/`analyzing` parados ha mais de uma hora."""

    async def test_pede_ao_banco_o_corte_de_uma_hora(self) -> None:
        stats = StatsDuble()
        await _report(stats)
        assert stats.stuck_pedido == STUCK_AFTER_SECS == 3600.0

    async def test_job_preso_entra_no_relatorio(self) -> None:
        preso = _job("preso", status=JobStatus.CRAWLING)
        report = await _report(StatsDuble(stuck=(preso,)))

        assert [job.id for job in report.stuck] == ["preso"]
        assert report.healthy is False, "job preso tira o painel do verde"


class TestUltimasFalhas:
    """CA-020.4 — os 10 jobs `failed` mais recentes."""

    async def test_pede_dez(self) -> None:
        stats = StatsDuble()
        await _report(stats)
        assert stats.limite_falhas == 10

    async def test_traz_url_e_mensagem_de_erro(self) -> None:
        falho = _job("falho", error_message="sitemap inacessivel")
        report = await _report(StatsDuble(failed=(falho,)))

        assert report.failed[0].url == "https://exemplo.com"
        assert report.failed[0].error_message == "sitemap inacessivel"


class TestDiagnostico:
    """CA-020.5 — versoes e configuracao com segredos mascarados."""

    async def test_versoes_entram_no_relatorio(self) -> None:
        report = await _report(StatsDuble(pg="16.4"))

        assert report.app_version == "0.1.0"
        assert report.python_version == "3.12.7"
        assert report.postgres_version == "16.4"

    async def test_a_configuracao_exibida_e_a_mascarada(self) -> None:
        report = await _report(StatsDuble())
        assert "***" in report.config["DATABASE_URL"]


class TestBancoFora:
    """O painel e a pagina que o usuario abre **porque** algo quebrou."""

    async def test_banco_inacessivel_vira_diagnostico_e_nao_excecao(self) -> None:
        report = await _report(StatsDuble(erro=RuntimeError("connection refused")))

        assert report.db_ok is False
        assert "connection refused" in (report.db_error or "")
        assert report.worker_health is WorkerHealth.UNKNOWN
        assert report.healthy is False

    async def test_mensagem_de_erro_nao_vaza_a_senha_do_banco(self) -> None:
        """CA-020.5 vale tambem para o texto da excecao."""
        from geo_analyzer.observability import logging_setup
        from geo_analyzer.settings import Settings

        logging_setup.reset_for_tests()
        settings = Settings(
            DATABASE_URL="postgresql+asyncpg://geo:senha-que-nao-pode-vazar@h:5432/db",
            _env_file=None,  # type: ignore[call-arg]
        )
        handler = logging_setup.configure_logging(settings)
        try:
            report = await _report(
                StatsDuble(
                    erro=RuntimeError(
                        "could not connect to "
                        "postgresql+asyncpg://geo:senha-que-nao-pode-vazar@h:5432/db"
                    )
                )
            )
            assert "senha-que-nao-pode-vazar" not in (report.db_error or "")
        finally:
            logging_setup.reset_for_tests()
            assert handler is not None

    async def test_sem_stats_montado_o_painel_ainda_abre(self) -> None:
        """App sem lifespan (teste, boot incompleto): a pagina explica em vez de cair."""
        report = await _report(None)
        assert report.db_ok is False


class TestRelatorioSaudavel:
    async def test_tudo_no_lugar(self) -> None:
        stats = StatsDuble(
            latency=1.5,
            jobs={"completed": 3, "failed": 0},
            ready=2,
            workers=(WorkerBeat(worker_id="w1", last_seen_at=AGORA, age_secs=1.0),),
        )

        report = await _report(
            stats, llm=describe_llm(configured=True, model="m", available=True, checked=True)
        )

        assert report.healthy is True
        assert report.db_latency_ms == 1.5
        assert report.queue_pending == 2
        assert report.jobs_24h.completed == 3
