"""Fase 1 end-to-end: POST /analyze -> crawl -> critérios -> dashboard.

Rede mockada com respx; repositorios em memoria. E o unico teste que exercita o
caminho completo do MVP, incluindo o `AnalysisRunner` real (background task).
"""

from __future__ import annotations

from collections.abc import AsyncIterator

import httpx
import pytest
import respx
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from geo_analyzer.domain.entities.job import JobStatus
from geo_analyzer.infrastructure.http.resolver import SystemHostResolver
from geo_analyzer.interface.deps import (
    get_host_resolver,
    get_job_repository,
    get_page_repository,
    get_runner,
)
from geo_analyzer.interface.runner import AnalysisRunner
from geo_analyzer.main import create_app
from geo_analyzer.settings import Settings
from tests.doubles import InMemoryJobRepository, InMemoryPageRepository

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
def settings() -> Settings:
    return Settings(
        DATABASE_URL="postgresql+asyncpg://geo:geo@127.0.0.1:5433/geo_test",
        CRAWL_DELAY_MS=0,
        _env_file=None,  # type: ignore[call-arg]
    )


@pytest.fixture
def e2e_app(
    jobs: InMemoryJobRepository, pages: InMemoryPageRepository, settings: Settings
) -> FastAPI:
    """App com o runner real e os repositorios em memoria."""
    app = create_app(settings)
    runner = AnalysisRunner(settings=settings, jobs=jobs, pages=pages, llm=None)
    app.dependency_overrides[get_job_repository] = lambda: jobs
    app.dependency_overrides[get_page_repository] = lambda: pages
    app.dependency_overrides[get_runner] = lambda: runner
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

    # POST /analyze: o BackgroundTasks roda antes do ASGITransport devolver a resposta
    criar = await e2e.post("/analyze", data={"url": "https://site-teste.exemplo"})
    assert criar.status_code == 303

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


async def _resolved() -> tuple[str, ...]:
    return ("93.184.216.34",)
