"""Benchmark competitivo: criacao, concorrentes e montagem do relatorio (T-009.2, CA-009.1).

Tres casos de uso, os tres fora da borda HTTP porque nenhum e decisao de
apresentacao:

- `CreateBenchmarkUseCase` cria o benchmark e, **se o site de referencia ainda
  nao tem analise concluida, enfileira uma** (CA-009.1). Nao e uma conveniencia:
  um benchmark sem a referencia medida nao tem o que comparar, e pedir ao
  usuario que volte a home, analise o proprio site e depois crie o benchmark
  seria tres telas para dizer o obvio;
- `AddCompetitorUseCase` cadastra o concorrente e, **se o site ainda nao tem
  analise concluida, enfileira uma**. A regra e a mesma dos dois lados: montar um
  benchmark a partir do que ja foi analisado e o caso comum, e quem acabou de
  analisar o proprio site e tres concorrentes nao deveria disparar quatro crawls
  de novo so para compara-los. Quem quer numeros frescos pede `reanalyze=True`,
  que e uma escolha explicita na tela, nao o default silencioso;
- `BuildBenchmarkReportUseCase` le os jobs apontados, pede as medias por
  criterio e entrega a `GapAnalysis` pronta.

Os jobs criados aqui sao jobs normais, `pending` com `auto_select=true`: o
worker, a Fase 6 e a resiliencia da Fase 3 valem sem uma linha a mais, como nos
agendamentos da Fase 7.
"""

from __future__ import annotations

import logging
import uuid
from collections.abc import Sequence
from datetime import UTC, datetime

from geo_analyzer.application.errors import BenchmarkNotFound
from geo_analyzer.application.queries.benchmark import (
    GapAnalysis,
    Participant,
    build_gaps_and_opportunities,
    host_label,
)
from geo_analyzer.domain.entities.benchmark import Benchmark, BenchmarkCompetitor
from geo_analyzer.domain.entities.job import Job, JobStatus
from geo_analyzer.domain.errors import CompetitorIsReference
from geo_analyzer.domain.ports.repositories import (
    BenchmarkRepository,
    JobRepository,
    PageRepository,
)

logger = logging.getLogger(__name__)


class _UsesAnalyses:
    """Base dos dois casos de uso: achar a analise do site, ou enfileirar uma.

    A regra vive em um lugar so porque ela tem de ser a mesma para a referencia e
    para o concorrente. Enquanto cada lado tinha a sua, a tela prometia
    "reaproveita o que ja foi analisado" e cumpria isso so metade das vezes.
    """

    def __init__(
        self,
        *,
        benchmarks: BenchmarkRepository,
        jobs: JobRepository,
        weight_profile: str,
    ) -> None:
        self._benchmarks = benchmarks
        self._jobs = jobs
        self._weight_profile = weight_profile

    async def _resolve_job(
        self,
        site_url: str,
        now: datetime,
        *,
        reanalyze: bool,
        profile: str | None = None,
    ) -> tuple[Job, bool]:
        """A analise que vai medir o site, e se ela acabou de ser enfileirada.

        Reaproveita a execucao `completed` mais recente do site; `reanalyze=True`
        pula o reaproveitamento e enfileira mesmo havendo uma. Site sem nenhuma
        analise concluida sempre enfileira: nao ha o que reaproveitar.
        """
        if not reanalyze:
            existing = await self._latest_completed(site_url)
            if existing is not None:
                return existing, False
        return await self._enqueue(site_url, now, profile=profile), True

    async def _latest_completed(self, site_url: str) -> Job | None:
        found = await self._jobs.list_by_site(site_url, status=JobStatus.COMPLETED, limit=1)
        return found[0] if found else None

    async def _enqueue(self, site_url: str, now: datetime, *, profile: str | None = None) -> Job:
        return await self._jobs.add(
            Job(
                id=str(uuid.uuid4()),
                url=site_url,
                status=JobStatus.PENDING,
                weight_profile=profile or self._weight_profile,
                auto_select=True,
                created_at=now,
            )
        )


class CreateBenchmarkUseCase(_UsesAnalyses):
    """Cria o benchmark de um site ja normalizado e validado pela borda."""

    async def execute(
        self,
        name: str,
        reference_url: str,
        *,
        reanalyze: bool = False,
        now: datetime | None = None,
    ) -> tuple[Benchmark, Job | None]:
        """Devolve o benchmark e o job enfileirado, quando foi preciso enfileirar.

        Reaproveita a analise concluida mais recente do site de referencia. Se
        nao houver — ou com `reanalyze=True` —, cria um job `pending` e o aponta:
        a tela ja nasce sabendo qual analise vai preencher a coluna da
        referencia, em vez de procurar por URL quando o job terminar.
        """
        moment = now or datetime.now(UTC)
        job, enfileirado = await self._resolve_job(reference_url, moment, reanalyze=reanalyze)

        benchmark = await self._benchmarks.add(
            Benchmark(
                id=str(uuid.uuid4()),
                name=name or host_label(reference_url),
                reference_url=reference_url,
                reference_job_id=job.id,
                created_at=moment,
            )
        )
        logger.info(
            "benchmark %s (%s): referencia %s pelo job %s",
            benchmark.id,
            reference_url,
            "sera analisada" if enfileirado else "reaproveitada",
            job.id,
        )
        return benchmark, job if enfileirado else None


