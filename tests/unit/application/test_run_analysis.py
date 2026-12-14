"""T-001.9 — `RunAnalysisUseCase`. Sem rede, sem banco.

Criterio da task: 3 paginas com 1 falha produzem job `completed` com 2 paginas
analisadas. Os demais testes cobrem o fluxo de status, o limite de paginas, o
aviso de sitemap e o cancelamento.

Quase todo job aqui nasce com `auto_select=True` (CA-006.4): sem isso a
descoberta para em `selecting` esperando a escolha do usuario e nenhum desses
testes chegaria a analise. A parada e a retomada tem testes proprios, em
`TestSelecaoDePaginas`.
"""

from __future__ import annotations

import pytest

from geo_analyzer.application.errors import JobNotFound
from geo_analyzer.application.use_cases.detect_regression import DetectRegressionUseCase
from geo_analyzer.application.use_cases.evaluate_page import (
    SUBJECTIVE_CRITERIA,
    EvaluatePageUseCase,
)
from geo_analyzer.application.use_cases.generate_summary import GenerateLlmSummaryUseCase
from geo_analyzer.application.use_cases.run_analysis import RunAnalysisUseCase
from geo_analyzer.domain.entities.job import Job, JobStatus
from geo_analyzer.domain.entities.skipped_url import SkippedUrl, SkipReason
from geo_analyzer.domain.ports.fetcher import DiscoveredUrls, FetchedPage
from geo_analyzer.domain.ports.llm import LlmEvaluation, LlmUnavailable
from geo_analyzer.settings import Settings
from tests.builders import page_content
from tests.doubles import (
    InMemoryJobRepository,
    InMemoryPageRepository,
    StubFetcher,
    StubResolver,
    StubSitemap,
)

SITE = "https://site.com/"
URL_A = "https://site.com/a"
URL_B = "https://site.com/b"
URL_C = "https://site.com/c"

TEXTO = (
    "Segundo o estudo de 2024, 70% dos usuarios preferem conteudo com fontes. "
    "De acordo com a pesquisa, a visibilidade cresce 2x quando ha citacao. "
    "O relatorio detalha o metodo e apresenta os dados completos."
)


def _settings(**kwargs: object) -> Settings:
    return Settings(
        DATABASE_URL="postgresql+asyncpg://geo:geo@127.0.0.1:5433/geo_test",
        _env_file=None,  # type: ignore[call-arg]
        **kwargs,  # type: ignore[arg-type]
    )


def _ok(url: str) -> FetchedPage:
    return FetchedPage(
        url=url,
        content=page_content(url=url, title=f"Titulo {url}", text=TEXTO),
        status_code=200,
    )


def _falha(url: str, error: str = "HTTP 500") -> FetchedPage:
    return FetchedPage(url=url, content=None, status_code=500, error=error)


def _paradas_expostas(jobs: InMemoryJobRepository) -> list[JobStatus]:
    """Os estados gravados em que o job apareceu "esperando a selecao".

    Quem le o repositorio no meio do caminho e o SSE, a cada meio segundo: um
    unico estado com `selecting` e `pages_list` nulo fora da parada real faz a
    tela de progresso redirecionar o usuario para escolher paginas de um job que
    nao esta esperando escolha nenhuma (CA-006.5).
    """
    return [job.status for job in jobs.persisted if job.awaiting_selection]


def _use_case(
    *,
    jobs: InMemoryJobRepository,
    pages: InMemoryPageRepository,
    fetched: dict[str, FetchedPage],
    discovered: DiscoveredUrls | Exception | None = None,
    settings: Settings | None = None,
    evaluate: EvaluatePageUseCase | None = None,
    summarize: GenerateLlmSummaryUseCase | None = None,
    detect_regression: DetectRegressionUseCase | None = None,
) -> tuple[RunAnalysisUseCase, StubFetcher]:
    fetcher = StubFetcher(fetched)
    config = settings or _settings()
    from geo_analyzer.application.use_cases.discover_urls import DiscoverUrlsUseCase

    discover = (
        DiscoverUrlsUseCase(
            sitemap=StubSitemap(discovered),
            resolver=StubResolver(),
            settings=config,
        )
        if discovered is not None
        else None
    )
    use_case = RunAnalysisUseCase(
        jobs=jobs,
        pages=pages,
        fetcher=fetcher,
        evaluate=evaluate or EvaluatePageUseCase(),
        settings=config,
        discover=discover,
        summarize=summarize,
        detect_regression=detect_regression,
    )
    return use_case, fetcher


async def test_tres_paginas_com_uma_falha_conclui_com_duas_analisadas() -> None:
    jobs = InMemoryJobRepository()
    pages = InMemoryPageRepository()
    await jobs.add(Job(id="j1", url=SITE, auto_select=True))
    use_case, _ = _use_case(
        jobs=jobs,
        pages=pages,
        fetched={URL_A: _ok(URL_A), URL_B: _falha(URL_B), URL_C: _ok(URL_C)},
        discovered=DiscoveredUrls(urls=(URL_A, URL_B, URL_C)),
    )

    job = await use_case.execute("j1")

    assert job.status is JobStatus.COMPLETED
    assert job.total_pages == 3
    assert job.processed_pages == 3

    guardadas = await pages.list_for_job("j1")
    analisadas = [page for page in guardadas if page.analyzed]
    com_erro = [page for page in guardadas if page.fetch_error]

    assert len(analisadas) == 2
    assert len(com_erro) == 1
    assert com_erro[0].url == URL_B
    assert com_erro[0].geo_score is None


