"""Cancelamento manual de um job (SPEC-013).

O cancelamento e uma **marca no banco**, nao uma ordem direta ao worker: quem
processa o job pode ser outro processo, em outra maquina, e nao ha canal para
interrompe-lo. O worker le a marca entre as paginas e para sozinho (CA-013.2),
preservando o que ja analisou.

Por isso o caso de uso termina em um `save` e nada mais: nenhuma espera pelo
worker, nenhum efeito colateral. A tela pode dizer "cancelado" na hora, porque
o status ja e esse — o que ainda falta e a pagina em curso terminar.
"""

from __future__ import annotations

import logging
from datetime import UTC, datetime

from geo_analyzer.application.errors import JobAlreadyFinished, JobNotFound
from geo_analyzer.domain.entities.job import Job, JobStatus
from geo_analyzer.domain.ports.repositories import JobRepository

logger = logging.getLogger(__name__)


class CancelJobUseCase:
    """Cancela um job ativo (CA-013.1)."""

    def __init__(self, *, jobs: JobRepository) -> None:
        self._jobs = jobs

    async def execute(self, job_id: str) -> Job:
        """Marca o job como `cancelled`.

        Levanta `JobNotFound` se ele nao existe e `JobAlreadyFinished` se ja
        esta `completed`, `failed` ou `cancelled` — inclusive quando ja estava
        cancelado, porque cancelar duas vezes nao e uma operacao sem efeito:
        reescrever `cancelled_at` apagaria a hora em que o usuario de fato
        cancelou.

        Qualquer status ativo e cancelavel, e e isso que a CA-013.1 lista: o job
        pode estar na fila, descobrindo, esperando selecao, esperando slot de
        dominio, baixando ou analisando.

        Como todo estado terminal, `cancelled` solta o lease do job no mesmo
        `save`. Isso nao entrega o job a outro worker — a fila so olha para os
        tres estados prontos, e nenhum deles e terminal —, e a renovacao recusada
        no worker que o processa ja tem tratamento: ele reconsulta o job, ve que
        terminou e nao anuncia reassuncao nenhuma (CA-011.3). O slot de crawl do
        dominio continua com ele ate que leia a marca e pare (CA-013.2).
        """
        job = await self._jobs.get(job_id)
        if job is None:
            raise JobNotFound(f"job '{job_id}' nao encontrado")
        if job.status.is_terminal:
            raise JobAlreadyFinished(f"job ja esta {job.status.value} e nao pode ser cancelado")

        cancelado = await self._jobs.save(
            job.transition_to(JobStatus.CANCELLED, now=datetime.now(UTC))
        )
        logger.info("job %s cancelado pelo usuario (estava em %s)", job.id, job.status.value)
        return cancelado