class AddCompetitorUseCase(_UsesAnalyses):
    """Cadastra um concorrente, reaproveitando a analise dele se houver (CA-009.1)."""

    async def execute(
        self,
        benchmark_id: str,
        url: str,
        *,
        reanalyze: bool = False,
        now: datetime | None = None,
    ) -> tuple[BenchmarkCompetitor, Job | None]:
        """Devolve o concorrente e o job enfileirado, quando houve um.

        Levanta `BenchmarkNotFound` se o benchmark nao existe,
        `CompetitorIsReference` se a URL e a da propria referencia e
        `CompetitorAlreadyExists` se ela ja esta no benchmark — nos dois ultimos
        casos sem ter enfileirado analise nenhuma.

        O perfil de peso de um job **novo** e o da referencia: a tabela compara
        criterio a criterio (que nao leva peso), mas a coluna de GEO Score medio
        leva, e analisar o concorrente em outro perfil tornaria essa coluna
        incomparavel sem necessidade. Uma analise **reaproveitada** mantem o
        perfil com que rodou — reescreve-lo seria mentir sobre como os numeros
        que ela ja tem foram calculados; a tela avisa quando os perfis divergem.
        """
        moment = now or datetime.now(UTC)
        benchmark = await self._benchmarks.get(benchmark_id)
        if benchmark is None:
            raise BenchmarkNotFound(f"benchmark '{benchmark_id}' nao encontrado")
        if url == benchmark.reference_url:
            raise CompetitorIsReference(f"{url} e o proprio site de referencia deste benchmark")

        # O cadastro vem **antes** de enfileirar. Na ordem inversa, um POST
        # repetido do mesmo concorrente — um duplo clique no formulario — era
        # recusado pela chave unica so depois de ja ter disparado um crawl que
        # ninguem ia ler. Reaproveitar nao tem efeito colateral, entao a busca
        # pela analise existente pode acontecer antes.
        existing = None if reanalyze else await self._latest_completed(url)
        competitor = await self._benchmarks.add_competitor(
            BenchmarkCompetitor(
                id=str(uuid.uuid4()),
                benchmark_id=benchmark_id,
                url=url,
                job_id=existing.id if existing else None,
                created_at=moment,
            )
        )
        if existing is not None:
            logger.info(
                "benchmark %s: concorrente %s cadastrado, analise reaproveitada pelo job %s",
                benchmark_id,
                url,
                existing.id,
            )
            return competitor, None

        job = await self._enqueue(url, moment, profile=await self._profile_of(benchmark))
        apontado = await self._benchmarks.set_competitor_job(benchmark_id, competitor.id, job.id)
        logger.info(
            "benchmark %s: concorrente %s cadastrado, job %s enfileirado",
            benchmark_id,
            url,
            job.id,
        )
        return apontado or competitor, job

    async def _profile_of(self, benchmark: Benchmark) -> str:
        if benchmark.reference_job_id is None:
            return self._weight_profile
        reference = await self._jobs.get(benchmark.reference_job_id)
        return reference.weight_profile if reference else self._weight_profile


class BuildBenchmarkReportUseCase:
    """Le os jobs do benchmark e monta a `GapAnalysis` (CA-009.2, CA-009.3)."""

    def __init__(
        self,
        *,
        benchmarks: BenchmarkRepository,
        jobs: JobRepository,
        pages: PageRepository,
    ) -> None:
        self._benchmarks = benchmarks
        self._jobs = jobs
        self._pages = pages

    async def execute(self, benchmark_id: str) -> tuple[Benchmark, GapAnalysis]:
        """Levanta `BenchmarkNotFound` se o benchmark nao existe."""
        benchmark = await self._benchmarks.get(benchmark_id)
        if benchmark is None:
            raise BenchmarkNotFound(f"benchmark '{benchmark_id}' nao encontrado")

        reference = await self._participant(benchmark.reference_url, benchmark.reference_job_id)
        competitors = [
            await self._participant(item.url, item.job_id, competitor_id=item.id)
            for item in await self._benchmarks.list_competitors(benchmark_id)
        ]
        return benchmark, build_gaps_and_opportunities(reference, competitors)

    async def _participant(
        self,
        url: str,
        job_id: str | None,
        *,
        competitor_id: str | None = None,
    ) -> Participant:
        """Um lado da comparacao, medido quando ha job **concluido**.

        So job `completed` fornece numeros (CA-009.2), pela mesma razao da
        Fase 7: um job interrompido deixa gravadas as paginas que ja tinha
        analisado, e a media desse pedaco e um numero real sobre meio site —
        colocada na tabela, faria o participante parecer melhor ou pior do que e
        por um crawl que nao terminou.
        """
        job = await self._jobs.get(job_id) if job_id else None
        if job is None or job.status is not JobStatus.COMPLETED:
            return Participant(
                label=host_label(url),
                url=url,
                job_id=job.id if job else None,
                job_status=job.status if job else None,
                competitor_id=competitor_id,
            )

        averages = await self._pages.get_job_criterion_averages(job.id)
        scores = await self._pages.average_scores([job.id])
        return Participant(
            label=host_label(url),
            url=url,
            job_id=job.id,
            job_status=job.status,
            averages=dict(averages),
            average_score=scores.get(job.id),
            weight_profile=job.weight_profile,
            analyzed_at=job.finished_at or job.created_at,
            competitor_id=competitor_id,
        )


async def competitor_counts(
    benchmarks: BenchmarkRepository, items: Sequence[Benchmark]
) -> dict[str, int]:
    """Concorrentes por benchmark, com zero para quem nao tem (a tela mostra o numero)."""
    counts = await benchmarks.count_competitors([item.id for item in items])
    return {item.id: counts.get(item.id, 0) for item in items}