async def test_segue_o_fluxo_de_status_do_job() -> None:
    jobs = InMemoryJobRepository()
    await jobs.add(Job(id="j1", url=SITE, auto_select=True))
    use_case, _ = _use_case(
        jobs=jobs,
        pages=InMemoryPageRepository(),
        fetched={URL_A: _ok(URL_A)},
        discovered=DiscoveredUrls(urls=(URL_A,)),
    )

    await use_case.execute("j1")

    assert jobs.status_history == [
        JobStatus.PENDING,
        JobStatus.DISCOVERING,
        JobStatus.SELECTING,
        JobStatus.CRAWLING,
        JobStatus.ANALYZING,
        JobStatus.COMPLETED,
    ]


async def test_grava_score_badge_e_criterios_da_pagina() -> None:
    jobs = InMemoryJobRepository()
    pages = InMemoryPageRepository()
    await jobs.add(Job(id="j1", url=SITE, auto_select=True))
    use_case, _ = _use_case(
        jobs=jobs,
        pages=pages,
        fetched={URL_A: _ok(URL_A)},
        discovered=DiscoveredUrls(urls=(URL_A,)),
    )

    await use_case.execute("j1")
    pagina = (await pages.list_for_job("j1"))[0]
    criterios = await pages.results_for_page(pagina.id)

    assert pagina.geo_score is not None
    assert pagina.badge is not None
    assert pagina.word_count > 0
    assert len(criterios) == 13


async def test_urls_informadas_dispensam_a_descoberta() -> None:
    """Selecao manual (SPEC-005): o caso de uso nao chama o sitemap."""
    jobs = InMemoryJobRepository()
    await jobs.add(Job(id="j1", url=SITE, auto_select=True))
    sitemap = StubSitemap(AssertionError("nao deveria ser chamado"))
    from geo_analyzer.application.use_cases.discover_urls import DiscoverUrlsUseCase

    use_case = RunAnalysisUseCase(
        jobs=jobs,
        pages=InMemoryPageRepository(),
        fetcher=StubFetcher({URL_A: _ok(URL_A)}),
        evaluate=EvaluatePageUseCase(),
        settings=_settings(),
        discover=DiscoverUrlsUseCase(
            sitemap=sitemap, resolver=StubResolver(), settings=_settings()
        ),
    )

    job = await use_case.execute("j1", urls=[URL_A])

    assert job.status is JobStatus.COMPLETED
    assert sitemap.calls == []


async def test_trunca_na_quantidade_maxima_de_paginas() -> None:
    """Defesa em profundidade: o back-end corta em MAX_PAGES_PER_JOB."""
    jobs = InMemoryJobRepository()
    pages = InMemoryPageRepository()
    await jobs.add(Job(id="j1", url=SITE, auto_select=True))
    urls = tuple(f"https://site.com/p{i}" for i in range(5))
    use_case, fetcher = _use_case(
        jobs=jobs,
        pages=pages,
        fetched={url: _ok(url) for url in urls},
        discovered=DiscoveredUrls(urls=urls),
        settings=_settings(MAX_PAGES_PER_JOB=2),
    )

    job = await use_case.execute("j1")

    assert job.total_pages == 2
    assert len(fetcher.requested) == 2
    assert len(await pages.list_for_job("j1")) == 2


async def test_aviso_da_descoberta_fica_no_job() -> None:
    """CA-003.2: conclui como completed, com aviso — nao como failed."""
    jobs = InMemoryJobRepository()
    await jobs.add(Job(id="j1", url=SITE, auto_select=True))
    use_case, _ = _use_case(
        jobs=jobs,
        pages=InMemoryPageRepository(),
        fetched={SITE: _ok(SITE)},
        discovered=DiscoveredUrls(urls=(SITE,), warning="Sitemap nao encontrado"),
    )

    job = await use_case.execute("j1")

    assert job.status is JobStatus.COMPLETED
    # o aviso de IA desabilitada se soma ao de sitemap; o do sitemap vem primeiro
    assert (job.warning_message or "").startswith("Sitemap nao encontrado")


async def test_urls_ignoradas_entram_no_aviso_com_o_motivo() -> None:
    """CA-003.3: o usuario precisa saber que URLs sairam e por que."""
    jobs = InMemoryJobRepository()
    await jobs.add(Job(id="j1", url=SITE, auto_select=True))
    use_case, _ = _use_case(
        jobs=jobs,
        pages=InMemoryPageRepository(),
        fetched={URL_A: _ok(URL_A)},
        discovered=DiscoveredUrls(
            urls=(URL_A,),
            skipped=(
                (URL_B, "robots_disallow"),
                (URL_C, "robots_disallow"),
                ("https://outro.com/x", "off_site"),
            ),
        ),
    )

    job = await use_case.execute("j1")
    aviso = job.warning_message or ""

    assert job.status is JobStatus.COMPLETED
    assert await jobs.list_skipped("j1") == [
        SkippedUrl(url=URL_B, reason=SkipReason.ROBOTS_DISALLOW),
        SkippedUrl(url=URL_C, reason=SkipReason.ROBOTS_DISALLOW),
        SkippedUrl(url="https://outro.com/x", reason=SkipReason.OFF_SITE),
    ]
    assert "3 URL(s) ignorada(s) na descoberta" in aviso
    assert "robots_disallow (2)" in aviso
    assert "off_site (1)" in aviso


