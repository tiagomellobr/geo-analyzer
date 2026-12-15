"""Execucao da analise de um job, montada a partir da configuracao.

O `AnalysisRunner` isola *como* o job roda de *quem* pede que ele rode. Na Fase
1 a borda HTTP o chamava em `BackgroundTasks`; desde a Fase 5 quem o chama e o
`Worker`, que assume o job da fila — e a troca nao tocou nas rotas, que hoje so
enfileiram (CA-011.1).
"""

from __future__ import annotations

import logging
import time

from geo_analyzer.application.use_cases.detect_regression import DetectRegressionUseCase
from geo_analyzer.application.use_cases.discover_urls import DiscoverUrlsUseCase
from geo_analyzer.application.use_cases.evaluate_page import EvaluatePageUseCase
from geo_analyzer.application.use_cases.generate_summary import GenerateLlmSummaryUseCase
from geo_analyzer.application.use_cases.notify_webhooks import NotifyJobWebhooksUseCase
from geo_analyzer.application.use_cases.run_analysis import RunAnalysisUseCase
from geo_analyzer.domain.entities.job import Job
from geo_analyzer.domain.ports.llm import LlmGateway
from geo_analyzer.domain.ports.repositories import JobRepository, PageRepository
from geo_analyzer.infrastructure import metrics
from geo_analyzer.infrastructure.http.fetcher import HttpxHtmlFetcher
from geo_analyzer.infrastructure.http.resolver import SystemHostResolver
from geo_analyzer.infrastructure.http.sitemap import SitemapDiscovery
from geo_analyzer.observability import tracing
from geo_analyzer.observability.logging_setup import log_context
from geo_analyzer.settings import Settings

logger = logging.getLogger(__name__)


class AnalysisRunner:
    """Monta e executa o `RunAnalysisUseCase` de um job."""

    def __init__(
        self,
        *,
        settings: Settings,
        jobs: JobRepository,
        pages: PageRepository,
        llm: LlmGateway | None = None,
        llm_disabled_warning: str | None = None,
        notify: NotifyJobWebhooksUseCase | None = None,
    ) -> None:
        self._settings = settings
        self._jobs = jobs
        self._pages = pages
        self._llm = llm
        self._notify = notify
        """Notificacao de webhooks ao fim do job (CA-016.2). None = ninguem avisa."""
        self._llm_disabled_warning = llm_disabled_warning
        """Motivo da IA estar fora, quando ela esta fora por algo diferente de
        chave ausente (modelo indisponivel, CA-002.3)."""

    async def run(self, job_id: str) -> None:
        """Executa o job inteiro. Nao levanta: o estado final fica no proprio job.

        Terminado o job, os webhooks assinantes sao avisados (CA-016.2). O aviso
        acontece aqui, e nao dentro do caso de uso: quem analisa nao precisa
        saber que existe notificacao, e o estado final que o evento descreve so
        existe depois que `execute` devolve.
        """
        with log_context(job_id=job_id), tracing.span("analyze_job", job_id=job_id):
            await self._run_instrumented(job_id)

    async def _run_instrumented(self, job_id: str) -> None:
        """O job em si, ja dentro do contexto de log e do span raiz."""
        started = time.perf_counter()
        fetcher = HttpxHtmlFetcher(self._settings)
        sitemap = SitemapDiscovery(self._settings)
        try:
            use_case = RunAnalysisUseCase(
                jobs=self._jobs,
                pages=self._pages,
                fetcher=fetcher,
                evaluate=self._build_evaluate(),
                settings=self._settings,
                discover=DiscoverUrlsUseCase(
                    sitemap=sitemap,
                    resolver=SystemHostResolver(),
                    settings=self._settings,
                ),
                summarize=self._build_summarize(),
                detect_regression=DetectRegressionUseCase(
                    jobs=self._jobs,
                    pages=self._pages,
                    threshold=self._settings.REGRESSION_THRESHOLD,
                ),
            )
            job = await use_case.execute(job_id)
            if job.status.is_terminal:
                # So job terminado entra no histograma (CA-018.2). A passada que
                # para em `selecting` esperando o usuario mediria o tempo de
                # leitura dele, nao o do sistema.
                metrics.METRICS.observe_job(duration_secs=time.perf_counter() - started)
            await self._announce(job)
        except Exception:
            logger.exception("execucao do job %s terminou em erro nao tratado", job_id)
        finally:
            await fetcher.aclose()
            await sitemap.aclose()

    async def _announce(self, job: Job) -> None:
        """Enfileira os eventos do job terminado, se ha quem os receba.

        O caso de uso ja engole as proprias falhas; o `if` aqui so evita o
        trabalho quando nenhum dispatcher foi montado (teste, ou processo sem
        webhooks configurados).
        """
        if self._notify is None:
            return
        await self._notify.execute(job)

    def _build_summarize(self) -> GenerateLlmSummaryUseCase:
        """Resumo por pagina (CA-004.1). Mesma regra da avaliacao: IA desligada
        pela verificacao de modelo nao e consultada."""
        return GenerateLlmSummaryUseCase(None if self._llm_disabled_warning else self._llm)

    def _build_evaluate(self) -> EvaluatePageUseCase:
        if self._llm_disabled_warning:
            return EvaluatePageUseCase(
                None,
                profile=self._settings.WEIGHT_PROFILE,
                disabled_warning=self._llm_disabled_warning,
                metrics=metrics.METRICS,
            )
        return EvaluatePageUseCase(
            self._llm, profile=self._settings.WEIGHT_PROFILE, metrics=metrics.METRICS
        )
