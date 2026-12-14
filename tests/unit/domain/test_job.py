"""T-001.1 — entidades de dominio e transicoes de status."""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime, timedelta

import pytest

from geo_analyzer.domain.entities.job import (
    ALLOWED_TRANSITIONS,
    JOB_LEASE_SECS,
    Job,
    JobStatus,
)
from geo_analyzer.domain.errors import EmptySelection, InvalidStatusTransition

NOW = datetime(2026, 12, 7, 12, 0, tzinfo=UTC)


def _job(status: JobStatus = JobStatus.PENDING) -> Job:
    return Job(id="job-1", url="https://exemplo.com", status=status, created_at=NOW)


class TestJobStatus:
    def test_status_terminais(self) -> None:
        terminais = {JobStatus.COMPLETED, JobStatus.FAILED, JobStatus.CANCELLED}
        for status in JobStatus:
            assert status.is_terminal is (status in terminais)

    def test_status_ativos_sao_o_complemento(self) -> None:
        for status in JobStatus:
            assert status.is_active is (not status.is_terminal)

    def test_todo_status_tem_transicoes_declaradas(self) -> None:
        assert set(ALLOWED_TRANSITIONS) == set(JobStatus)

    def test_terminal_nao_transiciona(self) -> None:
        for status in JobStatus:
            if status.is_terminal:
                assert ALLOWED_TRANSITIONS[status] == frozenset()

    def test_fluxo_feliz_completo(self) -> None:
        """CA-006.1 — pending -> discovering -> selecting -> crawling -> analyzing -> completed."""
        fluxo = [
            JobStatus.PENDING,
            JobStatus.DISCOVERING,
            JobStatus.SELECTING,
            JobStatus.CRAWLING,
            JobStatus.ANALYZING,
            JobStatus.COMPLETED,
        ]
        for origem, destino in zip(fluxo[:-1], fluxo[1:], strict=True):
            assert origem.can_transition_to(destino), f"{origem} -> {destino}"

    def test_qualquer_status_ativo_pode_ser_cancelado(self) -> None:
        """CA-013.1 — cancelamento vale para todo status nao terminal."""
        for status in JobStatus:
            if status.is_active:
                assert status.can_transition_to(JobStatus.CANCELLED)

    def test_qualquer_status_ativo_pode_falhar(self) -> None:
        for status in JobStatus:
            if status.is_active:
                assert status.can_transition_to(JobStatus.FAILED)

    def test_limite_de_dominio_entra_antes_do_crawl(self) -> None:
        """CA-012.1 — job excedente espera em queued_domain_limit."""
        assert JobStatus.SELECTING.can_transition_to(JobStatus.QUEUED_DOMAIN_LIMIT)
        assert JobStatus.QUEUED_DOMAIN_LIMIT.can_transition_to(JobStatus.CRAWLING)
        assert JobStatus.QUEUED_DOMAIN_LIMIT.can_transition_to(JobStatus.PENDING)

    def test_espera_por_slot_cabe_nos_dois_momentos_de_crawl(self) -> None:
        """CA-012.1 — quem assume o job so descobre o limite depois do claim.

        O job sai da fila ja em `discovering` (metade da descoberta) ou em
        `crawling` (metade da analise). Nao aceitar a espera nesses dois status
        deixaria o job automatico da CA-006.4 — que descobre e crawleia na mesma
        passada — sem lugar nenhum para esperar.
        """
        assert JobStatus.DISCOVERING.can_transition_to(JobStatus.QUEUED_DOMAIN_LIMIT)
        assert JobStatus.CRAWLING.can_transition_to(JobStatus.QUEUED_DOMAIN_LIMIT)

    def test_transicoes_invalidas(self) -> None:
        assert not JobStatus.PENDING.can_transition_to(JobStatus.COMPLETED)
        assert not JobStatus.PENDING.can_transition_to(JobStatus.ANALYZING)
        assert not JobStatus.COMPLETED.can_transition_to(JobStatus.CRAWLING)
        assert not JobStatus.CANCELLED.can_transition_to(JobStatus.PENDING)

    @pytest.mark.parametrize(
        ("origem", "destino"),
        [
            # T-006.2: nenhum atalho pula a descoberta nem a selecao.
            (JobStatus.PENDING, JobStatus.SELECTING),
            (JobStatus.PENDING, JobStatus.CRAWLING),
            (JobStatus.PENDING, JobStatus.QUEUED_DOMAIN_LIMIT),
            (JobStatus.DISCOVERING, JobStatus.CRAWLING),
            (JobStatus.DISCOVERING, JobStatus.ANALYZING),
            (JobStatus.SELECTING, JobStatus.ANALYZING),
            (JobStatus.SELECTING, JobStatus.COMPLETED),
            (JobStatus.SELECTING, JobStatus.DISCOVERING),
            (JobStatus.QUEUED_DOMAIN_LIMIT, JobStatus.ANALYZING),
            (JobStatus.QUEUED_DOMAIN_LIMIT, JobStatus.SELECTING),
            (JobStatus.CRAWLING, JobStatus.SELECTING),
            (JobStatus.ANALYZING, JobStatus.CRAWLING),
        ],
    )
    def test_atalhos_no_fluxo_estendido_sao_recusados(
        self, origem: JobStatus, destino: JobStatus
    ) -> None:
        """T-006.2: a transicao invalida levanta erro de dominio, nao passa calada."""
        assert not origem.can_transition_to(destino)
        with pytest.raises(InvalidStatusTransition):
            _job(origem).transition_to(destino, now=NOW)

    def test_nao_transiciona_para_si_mesmo(self) -> None:
        for status in JobStatus:
            assert not status.can_transition_to(status)