async def test_url_informada_bloqueada_conclui_sem_baixar_nada() -> None:
    """CA-003.3: descoberta vazia por robots.txt conclui com aviso, nao com falha."""
    jobs = InMemoryJobRepository()
    pages = InMemoryPageRepository()
    await jobs.add(Job(id="j1", url=SITE, auto_select=True))
    use_case, fetcher = _use_case(
        jobs=jobs,
        pages=pages,
        fetched={},
        discovered=DiscoveredUrls(
            urls=(),
            warning="URL informada bloqueada pelo robots.txt",
            skipped=((SITE, "robots_disallow"),),
        ),
    )

    job = await use_case.execute("j1")
    aviso = job.warning_message or ""

    assert job.status is JobStatus.COMPLETED
    assert fetcher.requested == []
    assert await pages.list_for_job("j1") == []
    assert await jobs.list_skipped("j1") == [
        SkippedUrl(url=SITE, reason=SkipReason.ROBOTS_DISALLOW)
    ]
    assert "robots.txt" in aviso
    assert "robots_disallow (1)" in aviso


async def test_falha_na_descoberta_reprova_o_job() -> None:
    jobs = InMemoryJobRepository()
    await jobs.add(Job(id="j1", url=SITE, auto_select=True))
    use_case, _ = _use_case(
        jobs=jobs,
        pages=InMemoryPageRepository(),
        fetched={},
        discovered=RuntimeError("DNS fora do ar"),
    )

    job = await use_case.execute("j1")

    assert job.status is JobStatus.FAILED
    assert "DNS fora do ar" in (job.error_message or "")


async def test_todas_as_paginas_falhando_ainda_conclui_com_aviso() -> None:
    jobs = InMemoryJobRepository()
    pages = InMemoryPageRepository()
    await jobs.add(Job(id="j1", url=SITE, auto_select=True))
    use_case, _ = _use_case(
        jobs=jobs,
        pages=pages,
        fetched={URL_A: _falha(URL_A), URL_B: _falha(URL_B)},
        discovered=DiscoveredUrls(urls=(URL_A, URL_B)),
    )

    job = await use_case.execute("j1")

    assert job.status is JobStatus.COMPLETED
    assert job.warning_message is not None
    assert len(await pages.list_for_job("j1")) == 2


async def test_job_inexistente_levanta() -> None:
    use_case, _ = _use_case(
        jobs=InMemoryJobRepository(),
        pages=InMemoryPageRepository(),
        fetched={},
        discovered=DiscoveredUrls(urls=()),
    )

    with pytest.raises(JobNotFound):
        await use_case.execute("nao-existe")


async def test_pagina_ja_analisada_nao_e_baixada_de_novo() -> None:
    """CA-014.3: job reassumido continua de onde parou."""
    jobs = InMemoryJobRepository()
    pages = InMemoryPageRepository()
    await jobs.add(Job(id="j1", url=SITE, auto_select=True))
    from geo_analyzer.domain.entities.page import Badge, Page

    await pages.add(Page(id="pre", job_id="j1", url=URL_A, geo_score=70.0, badge=Badge.YELLOW), [])
    use_case, fetcher = _use_case(
        jobs=jobs,
        pages=pages,
        fetched={URL_A: _ok(URL_A), URL_B: _ok(URL_B)},
        discovered=DiscoveredUrls(urls=(URL_A, URL_B)),
    )

    job = await use_case.execute("j1")

    assert fetcher.requested == [URL_B]
    assert job.processed_pages == 2
    assert job.status is JobStatus.COMPLETED


async def test_progresso_e_salvo_pagina_a_pagina() -> None:
    """A UI le o progresso pelo repositorio (SSE, CA-001.6): precisa de save por pagina."""
    jobs = InMemoryJobRepository()
    await jobs.add(Job(id="j1", url=SITE, auto_select=True))
    use_case, _ = _use_case(
        jobs=jobs,
        pages=InMemoryPageRepository(),
        fetched={URL_A: _ok(URL_A), URL_B: _ok(URL_B)},
        discovered=DiscoveredUrls(urls=(URL_A, URL_B)),
    )

    await use_case.execute("j1")

    # 4 transicoes + 2 progressos + conclusao
    assert jobs.saves >= 6


