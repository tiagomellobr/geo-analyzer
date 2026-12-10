"""Deteccao de regressao ao fim de um job (T-007.5, CA-007.3).

Roda no worker, dentro do `RunAnalysisUseCase`, no momento em que a analise
termina: compara o GEO Score medio do job com o da execucao anterior do mesmo
site e, se a queda alcanca `REGRESSION_THRESHOLD`, devolve a nota que vai
gravada em `jobs.regression_note`.

Por que gravar em vez de calcular na hora de desenhar o dashboard: o job
anterior pode ser excluido depois, e o alerta tem de continuar dizendo o que
foi observado quando a comparacao era possivel. Tambem e o que permite a Fase
13 disparar o webhook `regression.detected` sem refazer a conta.

Nada aqui reprova um job: falha ao consultar o historico significa job sem
alerta, nunca job com erro. Pela mesma razao o alerta se cala quando as duas
execucoes usaram perfis de peso diferentes: um alerta automatico afirma que o
**conteudo** piorou, e trocar o perfil muda o score sem que uma palavra do site
tenha mudado.
"""

from __future__ import annotations

import logging
from datetime import UTC, datetime

from geo_analyzer.application.queries.compare import average_score
from geo_analyzer.application.use_cases.compare_jobs import CompareJobsUseCase, same_profile
from geo_analyzer.domain.entities.job import Job
from geo_analyzer.domain.entities.regression import RegressionNote, detect_regression
from geo_analyzer.domain.ports.repositories import JobRepository, PageRepository

logger = logging.getLogger(__name__)


class DetectRegressionUseCase:
    """Compara o job com a execucao anterior do site e devolve a nota, ou None."""

    def __init__(
        self,
        *,
        jobs: JobRepository,
        pages: PageRepository,
        threshold: float,
    ) -> None:
        self._jobs = jobs
        self._pages = pages
        self._threshold = threshold
        self._previous = CompareJobsUseCase(jobs=jobs, pages=pages)

    @property
    def enabled(self) -> bool:
        """`REGRESSION_THRESHOLD <= 0` desliga o alerta (CA-007.3)."""
        return self._threshold > 0

    async def execute(self, job: Job, *, now: datetime | None = None) -> RegressionNote | None:
        """Nunca levanta: qualquer falha vira "sem alerta" e o job conclui igual."""
        if not self.enabled:
            return None
        try:
            previous = await self._previous.previous_of(job)
            if previous is None:
                return None
            if not same_profile(job, previous):
                logger.info(
                    "job %s: sem alerta de regressao — perfil mudou de %s para %s",
                    job.id,
                    previous.weight_profile,
                    job.weight_profile,
                )
                return None
            note = detect_regression(
                previous_job_id=previous.id,
                previous_score=average_score(await self._pages.list_for_job(previous.id)),
                current_score=average_score(await self._pages.list_for_job(job.id)),
                threshold=self._threshold,
                now=now or datetime.now(UTC),
            )
        except Exception:  # noqa: BLE001 - alerta nunca reprova o job
            logger.exception("job %s: deteccao de regressao falhou", job.id)
            return None
        if note is not None:
            logger.warning(
                "job %s: regressao de %.1f ponto(s) em %s (anterior %s)",
                job.id,
                note.drop,
                job.url,
                note.previous_job_id,
            )
        return note