class TestJobTransicao:
    def test_transicao_valida_retorna_nova_instancia(self) -> None:
        job = _job()
        novo = job.transition_to(JobStatus.DISCOVERING, now=NOW)

        assert novo.status is JobStatus.DISCOVERING
        assert novo.updated_at == NOW
        assert job.status is JobStatus.PENDING, "entidade original e imutavel"

    def test_transicao_invalida_levanta_erro_de_dominio(self) -> None:
        with pytest.raises(InvalidStatusTransition) as exc:
            _job().transition_to(JobStatus.COMPLETED, now=NOW)

        assert "pending" in str(exc.value)
        assert "completed" in str(exc.value)

    def test_conclusao_preenche_finished_at(self) -> None:
        job = _job(JobStatus.ANALYZING).transition_to(JobStatus.COMPLETED, now=NOW)
        assert job.finished_at == NOW

    def test_falha_registra_mensagem_de_erro(self) -> None:
        job = _job(JobStatus.CRAWLING).transition_to(
            JobStatus.FAILED, now=NOW, error_message="boom"
        )
        assert job.status is JobStatus.FAILED
        assert job.error_message == "boom"
        assert job.finished_at == NOW

    def test_conclusao_com_aviso_nao_e_falha(self) -> None:
        """CA-003.2 — sitemap invalido conclui com aviso, nao com erro."""
        job = _job(JobStatus.ANALYZING).transition_to(
            JobStatus.COMPLETED, now=NOW, warning_message="sitemap invalido"
        )
        assert job.status is JobStatus.COMPLETED
        assert job.warning_message == "sitemap invalido"
        assert job.error_message is None

    def test_cancelamento_registra_cancelled_at(self) -> None:
        job = _job(JobStatus.ANALYZING).transition_to(JobStatus.CANCELLED, now=NOW)
        assert job.cancelled_at == NOW
        assert job.finished_at == NOW


class TestJobProgresso:
    @pytest.mark.parametrize(
        ("total", "processadas", "esperado"),
        [(0, 0, 0), (10, 0, 0), (10, 5, 50), (10, 10, 100), (3, 1, 33)],
    )
    def test_percentual(self, total: int, processadas: int, esperado: int) -> None:
        job = Job(
            id="j",
            url="https://exemplo.com",
            total_pages=total,
            processed_pages=processadas,
        )
        assert job.progress_percent == esperado

    def test_percentual_nao_passa_de_100(self) -> None:
        job = Job(id="j", url="https://e.com", total_pages=5, processed_pages=9)
        assert job.progress_percent == 100


class TestFila:
    """T-005.8 — o worker assume e devolve jobs da fila."""

    def test_assumir_sai_de_pending_e_conta_tentativa(self) -> None:
        assumido = _job().claimed(now=NOW)

        assert assumido.status is JobStatus.DISCOVERING
        assert assumido.attempts == 1
        assert assumido.updated_at == NOW

    def test_so_job_pending_pode_ser_assumido(self) -> None:
        with pytest.raises(InvalidStatusTransition):
            _job(JobStatus.CRAWLING).claimed(now=NOW)

    @pytest.mark.parametrize(
        "status",
        [
            JobStatus.DISCOVERING,
            JobStatus.SELECTING,
            JobStatus.CRAWLING,
            JobStatus.ANALYZING,
            JobStatus.QUEUED_DOMAIN_LIMIT,
        ],
    )
    def test_job_em_andamento_volta_para_a_fila(self, status: JobStatus) -> None:
        devolvido = _job(status).returned_to_queue(now=NOW)

        assert devolvido.status is JobStatus.PENDING
        assert devolvido.updated_at == NOW

    @pytest.mark.parametrize("status", [JobStatus.COMPLETED, JobStatus.FAILED, JobStatus.CANCELLED])
    def test_job_terminado_nao_volta(self, status: JobStatus) -> None:
        with pytest.raises(InvalidStatusTransition):
            _job(status).returned_to_queue(now=NOW)