async def test_cancelamento_interrompe_o_laco() -> None:
    """CA-013.2: job cancelado durante a analise para e preserva o que analisou.

    O worker le `cancelled_at` entre as paginas — aqui, a cada pagina, bem
    dentro do limite de cinco da CA — e nao ha caminho em que ele volte a
    gravar progresso depois disso: a pagina ja analisada fica, as seguintes nao
    chegam a ser baixadas.
    """
    jobs = InMemoryJobRepository()
    pages = InMemoryPageRepository()
    await jobs.add(Job(id="j1", url=SITE, auto_select=True))
    urls = (URL_A, URL_B, URL_C)
    use_case, fetcher = _use_case(
        jobs=jobs,
        pages=pages,
        fetched={url: _ok(url) for url in urls},
        discovered=DiscoveredUrls(urls=urls),
    )

    original_add = pages.add
    cancelado = False

    async def cancelar_no_primeiro(page: object, results: object = ()) -> object:
        nonlocal cancelado
        resultado = await original_add(page, results)  # type: ignore[arg-type]
        if not cancelado:
            cancelado = True
            atual = jobs.jobs["j1"]
            jobs.jobs["j1"] = atual.transition_to(JobStatus.CANCELLED)
        return resultado

    pages.add = cancelar_no_primeiro  # type: ignore[method-assign]

    job = await use_case.execute("j1")

    assert job.status is JobStatus.CANCELLED
    assert len(await pages.list_for_job("j1")) == 1


async def test_sem_llm_o_job_conclui_com_aviso_de_ia_desabilitada() -> None:
    """CA-002.2: ausencia de chave nao impede a conclusao."""
    jobs = InMemoryJobRepository()
    await jobs.add(Job(id="j1", url=SITE, auto_select=True))
    use_case, _ = _use_case(
        jobs=jobs,
        pages=InMemoryPageRepository(),
        fetched={URL_A: _ok(URL_A)},
        discovered=DiscoveredUrls(urls=(URL_A,)),
    )

    job = await use_case.execute("j1")

    assert job.status is JobStatus.COMPLETED
    assert "OPENROUTER_API_KEY" in (job.warning_message or "")


class _FlakyLlm:
    """LLM que falha nas URLs indicadas e responde nas demais.

    Existe para cobrir o caso que a agregacao por primeira pagina escondia: a
    pagina 1 vai bem e as seguintes caem.
    """

    def __init__(
        self, *, failing_urls: frozenset[str], failing_summaries: frozenset[str] = frozenset()
    ) -> None:
        self._failing = failing_urls
        self._failing_summaries = failing_summaries
        self.summaries: list[tuple[str, str | None]] = []

    @property
    def enabled(self) -> bool:
        return True

    async def evaluate_criterion(
        self, *, criterion: object, page_url: str, content_excerpt: str
    ) -> LlmEvaluation:
        if page_url in self._failing:
            raise LlmUnavailable("timeout de 30s na chamada ao LLM")
        return LlmEvaluation(score=88.0, recommendation="mantenha o ritmo")

    async def summarize_page(self, *, page_url: str, title: str | None, scores: object) -> str:
        self.summaries.append((page_url, title))
        if page_url in self._failing_summaries:
            raise LlmUnavailable("HTTP 503")
        return f"resumo de {page_url}"


async def test_falha_de_ia_em_pagina_posterior_nao_se_perde() -> None:
    """CA-002.6: a 1a pagina ir bem nao pode apagar o aviso das seguintes."""
    jobs = InMemoryJobRepository()
    await jobs.add(Job(id="j1", url=SITE, auto_select=True))
    use_case, _ = _use_case(
        jobs=jobs,
        pages=InMemoryPageRepository(),
        fetched={URL_A: _ok(URL_A), URL_B: _ok(URL_B)},
        discovered=DiscoveredUrls(urls=(URL_A, URL_B)),
        evaluate=EvaluatePageUseCase(_FlakyLlm(failing_urls=frozenset({URL_B}))),
    )

    job = await use_case.execute("j1")

    assert job.status is JobStatus.COMPLETED
    aviso = job.warning_message or ""
    assert "IA indisponivel em 1 pagina(s)" in aviso
    assert "fluency_optimization" in aviso


async def test_avisos_de_ia_viram_uma_linha_so() -> None:
    """Um job de N paginas nao pode virar 4xN avisos de texto livre."""
    jobs = InMemoryJobRepository()
    await jobs.add(Job(id="j1", url=SITE, auto_select=True))
    urls = (URL_A, URL_B, URL_C)
    use_case, _ = _use_case(
        jobs=jobs,
        pages=InMemoryPageRepository(),
        fetched={url: _ok(url) for url in urls},
        discovered=DiscoveredUrls(urls=urls),
        evaluate=EvaluatePageUseCase(_FlakyLlm(failing_urls=frozenset(urls))),
    )

    job = await use_case.execute("j1")

    aviso = job.warning_message or ""
    assert aviso.count("IA indisponivel") == 1
    assert "em 3 pagina(s)" in aviso
    # os 4 criterios subjetivos, nomeados uma vez cada
    for criterion in SUBJECTIVE_CRITERIA:
        assert aviso.count(criterion.value) == 1


async def test_ia_integralmente_disponivel_nao_gera_aviso() -> None:
    jobs = InMemoryJobRepository()
    await jobs.add(Job(id="j1", url=SITE, auto_select=True))
    use_case, _ = _use_case(
        jobs=jobs,
        pages=InMemoryPageRepository(),
        fetched={URL_A: _ok(URL_A)},
        discovered=DiscoveredUrls(urls=(URL_A,)),
        evaluate=EvaluatePageUseCase(_FlakyLlm(failing_urls=frozenset())),
    )

    job = await use_case.execute("j1")

    assert job.warning_message is None


