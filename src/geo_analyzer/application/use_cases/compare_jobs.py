"""Comparacao de um job com a execucao anterior do mesmo site (T-007.4, CA-007.2).

O caso de uso faz o que a funcao pura `build_comparison` nao pode fazer: achar
**qual** e a execucao anterior. A regra e estreita de proposito — o job
`completed` imediatamente anterior do mesmo `site_url`, pelo `created_at`. Nao
o anterior "com score parecido", nem o ultimo bem-sucedido de qualquer site:
comparar duas coisas diferentes e pior que nao comparar.

Duas restricoes que o caso de uso aplica e que vale enunciar:

- **a busca e uma consulta dirigida ao banco**, nao um recorte de uma pagina de
  historico. Trazer as N execucoes mais recentes e filtrar em memoria acha o
  vizinho do job mais novo e perde o de qualquer job fora das N — um site com
  agendamento diario passa de 100 execucoes em pouco mais de tres meses;
- **so job concluido tem com que comparar.** Um job em andamento ainda nao
  gravou as paginas dele, e comparar nesse estado apresentaria todas as paginas
  da execucao anterior como "removidas" — dizendo que o site perdeu paginas
  quando o crawl apenas nao chegou nelas.
"""

from __future__ import annotations

from geo_analyzer.application.errors import JobNotFound
from geo_analyzer.application.queries.compare import (
    ComparisonView,
    build_comparison,
    same_profile,
)
from geo_analyzer.domain.entities.job import Job, JobStatus
from geo_analyzer.domain.ports.repositories import JobRepository, PageRepository


class CompareJobsUseCase:
    """Monta a comparacao de um job com o anterior, ou informa que nao ha anterior."""

    def __init__(self, *, jobs: JobRepository, pages: PageRepository) -> None:
        self._jobs = jobs
        self._pages = pages

    async def execute(self, job_id: str) -> ComparisonView | None:
        """None quando nao ha o que comparar (job em andamento ou sem anterior).

        Levanta `JobNotFound` se o job nao existe — "nao existe" e "nao tem
        anterior" sao respostas HTTP diferentes (404 contra uma tela
        explicando).
        """
        current = await self._jobs.get(job_id)
        if current is None:
            raise JobNotFound(f"job '{job_id}' nao encontrado")

        if not is_comparable(current):
            return None
        previous = await self.previous_of(current)
        if previous is None:
            return None

        return build_comparison(
            current,
            previous,
            await self._pages.list_for_job(current.id),
            await self._pages.list_for_job(previous.id),
        )

    async def previous_of(self, job: Job) -> Job | None:
        """O job `completed` imediatamente anterior do mesmo site.

        Usado tambem pela deteccao de regressao (CA-007.3), que chama com o job
        ainda **antes** da transicao para `completed` — por isso o filtro de
        "job comparavel" fica em `execute` e no dashboard, nao aqui.
        """
        if job.created_at is None:
            return None
        return await self._jobs.previous_completed(job.url, before=job.created_at)


def is_comparable(job: Job) -> bool:
    """O job ja tem um retrato completo para comparar?

    Job em andamento tem apenas parte das paginas gravadas, e `created_at`
    ausente significa job que nunca foi persistido.
    """
    return job.status is JobStatus.COMPLETED and job.created_at is not None


__all__ = ["CompareJobsUseCase", "is_comparable", "same_profile"]
"""`same_profile` e reexportado: mora na query pura, mas quem decide alertar
(CA-007.3) conhece este modulo, nao a view."""
