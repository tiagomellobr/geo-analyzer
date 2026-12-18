"""Remocao de paginas do resultado de uma analise (CA-001.11).

Nem tudo que o crawler baixou interessa no relatorio: pagina de login, carrinho,
politica de privacidade, uma URL duplicada que o sitemap listou duas vezes com
parametros diferentes. Enquanto ela esta no job, ela puxa a media do site e
aparece no "top 5 oportunidades" como se fosse conteudo a melhorar.

Remove **varias de uma vez**: a curadoria do resultado e feita olhando a tabela
inteira ("essas quatro nao sao conteudo"), e uma remocao por vez custaria quatro
confirmacoes e quatro recalculos para chegar no mesmo lugar.

A remocao e **definitiva**: a pagina sai do banco e leva junto, por CASCADE, os
resultados por criterio, as notas, as sugestoes de reescrita e o status das
recomendacoes. Foi a escolha deliberada em vez de uma flag `excluded`, porque
media, contadores, comparacao, PDF, benchmark e API leem todos das linhas que
existem: apagando, os numeros se corrigem sozinhos, e nao ha um filtro novo para
alguem esquecer em um desses lugares e mostrar um total inconsistente.

Tres regras moram aqui:

- **so job terminado.** Em job vivo `total_pages`/`processed_pages` sao do
  worker, e o laco de analise ainda pode gravar a pagina de novo — remover no
  meio disputaria a escrita com ele e mostraria um progresso que anda para tras;
- **os contadores do job acompanham** (`Job.recounted`): `total_pages` e o
  tamanho da selecao, e mante-lo faria o job dizer "50 paginas" com 49 no banco;
- **a analise do job e refeita sobre o que sobrou.** Media, contadores e top 5
  ja saem das paginas a cada abertura da tela, mas o alerta de regressao
  (CA-007.3) foi *gravado* no fim da analise: sem recalcula-lo, o job continuaria
  anunciando uma queda apurada com a pagina removida dentro. O alerta e
  recalculado contra a mesma execucao anterior e **apagado** quando a queda
  deixa de alcancar o limite.

O webhook `regression.detected` nao e redisparado: ele anuncia o fim de uma
analise, e remover pagina e curadoria do operador, nao uma execucao nova.

O PDF em cache do job e invalidado por quem chama (a borda tem o cache em maos):
dado de pagina removida nao pode voltar em um documento ja renderizado.
"""

from __future__ import annotations

import logging
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime

from geo_analyzer.application.errors import JobNotFinished, JobNotFound, PageNotFound
from geo_analyzer.application.use_cases.detect_regression import DetectRegressionUseCase
from geo_analyzer.domain.entities.activity import ActivityAction, ActivityEntity
from geo_analyzer.domain.entities.job import Job
from geo_analyzer.domain.ports.repositories import ActivityLog, JobRepository, PageRepository

logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class RemovedPages:
    """O que saiu e o que sobrou, para a tela avisar."""

    job: Job
    urls: tuple[str, ...]
    """URLs removidas: a tela as conta no aviso, e depois elas nao existem mais."""
    remaining: int
    missing: tuple[str, ...] = ()
    """Ids pedidos que nao estavam no job (ja removidos em outra aba, por exemplo)."""

    @property
    def count(self) -> int:
        return len(self.urls)


class RemovePagesUseCase:
    """Apaga paginas analisadas, reconta o job e refaz o alerta de regressao."""

    def __init__(
        self,
        *,
        jobs: JobRepository,
        pages: PageRepository,
        activity: ActivityLog | None = None,
        detect_regression: DetectRegressionUseCase | None = None,
    ) -> None:
        self._jobs = jobs
        self._pages = pages
        self._activity = activity
        self._detect_regression = detect_regression

    async def execute(self, job_id: str, page_ids: Sequence[str]) -> RemovedPages:
        """Levanta `JobNotFound`, `JobNotFinished` ou `PageNotFound`.

        `PageNotFound` so quando **nenhum** dos ids pedidos existia no job: com
        um lote, o id que sumiu entre a abertura da tela e o envio nao pode
        impedir a remocao dos outros.
        """
        job = await self._jobs.get(job_id)
        if job is None:
            raise JobNotFound(f"job '{job_id}' nao encontrado")
        if not job.status.is_terminal:
            raise JobNotFinished(
                f"job em '{job.status.value}' ainda esta sendo processado: "
                "aguarde a analise terminar para remover paginas"
            )

        removed: list[str] = []
        missing: list[str] = []
        for page_id in dict.fromkeys(page_ids):
            # A URL e lida antes do DELETE: depois nao existe mais de onde
            # tira-la, e um aviso (ou uma linha de log) sem dizer qual pagina
            # saiu nao serve.
            page = await self._pages.get(page_id)
            if page is None or page.job_id != job_id:
                missing.append(page_id)
                continue
            if not await self._pages.delete(job_id, page_id):
                missing.append(page_id)
                continue
            removed.append(page.url)
            if self._activity is not None:
                await self._activity.record(
                    ActivityAction.PAGE_DELETED,
                    ActivityEntity.PAGE,
                    page_id,
                    details={"url": page.url, "job_id": job_id, "site": job.url},
                )

        if not removed:
            raise PageNotFound(f"nenhuma das paginas pedidas esta no job '{job_id}'")

        remaining = len(await self._pages.list_for_job(job_id))
        recounted = job.recounted(remaining, now=datetime.now(UTC))
        saved = await self._jobs.save(await self._with_fresh_regression(recounted))

        logger.info(
            "job %s: %s pagina(s) removida(s), %s restantes", job_id, len(removed), remaining
        )
        return RemovedPages(
            job=saved,
            urls=tuple(removed),
            remaining=remaining,
            missing=tuple(missing),
        )

    # ------------------------------------------------------------- internals

    async def _with_fresh_regression(self, job: Job) -> Job:
        """Refaz o alerta da CA-007.3 sobre as paginas que sobraram.

        Sem detector montado, o alerta antigo e **apagado** em vez de mantido: a
        media que o gerou nao existe mais, e um numero velho ao lado de uma
        media nova e pior do que nenhum alerta.
        """
        if self._detect_regression is None or not self._detect_regression.enabled:
            return job.with_regression(None)
        return job.with_regression(await self._detect_regression.execute(job))