async def test_aviso_de_ia_desabilitada_aparece_uma_vez_em_varias_paginas() -> None:
    """CA-002.2: o texto e constante; repeti-lo por pagina seria ruido."""
    jobs = InMemoryJobRepository()
    await jobs.add(Job(id="j1", url=SITE, auto_select=True))
    urls = (URL_A, URL_B, URL_C)
    use_case, _ = _use_case(
        jobs=jobs,
        pages=InMemoryPageRepository(),
        fetched={url: _ok(url) for url in urls},
        discovered=DiscoveredUrls(urls=urls),
    )

    job = await use_case.execute("j1")

    assert (job.warning_message or "").count("OPENROUTER_API_KEY") == 1


async def test_motivo_customizado_de_ia_fora_chega_ao_job() -> None:
    """CA-002.3: modelo indisponivel explica o modelo, nao a chave."""
    jobs = InMemoryJobRepository()
    await jobs.add(Job(id="j1", url=SITE, auto_select=True))
    motivo = "Análise de IA desabilitada: modelo x/y nao esta disponivel"
    use_case, _ = _use_case(
        jobs=jobs,
        pages=InMemoryPageRepository(),
        fetched={URL_A: _ok(URL_A)},
        discovered=DiscoveredUrls(urls=(URL_A,)),
        evaluate=EvaluatePageUseCase(None, disabled_warning=motivo),
    )

    job = await use_case.execute("j1")

    assert job.warning_message == motivo
    assert "OPENROUTER_API_KEY" not in (job.warning_message or "")


async def test_job_reassumido_nao_duplica_ignoradas() -> None:
    """CA-014.3: rodar a descoberta de novo nao repete a lista."""
    jobs = InMemoryJobRepository()
    await jobs.add(Job(id="j1", url=SITE, auto_select=True))
    descoberta = DiscoveredUrls(urls=(URL_A,), skipped=((URL_B, "robots_disallow"),))
    use_case, _ = _use_case(
        jobs=jobs,
        pages=InMemoryPageRepository(),
        fetched={URL_A: _ok(URL_A)},
        discovered=descoberta,
    )
    await use_case.execute("j1")
    jobs.jobs["j1"] = Job(
        id="j1", url=SITE, auto_select=True
    )  # volta a pending, como apos um restart

    await use_case.execute("j1")

    assert len(await jobs.list_skipped("j1")) == 1


async def test_urls_informadas_nao_registram_ignoradas() -> None:
    jobs = InMemoryJobRepository()
    await jobs.add(Job(id="j1", url=SITE, auto_select=True))
    use_case, _ = _use_case(jobs=jobs, pages=InMemoryPageRepository(), fetched={URL_A: _ok(URL_A)})

    await use_case.execute("j1", urls=[URL_A])

    assert await jobs.list_skipped("j1") == []


# ------------------------------------------------------ resumo (CA-004.1)


async def test_resumo_de_ia_e_gravado_na_pagina() -> None:
    """T-004.2: com gateway, o resumo vai para `pages.llm_summary`."""
    jobs = InMemoryJobRepository()
    pages = InMemoryPageRepository()
    await jobs.add(Job(id="j1", url=SITE, auto_select=True))
    llm = _FlakyLlm(failing_urls=frozenset())
    use_case, _ = _use_case(
        jobs=jobs,
        pages=pages,
        fetched={URL_A: _ok(URL_A), URL_B: _falha(URL_B)},
        discovered=DiscoveredUrls(urls=(URL_A, URL_B)),
        evaluate=EvaluatePageUseCase(llm),
        summarize=GenerateLlmSummaryUseCase(llm),
    )

    job = await use_case.execute("j1")

    por_url = {page.url: page for page in pages.pages.values()}
    assert por_url[URL_A].llm_summary == f"resumo de {URL_A}"
    assert por_url[URL_B].llm_summary is None  # falha de download: nada a resumir
    assert llm.summaries == [(URL_A, f"Titulo {URL_A}")]
    assert job.warning_message is None


async def test_sem_chave_o_resumo_fica_none() -> None:
    """T-004.2: sem chave, o campo fica None e nao ha aviso extra de resumo."""
    jobs = InMemoryJobRepository()
    pages = InMemoryPageRepository()
    await jobs.add(Job(id="j1", url=SITE, auto_select=True))
    use_case, _ = _use_case(
        jobs=jobs,
        pages=pages,
        fetched={URL_A: _ok(URL_A)},
        discovered=DiscoveredUrls(urls=(URL_A,)),
        summarize=GenerateLlmSummaryUseCase(None),
    )

    job = await use_case.execute("j1")

    assert [page.llm_summary for page in pages.pages.values()] == [None]
    assert "Resumo" not in (job.warning_message or "")


