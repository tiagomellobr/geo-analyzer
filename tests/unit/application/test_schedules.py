"""T-007.6 — criacao e disparo de agendamentos (CA-007.4). Sem banco, sem rede."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from geo_analyzer.application.use_cases.schedules import (
    CreateScheduleUseCase,
    RunDueSchedulesUseCase,
)
from geo_analyzer.domain.entities.job import JobStatus
from geo_analyzer.domain.entities.schedule import Frequency, ScheduledAnalysis
from geo_analyzer.domain.errors import ScheduleAlreadyExists
from tests.doubles import InMemoryJobRepository, InMemoryScheduleRepository

SITE = "https://site.com/"
OUTRO = "https://outro.com/"
BASE = datetime(2026, 12, 10, 3, 0, tzinfo=UTC)


@pytest.fixture
def schedules() -> InMemoryScheduleRepository:
    return InMemoryScheduleRepository()


@pytest.fixture
def jobs() -> InMemoryJobRepository:
    return InMemoryJobRepository()


def _runner(
    schedules: InMemoryScheduleRepository, jobs: InMemoryJobRepository
) -> RunDueSchedulesUseCase:
    return RunDueSchedulesUseCase(schedules=schedules, jobs=jobs, weight_profile="factual")


async def _agendar(
    schedules: InMemoryScheduleRepository,
    *,
    site: str = SITE,
    frequency: Frequency = Frequency.DAILY,
    next_run_at: datetime = BASE,
    active: bool = True,
) -> ScheduledAnalysis:
    return await schedules.add(
        ScheduledAnalysis(
            id=f"s-{site}",
            site_url=site,
            frequency=frequency,
            next_run_at=next_run_at,
            active=active,
        )
    )


class TestCriacao:
    async def test_primeira_execucao_fica_um_periodo_a_frente(
        self, schedules: InMemoryScheduleRepository
    ) -> None:
        """Criar um agendamento nao e pedir uma analise imediata."""
        criado = await CreateScheduleUseCase(schedules=schedules).execute(
            SITE, Frequency.WEEKLY, now=BASE
        )
        assert criado.next_run_at == BASE + timedelta(days=7)
        assert criado.is_due(BASE) is False

    async def test_nasce_ativo_e_automatico(self, schedules: InMemoryScheduleRepository) -> None:
        """CA-007.4: o agendamento roda sem intervencao humana."""
        criado = await CreateScheduleUseCase(schedules=schedules).execute(
            SITE, Frequency.DAILY, now=BASE
        )
        assert criado.active is True
        assert criado.auto_select is True

    async def test_segundo_agendamento_do_mesmo_site_e_rejeitado(
        self, schedules: InMemoryScheduleRepository
    ) -> None:
        use_case = CreateScheduleUseCase(schedules=schedules)
        await use_case.execute(SITE, Frequency.DAILY, now=BASE)
        with pytest.raises(ScheduleAlreadyExists):
            await use_case.execute(SITE, Frequency.WEEKLY, now=BASE)


class TestDisparo:
    async def test_enfileira_job_pendente_e_automatico(
        self, schedules: InMemoryScheduleRepository, jobs: InMemoryJobRepository
    ) -> None:
        await _agendar(schedules)
        criados = await _runner(schedules, jobs).execute(now=BASE)

        assert len(criados) == 1
        job = criados[0]
        assert job.url == SITE
        assert job.status is JobStatus.PENDING
        assert job.auto_select is True
        assert job.weight_profile == "factual"

    async def test_nada_vencido_nao_cria_job(
        self, schedules: InMemoryScheduleRepository, jobs: InMemoryJobRepository
    ) -> None:
        await _agendar(schedules, next_run_at=BASE + timedelta(hours=1))
        assert await _runner(schedules, jobs).execute(now=BASE) == []
        assert jobs.jobs == {}

    async def test_pausado_nao_dispara(
        self, schedules: InMemoryScheduleRepository, jobs: InMemoryJobRepository
    ) -> None:
        await _agendar(schedules, active=False, next_run_at=BASE - timedelta(days=5))
        assert await _runner(schedules, jobs).execute(now=BASE) == []

    async def test_dispara_todos_os_vencidos_de_uma_vez(
        self, schedules: InMemoryScheduleRepository, jobs: InMemoryJobRepository
    ) -> None:
        await _agendar(schedules, site=SITE)
        await _agendar(schedules, site=OUTRO)
        criados = await _runner(schedules, jobs).execute(now=BASE)
        assert {job.url for job in criados} == {SITE, OUTRO}

    async def test_app_desligado_tres_dias_roda_uma_unica_vez_na_volta(
        self, schedules: InMemoryScheduleRepository, jobs: InMemoryJobRepository
    ) -> None:
        """CA-007.4: horarios perdidos nao acumulam."""
        await _agendar(schedules, next_run_at=BASE - timedelta(days=3))
        runner = _runner(schedules, jobs)

        primeira = await runner.execute(now=BASE)
        segunda = await runner.execute(now=BASE)

        assert len(primeira) == 1
        assert segunda == []
        assert len(jobs.jobs) == 1

    async def test_reagenda_a_partir_do_disparo(
        self, schedules: InMemoryScheduleRepository, jobs: InMemoryJobRepository
    ) -> None:
        agendado = await _agendar(schedules, next_run_at=BASE - timedelta(days=3))
        await _runner(schedules, jobs).execute(now=BASE)
        depois = await schedules.get(agendado.id)
        assert depois is not None
        assert depois.next_run_at == BASE + timedelta(days=1)
        assert depois.last_run_at == BASE


class TestResiliencia:
    async def test_falha_em_um_agendamento_nao_impede_os_outros(
        self, schedules: InMemoryScheduleRepository
    ) -> None:
        class JobsQueFalhamNoPrimeiro(InMemoryJobRepository):
            async def add(self, job: object) -> object:  # type: ignore[override]
                if job.url == SITE:  # type: ignore[attr-defined]
                    raise RuntimeError("banco fora")
                return await super().add(job)  # type: ignore[arg-type]

        jobs = JobsQueFalhamNoPrimeiro()
        await _agendar(schedules, site=SITE)
        await _agendar(schedules, site=OUTRO)

        criados = await _runner(schedules, jobs).execute(now=BASE)

        assert [job.url for job in criados] == [OUTRO]


# ------------------------------------------------- log de atividades (CA-010.4)


async def test_job_do_agendamento_entra_no_log(
    schedules: InMemoryScheduleRepository, jobs: InMemoryJobRepository
) -> None:
    """CA-010.4: e a unica analise que nasce sem ninguem olhando.

    Sem esta linha, a lista mostraria uma execucao de madrugada que o operador
    nao pediu e nao teria como saber de onde veio — dai o `origin`.
    """
    from geo_analyzer.domain.entities.activity import ActivityAction, ActivityEntity
    from tests.doubles import InMemoryActivityLog

    activity = InMemoryActivityLog()
    schedule = await _agendar(schedules, site=SITE, next_run_at=BASE)
    use_case = RunDueSchedulesUseCase(
        schedules=schedules, jobs=jobs, weight_profile="factual", activity=activity
    )

    (job,) = await use_case.execute(now=BASE + timedelta(minutes=1))

    (registro,) = activity.entries
    assert registro.action is ActivityAction.JOB_CREATED
    assert registro.entity is ActivityEntity.JOB
    assert registro.entity_id == job.id
    assert registro.details["origin"] == "schedule"
    assert registro.details["schedule_id"] == schedule.id
    assert registro.details["url"] == SITE


async def test_agendamento_que_nao_venceu_nao_registra_nada(
    schedules: InMemoryScheduleRepository, jobs: InMemoryJobRepository
) -> None:
    """Nenhum job criado, nenhuma linha: o log conta o que aconteceu."""
    from tests.doubles import InMemoryActivityLog

    activity = InMemoryActivityLog()
    await _agendar(schedules, site=SITE, next_run_at=BASE + timedelta(hours=2))
    use_case = RunDueSchedulesUseCase(
        schedules=schedules, jobs=jobs, weight_profile="factual", activity=activity
    )

    assert await use_case.execute(now=BASE) == []
    assert activity.entries == []


async def test_dois_agendamentos_vencidos_geram_duas_linhas(
    schedules: InMemoryScheduleRepository, jobs: InMemoryJobRepository
) -> None:
    """Uma linha por job criado — o criterio da T-010.5 vale aqui tambem."""
    from tests.doubles import InMemoryActivityLog

    activity = InMemoryActivityLog()
    await _agendar(schedules, site=SITE, next_run_at=BASE)
    await _agendar(schedules, site=OUTRO, next_run_at=BASE)
    use_case = RunDueSchedulesUseCase(
        schedules=schedules, jobs=jobs, weight_profile="factual", activity=activity
    )

    criados = await use_case.execute(now=BASE + timedelta(minutes=1))

    assert len(criados) == 2
    assert len(activity.entries) == 2
    assert {entry.entity_id for entry in activity.entries} == {job.id for job in criados}


async def test_sem_log_o_agendador_continua_funcionando(
    schedules: InMemoryScheduleRepository, jobs: InMemoryJobRepository
) -> None:
    """`activity` e opcional: o laco do worker nao depende do log para enfileirar."""
    await _agendar(schedules, site=SITE, next_run_at=BASE)

    criados = await _runner(schedules, jobs).execute(now=BASE + timedelta(minutes=1))

    assert len(criados) == 1
    assert criados[0].status is JobStatus.PENDING
