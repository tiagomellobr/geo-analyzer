"""Execucao da analise de um site (T-001.9).

Orquestra descoberta -> download -> criterios -> score -> persistencia, apenas
por portas: nao conhece httpx, SQLAlchemy nem OpenRouter.

Regras que o fluxo garante:

- o job caminha `pending -> discovering -> selecting -> crawling -> analyzing ->
  completed`, com o status gravado em cada etapa para o SSE ler (CA-001.6); o
  job assumido pelo worker ja chega em `discovering`;
- falha de uma pagina nao aborta o job (CA-001.3): a pagina e gravada com
  `fetch_error` e o laco continua;
- sitemap ausente ou invalido conclui como `completed` com aviso (CA-003.2);
- URL ignorada na descoberta (robots.txt, outro host) e gravada com o motivo em
  `job_skipped_urls`, e o aviso do job resume a contagem por motivo (CA-003.3);
- ao fim da analise de cada pagina, o LLM gera o resumo em `pages.llm_summary`
  (CA-004.1); sem IA ou com falha dela, o resumo fica `None` e o job segue;
- pagina ja gravada nao e baixada de novo, o que torna o job reassumivel
  (CA-014.3);
- cancelamento externo interrompe o laco (CA-012.1).
"""

from __future__ import annotations

import logging
import uuid
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime

from geo_analyzer.application.errors import JobNotFound
from geo_analyzer.application.use_cases.discover_urls import DiscoverUrlsUseCase
from geo_analyzer.application.use_cases.evaluate_page import (
    AI_DISABLED_WARNING,
    EvaluatePageUseCase,
    PageEvaluation,
)
from geo_analyzer.application.use_cases.generate_summary import GenerateLlmSummaryUseCase
from geo_analyzer.domain.entities.criterion import CriterionName
from geo_analyzer.domain.entities.job import Job, JobStatus
from geo_analyzer.domain.entities.page import Badge, Page
from geo_analyzer.domain.entities.skipped_url import SkippedUrl, SkipReason
from geo_analyzer.domain.ports.fetcher import FetchedPage, HtmlFetcher
from geo_analyzer.domain.ports.repositories import JobRepository, PageRepository
from geo_analyzer.settings import Settings

logger = logging.getLogger(__name__)

ALL_PAGES_FAILED_WARNING = (
    "Nenhuma pagina pudo ser analisada: todas as tentativas de download falharam."
)
NO_URLS_WARNING = "Nenhuma URL para analisar."