async def test_falha_no_resumo_vira_aviso_agregado() -> None:
    """Resumo que nao veio com a IA ligada e avisado, uma linha para o job todo."""
    jobs = InMemoryJobRepository()
    pages = InMemoryPageRepository()
    await jobs.add(Job(id="j1", url=SITE, auto_select=True))
    urls = (URL_A, URL_B, URL_C)
    llm = _FlakyLlm(failing_urls=frozenset(), failing_summaries=frozenset({URL_B, URL_C}))
    use_case, _ = _use_case(
        jobs=jobs,
        pages=pages,
        fetched={url: _ok(url) for url in urls},
        discovered=DiscoveredUrls(urls=urls),
        evaluate=EvaluatePageUseCase(llm),
        summarize=GenerateLlmSummaryUseCase(llm),
    )

    job = await use_case.execute("j1")

    assert job.status is JobStatus.COMPLETED
    assert (job.warning_message or "").count("Resumo de IA indisponivel em 2 pagina(s).") == 1
    resumos = {page.url: page.llm_summary for page in pages.pages.values()}
    assert resumos == {URL_A: f"resumo de {URL_A}", URL_B: None, URL_C: None}


async def test_job_assumido_pelo_worker_comeca_em_discovering() -> None:
    """T-005.8: o worker entrega o job ja em `discovering` (`Job.claimed`)."""
    jobs = InMemoryJobRepository()
    await jobs.add(Job(id="j1", url=SITE, auto_select=True))
    assumido = await jobs.claim_next_ready()
    assert assumido is not None
    use_case, _ = _use_case(
        jobs=jobs,
        pages=InMemoryPageRepository(),
        fetched={URL_A: _ok(URL_A)},
        discovered=DiscoveredUrls(urls=(URL_A,)),
    )

    final = await use_case.execute("j1")

    assert final.status is JobStatus.COMPLETED
    assert final.attempts == 1
    assert jobs.status_history == [
        JobStatus.PENDING,
        JobStatus.DISCOVERING,
        JobStatus.SELECTING,
        JobStatus.CRAWLING,
        JobStatus.ANALYZING,
        JobStatus.COMPLETED,
    ]


# ------------------------------------------------- selecao de paginas (SPEC-006)


