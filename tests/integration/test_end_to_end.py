"""End-to-end: POST /analyze -> crawl -> critérios -> dashboard.

Rede mockada com respx; repositorios em memoria. E o unico teste que exercita o
caminho completo, incluindo o `AnalysisRunner` real, executado pelo `Worker` que consome a fila
(a rota so enfileira, CA-005.3).

Cobre a Fase 1 (fluxo do MVP), a Fase 3 (sitemap invalido, 429 e robots.txt
concluindo o job como `completed` com aviso, nunca `failed`), a Fase 6 (a
descoberta parando em `selecting`, a tela de selecao e a analise so do que foi
escolhido) e a Fase 7 (agendamento disparado pelo laco do worker, alerta de
regressao, comparacao e historico).

Os testes que exercitam a analise inteira criam o job com `auto_select=true`
(CA-006.4); o caminho manual tem teste proprio no fim do arquivo.
"""

from __future__ import annotations

import dataclasses
import re
from collections.abc import AsyncIterator

import httpx
import pytest
import respx
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from geo_analyzer.application.use_cases.schedules import RunDueSchedulesUseCase
from geo_analyzer.domain.entities.job import JobStatus
from geo_analyzer.infrastructure.http.resolver import SystemHostResolver
from geo_analyzer.interface.deps import (
    get_activity_log,
    get_host_resolver,
    get_job_repository,
    get_note_repository,
    get_page_repository,
    get_queue_notifier,
    get_rec_status_repository,
    get_rewrite_repository,
    get_schedule_repository,
)
from geo_analyzer.interface.runner import AnalysisRunner
from geo_analyzer.main import create_app
from geo_analyzer.settings import Settings
from geo_analyzer.worker import Worker
from tests.doubles import (
    InMemoryActivityLog,
    InMemoryJobRepository,
    InMemoryPageNoteRepository,
    InMemoryPageRepository,
    InMemoryRecommendationStatusRepository,
    InMemoryRewriteSuggestionRepository,
    InMemoryScheduleRepository,
    InMemoryWorkerHeartbeats,
)

SITEMAP = """<?xml version="1.0" encoding="UTF-8"?>
<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">
  <url><loc>https://site-teste.exemplo/bom</loc></url>
  <url><loc>https://site-teste.exemplo/ruim</loc></url>
  <url><loc>https://site-teste.exemplo/quebrado</loc></url>
</urlset>
"""

PAGINA_BOA = """
<!doctype html><html><head><title>Guia completo de GEO</title>
<meta name="description" content="Guia com fontes, dados e citacoes verificaveis.">
<script type="application/ld+json">{"@type":"Article"}</script></head>
<body><main>
<h1>Guia completo de GEO</h1><h2>O que o estudo mediu</h2>
<p>Segundo Aggarwal et al. (2024), "a visibilidade aumenta quando a fonte traz citacoes".</p>
<p>De acordo com o estudo, 40% das fontes ganham posicao ao incluir estatisticas claras.</p>
<p>O relatorio mostra crescimento de 2x em Position-Adjusted Word Count nos testes.</p>
<p>Portanto, a pratica recomendada combina citacao, dado numerico e fonte externa.</p>
<ul><li>Primeiro item com explicacao suficiente</li><li>Segundo item igualmente claro</li></ul>
<p>Veja <a href="https://www.nih.gov/estudo">o estudo no NIH</a> e
<a href="https://arxiv.org/abs/2311.09735">o paper original</a>.</p>
</main></body></html>
"""

PAGINA_RUIM = (
    "<!doctype html><html><head><title>oferta</title></head><body><main>"
    "<p>oferta oferta oferta oferta oferta oferta oferta oferta oferta oferta.</p>"
    "</main></body></html>"
)


@pytest.fixture
def jobs() -> InMemoryJobRepository:
    return InMemoryJobRepository()


@pytest.fixture
def pages() -> InMemoryPageRepository:
    return InMemoryPageRepository()


@pytest.fixture
def schedules() -> InMemoryScheduleRepository:
    return InMemoryScheduleRepository()


@pytest.fixture
def activity() -> InMemoryActivityLog:
    """Log de atividades (CA-010.4): o fluxo completo tambem o alimenta."""
    return InMemoryActivityLog()


@pytest.fixture
def settings() -> Settings:
    return Settings(
        DATABASE_URL="postgresql+asyncpg://geo:geo@127.0.0.1:5433/geo_test",
        CRAWL_DELAY_MS=0,
        _env_file=None,  # type: ignore[call-arg]
    )