@dataclass(slots=True)
class _LlmTally:
    """Acumula, ao longo do job, o que a IA deixou de avaliar.

    Guardar o aviso da primeira pagina nao serve: se a pagina 1 e avaliada pelo
    LLM e as 49 seguintes caem em timeout, o job concluiria sem aviso nenhum e o
    usuario leria scores heuristicos como se fossem da IA. Por outro lado, um
    aviso por pagina e por criterio daria 200 linhas em um job de 50 paginas.
    Entao: contamos paginas afetadas e reunimos os criterios, uma linha so.
    """

    disabled_warning: str | None = None
    pages: int = 0
    criteria: set[CriterionName] = field(default_factory=set)
    missing_summaries: int = 0
    """Paginas em que a IA estava ligada e o resumo (CA-004.1) nao veio."""

    def observe(self, evaluation: PageEvaluation) -> None:
        if evaluation.llm_disabled:
            self.disabled_warning = (
                evaluation.warnings[0] if evaluation.warnings else AI_DISABLED_WARNING
            )
            return
        if evaluation.llm_fallback_criteria:
            self.pages += 1
            self.criteria.update(evaluation.llm_fallback_criteria)

    def observe_summary(self, summary: str | None) -> None:
        if summary is None:
            self.missing_summaries += 1

    @property
    def warning(self) -> str | None:
        """Uma linha, ou nada. IA desligada tem precedencia: explica tudo."""
        if self.disabled_warning:
            return self.disabled_warning
        criterios: str | None = None
        if self.pages:
            nomes = ", ".join(sorted(criterion.value for criterion in self.criteria))
            criterios = (
                f"IA indisponivel em {self.pages} pagina(s): {nomes} avaliado(s) por heuristica."
            )
        resumos = (
            f"Resumo de IA indisponivel em {self.missing_summaries} pagina(s)."
            if self.missing_summaries
            else None
        )
        return _join(criterios, resumos)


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
        summarize: GenerateLlmSummaryUseCase | None = None,
    ) -> None:
        self._jobs = jobs
        self._pages = pages
        self._fetcher = fetcher
        self._evaluate = evaluate
        self._settings = settings
        self._discover = discover
        self._summarize = summarize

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
        # O worker assume o job da fila ja em `discovering` (`Job.claimed`).
        if job.status is not JobStatus.DISCOVERING:
            job = await self._advance(job, JobStatus.DISCOVERING)

        warning: str | None = None
        skipped: tuple[tuple[str, str], ...] = ()
        if urls is None:
            if self._discover is None:
                raise RuntimeError("nenhuma URL informada e nenhuma descoberta configurada")
            found = await self._discover.execute(job.url)
            selected = list(found.urls)
            warning = found.warning
            skipped = found.skipped
            await self._jobs.add_skipped(
                job.id, [SkippedUrl(url=url, reason=SkipReason(reason)) for url, reason in skipped]
            )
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
                job.transition_to(
                    JobStatus.COMPLETED,
                    now=_now(),
                    warning_message=_join(warning, NO_URLS_WARNING, _skipped_warning(skipped)),
                )
            )

        job = await self._advance(job, JobStatus.CRAWLING)
        job = await self._advance(job, JobStatus.ANALYZING)

        analyzed, failed, tally = await self._process(job, selected)

        current = await self._jobs.get(job.id) or job
        if current.status is JobStatus.CANCELLED:
            return current

        final_warning = _final_warning(
            warning,
            analyzed=analyzed,
            failed=failed,
            llm_warning=tally.warning,
            skipped=skipped,
        )
        return await self._jobs.save(
            current.transition_to(JobStatus.COMPLETED, now=_now(), warning_message=final_warning)
        )

    async def _process(self, job: Job, urls: Sequence[str]) -> tuple[int, int, _LlmTally]:
        """Baixa e avalia cada URL. Devolve (analisadas, falhas, balanco da IA)."""
        analyzed = 0
        failed = 0
        tally = _LlmTally()

        for url in urls:
            current = await self._jobs.get(job.id) or job
            if current.status is JobStatus.CANCELLED:
                logger.info("job %s cancelado: interrompendo em %s", job.id, url)
                return analyzed, failed, tally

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
                tally.observe(evaluation)
                summary = await self._summary_for(url, fetched.content.title, evaluation, tally)
                await self._pages.add(
                    Page(
                        id=str(uuid.uuid4()),
                        job_id=job.id,
                        url=url,
                        title=fetched.content.title,
                        word_count=fetched.content.word_count,
                        geo_score=evaluation.score.value,
                        badge=Badge.from_score(evaluation.score.value),
                        llm_summary=summary,
                    ),
                    list(evaluation.results.values()),
                )
                analyzed += 1

            current = await self._jobs.get(job.id) or job
            await self._jobs.save(_with_progress(current, processed=analyzed + failed))

        return analyzed, failed, tally

    async def _summary_for(
        self,
        url: str,
        title: str | None,
        evaluation: PageEvaluation,
        tally: _LlmTally,
    ) -> str | None:
        """Resumo da pagina (CA-004.1), ou None sem IA.

        IA desligada para o job ja tem aviso proprio: nao se tenta o resumo nem
        se conta a ausencia dele, que e esperada.
        """
        if self._summarize is None or not self._summarize.enabled or evaluation.llm_disabled:
            return None
        summary = await self._summarize.execute(
            page_url=url, title=title, results=evaluation.results
        )
        tally.observe_summary(summary)
        return summary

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
    llm_warning: str | None,
    skipped: tuple[tuple[str, str], ...] = (),
) -> str | None:
    """Junta os avisos do job, do mais importante para o menos."""
    return _join(
        discovery_warning,
        ALL_PAGES_FAILED_WARNING if analyzed == 0 and failed else None,
        _skipped_warning(skipped),
        llm_warning,
    )


def _skipped_warning(skipped: tuple[tuple[str, str], ...]) -> str | None:
    """Uma linha com quantas URLs ficaram de fora e por que (CA-003.3).

    Uma linha por URL daria um aviso ilegivel em sitemap grande, e perder o
    motivo deixaria o usuario sem saber se o robots.txt barrou ou se o sitemap
    aponta para outro dominio. Entao: total + contagem por motivo.
    """
    if not skipped:
        return None
    por_motivo = Counter(reason for _, reason in skipped)
    detalhe = ", ".join(f"{motivo} ({total})" for motivo, total in sorted(por_motivo.items()))
    return f"{len(skipped)} URL(s) ignorada(s) na descoberta: {detalhe}."


def _join(*parts: str | None) -> str | None:
    presentes = [part for part in parts if part]
    return " ".join(presentes) if presentes else None


def _now() -> datetime:
    return datetime.now(UTC)