class TestSelecaoDePaginas:
    """T-006.3 e T-006.6 — descoberta ilimitada, parada e retomada."""

    async def test_descoberta_persiste_todas_as_urls_sem_truncar(self) -> None:
        """CA-006.2: sitemap com 500 URLs e MAX_PAGES_PER_JOB=100 grava 500."""
        jobs = InMemoryJobRepository()
        await jobs.add(Job(id="j1", url=SITE))
        urls = tuple(f"https://site.com/p{n}" for n in range(500))
        use_case, fetcher = _use_case(
            jobs=jobs,
            pages=InMemoryPageRepository(),
            fetched={},
            discovered=DiscoveredUrls(urls=urls),
            settings=_settings(MAX_PAGES_PER_JOB=100),
        )

        job = await use_case.execute("j1")

        assert len(await jobs.list_discovered("j1")) == 500
        assert list(await jobs.list_discovered("j1")) == list(urls)
        assert job.status is JobStatus.SELECTING
        assert job.awaiting_selection is True
        assert fetcher.requested == [], "nada e baixado antes da escolha"

    async def test_parada_na_selecao_nao_grava_total_nem_paginas(self) -> None:
        jobs = InMemoryJobRepository()
        pages = InMemoryPageRepository()
        await jobs.add(Job(id="j1", url=SITE))
        use_case, _ = _use_case(
            jobs=jobs,
            pages=pages,
            fetched={URL_A: _ok(URL_A)},
            discovered=DiscoveredUrls(urls=(URL_A, URL_B)),
        )

        job = await use_case.execute("j1")

        assert job.pages_list is None
        assert job.total_pages == 0
        assert await pages.list_for_job("j1") == []
        assert jobs.status_history == [
            JobStatus.PENDING,
            JobStatus.DISCOVERING,
            JobStatus.SELECTING,
        ]

    async def test_aviso_da_descoberta_fica_gravado_na_parada(self) -> None:
        """A segunda metade roda em outra passada: o aviso tem de sobreviver."""
        jobs = InMemoryJobRepository()
        await jobs.add(Job(id="j1", url=SITE))
        use_case, _ = _use_case(
            jobs=jobs,
            pages=InMemoryPageRepository(),
            fetched={},
            discovered=DiscoveredUrls(urls=(URL_A, URL_B), warning="Sitemap nao encontrado"),
        )

        job = await use_case.execute("j1")

        assert job.warning_message == "Sitemap nao encontrado"

    async def test_auto_select_analisa_as_primeiras_do_limite(self) -> None:
        """CA-006.4: pula a tela e analisa as primeiras MAX_PAGES_PER_JOB."""
        jobs = InMemoryJobRepository()
        pages = InMemoryPageRepository()
        await jobs.add(Job(id="j1", url=SITE, auto_select=True))
        urls = tuple(f"https://site.com/p{n}" for n in range(5))
        use_case, fetcher = _use_case(
            jobs=jobs,
            pages=pages,
            fetched={url: _ok(url) for url in urls},
            discovered=DiscoveredUrls(urls=urls),
            settings=_settings(MAX_PAGES_PER_JOB=2),
        )

        job = await use_case.execute("j1")

        assert job.status is JobStatus.COMPLETED
        assert job.pages_list == urls[:2], "as primeiras, na ordem de descoberta"
        assert fetcher.requested == list(urls[:2])
        assert len(await jobs.list_discovered("j1")) == 5, "a descoberta continua inteira"
        assert len(await pages.list_for_job("j1")) == 2

    async def test_auto_select_nunca_para_em_awaiting_selection(self) -> None:
        """CA-006.5: o SSE nao pode mandar o usuario escolher paginas de um job
        automatico. Status e selecao vao no mesmo save, por isso nao ha janela."""
        jobs = InMemoryJobRepository()
        await jobs.add(Job(id="j1", url=SITE, auto_select=True))
        use_case, _ = _use_case(
            jobs=jobs,
            pages=InMemoryPageRepository(),
            fetched={URL_A: _ok(URL_A)},
            discovered=DiscoveredUrls(urls=(URL_A,)),
        )

        await use_case.execute("j1")

        assert _paradas_expostas(jobs) == []

    async def test_descoberta_vazia_nunca_para_em_awaiting_selection(self) -> None:
        """Mesma janela, no caminho sem nenhuma URL: aqui nao existe selecao
        para gravar junto do status, entao o `selecting` nao e gravado."""
        jobs = InMemoryJobRepository()
        await jobs.add(Job(id="j1", url=SITE))
        use_case, _ = _use_case(
            jobs=jobs,
            pages=InMemoryPageRepository(),
            fetched={},
            discovered=DiscoveredUrls(urls=(), warning="Sitemap nao encontrado"),
        )

        job = await use_case.execute("j1")

        assert job.status is JobStatus.COMPLETED
        assert _paradas_expostas(jobs) == []
        assert JobStatus.SELECTING not in jobs.status_history

    async def test_selecao_gravada_e_retomada_sem_redescobrir(self) -> None:
        """CA-006.3: a segunda passada analisa so o que `pages_list` lista."""
        jobs = InMemoryJobRepository()
        pages = InMemoryPageRepository()
        await jobs.add(Job(id="j1", url=SITE))
        use_case, fetcher = _use_case(
            jobs=jobs,
            pages=pages,
            fetched={URL_A: _ok(URL_A), URL_B: _ok(URL_B), URL_C: _ok(URL_C)},
            discovered=DiscoveredUrls(urls=(URL_A, URL_B, URL_C)),
        )
        parado = await use_case.execute("j1")
        assert parado.awaiting_selection is True

        # o que a rota de selecao faz, e depois o que o worker faz
        await jobs.save(parado.with_selection([URL_C, URL_A], limit=100))
        assumido = await jobs.claim_next_ready()
        assert assumido is not None
        assert assumido.status is JobStatus.CRAWLING

        job = await use_case.execute("j1")

        assert job.status is JobStatus.COMPLETED
        assert job.total_pages == 2
        assert job.processed_pages == 2
        assert fetcher.requested == [URL_C, URL_A]
        assert {page.url for page in await pages.list_for_job("j1")} == {URL_C, URL_A}

    async def test_aviso_da_descoberta_chega_ao_aviso_final_da_segunda_passada(self) -> None:
        """O aviso e as ignoradas vem do banco, nao da memoria da primeira passada."""
        jobs = InMemoryJobRepository()
        await jobs.add(Job(id="j1", url=SITE))
        use_case, _ = _use_case(
            jobs=jobs,
            pages=InMemoryPageRepository(),
            fetched={URL_A: _ok(URL_A)},
            discovered=DiscoveredUrls(
                urls=(URL_A,),
                warning="Sitemap nao encontrado",
                skipped=((f"{SITE}privado", "robots_disallow"),),
            ),
        )
        parado = await use_case.execute("j1")
        await jobs.save(parado.with_selection([URL_A], limit=100))

        job = await use_case.execute("j1")

        aviso = job.warning_message or ""
        assert job.status is JobStatus.COMPLETED
        assert aviso.startswith("Sitemap nao encontrado")
        assert "robots_disallow (1)" in aviso

    async def test_descoberta_vazia_conclui_sem_pedir_selecao(self) -> None:
        """Nao ha o que escolher: o job conclui com aviso, como antes."""
        jobs = InMemoryJobRepository()
        await jobs.add(Job(id="j1", url=SITE))
        use_case, _ = _use_case(
            jobs=jobs,
            pages=InMemoryPageRepository(),
            fetched={},
            discovered=DiscoveredUrls(urls=(), warning="Sitemap nao encontrado"),
        )

        job = await use_case.execute("j1")

        assert job.status is JobStatus.COMPLETED
        assert job.pages_list is None
        assert "Nenhuma URL para analisar." in (job.warning_message or "")

    async def test_redescoberta_de_job_reassumido_nao_duplica(self) -> None:
        """CA-014.3: a lista descoberta e idempotente por (job_id, url)."""
        jobs = InMemoryJobRepository()
        await jobs.add(Job(id="j1", url=SITE))
        use_case, _ = _use_case(
            jobs=jobs,
            pages=InMemoryPageRepository(),
            fetched={},
            discovered=DiscoveredUrls(urls=(URL_A, URL_B)),
        )
        await use_case.execute("j1")

        # volta para a fila (sem selecao) e e assumido de novo
        jobs.jobs["j1"] = Job(id="j1", url=SITE)
        await use_case.execute("j1")

        assert list(await jobs.list_discovered("j1")) == [URL_A, URL_B]

    async def test_urls_explicitas_ignoram_a_selecao(self) -> None:
        """Chamada direta com URLs nao passa pela tela nem pela descoberta."""
        jobs = InMemoryJobRepository()
        await jobs.add(Job(id="j1", url=SITE))
        use_case, fetcher = _use_case(
            jobs=jobs,
            pages=InMemoryPageRepository(),
            fetched={URL_A: _ok(URL_A)},
            discovered=DiscoveredUrls(urls=(URL_B,)),
        )

        job = await use_case.execute("j1", urls=[URL_A])

        assert job.status is JobStatus.COMPLETED
        assert job.pages_list == (URL_A,)
        assert fetcher.requested == [URL_A]
        assert await jobs.list_discovered("j1") == []


