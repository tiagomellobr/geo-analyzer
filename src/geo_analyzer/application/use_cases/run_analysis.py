"""Execucao da analise de um site (T-001.9).

Orquestra descoberta -> download -> criterios -> score -> persistencia, apenas
por portas: nao conhece httpx, SQLAlchemy nem OpenRouter.

Regras que o fluxo garante:

- o job caminha `pending -> discovering -> selecting -> crawling -> analyzing ->
  completed`, com o status gravado em cada etapa para o SSE ler (CA-001.6);
- falha de uma pagina nao aborta o job (CA-001.3): a pagina e gravada com
  `fetch_error` e o laco continua;
- sitemap ausente ou invalido conclui como `completed` com aviso (CA-003.2);
- pagina ja gravada nao e baixada de novo, o que torna o job reassumivel
  (CA-014.3);
- cancelamento externo interrompe o laco (CA-012.1).
"""

from __future__ import annotations

import logging
import uuid
from collections.abc import Sequence
from datetime import UTC, datetime

from geo_analyzer.application.errors import JobNotFound
from geo_analyzer.application.use_cases.discover_urls import DiscoverUrlsUseCase
from geo_analyzer.application.use_cases.evaluate_page import EvaluatePageUseCase
from geo_analyzer.domain.entities.job import Job, JobStatus
from geo_analyzer.domain.entities.page import Badge, Page
from geo_analyzer.domain.ports.fetcher import FetchedPage, HtmlFetcher
from geo_analyzer.domain.ports.repositories import JobRepository, PageRepository
from geo_analyzer.settings import Settings

logger = logging.getLogger(__name__)

ALL_PAGES_FAILED_WARNING = (
    "Nenhuma pagina pudo ser analisada: todas as tentativas de download falharam."
)
NO_URLS_WARNING = "Nenhuma URL para analisar."


class RunAnalysisUseCase:
    """Executa um job de analise do inicio ao fim."""

    def __init__(
        self,
        *,
        jobs: JobRepository,
        pages: PageRepository,
        fetcher: HtmlFetcher,
        evaluate: EvaluatePageUseCase,
        settings: Settings,
        discover: DiscoverUrlsUseCase | None = None,
    ) -> None:
        self._jobs = jobs
        self._pages = pages
        self._fetcher = fetcher
        self._evaluate = evaluate
        self._settings = settings
        self._discover = discover

    async def execute(self, job_id: str, *, urls: Sequence[str] | None = None) -> Job:
        """Roda o job. Erro de orquestracao reprova o job em vez de propagar."""
        job = await self._jobs.get(job_id)
        if job is None:
            raise JobNotFound(f"job '{job_id}' nao encontrado")

        try:
            return await self._run(job, urls)
        except Exception as exc:  # noqa: BLE001 - qualquer falha global vira job failed
            logger.exception("job %s falhou", job.id)
            atual = await self._jobs.get(job.id) or job
            if atual.status.is_terminal:
                return atual
            return await self._jobs.save(
                atual.transition_to(JobStatus.FAILED, now=_now(), error_message=str(exc))
            )

    # ------------------------------------------------------------- internals

    async def _run(self, job: Job, urls: Sequence[str] | None) -> Job:
        job = await self._advance(job, JobStatus.DISCOVERING)

        warning: str | None = None
        if urls is None:
            if self._discover is None:
                raise RuntimeError("nenhuma URL informada e nenhuma descoberta configurada")
            found = await self._discover.execute(job.url)
            selected = list(found.urls)
            warning = found.warning
        else:
            selected = list(urls)

        selected = selected[: self._settings.MAX_PAGES_PER_JOB]
        job = await self._jobs.save(
            job.transition_to(JobStatus.SELECTING, now=_now(), warning_message=warning)
        )
        job = await self._jobs.save(_with_totals(job, total=len(selected)))

        if not selected:
            job = await self._advance(job, JobStatus.CRAWLING)
            job = await self._advance(job, JobStatus.ANALYZING)
            return await self._jobs.save(
                job.transition_to(JobStatus.COMPLETED, now=_now(), warning_message=NO_URLS_WARNING)
            )

        job = await self._advance(job, JobStatus.CRAWLING)
        job = await self._advance(job, JobStatus.ANALYZING)

        analyzed, failed, llm_warnings = await self._process(job, selected)

        current = await self._jobs.get(job.id) or job
        if current.status is JobStatus.CANCELLED:
            return current

        final_warning = _final_warning(
            warning, analyzed=analyzed, failed=failed, llm_warnings=llm_warnings
        )
        return await self._jobs.save(
            current.transition_to(JobStatus.COMPLETED, now=_now(), warning_message=final_warning)
        )

    async def _process(self, job: Job, urls: Sequence[str]) -> tuple[int, int, tuple[str, ...]]:
        """Baixa e avalia cada URL. Devolve (analisadas, falhas, avisos de LLM)."""
        analyzed = 0
        failed = 0
        llm_warnings: tuple[str, ...] = ()

        for url in urls:
            current = await self._jobs.get(job.id) or job
            if current.status is JobStatus.CANCELLED:
                logger.info("job %s cancelado: interrompendo em %s", job.id, url)
                return analyzed, failed, llm_warnings

            if await self._pages.exists(job.id, url):
                analyzed += 1
                await self._jobs.save(_with_progress(current, processed=analyzed + failed))
                continue

            fetched = await self._fetcher.fetch(url)
            if not fetched.ok or fetched.content is None:
                failed += 1
                await self._pages.add(_failed_page(job.id, fetched), [])
            else:
                evaluation = await self._evaluate.execute(
                    fetched.content, profile=job.weight_profile
                )
                llm_warnings = llm_warnings or evaluation.warnings
                await self._pages.add(
                    Page(
                        id=str(uuid.uuid4()),
                        job_id=job.id,
                        url=url,
                        title=fetched.content.title,
                        word_count=fetched.content.word_count,
                        geo_score=evaluation.score.value,
                        badge=Badge.from_score(evaluation.score.value),
                    ),
                    list(evaluation.results.values()),
                )
                analyzed += 1

            current = await self._jobs.get(job.id) or job
            await self._jobs.save(_with_progress(current, processed=analyzed + failed))

        return analyzed, failed, llm_warnings

    async def _advance(self, job: Job, status: JobStatus) -> Job:
        return await self._jobs.save(job.transition_to(status, now=_now()))


def _failed_page(job_id: str, fetched: FetchedPage) -> Page:
    return Page(
        id=str(uuid.uuid4()),
        job_id=job_id,
        url=fetched.url,
        fetch_error=fetched.error or "falha desconhecida no download",
    )


def _with_totals(job: Job, *, total: int) -> Job:
    from dataclasses import replace

    return replace(job, total_pages=total, updated_at=_now())


def _with_progress(job: Job, *, processed: int) -> Job:
    from dataclasses import replace

    return replace(job, processed_pages=processed, updated_at=_now())


def _final_warning(
    discovery_warning: str | None,
    *,
    analyzed: int,
    failed: int,
    llm_warnings: Sequence[str],
) -> str | None:
    """Junta os avisos do job, do mais importante para o menos."""
    parts = [discovery_warning] if discovery_warning else []
    if analyzed == 0 and failed:
        parts.append(ALL_PAGES_FAILED_WARNING)
    parts.extend(llm_warnings)
    return " ".join(parts) if parts else None


def _now() -> datetime:
    return datetime.now(UTC)
