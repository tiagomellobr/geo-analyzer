"""T-009.2 — criacao de benchmark, concorrentes e montagem do relatorio (CA-009.1).

Criterio da task: criar benchmark de site nao analisado enfileira job
automaticamente. Sem banco e sem rede: tudo roda sobre os dubles em memoria.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from geo_analyzer.application.errors import BenchmarkNotFound
from geo_analyzer.application.use_cases.benchmarks import (
    AddCompetitorUseCase,
    BuildBenchmarkReportUseCase,
    CreateBenchmarkUseCase,
    competitor_counts,
)
from geo_analyzer.domain.entities.benchmark import Benchmark, BenchmarkCompetitor
from geo_analyzer.domain.entities.criterion import CriterionName, CriterionResult
from geo_analyzer.domain.entities.job import Job, JobStatus
from geo_analyzer.domain.entities.page import Badge, Page
from geo_analyzer.domain.errors import CompetitorAlreadyExists, CompetitorIsReference
from tests.doubles import (
    InMemoryBenchmarkRepository,
    InMemoryJobRepository,
    InMemoryPageRepository,
)

AGORA = datetime(2026, 12, 14, 10, 0, tzinfo=UTC)
SITE = "https://eu.com/"
RIVAL = "https://rival.com/"


@pytest.fixture
def benchmarks() -> InMemoryBenchmarkRepository:
    return InMemoryBenchmarkRepository()


@pytest.fixture
def jobs() -> InMemoryJobRepository:
    return InMemoryJobRepository()


@pytest.fixture
def pages() -> InMemoryPageRepository:
    return InMemoryPageRepository()


async def _analise_concluida(
    jobs: InMemoryJobRepository,
    pages: InMemoryPageRepository,
    *,
    job_id: str,
    url: str,
    cite_sources: float = 60.0,
    profile: str = "geral",
    status: JobStatus = JobStatus.COMPLETED,
    fetch_error: str | None = None,
) -> Job:
    """Um job com uma pagina analisada e um criterio gravado."""
    job = await jobs.add(
        Job(
            id=job_id,
            url=url,
            status=status,
            weight_profile=profile,
            created_at=AGORA,
        )
    )
    await pages.add(
        Page(
            id=f"p-{job_id}",
            job_id=job_id,
            url=f"{url}a",
            word_count=300,
            geo_score=None if fetch_error else 70.0,
            badge=None if fetch_error else Badge.YELLOW,
            fetch_error=fetch_error,
        ),
        [
            CriterionResult(
                name=CriterionName.CITE_SOURCES,
                score=cite_sources,
                passed=cite_sources >= 50,
                details="fixture",
            )
        ],
    )
    return job


class TestCriarBenchmark:
    async def test_site_sem_analise_enfileira_job(
        self, benchmarks: InMemoryBenchmarkRepository, jobs: InMemoryJobRepository
    ) -> None:
        """CA-009.1 — criterio de conclusao da T-009.2."""
        use_case = CreateBenchmarkUseCase(benchmarks=benchmarks, jobs=jobs, weight_profile="geral")

        benchmark, job = await use_case.execute("Meu site", SITE, now=AGORA)

        assert job is not None
        assert job.status is JobStatus.PENDING
        assert job.url == SITE
        assert job.auto_select is True
        assert benchmark.reference_job_id == job.id

    async def test_site_ja_analisado_reaproveita_o_job(
        self,
        benchmarks: InMemoryBenchmarkRepository,
        jobs: InMemoryJobRepository,
        pages: InMemoryPageRepository,
    ) -> None:
        """Nao e preciso recrawlear o proprio site para montar o benchmark."""
        existente = await _analise_concluida(jobs, pages, job_id="j1", url=SITE)
        use_case = CreateBenchmarkUseCase(benchmarks=benchmarks, jobs=jobs, weight_profile="geral")

        benchmark, job = await use_case.execute("Meu site", SITE, now=AGORA)

        assert job is None
        assert benchmark.reference_job_id == existente.id
        assert len(jobs.jobs) == 1

    async def test_job_em_andamento_nao_conta_como_analise(
        self, benchmarks: InMemoryBenchmarkRepository, jobs: InMemoryJobRepository
    ) -> None:
        """So job `completed` fornece numeros; um em andamento nao dispensa o novo."""
        await jobs.add(Job(id="j1", url=SITE, status=JobStatus.CRAWLING, created_at=AGORA))
        use_case = CreateBenchmarkUseCase(benchmarks=benchmarks, jobs=jobs, weight_profile="geral")

        _, job = await use_case.execute("Meu site", SITE, now=AGORA)

        assert job is not None

    async def test_nome_em_branco_vira_o_dominio(
        self, benchmarks: InMemoryBenchmarkRepository, jobs: InMemoryJobRepository
    ) -> None:
        use_case = CreateBenchmarkUseCase(benchmarks=benchmarks, jobs=jobs, weight_profile="geral")

        benchmark, _ = await use_case.execute("", "https://www.eu.com/blog", now=AGORA)

        assert benchmark.name == "eu.com"


class TestAdicionarConcorrente:
    async def test_cadastra_e_enfileira(
        self, benchmarks: InMemoryBenchmarkRepository, jobs: InMemoryJobRepository
    ) -> None:
        """CA-009.1: a analise do concorrente roda em background."""
        await benchmarks.add(Benchmark(id="b1", name="b", reference_url=SITE, created_at=AGORA))
        use_case = AddCompetitorUseCase(benchmarks=benchmarks, jobs=jobs, weight_profile="geral")

        competitor, job = await use_case.execute("b1", RIVAL, now=AGORA)

        assert competitor.url == RIVAL
        assert competitor.job_id == job.id
        assert job.status is JobStatus.PENDING
        assert job.auto_select is True

    async def test_usa_o_perfil_de_peso_da_referencia(
        self,
        benchmarks: InMemoryBenchmarkRepository,
        jobs: InMemoryJobRepository,
        pages: InMemoryPageRepository,
    ) -> None:
        """A coluna de GEO Score medio so se compara dentro do mesmo perfil."""
        await _analise_concluida(jobs, pages, job_id="j1", url=SITE, profile="factual")
        await benchmarks.add(
            Benchmark(
                id="b1",
                name="b",
                reference_url=SITE,
                reference_job_id="j1",
                created_at=AGORA,
            )
        )
        use_case = AddCompetitorUseCase(benchmarks=benchmarks, jobs=jobs, weight_profile="geral")

        _, job = await use_case.execute("b1", RIVAL, now=AGORA)

        assert job.weight_profile == "factual"

    async def test_benchmark_inexistente_levanta(
        self, benchmarks: InMemoryBenchmarkRepository, jobs: InMemoryJobRepository
    ) -> None:
        use_case = AddCompetitorUseCase(benchmarks=benchmarks, jobs=jobs, weight_profile="geral")

        with pytest.raises(BenchmarkNotFound):
            await use_case.execute("nao-existe", RIVAL, now=AGORA)

    async def test_url_repetida_nao_deixa_job_orfao(
        self, benchmarks: InMemoryBenchmarkRepository, jobs: InMemoryJobRepository
    ) -> None:
        """Duplo clique no formulário não pode disparar um crawl que ninguém vai ler."""
        await benchmarks.add(Benchmark(id="b1", name="b", reference_url=SITE, created_at=AGORA))
        use_case = AddCompetitorUseCase(benchmarks=benchmarks, jobs=jobs, weight_profile="geral")
        await use_case.execute("b1", RIVAL, now=AGORA)
        apos_primeiro = len(jobs.jobs)

        with pytest.raises(CompetitorAlreadyExists):
            await use_case.execute("b1", RIVAL, now=AGORA)

        assert len(jobs.jobs) == apos_primeiro

    async def test_concorrente_novo_fica_apontando_para_o_job(
        self, benchmarks: InMemoryBenchmarkRepository, jobs: InMemoryJobRepository
    ) -> None:
        """O cadastro vem antes do job, então o `job_id` é gravado num segundo passo."""
        await benchmarks.add(Benchmark(id="b1", name="b", reference_url=SITE, created_at=AGORA))
        use_case = AddCompetitorUseCase(benchmarks=benchmarks, jobs=jobs, weight_profile="geral")

        competitor, job = await use_case.execute("b1", RIVAL, now=AGORA)
        gravado = (await benchmarks.list_competitors("b1"))[0]

        assert job is not None
        assert competitor.job_id == job.id
        assert gravado.job_id == job.id

    async def test_url_repetida_e_recusada(
        self, benchmarks: InMemoryBenchmarkRepository, jobs: InMemoryJobRepository
    ) -> None:
        """A mesma URL duas vezes repetiria uma coluna e dobraria o crawl."""
        await benchmarks.add(Benchmark(id="b1", name="b", reference_url=SITE, created_at=AGORA))
        use_case = AddCompetitorUseCase(benchmarks=benchmarks, jobs=jobs, weight_profile="geral")
        await use_case.execute("b1", RIVAL, now=AGORA)

        with pytest.raises(CompetitorAlreadyExists):
            await use_case.execute("b1", RIVAL, now=AGORA)


class TestReaproveitarAnalise:
    """O caso que o usuário pediu: montar benchmark com sites já analisados."""

    async def test_concorrente_ja_analisado_reaproveita_sem_novo_crawl(
        self,
        benchmarks: InMemoryBenchmarkRepository,
        jobs: InMemoryJobRepository,
        pages: InMemoryPageRepository,
    ) -> None:
        existente = await _analise_concluida(jobs, pages, job_id="jr", url=RIVAL)
        await benchmarks.add(Benchmark(id="b1", name="b", reference_url=SITE, created_at=AGORA))
        use_case = AddCompetitorUseCase(benchmarks=benchmarks, jobs=jobs, weight_profile="geral")

        competitor, job = await use_case.execute("b1", RIVAL, now=AGORA)

        assert job is None, "nada foi enfileirado"
        assert competitor.job_id == existente.id
        assert len(jobs.jobs) == 1

    async def test_reanalyze_forca_analise_nova(
        self,
        benchmarks: InMemoryBenchmarkRepository,
        jobs: InMemoryJobRepository,
        pages: InMemoryPageRepository,
    ) -> None:
        """A caixa "analisar de novo" é a saída para conteúdo que mudou."""
        existente = await _analise_concluida(jobs, pages, job_id="jr", url=RIVAL)
        await benchmarks.add(Benchmark(id="b1", name="b", reference_url=SITE, created_at=AGORA))
        use_case = AddCompetitorUseCase(benchmarks=benchmarks, jobs=jobs, weight_profile="geral")

        competitor, job = await use_case.execute("b1", RIVAL, reanalyze=True, now=AGORA)

        assert job is not None
        assert job.id != existente.id
        assert job.status is JobStatus.PENDING
        assert competitor.job_id == job.id

    async def test_analise_reaproveitada_mantem_o_perfil_com_que_rodou(
        self,
        benchmarks: InMemoryBenchmarkRepository,
        jobs: InMemoryJobRepository,
        pages: InMemoryPageRepository,
    ) -> None:
        """Reescrever o perfil mentiria sobre como aqueles números foram calculados."""
        await _analise_concluida(jobs, pages, job_id="jr", url=RIVAL, profile="factual")
        await benchmarks.add(Benchmark(id="b1", name="b", reference_url=SITE, created_at=AGORA))
        use_case = AddCompetitorUseCase(benchmarks=benchmarks, jobs=jobs, weight_profile="geral")

        competitor, _ = await use_case.execute("b1", RIVAL, now=AGORA)
        reaproveitado = await jobs.get(competitor.job_id or "")

        assert reaproveitado is not None
        assert reaproveitado.weight_profile == "factual"

    async def test_reanalyze_na_referencia_tambem_vale(
        self,
        benchmarks: InMemoryBenchmarkRepository,
        jobs: InMemoryJobRepository,
        pages: InMemoryPageRepository,
    ) -> None:
        existente = await _analise_concluida(jobs, pages, job_id="j1", url=SITE)
        use_case = CreateBenchmarkUseCase(benchmarks=benchmarks, jobs=jobs, weight_profile="geral")

        benchmark, job = await use_case.execute("x", SITE, reanalyze=True, now=AGORA)

        assert job is not None
        assert job.id != existente.id
        assert benchmark.reference_job_id == job.id

    async def test_data_da_analise_acompanha_o_participante(
        self,
        benchmarks: InMemoryBenchmarkRepository,
        jobs: InMemoryJobRepository,
        pages: InMemoryPageRepository,
    ) -> None:
        """Sem a data, número de meses atrás fica igual a número de agora."""
        await _analise_concluida(jobs, pages, job_id="j1", url=SITE)
        await benchmarks.add(
            Benchmark(
                id="b1",
                name="b",
                reference_url=SITE,
                reference_job_id="j1",
                created_at=AGORA,
            )
        )

        _, analise = await BuildBenchmarkReportUseCase(
            benchmarks=benchmarks, jobs=jobs, pages=pages
        ).execute("b1")

        assert analise.reference.analyzed_at == AGORA


class TestSitesJaAnalisados:
    async def test_um_registro_por_url_mais_recente_primeiro(
        self, jobs: InMemoryJobRepository
    ) -> None:
        """Site reanalisado toda semana apareceria dezenas de vezes na lista."""
        for indice, momento in enumerate(
            (AGORA, AGORA - timedelta(days=2), AGORA - timedelta(days=4))
        ):
            await jobs.add(
                Job(
                    id=f"j{indice}",
                    url=SITE,
                    status=JobStatus.COMPLETED,
                    created_at=momento,
                    finished_at=momento,
                )
            )
        await jobs.add(
            Job(
                id="outro",
                url=RIVAL,
                status=JobStatus.COMPLETED,
                created_at=AGORA - timedelta(days=1),
                finished_at=AGORA - timedelta(days=1),
            )
        )

        sites = await jobs.list_analyzed_sites()

        assert [site.url for site in sites] == [SITE, RIVAL]
        assert sites[0].runs == 3
        assert sites[0].last_analyzed_at == AGORA

    async def test_so_job_concluido_entra(self, jobs: InMemoryJobRepository) -> None:
        """Job em andamento não tem o que reaproveitar."""
        await jobs.add(Job(id="j1", url=SITE, status=JobStatus.CRAWLING, created_at=AGORA))
        await jobs.add(Job(id="j2", url=RIVAL, status=JobStatus.FAILED, created_at=AGORA))

        assert await jobs.list_analyzed_sites() == []


class TestMontarRelatorio:
    async def test_le_as_medias_dos_dois_lados(
        self,
        benchmarks: InMemoryBenchmarkRepository,
        jobs: InMemoryJobRepository,
        pages: InMemoryPageRepository,
    ) -> None:
        """CA-009.2: a tabela sai dos jobs apontados pelo benchmark."""
        await _analise_concluida(jobs, pages, job_id="j1", url=SITE, cite_sources=40.0)
        await _analise_concluida(jobs, pages, job_id="j2", url=RIVAL, cite_sources=80.0)
        await benchmarks.add(
            Benchmark(
                id="b1",
                name="b",
                reference_url=SITE,
                reference_job_id="j1",
                created_at=AGORA,
            )
        )
        await benchmarks.add_competitor(
            BenchmarkCompetitor(
                id="c1", benchmark_id="b1", url=RIVAL, job_id="j2", created_at=AGORA
            )
        )

        _, analise = await BuildBenchmarkReportUseCase(
            benchmarks=benchmarks, jobs=jobs, pages=pages
        ).execute("b1")
        linha = next(item for item in analise.criteria if item.name is CriterionName.CITE_SOURCES)

        assert analise.comparable is True
        assert linha.reference_score == pytest.approx(40.0)
        assert linha.gap == pytest.approx(40.0)
        assert analise.competitors[0].competitor_id == "c1"

    async def test_job_nao_concluido_nao_fornece_numeros(
        self,
        benchmarks: InMemoryBenchmarkRepository,
        jobs: InMemoryJobRepository,
        pages: InMemoryPageRepository,
    ) -> None:
        """Media de meio site faria o concorrente parecer melhor ou pior do que e."""
        await _analise_concluida(jobs, pages, job_id="j1", url=SITE)
        await _analise_concluida(jobs, pages, job_id="j2", url=RIVAL, status=JobStatus.ANALYZING)
        await benchmarks.add(
            Benchmark(
                id="b1",
                name="b",
                reference_url=SITE,
                reference_job_id="j1",
                created_at=AGORA,
            )
        )
        await benchmarks.add_competitor(
            BenchmarkCompetitor(
                id="c1", benchmark_id="b1", url=RIVAL, job_id="j2", created_at=AGORA
            )
        )

        _, analise = await BuildBenchmarkReportUseCase(
            benchmarks=benchmarks, jobs=jobs, pages=pages
        ).execute("b1")

        assert analise.competitors[0].measured is False
        assert analise.competitors[0].running is True
        assert analise.pending is True

    async def test_job_excluido_deixa_o_lado_sem_medicao(
        self,
        benchmarks: InMemoryBenchmarkRepository,
        jobs: InMemoryJobRepository,
        pages: InMemoryPageRepository,
    ) -> None:
        """`SET NULL` na FK: o benchmark sobrevive a exclusao do job (CA-001.10)."""
        await benchmarks.add(
            Benchmark(
                id="b1",
                name="b",
                reference_url=SITE,
                reference_job_id=None,
                created_at=AGORA,
            )
        )

        _, analise = await BuildBenchmarkReportUseCase(
            benchmarks=benchmarks, jobs=jobs, pages=pages
        ).execute("b1")

        assert analise.reference.measured is False
        assert analise.reference.job_id is None
        assert analise.pending is False

    async def test_pagina_com_erro_de_fetch_fica_fora_da_media(
        self,
        benchmarks: InMemoryBenchmarkRepository,
        jobs: InMemoryJobRepository,
        pages: InMemoryPageRepository,
    ) -> None:
        """CA-009.2: erro de rede nao e nota baixa de critério."""
        await _analise_concluida(jobs, pages, job_id="j1", url=SITE, cite_sources=80.0)
        await pages.add(
            Page(id="p-erro", job_id="j1", url=f"{SITE}b", fetch_error="HTTP 500"),
            [
                CriterionResult(
                    name=CriterionName.CITE_SOURCES,
                    score=0.0,
                    passed=False,
                    details="nao baixou",
                )
            ],
        )
        await benchmarks.add(
            Benchmark(
                id="b1",
                name="b",
                reference_url=SITE,
                reference_job_id="j1",
                created_at=AGORA,
            )
        )

        _, analise = await BuildBenchmarkReportUseCase(
            benchmarks=benchmarks, jobs=jobs, pages=pages
        ).execute("b1")
        linha = next(item for item in analise.criteria if item.name is CriterionName.CITE_SOURCES)

        assert linha.reference_score == pytest.approx(80.0)

    async def test_benchmark_inexistente_levanta(
        self,
        benchmarks: InMemoryBenchmarkRepository,
        jobs: InMemoryJobRepository,
        pages: InMemoryPageRepository,
    ) -> None:
        with pytest.raises(BenchmarkNotFound):
            await BuildBenchmarkReportUseCase(
                benchmarks=benchmarks, jobs=jobs, pages=pages
            ).execute("nao-existe")


class TestContagemDeConcorrentes:
    async def test_zero_para_benchmark_sem_concorrente(
        self, benchmarks: InMemoryBenchmarkRepository
    ) -> None:
        """A tela mostra o numero: ausente no mapa viraria `None` na coluna."""
        vazio = await benchmarks.add(
            Benchmark(id="b1", name="b", reference_url=SITE, created_at=AGORA)
        )
        cheio = await benchmarks.add(
            Benchmark(id="b2", name="c", reference_url=RIVAL, created_at=AGORA)
        )
        await benchmarks.add_competitor(
            BenchmarkCompetitor(id="c1", benchmark_id="b2", url=SITE, created_at=AGORA)
        )

        counts = await competitor_counts(benchmarks, [vazio, cheio])

        assert counts == {"b1": 0, "b2": 1}


class TestConcorrenteInvalido:
    async def test_referencia_nao_pode_ser_concorrente_dela_mesma(
        self, benchmarks: InMemoryBenchmarkRepository, jobs: InMemoryJobRepository
    ) -> None:
        """Seria uma coluna idêntica, com gap zero em tudo: nenhuma informação."""
        await benchmarks.add(Benchmark(id="b1", name="b", reference_url=SITE, created_at=AGORA))
        use_case = AddCompetitorUseCase(benchmarks=benchmarks, jobs=jobs, weight_profile="geral")

        with pytest.raises(CompetitorIsReference):
            await use_case.execute("b1", SITE, now=AGORA)

        assert await benchmarks.list_competitors("b1") == []
        assert jobs.jobs == {}