class TestSelecaoDePaginas:
    """T-006.2 e T-006.5 — selecao de paginas no dominio (CA-006.1, CA-006.3)."""

    def test_job_novo_nao_tem_selecao(self) -> None:
        job = _job()
        assert job.pages_list is None
        assert job.auto_select is False

    def test_selecting_sem_selecao_espera_o_usuario(self) -> None:
        """CA-006.5: e esse estado que faz o SSE mandar o cliente para a tela."""
        job = _job(JobStatus.SELECTING)

        assert job.awaiting_selection is True
        assert job.ready_for_analysis is False

    def test_selecting_com_selecao_esta_pronto_para_analise(self) -> None:
        job = _job(JobStatus.SELECTING).with_selection(["https://e.com/a"], limit=10)

        assert job.awaiting_selection is False
        assert job.ready_for_analysis is True

    @pytest.mark.parametrize(
        "status",
        [s for s in JobStatus if s is not JobStatus.SELECTING],
    )
    def test_fora_de_selecting_nenhum_dos_dois_vale(self, status: JobStatus) -> None:
        job = _job(status)
        assert job.awaiting_selection is False
        assert job.ready_for_analysis is False

    def test_selecao_grava_urls_e_total(self) -> None:
        job = _job(JobStatus.SELECTING).with_selection(
            ["https://e.com/a", "https://e.com/b"], limit=10, now=NOW
        )

        assert job.pages_list == ("https://e.com/a", "https://e.com/b")
        assert job.total_pages == 2
        assert job.updated_at == NOW

    def test_selecao_e_truncada_no_limite(self) -> None:
        """CA-006.3: 150 URLs com limite 100 viram exatamente 100."""
        urls = [f"https://e.com/p{n}" for n in range(150)]

        job = _job(JobStatus.SELECTING).with_selection(urls, limit=100)

        assert job.pages_list is not None
        assert len(job.pages_list) == 100
        assert job.total_pages == 100
        assert job.pages_list[0] == "https://e.com/p0"
        assert job.pages_list[-1] == "https://e.com/p99"

    def test_selecao_deduplica_preservando_a_ordem(self) -> None:
        job = _job(JobStatus.SELECTING).with_selection(
            ["https://e.com/b", "https://e.com/a", "https://e.com/b"], limit=10
        )

        assert job.pages_list == ("https://e.com/b", "https://e.com/a")

    def test_selecao_vazia_levanta_erro_de_dominio(self) -> None:
        with pytest.raises(EmptySelection):
            _job(JobStatus.SELECTING).with_selection([], limit=100)

    def test_limite_zero_tambem_e_selecao_vazia(self) -> None:
        with pytest.raises(EmptySelection):
            _job(JobStatus.SELECTING).with_selection(["https://e.com/a"], limit=0)

    def test_selecao_nao_muda_o_job_original(self) -> None:
        job = _job(JobStatus.SELECTING)

        job.with_selection(["https://e.com/a"], limit=10)

        assert job.pages_list is None


class TestFilaDeAnalise:
    """T-006.5 — o worker assume a segunda metade do job (CA-006.3)."""

    def test_assumir_para_analise_vai_para_crawling_e_conta_tentativa(self) -> None:
        pronto = _job(JobStatus.SELECTING).with_selection(["https://e.com/a"], limit=10)

        assumido = pronto.claimed_for_analysis(now=NOW)

        assert assumido.status is JobStatus.CRAWLING
        assert assumido.attempts == 1
        assert assumido.updated_at == NOW
        assert assumido.pages_list == ("https://e.com/a",)

    def test_job_sem_selecao_nao_pode_ser_assumido_para_analise(self) -> None:
        with pytest.raises(InvalidStatusTransition) as exc:
            _job(JobStatus.SELECTING).claimed_for_analysis(now=NOW)

        assert "selecao" in str(exc.value)

    @pytest.mark.parametrize(
        "status", [JobStatus.PENDING, JobStatus.DISCOVERING, JobStatus.ANALYZING]
    )
    def test_fora_de_selecting_a_transicao_e_invalida(self, status: JobStatus) -> None:
        com_selecao = replace(_job(status), pages_list=("https://e.com/a",))

        with pytest.raises(InvalidStatusTransition):
            com_selecao.claimed_for_analysis(now=NOW)

    def test_job_com_selecao_volta_para_selecting_nao_para_o_inicio(self) -> None:
        """Redescobrir nao acrescentaria nada, e a escolha do usuario vale."""
        interrompido = replace(
            _job(JobStatus.CRAWLING), pages_list=("https://e.com/a",), total_pages=1
        )

        devolvido = interrompido.returned_to_queue(now=NOW)

        assert devolvido.status is JobStatus.SELECTING
        assert devolvido.ready_for_analysis is True
        assert devolvido.pages_list == ("https://e.com/a",)


