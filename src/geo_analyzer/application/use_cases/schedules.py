"""Agendamentos de reanalise: criacao e disparo (T-007.6, CA-007.4).

Duas responsabilidades, as duas fora da borda HTTP porque nenhuma e decisao de
apresentacao:

- `CreateScheduleUseCase` monta o agendamento com o primeiro horario ja
  calculado. A primeira execucao fica **um periodo a frente**, nao agora: criar
  um agendamento diario nao e pedir uma analise imediata, e quem quer resultado
  na hora tem o botao "Analisar" na home;
- `RunDueSchedulesUseCase` e o que o laco do worker chama a cada 5 minutos.
  Ele nao analisa nada: enfileira um job `pending` normal, igual ao que a rota
  `POST /analyze` cria, com `auto_select=true` (CA-007.4). Toda a Fase 6 e a
  resiliencia da Fase 3 valem sem uma linha a mais.

O reagendamento acontece dentro de `claim_due`, no mesmo commit do claim: e o
que garante que dois workers nao enfileirem a mesma reanalise e que horarios
perdidos nao acumulem.
"""

from __future__ import annotations

import logging
import uuid
from collections.abc import Sequence
from datetime import UTC, datetime

from geo_analyzer.domain.entities.activity import ActivityAction, ActivityEntity
from geo_analyzer.domain.entities.job import Job, JobStatus
from geo_analyzer.domain.entities.schedule import Frequency, ScheduledAnalysis
from geo_analyzer.domain.ports.repositories import (
    ActivityLog,
    JobRepository,
    ScheduleRepository,
)

logger = logging.getLogger(__name__)


class CreateScheduleUseCase:
    """Cria o agendamento de um site ja normalizado e validado pela borda."""

    def __init__(self, *, schedules: ScheduleRepository) -> None:
        self._schedules = schedules

    async def execute(
        self,
        site_url: str,
        frequency: Frequency,
        *,
        now: datetime | None = None,
    ) -> ScheduledAnalysis:
        """Levanta `ScheduleAlreadyExists` quando o site ja tem agendamento."""
        moment = now or datetime.now(UTC)
        return await self._schedules.add(
            ScheduledAnalysis(
                id=str(uuid.uuid4()),
                site_url=site_url,
                frequency=frequency,
                next_run_at=frequency.advance(moment),
                active=True,
                auto_select=True,
                created_at=moment,
            )
        )


class RunDueSchedulesUseCase:
    """Enfileira um job para cada agendamento vencido (CA-007.4)."""

    def __init__(
        self,
        *,
        schedules: ScheduleRepository,
        jobs: JobRepository,
        weight_profile: str,
        activity: ActivityLog | None = None,
    ) -> None:
        self._schedules = schedules
        self._jobs = jobs
        self._weight_profile = weight_profile
        self._activity = activity
        """Log de atividades (CA-010.4), opcional.

        O agendamento cria job sem ninguem olhando, e e justamente esse que o
        log precisa explicar: sem a linha, a lista de analises mostraria uma
        execucao de madrugada que o operador nao pediu e nao saberia de onde
        veio. Opcional porque o teste do laco do worker nao precisa de log para
        verificar o enfileiramento.
        """

    async def execute(self, *, now: datetime | None = None) -> Sequence[Job]:
        """Devolve os jobs criados. Lista vazia quando nada venceu.

        Falha ao criar **um** job nao impede os demais: um site fora do ar na
        hora errada nao pode cancelar a reanalise dos outros. O agendamento que
        falhou ja foi reagendado por `claim_due` e tenta de novo no periodo
        seguinte, em vez de repetir em loop.
        """
        moment = now or datetime.now(UTC)
        due = await self._schedules.claim_due(now=moment)
        created: list[Job] = []
        for schedule in due:
            try:
                created.append(await self._enqueue(schedule, moment))
            except Exception:  # noqa: BLE001 - um agendamento nao derruba os outros
                logger.exception(
                    "agendamento %s (%s): falha ao enfileirar a reanalise",
                    schedule.id,
                    schedule.site_url,
                )
        return created

    async def _enqueue(self, schedule: ScheduledAnalysis, now: datetime) -> Job:
        job = await self._jobs.add(
            Job(
                id=str(uuid.uuid4()),
                url=schedule.site_url,
                status=JobStatus.PENDING,
                weight_profile=self._weight_profile,
                auto_select=schedule.auto_select,
                created_at=now,
            )
        )
        if self._activity is not None:
            await self._activity.record(
                ActivityAction.JOB_CREATED,
                ActivityEntity.JOB,
                job.id,
                details={
                    "url": job.url,
                    "weight_profile": job.weight_profile,
                    "origin": "schedule",
                    "schedule_id": schedule.id,
                },
            )
        logger.info(
            "agendamento %s (%s, %s): job %s enfileirado",
            schedule.id,
            schedule.site_url,
            schedule.frequency.value,
            job.id,
        )
        return job