@pytest.fixture
def worker(
    jobs: InMemoryJobRepository,
    pages: InMemoryPageRepository,
    schedules: InMemoryScheduleRepository,
    activity: InMemoryActivityLog,
    settings: Settings,
) -> Worker:
    """Worker real sobre os repositorios em memoria; o teste o aciona.

    Leva o agendador da CA-007.4 para que o teste possa acionar uma verificacao
    com `tick_schedules()`, sem esperar os 5 minutos do laco.
    """
    runner = AnalysisRunner(settings=settings, jobs=jobs, pages=pages, llm=None)
    return Worker(
        jobs=jobs,
        runner=runner,
        heartbeats=InMemoryWorkerHeartbeats(),
        concurrency=1,
        scheduler=RunDueSchedulesUseCase(
            schedules=schedules,
            jobs=jobs,
            weight_profile=settings.WEIGHT_PROFILE,
            activity=activity,
        ),
    )


@pytest.fixture
def e2e_app(
    jobs: InMemoryJobRepository,
    pages: InMemoryPageRepository,
    schedules: InMemoryScheduleRepository,
    activity: InMemoryActivityLog,
    settings: Settings,
    worker: Worker,
) -> FastAPI:
    """App com o runner real e os repositorios em memoria."""
    app = create_app(settings)
    app.dependency_overrides[get_job_repository] = lambda: jobs
    app.dependency_overrides[get_page_repository] = lambda: pages
    app.dependency_overrides[get_schedule_repository] = lambda: schedules
    app.dependency_overrides[get_rewrite_repository] = InMemoryRewriteSuggestionRepository
    app.dependency_overrides[get_note_repository] = lambda: InMemoryPageNoteRepository(pages)
    app.dependency_overrides[get_rec_status_repository] = lambda: (
        InMemoryRecommendationStatusRepository(pages)
    )
    app.dependency_overrides[get_activity_log] = lambda: activity
    app.dependency_overrides[get_queue_notifier] = lambda: worker
    # sem lifespan, o state nao tem resolver: usa a classe real, cujo `resolve` o
    # teste monkeypatcha para nao fazer DNS
    app.dependency_overrides[get_host_resolver] = SystemHostResolver
    return app