class TestLeaseDoJob:
    """T-011.1/T-011.5 — o lease que diz qual worker detem o job (CA-011.3)."""

    def test_job_novo_nasce_sem_lease(self) -> None:
        job = _job()

        assert job.locked_until is None
        assert job.lock_token is None
        assert job.lease_expired(now=NOW) is False

    def test_lease_gravado_guarda_token_e_vencimento(self) -> None:
        ate = NOW + timedelta(seconds=JOB_LEASE_SECS)

        leased = _job().claimed(now=NOW).leased(token="tok-1", until=ate)

        assert leased.lock_token == "tok-1"
        assert leased.locked_until == ate
        assert leased.lease_expired(now=NOW) is False
        assert leased.lease_expired(now=ate - timedelta(seconds=1)) is False

    def test_lease_vence_no_instante_do_prazo(self) -> None:
        """No limite ele ja venceu: o prazo e ate quando o worker tinha de falar."""
        ate = NOW + timedelta(seconds=JOB_LEASE_SECS)
        leased = _job().leased(token="tok-1", until=ate)

        assert leased.lease_expired(now=ate) is True
        assert leased.lease_expired(now=ate + timedelta(seconds=1)) is True

    def test_soltar_o_lease_nao_mexe_no_status(self) -> None:
        processando = _job().claimed(now=NOW).leased(token="tok-1", until=NOW)

        solto = processando.lease_released()

        assert solto.lock_token is None
        assert solto.locked_until is None
        assert solto.status is JobStatus.DISCOVERING
        assert solto.attempts == 1

    def test_job_terminado_solta_o_lease(self) -> None:
        """`completed` com dono gravado mentiria sobre quem o esta processando."""
        processando = _job(JobStatus.ANALYZING).leased(
            token="tok-1", until=NOW + timedelta(seconds=JOB_LEASE_SECS)
        )

        feito = processando.transition_to(JobStatus.COMPLETED, now=NOW)

        assert feito.lock_token is None
        assert feito.locked_until is None

    def test_devolver_para_a_fila_solta_o_lease(self) -> None:
        """Com lease no futuro, o job de volta na fila esperaria 5 min por nada."""
        processando = _job(JobStatus.DISCOVERING).leased(
            token="tok-1", until=NOW + timedelta(seconds=JOB_LEASE_SECS)
        )

        devolvido = processando.returned_to_queue(now=NOW)

        assert devolvido.status is JobStatus.PENDING
        assert devolvido.lock_token is None
        assert devolvido.locked_until is None


class TestLimiteDeTentativas:
    """T-011.6 — job que esgota `MAX_JOB_ATTEMPTS` sai da fila (CA-011.5)."""

    @pytest.mark.parametrize(
        ("attempts", "esgotado"), [(0, False), (1, False), (2, False), (3, True), (4, True)]
    )
    def test_esgota_ao_atingir_o_limite(self, attempts: int, esgotado: bool) -> None:
        """Comparado antes de contar a proxima: 3 tentativas gastas = acabou."""
        job = replace(_job(), attempts=attempts)

        assert job.attempts_exhausted(3) is esgotado

    def test_limite_nao_positivo_desliga_o_corte(self) -> None:
        job = replace(_job(), attempts=99)

        assert job.attempts_exhausted(0) is False
        assert job.attempts_exhausted(-1) is False

    def test_reprovado_explica_a_causa(self) -> None:
        job = replace(_job(), attempts=3)

        reprovado = job.exhausted(max_attempts=3, now=NOW)

        assert reprovado.status is JobStatus.FAILED
        assert reprovado.finished_at == NOW
        assert reprovado.error_message is not None
        assert "3" in reprovado.error_message
        assert "MAX_JOB_ATTEMPTS" in reprovado.error_message

    def test_reprova_tambem_o_job_parado_na_selecao(self) -> None:
        """A segunda metade do job tem o mesmo limite que a primeira."""
        pronto = replace(_job(JobStatus.SELECTING), attempts=3, pages_list=("https://e.com/a",))

        reprovado = pronto.exhausted(max_attempts=3, now=NOW)

        assert reprovado.status is JobStatus.FAILED
