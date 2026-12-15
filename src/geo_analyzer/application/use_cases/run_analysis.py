"""Execucao da analise de um site (T-001.9).

Orquestra descoberta -> download -> criterios -> score -> persistencia, apenas
por portas: nao conhece httpx, SQLAlchemy nem OpenRouter.

Regras que o fluxo garante:

- o job caminha `pending -> discovering -> selecting -> crawling -> analyzing ->
  completed`, com o status gravado em cada etapa para o SSE ler (CA-001.6); o
  job assumido pelo worker ja chega em `discovering`;
- a descoberta grava **todas** as URLs encontradas, sem truncar (CA-006.2), e o
  job para em `selecting` esperando a escolha do usuario; com `auto_select`, ou
  quando nao ha nada para escolher, a analise segue na mesma passada (CA-006.4).
  Enviada a selecao, uma segunda passada de worker retoma o job em `crawling` e
  analisa so o que `pages_list` lista (CA-006.3);
- falha de uma pagina nao aborta o job (CA-001.3): a pagina e gravada com
  `fetch_error` e o laco continua;
- sitemap ausente ou invalido conclui como `completed` com aviso (CA-003.2);
- URL ignorada na descoberta (robots.txt, outro host) e gravada com o motivo em
  `job_skipped_urls`, e o aviso do job resume a contagem por motivo (CA-003.3);
- ao fim da analise de cada pagina, o LLM gera o resumo em `pages.llm_summary`
  (CA-004.1); sem IA ou com falha dela, o resumo fica `None` e o job segue;
- ao concluir, o score medio e comparado com o da execucao anterior do mesmo
  site e uma queda de `REGRESSION_THRESHOLD` pontos grava `jobs.regression_note`
  (CA-007.3); falha nessa consulta deixa o job sem alerta, nunca com erro;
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
from geo_analyzer.application.use_cases.detect_regression import DetectRegressionUseCase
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
from geo_analyzer.domain.entities.regression import RegressionNote
from geo_analyzer.domain.entities.skipped_url import SkippedUrl, SkipReason
from geo_analyzer.domain.ports.fetcher import FetchedPage, HtmlFetcher
from geo_analyzer.domain.ports.repositories import JobRepository, PageRepository
from geo_analyzer.observability import tracing
from geo_analyzer.observability.logging_setup import log_context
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
        detect_regression: DetectRegressionUseCase | None = None,
    ) -> None:
        self._jobs = jobs
        self._pages = pages
        self._fetcher = fetcher
        self._evaluate = evaluate
        self._settings = settings
        self._discover = discover
        self._summarize = summarize
        self._detect_regression = detect_regression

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
        """Decide qual das duas metades do job rodar.

        Um job de analise acontece em duas passadas de worker quando o usuario
        escolhe as paginas (CA-006.3): a primeira descobre e para em
        `selecting`; a segunda, disparada pelo envio da selecao, baixa e avalia.
        `pages_list` e o que distingue as duas — e tambem o que permite retomar
        a segunda metade depois de uma interrupcao, sem redescobrir.
        """
        if urls is not None:
            # Chamada direta com URLs (API, teste): nao ha nada a descobrir nem
            # a selecionar.
            job = await self._to_discovering(job)
            return await self._select_and_analyze(job, list(urls), warning=None)
        if job.pages_list is not None:
            return await self._analyze(job, list(job.pages_list))
        return await self._discover_pages(job)

    async def _discover_pages(self, job: Job) -> Job:
        """Primeira metade: descobre as URLs e grava todas (CA-006.2).

        Com `auto_select`, ou quando nao ha nada para escolher, segue direto
        para a analise; sem ele, para em `selecting` e espera o usuario.
        """
        job = await self._to_discovering(job)
        if self._discover is None:
            raise RuntimeError("nenhuma URL informada e nenhuma descoberta configurada")
        with tracing.span("discover_urls", url=job.url):
            found = await self._discover.execute(job.url)
        await self._jobs.add_skipped(
            job.id,
            [SkippedUrl(url=url, reason=SkipReason(reason)) for url, reason in found.skipped],
        )
        # Sem truncamento: o limite vale para o que se analisa, nao para o que
        # se descobre (CA-006.2).
        await self._jobs.add_discovered(job.id, found.urls)

        if job.auto_select or not found.urls:
            return await self._select_and_analyze(job, list(found.urls), warning=found.warning)

        logger.info(
            "job %s: %s URL(s) descoberta(s), aguardando selecao do usuario",
            job.id,
            len(found.urls),
        )
        return await self._jobs.save(
            job.transition_to(JobStatus.SELECTING, now=_now(), warning_message=found.warning)
        )

    async def _select_and_analyze(
        self, job: Job, selected: list[str], *, warning: str | None
    ) -> Job:
        """Grava a selecao automatica e analisa, sem passar pela tela (CA-006.4).

        Nenhum `save` deste caminho deixa o job em `selecting` com `pages_list`
        nulo: essa e a condicao de "parado esperando o usuario" (CA-006.5), e
        um instante dela no banco faria o SSE emitir o `redirect` e mandar o
        usuario escolher as paginas de um job que ja esta analisando. Por isso
        status e selecao vao em um unico `save`, e no caso sem nada a analisar o
        `selecting` fica so em memoria.
        """
        limit = max(0, self._settings.MAX_PAGES_PER_JOB)
        waiting = job.transition_to(JobStatus.SELECTING, now=_now(), warning_message=warning)
        if not selected or limit == 0:
            # Nada para analisar: a descoberta veio vazia, ou o limite
            # configurado e zero. Nos dois casos o job conclui com aviso — uma
            # configuracao absurda nao transforma o job em falha.
            #
            # O `selecting` nao e gravado: nao ha selecao para acompanha-lo no
            # mesmo `save`, e o job nao tem pagina alguma para o usuario
            # escolher. O caminho do dominio continua sendo percorrido
            # (`discovering -> selecting -> crawling`); o proximo `save` e o de
            # `crawling`, feito por `_to_crawling`.
            return await self._analyze(_with_totals(waiting, total=0), [])
        job = await self._jobs.save(waiting.with_selection(selected, limit=limit, now=_now()))
        return await self._analyze(job, list(job.pages_list or ()))

    async def _analyze(self, job: Job, selected: list[str]) -> Job:
        """Segunda metade: baixa, avalia e conclui as paginas selecionadas.

        O aviso da descoberta e as URLs ignoradas vem do banco, nao da memoria:
        esta metade pode rodar em outra passada de worker, horas depois, e o que
        a descoberta apurou tem de chegar ao aviso final de qualquer jeito.
        """
        discovery_warning = job.warning_message
        skipped = tuple(
            (item.url, item.reason.value) for item in await self._jobs.list_skipped(job.id)
        )

        job = await self._to_crawling(job)
        job = await self._advance(job, JobStatus.ANALYZING)

        if not selected:
            return await self._jobs.save(
                job.transition_to(
                    JobStatus.COMPLETED,
                    now=_now(),
                    warning_message=_join(
                        discovery_warning, NO_URLS_WARNING, _skipped_warning(skipped)
                    ),
                )
            )

        analyzed, failed, tally = await self._process(job, selected)

        current = await self._jobs.get(job.id) or job
        if current.status is JobStatus.CANCELLED:
            return current

        final_warning = _final_warning(
            discovery_warning,
            analyzed=analyzed,
            failed=failed,
            llm_warning=tally.warning,
            skipped=skipped,
        )
        completed = current.transition_to(
            JobStatus.COMPLETED, now=_now(), warning_message=final_warning
        )
        return await self._jobs.save(completed.with_regression(await self._regression_for(current)))

    async def _regression_for(self, job: Job) -> RegressionNote | None:
        """Alerta de regressao da CA-007.3, ou None.

        Calculado antes do `save` que conclui o job, para que status final e
        alerta cheguem ao banco juntos: um dashboard aberto entre os dois
        gravaria o momento em que o job esta pronto e o aviso ainda nao existe.
        """
        if self._detect_regression is None:
            return None
        return await self._detect_regression.execute(job)

    async def _to_discovering(self, job: Job) -> Job:
        """O worker assume o job da fila ja em `discovering` (`Job.claimed`)."""
        if job.status.can_transition_to(JobStatus.DISCOVERING):
            return await self._advance(job, JobStatus.DISCOVERING)
        return job

    async def _to_crawling(self, job: Job) -> Job:
        """Leva o job ate `crawling`, de onde quer que ele esteja.

        Percorre o caminho declarado no dominio em vez de assumir o status de
        partida: a analise entra tanto de `discovering` (selecao automatica)
        quanto de `selecting` (selecao do usuario, ainda nao assumida) ou
        direto de `crawling`, quando o claim ja a moveu
        (`Job.claimed_for_analysis`).
        """
        for status in (JobStatus.DISCOVERING, JobStatus.SELECTING, JobStatus.CRAWLING):
            if job.status.can_transition_to(status):
                job = await self._advance(job, status)
        return job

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

            with log_context(page_url=url):
                analyzed, failed = await self._process_one(
                    job, url, analyzed=analyzed, failed=failed, tally=tally
                )

            current = await self._jobs.get(job.id) or job
            await self._jobs.save(_with_progress(current, processed=analyzed + failed))

        return analyzed, failed, tally

    async def _process_one(
        self, job: Job, url: str, *, analyzed: int, failed: int, tally: _LlmTally
    ) -> tuple[int, int]:
        """Baixa, avalia e grava uma pagina. Devolve os contadores atualizados.

        Os tres spans da CA-019.1 — `crawl_page`, `analyze_page` e
        `save_results` — sao irmaos e nao aninhados: o que o trace precisa
        responder e "onde foi o tempo desta pagina", e aninhar a gravacao
        dentro da avaliacao embutiria um numero no outro.
        """
        with tracing.span("crawl_page", url=url):
            fetched = await self._fetcher.fetch(url)
        if not fetched.ok or fetched.content is None:
            with tracing.span("save_results", url=url, ok=False):
                await self._pages.add(_failed_page(job.id, fetched), [])
            return analyzed, failed + 1

        with tracing.span("analyze_page", url=url):
            evaluation = await self._evaluate.execute(fetched.content, profile=job.weight_profile)
            tally.observe(evaluation)
            summary = await self._summary_for(url, fetched.content.title, evaluation, tally)
        with tracing.span("save_results", url=url, ok=True):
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
        return analyzed + 1, failed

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