async def test_limite_zero_conclui_com_aviso_em_vez_de_falhar() -> None:
    """Configuracao absurda nao vira job `failed` com mensagem de selecao vazia."""
    jobs = InMemoryJobRepository()
    await jobs.add(Job(id="j1", url=SITE, auto_select=True))
    use_case, fetcher = _use_case(
        jobs=jobs,
        pages=InMemoryPageRepository(),
        fetched={URL_A: _ok(URL_A)},
        discovered=DiscoveredUrls(urls=(URL_A,)),
        settings=_settings(MAX_PAGES_PER_JOB=0),
    )

    job = await use_case.execute("j1")

    assert job.status is JobStatus.COMPLETED
    assert job.error_message is None
    assert "Nenhuma URL para analisar." in (job.warning_message or "")
    assert fetcher.requested == []
    assert len(await jobs.list_discovered("j1")) == 1, "a descoberta continua gravada"
    assert _paradas_expostas(jobs) == [], "nem aqui o SSE pede uma selecao impossivel"


class TestRegressao:
    """CA-007.3 — o alerta nasce no fim do job, no mesmo `save` da conclusao."""

    async def _execucao_anterior(
        self, jobs: InMemoryJobRepository, pages: InMemoryPageRepository, score: float
    ) -> None:
        from datetime import UTC, datetime

        from geo_analyzer.domain.entities.page import Badge, Page

        await jobs.add(
            Job(
                id="anterior",
                url=SITE,
                status=JobStatus.COMPLETED,
                created_at=datetime(2020, 1, 1, tzinfo=UTC),
            )
        )
        await pages.add(
            Page(
                id="anterior-p",
                job_id="anterior",
                url=URL_A,
                geo_score=score,
                badge=Badge.from_score(score),
            )
        )

    async def _rodar(
        self,
        jobs: InMemoryJobRepository,
        pages: InMemoryPageRepository,
        *,
        limite: float = 5.0,
    ) -> Job:
        from datetime import UTC, datetime

        await jobs.add(
            Job(
                id="j1",
                url=SITE,
                auto_select=True,
                created_at=datetime(2026, 1, 1, tzinfo=UTC),
            )
        )
        use_case, _ = _use_case(
            jobs=jobs,
            pages=pages,
            fetched={URL_A: _ok(URL_A)},
            discovered=DiscoveredUrls(urls=(URL_A,)),
            detect_regression=DetectRegressionUseCase(jobs=jobs, pages=pages, threshold=limite),
        )
        return await use_case.execute("j1")

    async def test_queda_grava_a_nota_no_job_concluido(self) -> None:
        jobs = InMemoryJobRepository()
        pages = InMemoryPageRepository()
        await self._execucao_anterior(jobs, pages, 100.0)

        job = await self._rodar(jobs, pages)

        assert job.status is JobStatus.COMPLETED
        assert job.regression_note is not None
        assert job.regression_note.previous_job_id == "anterior"

    async def test_status_final_e_alerta_chegam_no_mesmo_estado_persistido(self) -> None:
        """Um dashboard aberto no intervalo veria job pronto e sem aviso."""
        jobs = InMemoryJobRepository()
        pages = InMemoryPageRepository()
        await self._execucao_anterior(jobs, pages, 100.0)

        await self._rodar(jobs, pages)

        concluidos = [
            estado
            for estado in jobs.persisted
            if estado.id == "j1" and estado.status is JobStatus.COMPLETED
        ]
        assert concluidos
        assert all(estado.regression_note is not None for estado in concluidos)

    async def test_sem_execucao_anterior_o_job_conclui_sem_nota(self) -> None:
        jobs = InMemoryJobRepository()
        pages = InMemoryPageRepository()

        job = await self._rodar(jobs, pages)

        assert job.status is JobStatus.COMPLETED
        assert job.regression_note is None

    async def test_sem_detector_o_job_conclui_igual(self) -> None:
        """A Fase 1 nao conhecia regressao: o fluxo nao depende do detector."""
        jobs = InMemoryJobRepository()
        pages = InMemoryPageRepository()
        await jobs.add(Job(id="j1", url=SITE, auto_select=True))
        use_case, _ = _use_case(
            jobs=jobs,
            pages=pages,
            fetched={URL_A: _ok(URL_A)},
            discovered=DiscoveredUrls(urls=(URL_A,)),
        )

        job = await use_case.execute("j1")

        assert job.status is JobStatus.COMPLETED
        assert job.regression_note is None