@pytest.fixture
async def e2e(e2e_app: FastAPI) -> AsyncIterator[AsyncClient]:
    transport = ASGITransport(app=e2e_app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        yield client


def _mock_site() -> None:
    respx.get("https://site-teste.exemplo/robots.txt").mock(
        return_value=httpx.Response(200, text="User-agent: *\nAllow: /\n")
    )
    respx.get("https://site-teste.exemplo/sitemap.xml").mock(
        return_value=httpx.Response(200, text=SITEMAP)
    )
    respx.get("https://site-teste.exemplo/bom").mock(
        return_value=httpx.Response(200, html=PAGINA_BOA)
    )
    respx.get("https://site-teste.exemplo/ruim").mock(
        return_value=httpx.Response(200, html=PAGINA_RUIM)
    )
    respx.get("https://site-teste.exemplo/quebrado").mock(return_value=httpx.Response(404))


@respx.mock
async def test_fluxo_completo_do_mvp(
    e2e: AsyncClient,
    worker: Worker,
    jobs: InMemoryJobRepository,
    pages: InMemoryPageRepository,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Analisa um site de 3 paginas (1 com 404) e mostra o resultado."""
    from geo_analyzer.infrastructure.http import resolver as resolver_module

    monkeypatch.setattr(
        resolver_module.SystemHostResolver,
        "resolve",
        lambda self, host: _resolved(),
    )
    _mock_site()

    criar = await e2e.post(
        "/analyze", data={"url": "https://site-teste.exemplo", "auto_select": "true"}
    )
    assert criar.status_code == 303
    assert await worker.process_next() is True

    job_id = next(iter(jobs.jobs))
    job = jobs.jobs[job_id]
    assert job.status is JobStatus.COMPLETED
    assert job.total_pages == 3
    assert job.processed_pages == 3

    guardadas = await pages.list_for_job(job_id)
    analisadas = sorted((p for p in guardadas if p.analyzed), key=lambda p: p.url)
    com_erro = [p for p in guardadas if p.fetch_error]

    assert len(analisadas) == 2
    assert [p.url for p in com_erro] == ["https://site-teste.exemplo/quebrado"]

    # a pagina com citacoes, dados e fontes pontua mais que a de keyword stuffing
    boa = next(p for p in analisadas if p.url.endswith("/bom"))
    ruim = next(p for p in analisadas if p.url.endswith("/ruim"))
    assert boa.geo_score is not None and ruim.geo_score is not None
    assert boa.geo_score > ruim.geo_score

    # dashboard mostra as tres paginas e o aviso de IA desabilitada
    painel = await e2e.get(f"/jobs/{job_id}")
    assert painel.status_code == 200
    assert "OPENROUTER_API_KEY" in painel.text
    assert "/quebrado" in painel.text or "HTTP 404" in painel.text

    # detalhe da melhor pagina traz os criterios
    detalhe = await e2e.get(f"/jobs/{job_id}/pages/{boa.id}")
    assert detalhe.status_code == 200
    assert "Critérios do estudo GEO" in detalhe.text

    # export JSON fecha o fluxo
    export = await e2e.get(f"/jobs/{job_id}/export?format=json")
    assert export.status_code == 200
    assert len(export.json()["pages"]) == 3


@respx.mock
async def test_sitemap_invalido_robots_e_429_concluem_com_aviso(
    e2e: AsyncClient,
    worker: Worker,
    jobs: InMemoryJobRepository,
    pages: InMemoryPageRepository,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """CA-003.1 a CA-003.4 juntos, pelo caminho real da rota.

    O site serve XML corrompido, bloqueia `/privado` no robots.txt e devolve 429
    antes do 200 na pagina publica. Nada disso e falha: o job conclui com aviso.
    """
    from geo_analyzer.infrastructure.http import fetcher as fetcher_module
    from geo_analyzer.infrastructure.http import resolver as resolver_module

    monkeypatch.setattr(
        resolver_module.SystemHostResolver, "resolve", lambda self, host: _resolved()
    )

    async def sem_espera(seconds: float) -> None:
        return None

    monkeypatch.setattr(fetcher_module.asyncio, "sleep", sem_espera)

    respx.get("https://site-teste.exemplo/robots.txt").mock(
        return_value=httpx.Response(
            200,
            text=(
                "User-agent: *\nDisallow: /privado\nSitemap: https://site-teste.exemplo/mapa.xml\n"
            ),
        )
    )
    respx.get("https://site-teste.exemplo/mapa.xml").mock(
        return_value=httpx.Response(200, text="<urlset><url><loc>sem fechar")
    )
    respx.get(url__regex=r"https://site-teste\.exemplo/.*sitemap.*").mock(
        return_value=httpx.Response(404)
    )
    publica = respx.get("https://site-teste.exemplo/").mock(
        side_effect=[
            httpx.Response(429, headers={"Retry-After": "1"}),
            httpx.Response(200, html=PAGINA_BOA),
        ]
    )

    criar = await e2e.post(
        "/analyze", data={"url": "https://site-teste.exemplo", "auto_select": "true"}
    )
    assert criar.status_code == 303
    assert await worker.process_next() is True

    job_id = next(iter(jobs.jobs))
    job = jobs.jobs[job_id]
    aviso = job.warning_message or ""

    assert job.status is JobStatus.COMPLETED  # CA-003.2: aviso, nao falha
    assert publica.call_count == 2  # CA-003.1: 429 teve retentativa
    assert "Sitemap nao encontrado ou invalido" in aviso  # CA-003.2
    assert len(await pages.list_for_job(job_id)) == 1  # CA-003.3: a URL informada

    painel = (await e2e.get(f"/jobs/{job_id}")).text
    assert "⚠️" in painel
    assert "Sitemap nao encontrado ou invalido" in painel


@respx.mock
async def test_url_informada_bloqueada_pelo_robots_nao_e_baixada(
    e2e: AsyncClient,
    worker: Worker,
    jobs: InMemoryJobRepository,
    pages: InMemoryPageRepository,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """CA-003.3: `Disallow` no caminho informado e aviso, e nenhuma requisicao."""
    from geo_analyzer.infrastructure.http import resolver as resolver_module

    monkeypatch.setattr(
        resolver_module.SystemHostResolver, "resolve", lambda self, host: _resolved()
    )

    respx.get("https://site-teste.exemplo/robots.txt").mock(
        return_value=httpx.Response(200, text="User-agent: *\nDisallow: /privado\n")
    )
    respx.get(url__regex=r"https://site-teste\.exemplo/.*sitemap.*").mock(
        return_value=httpx.Response(404)
    )
    proibida = respx.get("https://site-teste.exemplo/privado").mock(
        return_value=httpx.Response(200, html=PAGINA_BOA)
    )

    criar = await e2e.post("/analyze", data={"url": "https://site-teste.exemplo/privado"})
    assert criar.status_code == 303
    assert await worker.process_next() is True

    job_id = next(iter(jobs.jobs))
    job = jobs.jobs[job_id]
    aviso = job.warning_message or ""

    assert job.status is JobStatus.COMPLETED
    assert proibida.call_count == 0
    assert await pages.list_for_job(job_id) == []
    assert "robots.txt" in aviso
    assert "robots_disallow (1)" in aviso

    # CA-003.3: listada em skipped_urls, na tela e no export
    painel = (await e2e.get(f"/jobs/{job_id}")).text
    assert 'id="skipped-urls"' in painel
    assert "https://site-teste.exemplo/privado" in painel
    export = (await e2e.get(f"/jobs/{job_id}/export?format=json")).json()
    assert export["skipped_urls"] == [
        {"url": "https://site-teste.exemplo/privado", "reason": "robots_disallow"}
    ]


async def _resolved() -> tuple[str, ...]:
    return ("93.184.216.34",)


@respx.mock
async def test_fluxo_de_selecao_manual_analisa_so_o_escolhido(
    e2e: AsyncClient,
    worker: Worker,
    jobs: InMemoryJobRepository,
    pages: InMemoryPageRepository,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """SPEC-006 pelo caminho real: descobre, para, escolhe, analisa.

    O sitemap tem 3 URLs; o usuario escolhe 1. Duas passadas do worker: a
    primeira descobre e para em `selecting`, a segunda analisa so a escolhida.
    """
    from geo_analyzer.infrastructure.http import resolver as resolver_module

    monkeypatch.setattr(
        resolver_module.SystemHostResolver, "resolve", lambda self, host: _resolved()
    )
    _mock_site()

    criar = await e2e.post("/analyze", data={"url": "https://site-teste.exemplo"})
    assert criar.status_code == 303

    # 1a passada: descoberta ilimitada (CA-006.2) e parada em `selecting`
    assert await worker.process_next() is True
    job_id = next(iter(jobs.jobs))
    parado = jobs.jobs[job_id]
    assert parado.status is JobStatus.SELECTING
    assert parado.awaiting_selection is True
    assert len(await jobs.list_discovered(job_id)) == 3
    assert await pages.list_for_job(job_id) == [], "nada baixado antes da escolha"
    assert await worker.process_next() is False, "o job espera o usuario, nao o worker"

    # a tela de selecao lista as 3 URLs (CA-006.3)
    tela = await e2e.get(f"/jobs/{job_id}/select-pages")
    assert tela.status_code == 200
    for sufixo in ("/bom", "/ruim", "/quebrado"):
        assert f'value="https://site-teste.exemplo{sufixo}"' in tela.text

    # o usuario escolhe uma e envia
    enviar = await e2e.post(
        f"/jobs/{job_id}/select-pages",
        data={"urls": ["https://site-teste.exemplo/bom"]},
    )
    assert enviar.status_code == 303
    assert enviar.headers["location"] == f"/jobs/{job_id}/progress"

    # 2a passada: analisa so a escolhida
    assert await worker.process_next() is True
    job = jobs.jobs[job_id]
    assert job.status is JobStatus.COMPLETED
    assert job.total_pages == 1
    assert job.processed_pages == 1
    analisadas = await pages.list_for_job(job_id)
    assert [p.url for p in analisadas] == ["https://site-teste.exemplo/bom"]
    assert analisadas[0].geo_score is not None

    painel = await e2e.get(f"/jobs/{job_id}")
    assert painel.status_code == 200
    assert "/bom" in painel.text
    assert "/ruim" not in painel.text


@respx.mock
async def test_selecao_vazia_nao_inicia_a_analise(
    e2e: AsyncClient,
    worker: Worker,
    jobs: InMemoryJobRepository,
    pages: InMemoryPageRepository,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """CA-006.3: erro inline e o job continua esperando a escolha."""
    from geo_analyzer.infrastructure.http import resolver as resolver_module

    monkeypatch.setattr(
        resolver_module.SystemHostResolver, "resolve", lambda self, host: _resolved()
    )
    _mock_site()

    await e2e.post("/analyze", data={"url": "https://site-teste.exemplo"})
    assert await worker.process_next() is True
    job_id = next(iter(jobs.jobs))

    enviar = await e2e.post(f"/jobs/{job_id}/select-pages", data={})

    assert enviar.status_code == 400
    assert "selecione ao menos uma pagina" in enviar.text
    assert jobs.jobs[job_id].awaiting_selection is True
    assert await worker.process_next() is False
    assert await pages.list_for_job(job_id) == []


@respx.mock
async def test_agendamento_dispara_reanalise_que_detecta_regressao(
    e2e: AsyncClient,
    worker: Worker,
    jobs: InMemoryJobRepository,
    pages: InMemoryPageRepository,
    schedules: InMemoryScheduleRepository,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Fase 7 de ponta a ponta: agenda, dispara, piora o site e compara.

    Exercita as quatro CAs juntas, porque e assim que elas se usam: a reanalise
    da CA-007.4 produz a segunda execucao que alimenta o alerta da CA-007.3, a
    comparacao da CA-007.2 e o historico da CA-007.1.
    """
    from datetime import UTC, datetime, timedelta

    from geo_analyzer.infrastructure.http import resolver as resolver_module

    monkeypatch.setattr(
        resolver_module.SystemHostResolver,
        "resolve",
        lambda self, host: _resolved(),
    )
    _mock_site()

    # --- primeira execucao: manual, com o site em boa forma
    primeira = await e2e.post(
        "/analyze", data={"url": "https://site-teste.exemplo", "auto_select": "true"}
    )
    assert primeira.status_code == 303
    assert await worker.process_next() is True
    primeiro_id = next(iter(jobs.jobs))
    assert jobs.jobs[primeiro_id].status is JobStatus.COMPLETED

    # --- agenda a reanalise (CA-007.4)
    agendar = await e2e.post(
        "/schedules", data={"url": "https://site-teste.exemplo", "frequency": "daily"}
    )
    assert agendar.status_code == 303
    agendamento = next(iter(schedules.schedules.values()))
    assert agendamento.site_url == "https://site-teste.exemplo/"

    # nada vencido: a verificacao do worker nao cria job nenhum
    assert await worker.tick_schedules() == 0

    # --- o site piora e o horario chega
    respx.get("https://site-teste.exemplo/bom").mock(
        return_value=httpx.Response(200, html=PAGINA_RUIM)
    )
    await schedules.save(
        dataclasses.replace(agendamento, next_run_at=datetime.now(UTC) - timedelta(minutes=1))
    )

    assert await worker.tick_schedules() == 1

    reanalise = next(job for job in jobs.jobs.values() if job.id != primeiro_id)
    assert reanalise.auto_select is True
    assert reanalise.status is JobStatus.PENDING
    assert await worker.process_next() is True

    segundo = jobs.jobs[reanalise.id]
    assert segundo.status is JobStatus.COMPLETED

    # horario perdido nao acumula: a segunda verificacao nao dispara de novo
    assert await worker.tick_schedules() == 0
    assert len(jobs.jobs) == 2

    # --- CA-007.3: o alerta esta gravado e o dashboard o mostra
    assert segundo.regression_note is not None
    assert segundo.regression_note.previous_job_id == primeiro_id
    painel = await e2e.get(f"/jobs/{segundo.id}")
    assert painel.status_code == 200
    assert 'id="regression"' in painel.text
    assert f"/jobs/{segundo.id}/compare" in painel.text

    # --- CA-007.2: a comparacao mostra a pagina que caiu
    comparar = await e2e.get(f"/jobs/{segundo.id}/compare")
    assert comparar.status_code == 200
    assert "/bom" in comparar.text
    assert 'data-kind="changed"' in comparar.text

    # --- CA-007.1: o historico tem as duas execucoes, o delta e a sparkline
    historico = await e2e.get("/history", params={"url": "https://site-teste.exemplo/"})
    assert historico.status_code == 200
    assert f'data-job="{primeiro_id}"' in historico.text
    assert f'data-job="{segundo.id}"' in historico.text
    assert "<svg" in historico.text
    # o delta da segunda execucao e negativo, com uma casa decimal
    inicio = historico.text.index(f'data-job="{segundo.id}"')
    linha = historico.text[inicio : historico.text.index("</tr>", inicio)]
    assert re.search(r">\s*-\d+\.\d\s*<", linha), linha

    # --- a tela de agendamentos registra a execucao
    tela = await e2e.get("/schedules")
    assert tela.status_code == 200
    assert f'data-schedule="{agendamento.id}"' in tela.text
    assert schedules.schedules[agendamento.id].last_run_at is not None
