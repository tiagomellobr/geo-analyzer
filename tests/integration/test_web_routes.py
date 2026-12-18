"""T-001.12 a T-001.18 — rotas HTML e de dados.

Sem banco: os repositorios sao dublês em memoria, injetados por
`dependency_overrides`. O que se verifica e a borda — status, redirecionamento,
template renderizado e a presenca do rotulo de proxy (CA-001.5b).
"""

from __future__ import annotations

import csv
import dataclasses
import io
import json
import os
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from pathlib import Path

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from geo_analyzer.domain.criteria.score import PROXY_LABEL
from geo_analyzer.domain.entities.activity import ActivityAction
from geo_analyzer.domain.entities.benchmark import Benchmark, BenchmarkCompetitor
from geo_analyzer.domain.entities.criterion import CriterionName, CriterionResult
from geo_analyzer.domain.entities.job import Job, JobStatus
from geo_analyzer.domain.entities.page import Badge, Page
from geo_analyzer.domain.entities.regression import RegressionNote
from geo_analyzer.domain.entities.rewrite import RewriteSuggestion
from geo_analyzer.domain.entities.schedule import Frequency, ScheduledAnalysis
from geo_analyzer.domain.entities.skipped_url import SkippedUrl, SkipReason
from geo_analyzer.domain.ports.fetcher import FetchedPage
from geo_analyzer.domain.ports.llm import RewriteDraft
from geo_analyzer.infrastructure.pdf import report as pdf_report
from geo_analyzer.infrastructure.pdf.cache import PdfCache
from geo_analyzer.interface.api import routes as api_routes
from geo_analyzer.interface.deps import (
    get_activity_log,
    get_benchmark_repository,
    get_host_resolver,
    get_idempotency_keys,
    get_job_repository,
    get_llm_gateway,
    get_note_repository,
    get_page_repository,
    get_pdf_cache,
    get_queue_notifier,
    get_rec_status_repository,
    get_rewrite_repository,
    get_robots_policy,
    get_schedule_repository,
    get_settings,
)
from geo_analyzer.interface.web import routes
from geo_analyzer.main import create_app
from geo_analyzer.settings import Settings
from tests.builders import page_content, settings_with
from tests.doubles import (
    InMemoryActivityLog,
    InMemoryBenchmarkRepository,
    InMemoryIdempotencyKeys,
    InMemoryJobRepository,
    InMemoryPageNoteRepository,
    InMemoryPageRepository,
    InMemoryRecommendationStatusRepository,
    InMemoryRewriteSuggestionRepository,
    InMemoryScheduleRepository,
    StubResolver,
    StubRobots,
)

SITE = "https://site.com/"


def _settings_com(**overrides: object) -> Settings:
    """Settings do app de teste com um ajuste (ex.: MAX_PAGES_PER_JOB menor)."""
    return settings_with(
        Settings(
            DATABASE_URL="postgresql+asyncpg://geo:geo@127.0.0.1:5433/geo_test",
            _env_file=None,  # type: ignore[call-arg]
        ),
        **overrides,
    )


def _banner(corpo: str, nome: str) -> str:
    """Recorta a `<div id="nome">` do parcial de banners (CA-003.2)."""
    inicio = corpo.index(f'id="{nome}"')
    return corpo[inicio : corpo.index("</div>", inicio)]


def _escondido(banner: str) -> bool:
    """O atributo `hidden` do proprio div — nao o `aria-hidden` do emoji."""
    return "hidden>" in banner.split(">", 1)[0] + ">"


class SpyQueue:
    """Worker embutido de mentira: conta quantas vezes foi acordado."""

    def __init__(self) -> None:
        self.notified = 0

    def notify(self) -> None:
        self.notified += 1


@pytest.fixture
def jobs() -> InMemoryJobRepository:
    return InMemoryJobRepository()


@pytest.fixture
def pages() -> InMemoryPageRepository:
    return InMemoryPageRepository()


@pytest.fixture
def queue() -> SpyQueue:
    return SpyQueue()


@pytest.fixture
def schedules() -> InMemoryScheduleRepository:
    return InMemoryScheduleRepository()


@pytest.fixture
def rewrites() -> InMemoryRewriteSuggestionRepository:
    return InMemoryRewriteSuggestionRepository()


@pytest.fixture
def benchmarks() -> InMemoryBenchmarkRepository:
    return InMemoryBenchmarkRepository()


@pytest.fixture
def notes(pages: InMemoryPageRepository) -> InMemoryPageNoteRepository:
    """Anotacoes por pagina (CA-010.1); conhece `pages` por causa do JOIN do SQL."""
    return InMemoryPageNoteRepository(pages)


@pytest.fixture
def rec_status(pages: InMemoryPageRepository) -> InMemoryRecommendationStatusRepository:
    return InMemoryRecommendationStatusRepository(pages)


@pytest.fixture
def activity() -> InMemoryActivityLog:
    return InMemoryActivityLog()


@pytest.fixture
def idempotency() -> InMemoryIdempotencyKeys:
    """Chaves `Idempotency-Key` ja usadas (CA-014.2)."""
    return InMemoryIdempotencyKeys()


@pytest.fixture
def robots() -> StubRobots:
    """`robots.txt` do site: libera tudo, salvo o que o teste barrar."""
    return StubRobots()


@pytest.fixture
def pdf_cache(tmp_path: Path) -> PdfCache:
    """Cache de PDF isolado por teste: nada vai para o temporario do sistema."""
    return PdfCache(tmp_path / "pdf-cache")


@pytest.fixture
def web_app(
    jobs: InMemoryJobRepository,
    pages: InMemoryPageRepository,
    schedules: InMemoryScheduleRepository,
    rewrites: InMemoryRewriteSuggestionRepository,
    benchmarks: InMemoryBenchmarkRepository,
    notes: InMemoryPageNoteRepository,
    rec_status: InMemoryRecommendationStatusRepository,
    activity: InMemoryActivityLog,
    idempotency: InMemoryIdempotencyKeys,
    queue: SpyQueue,
    pdf_cache: PdfCache,
    robots: StubRobots,
) -> FastAPI:
    """App com as portas trocadas por dublês: nenhuma rota toca o banco."""
    app = create_app(
        Settings(
            DATABASE_URL="postgresql+asyncpg://geo:geo@127.0.0.1:5433/geo_test",
            _env_file=None,  # type: ignore[call-arg]
        )
    )
    app.dependency_overrides[get_job_repository] = lambda: jobs
    app.dependency_overrides[get_page_repository] = lambda: pages
    app.dependency_overrides[get_schedule_repository] = lambda: schedules
    app.dependency_overrides[get_rewrite_repository] = lambda: rewrites
    app.dependency_overrides[get_benchmark_repository] = lambda: benchmarks
    app.dependency_overrides[get_note_repository] = lambda: notes
    app.dependency_overrides[get_rec_status_repository] = lambda: rec_status
    app.dependency_overrides[get_activity_log] = lambda: activity
    app.dependency_overrides[get_idempotency_keys] = lambda: idempotency
    app.dependency_overrides[get_queue_notifier] = lambda: queue
    app.dependency_overrides[get_pdf_cache] = lambda: pdf_cache
    # resolver dublado por padrao: nenhum teste faz DNS de verdade
    app.dependency_overrides[get_host_resolver] = lambda: StubResolver()
    # robots dublado: a inclusão manual de páginas (CA-006.6) consulta o site
    app.dependency_overrides[get_robots_policy] = lambda: robots
    return app


@pytest.fixture
async def web(web_app: FastAPI) -> AsyncIterator[AsyncClient]:
    """Cliente sem lifespan: as dependencias ja estao injetadas."""
    transport = ASGITransport(app=web_app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        yield client


async def _seed(
    jobs: InMemoryJobRepository,
    pages: InMemoryPageRepository,
    *,
    status: JobStatus = JobStatus.COMPLETED,
) -> Job:
    job = await jobs.add(Job(id="j1", url=SITE, status=status, total_pages=2, processed_pages=2))
    await pages.add(
        Page(
            id="p1",
            job_id="j1",
            url=f"{SITE}a",
            title="Pagina A",
            word_count=420,
            geo_score=76.5,
            badge=Badge.YELLOW,
        ),
        [
            CriterionResult(
                name=CriterionName.CITE_SOURCES,
                score=80.0,
                passed=True,
                details="3 fontes externas",
                evidence=("https://a.org",),
            ),
            CriterionResult(
                name=CriterionName.CONTENT_DEPTH,
                score=40.0,
                passed=False,
                details="texto curto",
            ),
        ],
    )
    await pages.add(Page(id="p2", job_id="j1", url=f"{SITE}b", fetch_error="HTTP 500"), [])
    return job


# ------------------------------------------------------------------ home


async def test_home_lista_recentes_e_nao_fala_de_conta(
    web: AsyncClient, jobs: InMemoryJobRepository
) -> None:
    await jobs.add(Job(id="j1", url=SITE, status=JobStatus.COMPLETED))

    response = await web.get("/")
    corpo = response.text

    assert response.status_code == 200
    assert SITE in corpo
    assert PROXY_LABEL in corpo
    for proibido in ("login", "Entrar", "plano", "assinatura", "cadastro"):
        assert proibido.lower() not in corpo.lower()


# --------------------------------------------------------------- analyze


async def test_analyze_cria_job_e_redireciona(
    web: AsyncClient, jobs: InMemoryJobRepository, queue: SpyQueue
) -> None:
    response = await web.post(
        "/analyze", data={"url": "https://exemplo.com", "weight_profile": "factual"}
    )

    assert response.status_code == 303
    criado = next(iter(jobs.jobs.values()))
    assert response.headers["location"] == f"/jobs/{criado.id}/progress"
    assert criado.url == "https://exemplo.com/"
    assert criado.weight_profile == "factual"
    assert criado.status is JobStatus.PENDING
    assert queue.notified == 1


async def test_analyze_rejeita_esquema_invalido(
    web: AsyncClient, jobs: InMemoryJobRepository, queue: SpyQueue
) -> None:
    response = await web.post("/analyze", data={"url": "ftp://exemplo.com"})

    assert response.status_code == 400
    assert jobs.jobs == {}
    assert queue.notified == 0


async def test_analyze_rejeita_url_sem_host(web: AsyncClient, jobs: InMemoryJobRepository) -> None:
    """Host unico sem ponto e aceito (intranet); o que nao passa e URL sem host."""
    response = await web.post("/analyze", data={"url": "https:///so-caminho"})

    assert response.status_code == 400
    assert jobs.jobs == {}


async def test_analyze_cai_no_perfil_default_se_desconhecido(
    web: AsyncClient, jobs: InMemoryJobRepository
) -> None:
    await web.post("/analyze", data={"url": "https://exemplo.com", "weight_profile": "roxo"})

    assert next(iter(jobs.jobs.values())).weight_profile == "geral"


# -------------------------------------------------------------- progresso


async def test_progress_renderiza_stepper(
    web: AsyncClient, jobs: InMemoryJobRepository, pages: InMemoryPageRepository
) -> None:
    await _seed(jobs, pages, status=JobStatus.PENDING)

    response = await web.get("/jobs/j1/progress")

    assert response.status_code == 200
    assert "/jobs/j1/status" in response.text
    # CA-006.5: cinco passos, nesta ordem; `pending` nao e passo, e rotulo
    passos = [
        response.text.index(f'data-step="{status}"')
        for status in ("discovering", "selecting", "crawling", "analyzing", "completed")
    ]
    assert passos == sorted(passos)
    assert 'data-step="pending"' not in response.text
    assert ">na fila<" in response.text, "o rotulo do status diz onde o job esta"
    for rotulo in ("descobrindo", "selecionando", "baixando", "analisando", "pronto"):
        assert f">{rotulo}<" in response.text, rotulo


async def test_progress_de_job_inexistente_da_404(web: AsyncClient) -> None:
    assert (await web.get("/jobs/nao-existe/progress")).status_code == 404


# --------------------------------------------------- selecao de paginas


async def _em_selecao(
    jobs: InMemoryJobRepository, *, discovered: int = 3, selection: list[str] | None = None
) -> list[str]:
    """Job parado esperando a escolha das paginas (CA-006.3)."""
    urls = [f"{SITE}p{n}" for n in range(discovered)]
    job = Job(id="j1", url=SITE, status=JobStatus.SELECTING)
    if selection is not None:
        job = job.with_selection(selection, limit=100)
    await jobs.add(job)
    await jobs.add_discovered("j1", urls)
    return urls


async def test_select_pages_mostra_todas_as_urls_limite_contador_e_busca(
    web: AsyncClient, jobs: InMemoryJobRepository
) -> None:
    """CA-006.3 verificada no HTML: lista, badge, contador, botoes e busca."""
    urls = await _em_selecao(jobs, discovered=4)

    response = await web.get("/jobs/j1/select-pages")
    corpo = response.text

    assert response.status_code == 200
    for url in urls:
        assert f'value="{url}"' in corpo
    assert corpo.count('name="urls"') == 4
    assert 'id="limit-badge"' in corpo and "limite de 100 páginas" in corpo
    assert 'id="selected-count"' in corpo
    assert 'id="select-all"' in corpo and "Selecionar tudo" in corpo
    assert 'id="clear-all"' in corpo and "Desmarcar tudo" in corpo
    assert 'id="search"' in corpo
    assert 'action="/jobs/j1/select-pages"' in corpo


async def test_select_pages_marca_tudo_quando_cabe_no_limite(
    web: AsyncClient, jobs: InMemoryJobRepository
) -> None:
    await _em_selecao(jobs, discovered=3)

    corpo = (await web.get("/jobs/j1/select-pages")).text

    assert corpo.count("checked>") == 3
    assert 'id="selected-count">3</span>/100' in corpo


async def test_select_pages_nao_marca_nada_acima_do_limite(
    web_app: FastAPI, jobs: InMemoryJobRepository
) -> None:
    """Acima do limite a escolha e do usuario: nada vem marcado."""
    web_app.dependency_overrides[get_settings] = lambda: _settings_com(MAX_PAGES_PER_JOB=2)
    await _em_selecao(jobs, discovered=5)

    transport = ASGITransport(app=web_app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        corpo = (await client.get("/jobs/j1/select-pages")).text

    assert "checked>" not in corpo
    assert 'id="selected-count">0</span>/2' in corpo
    assert "limite de 2 páginas" in corpo
    assert "mais do que o limite" in corpo
    assert "const limite = 2;" in corpo


async def test_select_pages_de_job_que_nao_espera_selecao_redireciona(
    web: AsyncClient, jobs: InMemoryJobRepository, pages: InMemoryPageRepository
) -> None:
    await _seed(jobs, pages, status=JobStatus.CRAWLING)

    response = await web.get("/jobs/j1/select-pages")

    assert response.status_code == 303
    assert response.headers["location"] == "/jobs/j1/progress"


async def test_select_pages_de_job_terminado_vai_para_o_resultado(
    web: AsyncClient, jobs: InMemoryJobRepository, pages: InMemoryPageRepository
) -> None:
    await _seed(jobs, pages, status=JobStatus.COMPLETED)

    response = await web.get("/jobs/j1/select-pages")

    assert response.status_code == 303
    assert response.headers["location"] == "/jobs/j1"


async def test_select_pages_de_job_inexistente_da_404(web: AsyncClient) -> None:
    assert (await web.get("/jobs/nao-existe/select-pages")).status_code == 404


async def test_submit_grava_selecao_e_enfileira(
    web: AsyncClient, jobs: InMemoryJobRepository, queue: SpyQueue
) -> None:
    urls = await _em_selecao(jobs, discovered=3)

    response = await web.post("/jobs/j1/select-pages", data={"urls": [urls[2], urls[0]]})

    assert response.status_code == 303
    assert response.headers["location"] == "/jobs/j1/progress"
    job = jobs.jobs["j1"]
    assert job.pages_list == (urls[0], urls[2]), "na ordem de descoberta"
    assert job.total_pages == 2
    assert job.ready_for_analysis is True
    assert queue.notified == 1


async def test_submit_trunca_cento_e_cinquenta_para_cem(
    web: AsyncClient, jobs: InMemoryJobRepository
) -> None:
    """CA-006.3: 150 URLs enviadas com limite 100 persistem exatamente 100."""
    urls = await _em_selecao(jobs, discovered=150)

    response = await web.post("/jobs/j1/select-pages", data={"urls": urls})

    assert response.status_code == 303
    job = jobs.jobs["j1"]
    assert job.pages_list is not None
    assert len(job.pages_list) == 100
    assert job.total_pages == 100


async def test_submit_vazio_mostra_erro_inline_e_nao_enfileira(
    web: AsyncClient, jobs: InMemoryJobRepository, queue: SpyQueue
) -> None:
    """CA-006.3: selecao vazia -> erro inline, sem iniciar analise."""
    await _em_selecao(jobs, discovered=3)

    response = await web.post("/jobs/j1/select-pages", data={})

    assert response.status_code == 400
    assert 'id="selection-error"' in response.text
    assert "selecione ao menos uma pagina" in response.text
    assert 'name="urls"' in response.text, "a lista continua na tela"
    assert jobs.jobs["j1"].pages_list is None
    assert jobs.jobs["j1"].awaiting_selection is True
    assert queue.notified == 0


async def test_submit_so_com_url_nao_descoberta_tambem_e_erro(
    web: AsyncClient, jobs: InMemoryJobRepository, queue: SpyQueue
) -> None:
    """O formulario pode ser montado a mao; o crawler nao baixa o que quiserem."""
    await _em_selecao(jobs, discovered=2)

    response = await web.post(
        "/jobs/j1/select-pages", data={"urls": ["http://169.254.169.254/latest/meta-data"]}
    )

    assert response.status_code == 400
    assert jobs.jobs["j1"].pages_list is None
    assert queue.notified == 0


async def test_submit_descarta_a_url_estranha_e_mantem_as_descobertas(
    web: AsyncClient, jobs: InMemoryJobRepository
) -> None:
    urls = await _em_selecao(jobs, discovered=2)

    response = await web.post(
        "/jobs/j1/select-pages", data={"urls": [urls[0], "https://ataque.exemplo/x"]}
    )

    assert response.status_code == 303
    assert jobs.jobs["j1"].pages_list == (urls[0],)


async def test_add_pages_mostra_a_caixa_de_inclusao_manual(
    web: AsyncClient, jobs: InMemoryJobRepository
) -> None:
    """CA-006.6: sitemap incompleto tem saida na propria tela de selecao."""
    await _em_selecao(jobs, discovered=2)

    corpo = (await web.get("/jobs/j1/select-pages")).text

    assert 'action="/jobs/j1/add-pages"' in corpo
    assert 'name="manual_urls"' in corpo


async def test_add_pages_acrescenta_url_a_lista_e_ela_fica_selecionavel(
    web: AsyncClient, jobs: InMemoryJobRepository
) -> None:
    await _em_selecao(jobs, discovered=2)

    response = await web.post("/jobs/j1/add-pages", data={"manual_urls": f"{SITE}fora-do-sitemap"})

    assert response.status_code == 200
    assert f'value="{SITE}fora-do-sitemap"' in response.text
    assert await jobs.list_discovered("j1") == [
        f"{SITE}p0",
        f"{SITE}p1",
        f"{SITE}fora-do-sitemap",
    ]

    # e, adicionada, ela pode ser analisada como qualquer descoberta
    enviado = await web.post("/jobs/j1/select-pages", data={"urls": [f"{SITE}fora-do-sitemap"]})
    assert enviado.status_code == 303
    assert jobs.jobs["j1"].pages_list == (f"{SITE}fora-do-sitemap",)


async def test_add_pages_recusa_url_de_outro_site_e_explica(
    web: AsyncClient, jobs: InMemoryJobRepository
) -> None:
    await _em_selecao(jobs, discovered=2)

    response = await web.post("/jobs/j1/add-pages", data={"manual_urls": "https://outro.com/x"})

    assert response.status_code == 400
    assert "de outro site" in response.text
    assert await jobs.list_discovered("j1") == [f"{SITE}p0", f"{SITE}p1"]


async def test_add_pages_respeita_o_robots_do_site(
    web: AsyncClient, jobs: InMemoryJobRepository, robots: StubRobots
) -> None:
    """CA-003.4: a inclusao manual nao e um atalho para o que o site barrou."""
    await _em_selecao(jobs, discovered=1)
    robots.blocked.add(f"{SITE}privado")

    response = await web.post("/jobs/j1/add-pages", data={"manual_urls": f"{SITE}privado"})

    assert response.status_code == 400
    assert "robots.txt" in response.text
    assert f"{SITE}privado" not in [url for url in await jobs.list_discovered("j1")]


async def test_add_pages_vazio_pede_uma_url(web: AsyncClient, jobs: InMemoryJobRepository) -> None:
    await _em_selecao(jobs, discovered=1)

    response = await web.post("/jobs/j1/add-pages", data={"manual_urls": "  "})

    assert response.status_code == 400
    assert "Informe ao menos uma URL" in response.text


async def test_add_pages_em_job_que_nao_espera_selecao_redireciona(
    web: AsyncClient, jobs: InMemoryJobRepository
) -> None:
    await _em_selecao(jobs, discovered=2, selection=[f"{SITE}p0"])
    await jobs.save(jobs.jobs["j1"].transition_to(JobStatus.CRAWLING))

    response = await web.post("/jobs/j1/add-pages", data={"manual_urls": f"{SITE}nova"})

    assert response.status_code == 303
    assert await jobs.list_discovered("j1") == [f"{SITE}p0", f"{SITE}p1"]


async def test_add_pages_de_job_inexistente(web: AsyncClient) -> None:
    response = await web.post("/jobs/nao-existe/add-pages", data={"manual_urls": f"{SITE}x"})

    assert response.status_code == 404


async def test_submit_de_job_que_nao_espera_selecao_redireciona(
    web: AsyncClient, jobs: InMemoryJobRepository, queue: SpyQueue
) -> None:
    """Segundo envio (ou envio apos o worker assumir) nao sobrescreve nada."""
    urls = await _em_selecao(jobs, discovered=3, selection=[f"{SITE}p0"])

    response = await web.post("/jobs/j1/select-pages", data={"urls": urls})

    assert response.status_code == 303
    assert response.headers["location"] == "/jobs/j1/progress"
    assert jobs.jobs["j1"].pages_list == (f"{SITE}p0",)
    assert queue.notified == 0


async def test_submit_de_job_inexistente_da_404(web: AsyncClient) -> None:
    response = await web.post("/jobs/nao-existe/select-pages", data={"urls": ["https://x.com/"]})
    assert response.status_code == 404


async def test_home_leva_job_em_selecao_para_a_tela_de_escolha(
    web: AsyncClient, jobs: InMemoryJobRepository
) -> None:
    await _em_selecao(jobs, discovered=2)

    corpo = (await web.get("/")).text

    assert "/jobs/j1/select-pages" in corpo
    assert "aguardando seleção de páginas" in corpo


async def test_progress_de_job_em_selecao_oferece_o_link(
    web: AsyncClient, jobs: InMemoryJobRepository
) -> None:
    """Sem JavaScript, o link cobre o que o evento de redirect faria."""
    await _em_selecao(jobs, discovered=2)

    corpo = (await web.get("/jobs/j1/progress")).text

    assert 'id="selection-pending"' in corpo
    assert "/jobs/j1/select-pages" in corpo


# -------------------------------------------------------------- dashboard


async def test_dashboard_mostra_tabela_contadores_e_rotulo(
    web: AsyncClient, jobs: InMemoryJobRepository, pages: InMemoryPageRepository
) -> None:
    await _seed(jobs, pages)

    response = await web.get("/jobs/j1")
    corpo = response.text

    assert response.status_code == 200
    assert "Pagina A" in corpo
    assert "76.5" in corpo
    assert "HTTP 500" in corpo
    assert PROXY_LABEL in corpo


async def test_dashboard_com_filtro_mantem_contadores(
    web: AsyncClient, jobs: InMemoryJobRepository, pages: InMemoryPageRepository
) -> None:
    """CA-001.7: filtro muda a tabela, nao os contadores."""
    await _seed(jobs, pages)

    sem_filtro = (await web.get("/jobs/j1")).text
    com_filtro = (await web.get("/jobs/j1?filter=green")).text

    assert 'id="total-pages" class="text-lg font-semibold">2' in sem_filtro
    assert 'id="total-pages" class="text-lg font-semibold">2' in com_filtro
    assert "Pagina A" not in com_filtro  # amarela, fora do filtro verde


async def test_dashboard_distingue_aviso_de_falha(
    web: AsyncClient, jobs: InMemoryJobRepository, pages: InMemoryPageRepository
) -> None:
    """CA-003.2: completed com aviso e amarelo; failed e vermelho."""
    await _seed(jobs, pages)
    job = await jobs.get("j1")
    assert job is not None
    await jobs.save(dataclasses.replace(job, warning_message="Sitemap nao encontrado"))

    corpo = (await web.get("/jobs/j1")).text
    aviso = _banner(corpo, "warning")
    falha = _banner(corpo, "error")

    assert "⚠️" in aviso
    assert "Sitemap nao encontrado" in aviso
    assert "amber" in aviso
    assert not _escondido(aviso)
    assert _escondido(falha)  # nada de banner vermelho em job concluido


async def test_dashboard_de_job_falho_mostra_banner_vermelho(
    web: AsyncClient, jobs: InMemoryJobRepository, pages: InMemoryPageRepository
) -> None:
    await _seed(jobs, pages, status=JobStatus.FAILED)
    job = await jobs.get("j1")
    assert job is not None
    await jobs.save(dataclasses.replace(job, error_message="DNS fora do ar"))

    corpo = (await web.get("/jobs/j1")).text
    falha = _banner(corpo, "error")

    assert "🔴" in falha
    assert "DNS fora do ar" in falha
    assert "rose" in falha
    assert not _escondido(falha)
    assert _escondido(_banner(corpo, "warning"))


async def test_css_esconde_elementos_com_hidden(
    web: AsyncClient, jobs: InMemoryJobRepository, pages: InMemoryPageRepository
) -> None:
    """Sem esta regra o `hidden` nao esconde nada: as utilitarias de display do
    Tailwind empatam com a regra do navegador e, vindo da folha do autor, vencem.
    Os banners usam `flex` + `hidden`, entao apareceriam vazios."""
    await _seed(jobs, pages, status=JobStatus.COMPLETED)

    corpo = (await web.get("/jobs/j1")).text

    assert "[hidden] { display: none !important; }" in corpo


async def test_job_falho_sem_mensagem_nao_mostra_banner(
    web: AsyncClient, jobs: InMemoryJobRepository, pages: InMemoryPageRepository
) -> None:
    """Banner de falha so com mensagem: sem `error_message`, nada de vermelho."""
    await _seed(jobs, pages, status=JobStatus.FAILED)

    falha = _banner((await web.get("/jobs/j1")).text, "error")

    assert _escondido(falha)


async def test_progress_esconde_banners_sem_mensagem(
    web: AsyncClient, jobs: InMemoryJobRepository, pages: InMemoryPageRepository
) -> None:
    await _seed(jobs, pages, status=JobStatus.CRAWLING)

    corpo = (await web.get("/jobs/j1/progress")).text

    assert _escondido(_banner(corpo, "warning"))
    assert _escondido(_banner(corpo, "error"))


async def test_progress_mostra_aviso_em_amarelo(
    web: AsyncClient, jobs: InMemoryJobRepository, pages: InMemoryPageRepository
) -> None:
    """CA-003.2: a distincao vale tambem na tela de progresso."""
    await _seed(jobs, pages, status=JobStatus.CRAWLING)
    job = await jobs.get("j1")
    assert job is not None
    await jobs.save(dataclasses.replace(job, warning_message="robots_disallow (1)"))

    aviso = _banner((await web.get("/jobs/j1/progress")).text, "warning")

    assert "⚠️" in aviso
    assert "robots_disallow (1)" in aviso
    assert not _escondido(aviso)


async def test_home_marca_aviso_e_falha_na_lista(
    web: AsyncClient, jobs: InMemoryJobRepository
) -> None:
    await jobs.add(
        Job(
            id="j1",
            url=SITE,
            status=JobStatus.COMPLETED,
            warning_message="Sitemap nao encontrado",
        )
    )
    await jobs.add(Job(id="j2", url=SITE, status=JobStatus.FAILED, error_message="DNS fora do ar"))

    corpo = (await web.get("/")).text

    assert "⚠️ completed com aviso" in corpo
    assert "🔴 failed" in corpo


async def test_dashboard_lista_urls_ignoradas_com_motivo(
    web: AsyncClient, jobs: InMemoryJobRepository, pages: InMemoryPageRepository
) -> None:
    """CA-003.3: a URL ignorada aparece listada, com o motivo legivel e o codigo."""
    await _seed(jobs, pages)
    await jobs.add_skipped(
        "j1",
        [
            SkippedUrl(url=f"{SITE}privado", reason=SkipReason.ROBOTS_DISALLOW),
            SkippedUrl(url="https://outro.com/x", reason=SkipReason.OFF_SITE),
        ],
    )

    corpo = (await web.get("/jobs/j1")).text
    inicio = corpo.index('id="skipped-urls"')
    secao = corpo[inicio : corpo.index("</section>", inicio)]

    assert "URLs ignoradas na descoberta (2)" in secao
    assert f"{SITE}privado" in secao
    assert 'data-reason="robots_disallow"' in secao
    assert "bloqueada pelo robots.txt" in secao
    assert 'data-reason="off_site"' in secao


async def test_dashboard_sem_ignoradas_nao_mostra_a_secao(
    web: AsyncClient, jobs: InMemoryJobRepository, pages: InMemoryPageRepository
) -> None:
    await _seed(jobs, pages)

    assert 'id="skipped-urls"' not in (await web.get("/jobs/j1")).text


async def test_export_json_traz_as_ignoradas(
    web: AsyncClient, jobs: InMemoryJobRepository, pages: InMemoryPageRepository
) -> None:
    await _seed(jobs, pages)
    await jobs.add_skipped(
        "j1", [SkippedUrl(url=f"{SITE}privado", reason=SkipReason.ROBOTS_DISALLOW)]
    )

    payload = (await web.get("/jobs/j1/export?format=json")).json()

    assert payload["skipped_urls"] == [{"url": f"{SITE}privado", "reason": "robots_disallow"}]


async def test_dashboard_de_job_inexistente_da_404(web: AsyncClient) -> None:
    assert (await web.get("/jobs/nao-existe")).status_code == 404


# ---------------------------------------------------------- detalhe pagina


async def test_detalhe_mostra_criterios_evidencias_e_grupos(
    web: AsyncClient, jobs: InMemoryJobRepository, pages: InMemoryPageRepository
) -> None:
    """CA-001.8 e CA-001.4: SEO classico aparece separado do GEO Score."""
    await _seed(jobs, pages)

    response = await web.get("/jobs/j1/pages/p1")
    corpo = response.text

    assert response.status_code == 200
    assert "3 fontes externas" in corpo
    assert "https://a.org" in corpo
    assert "Critérios do estudo GEO" in corpo
    assert "SEO clássico (fora do GEO Score e fora do estudo)" in corpo
    assert PROXY_LABEL in corpo


async def test_detalhe_de_pagina_de_outro_job_da_404(
    web: AsyncClient, jobs: InMemoryJobRepository, pages: InMemoryPageRepository
) -> None:
    await _seed(jobs, pages)
    await jobs.add(Job(id="j2", url="https://outro.com/"))

    assert (await web.get("/jobs/j2/pages/p1")).status_code == 404


async def test_detalhe_de_pagina_com_erro_nao_mostra_score(
    web: AsyncClient, jobs: InMemoryJobRepository, pages: InMemoryPageRepository
) -> None:
    await _seed(jobs, pages)

    corpo = (await web.get("/jobs/j1/pages/p2")).text

    assert "Falha no download: HTTP 500" in corpo
    assert 'id="page-score"' not in corpo


async def test_detalhe_mostra_card_do_resumo_de_ia(
    web: AsyncClient, jobs: InMemoryJobRepository, pages: InMemoryPageRepository
) -> None:
    """CA-004.1: resumo vira card com icone de IA no detalhe da pagina."""
    await _seed(jobs, pages)
    pages.pages["p1"] = dataclasses.replace(pages.pages["p1"], llm_summary="Resumo <b>da</b> IA.")

    corpo = (await web.get("/jobs/j1/pages/p1")).text

    assert 'id="llm-summary"' in corpo
    assert "Resumo da IA" in corpo
    assert "<svg" in corpo
    assert "Resumo &lt;b&gt;da&lt;/b&gt; IA." in corpo  # texto do LLM e escapado


async def test_detalhe_sem_resumo_nao_renderiza_o_card(
    web: AsyncClient, jobs: InMemoryJobRepository, pages: InMemoryPageRepository
) -> None:
    """CA-004.1: sem OPENROUTER_API_KEY o card nao aparece."""
    await _seed(jobs, pages)

    corpo = (await web.get("/jobs/j1/pages/p1")).text

    assert 'id="llm-summary"' not in corpo


async def test_exports_csv_e_json_levam_o_resumo(
    web: AsyncClient, jobs: InMemoryJobRepository, pages: InMemoryPageRepository
) -> None:
    """CA-004.1 nos formatos de dados: coluna adicional no CSV, campo no JSON."""
    await _seed(jobs, pages)
    pages.pages["p1"] = dataclasses.replace(pages.pages["p1"], llm_summary="Resumo da IA.")

    linhas = list(csv.reader(io.StringIO((await web.get("/jobs/j1/export?format=csv")).text)))[1:]
    payload = json.loads((await web.get("/jobs/j1/export?format=json")).text)

    assert linhas[0][-1] == "llm_summary"
    assert "Resumo da IA." in [linha[-1] for linha in linhas[1:]]
    assert {p["url"]: p["llm_summary"] for p in payload["pages"]} == {
        f"{SITE}a": "Resumo da IA.",
        f"{SITE}b": None,
    }


# ------------------------------------------------------------------ delete


async def test_delete_remove_e_redireciona(
    web: AsyncClient, jobs: InMemoryJobRepository, pages: InMemoryPageRepository
) -> None:
    await _seed(jobs, pages)

    response = await web.post("/jobs/j1/delete")

    assert response.status_code == 303
    assert response.headers["location"] == "/"
    assert jobs.jobs == {}


async def test_delete_de_job_inexistente_da_404(web: AsyncClient) -> None:
    assert (await web.post("/jobs/nao-existe/delete")).status_code == 404


# ------------------------------------------------------------------ export


async def test_export_csv_tem_anexo_e_uma_linha_por_pagina(
    web: AsyncClient, jobs: InMemoryJobRepository, pages: InMemoryPageRepository
) -> None:
    await _seed(jobs, pages)

    response = await web.get("/jobs/j1/export?format=csv")
    linhas = list(csv.reader(io.StringIO(response.text)))[1:]

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/csv")
    assert 'attachment; filename="geo-analyzer-j1.csv"' in response.headers["content-disposition"]
    assert len(linhas) == 3  # cabecalho + 2 paginas
    assert PROXY_LABEL in response.text


async def test_export_json_declara_proxy(
    web: AsyncClient, jobs: InMemoryJobRepository, pages: InMemoryPageRepository
) -> None:
    await _seed(jobs, pages)

    response = await web.get("/jobs/j1/export?format=json")
    payload = json.loads(response.text)

    assert response.status_code == 200
    assert "attachment" in response.headers["content-disposition"]
    assert payload["score_type"] == "heuristic_proxy"
    assert payload["paper_metric"] is None
    assert len(payload["pages"]) == 2


async def test_export_formato_invalido_da_422(
    web: AsyncClient, jobs: InMemoryJobRepository, pages: InMemoryPageRepository
) -> None:
    await _seed(jobs, pages)

    assert (await web.get("/jobs/j1/export?format=xml")).status_code == 422


# --------------------------------------------------------------- PDF (T-004.5)


class _RenderSpy:
    """Conta as geracoes de PDF, delegando para o gerador real."""

    def __init__(self) -> None:
        self.calls = 0
        self._real = pdf_report.render_job_report

    def __call__(self, report: object) -> bytes:
        self.calls += 1
        return self._real(report)  # type: ignore[arg-type]


async def test_export_pdf_e_download_valido(
    web: AsyncClient, jobs: InMemoryJobRepository, pages: InMemoryPageRepository
) -> None:
    """CA-004.2: `?format=pdf` devolve o PDF como anexo."""
    await _seed(jobs, pages)

    response = await web.get("/jobs/j1/export?format=pdf")

    assert response.status_code == 200
    assert response.headers["content-type"] == "application/pdf"
    assert 'attachment; filename="geo-analyzer-j1.pdf"' in response.headers["content-disposition"]
    assert response.content.startswith(b"%PDF-")


async def test_dashboard_tem_remocao_em_lote(
    web: AsyncClient, jobs: InMemoryJobRepository, pages: InMemoryPageRepository
) -> None:
    """CA-001.11: caixas por linha, "marcar todas" e um envio só, com filtro junto."""
    await _seed(jobs, pages)

    corpo = (await web.get("/jobs/j1?filter=all&sort=url")).text

    assert 'action="/jobs/j1/pages/delete"' in corpo
    assert corpo.count('name="page_ids"') == 2
    assert 'id="check-all"' in corpo and 'id="remove-selected"' in corpo
    assert 'name="sort" value="url"' in corpo


async def test_dashboard_de_job_em_andamento_nao_tem_remocao(
    web: AsyncClient, jobs: InMemoryJobRepository, pages: InMemoryPageRepository
) -> None:
    """Em job vivo os contadores são do worker e o laço ainda grava páginas."""
    await _seed(jobs, pages, status=JobStatus.ANALYZING)

    corpo = (await web.get("/jobs/j1")).text

    assert 'name="page_ids"' not in corpo
    assert 'id="remove-selected"' not in corpo


async def test_remover_varias_paginas_de_uma_vez(
    web: AsyncClient,
    jobs: InMemoryJobRepository,
    pages: InMemoryPageRepository,
    activity: InMemoryActivityLog,
) -> None:
    """CA-001.11: um envio remove o lote inteiro e reconta o job uma vez só."""
    await _seed(jobs, pages)

    response = await web.post(
        "/jobs/j1/pages/delete",
        data={"page_ids": ["p1", "p2"], "filter": "all", "sort": "url", "page": 1},
    )

    assert response.status_code == 303
    assert "removed=2" in response.headers["location"]
    assert await pages.list_for_job("j1") == []
    assert jobs.jobs["j1"].total_pages == 0
    assert [entry.action for entry in activity.entries] == [
        ActivityAction.PAGE_DELETED,
        ActivityAction.PAGE_DELETED,
    ]


async def test_remover_pagina_apaga_recalcula_e_volta_para_o_filtro(
    web: AsyncClient,
    jobs: InMemoryJobRepository,
    pages: InMemoryPageRepository,
    activity: InMemoryActivityLog,
) -> None:
    """CA-001.11 ponta a ponta: some da tabela, contadores recontados, log escrito."""
    await _seed(jobs, pages)

    response = await web.post(
        "/jobs/j1/pages/delete",
        data={"page_ids": ["p1"], "filter": "red", "sort": "url", "page": 1},
    )

    assert response.status_code == 303
    destino = response.headers["location"]
    assert destino.startswith("/jobs/j1?")
    assert "filter=red" in destino and "sort=url" in destino and "removed=1" in destino
    assert await pages.get("p1") is None
    assert jobs.jobs["j1"].total_pages == 1
    assert [entry.action for entry in activity.entries] == [ActivityAction.PAGE_DELETED]

    corpo = (await web.get(destino)).text
    assert 'id="removed-notice"' in corpo
    assert "/jobs/j1/pages/p1" not in corpo


async def test_remover_refaz_o_alerta_de_regressao_do_job(
    web: AsyncClient, jobs: InMemoryJobRepository, pages: InMemoryPageRepository
) -> None:
    """CA-007.3 + CA-001.11: o alerta foi gravado na análise; removida a página
    que o causou, ele não pode continuar anunciando a queda antiga."""
    await _seed(jobs, pages)
    anterior = await jobs.add(
        Job(
            id="j0",
            url=SITE,
            status=JobStatus.COMPLETED,
            created_at=datetime(2026, 1, 1, tzinfo=UTC),
            finished_at=datetime(2026, 1, 1, tzinfo=UTC),
        )
    )
    await pages.add(Page(id="p0", job_id=anterior.id, url=f"{SITE}a", geo_score=76.5), [])
    await jobs.save(
        jobs.jobs["j1"].with_regression(
            RegressionNote(
                previous_job_id="j0",
                previous_score=96.5,
                current_score=66.5,
                detected_at=datetime(2026, 2, 1, tzinfo=UTC),
            )
        )
    )

    await web.post("/jobs/j1/pages/delete", data={"page_ids": ["p2"]})

    # p2 é a página com `fetch_error` (sem score): a média não muda, e com as
    # duas execuções empatadas em 76,5 não há mais queda a anunciar.
    assert jobs.jobs["j1"].regression_note is None


async def test_remover_pagina_invalida_o_pdf_em_cache(
    web: AsyncClient,
    jobs: InMemoryJobRepository,
    pages: InMemoryPageRepository,
    pdf_cache: PdfCache,
) -> None:
    """Documento já renderizado não pode continuar mostrando a página removida."""
    await _seed(jobs, pages)
    await web.get("/jobs/j1/export?format=pdf")
    assert pdf_cache.path_for("j1", detail=False).is_file()

    await web.post("/jobs/j1/pages/delete", data={"page_ids": ["p1"]})

    assert not pdf_cache.path_for("j1", detail=False).is_file()


async def test_remover_sem_marcar_nada_mostra_erro_inline(
    web: AsyncClient, jobs: InMemoryJobRepository, pages: InMemoryPageRepository
) -> None:
    """Envio vazio não apaga nada e a tabela continua na tela."""
    await _seed(jobs, pages)

    response = await web.post("/jobs/j1/pages/delete", data={"filter": "all"})

    assert response.status_code == 400
    assert 'id="remove-error"' in response.text
    assert "Marque ao menos uma página" in response.text
    assert len(await pages.list_for_job("j1")) == 2


async def test_remover_lote_ja_removido_explica_sem_apagar_nada(
    web: AsyncClient, jobs: InMemoryJobRepository, pages: InMemoryPageRepository
) -> None:
    """Segundo envio da mesma aba: as páginas já saíram, e nada mais sai."""
    await _seed(jobs, pages)

    response = await web.post("/jobs/j1/pages/delete", data={"page_ids": ["sumiu"]})

    assert response.status_code == 400
    assert "já as removeu" in response.text
    assert len(await pages.list_for_job("j1")) == 2


async def test_remover_pagina_de_job_em_andamento_responde_409(
    web: AsyncClient, jobs: InMemoryJobRepository, pages: InMemoryPageRepository
) -> None:
    await _seed(jobs, pages, status=JobStatus.CRAWLING)

    response = await web.post("/jobs/j1/pages/delete", data={"page_ids": ["p1"]})

    assert response.status_code == 409
    assert await pages.get("p1") is not None


async def test_remover_pagina_de_job_inexistente_responde_404(
    web: AsyncClient, jobs: InMemoryJobRepository, pages: InMemoryPageRepository
) -> None:
    await _seed(jobs, pages)

    response = await web.post("/jobs/nao-existe/pages/delete", data={"page_ids": ["p1"]})

    assert response.status_code == 404


async def test_export_pdf_detalhado_tem_nome_e_cache_proprios(
    web: AsyncClient,
    jobs: InMemoryJobRepository,
    pages: InMemoryPageRepository,
    pdf_cache: PdfCache,
) -> None:
    await _seed(jobs, pages)

    resumo = await web.get("/jobs/j1/export?format=pdf")
    detalhado = await web.get("/jobs/j1/export?format=pdf&detail=true")

    assert "geo-analyzer-j1-detalhado.pdf" in detalhado.headers["content-disposition"]
    assert len(detalhado.content) > len(resumo.content)
    assert pdf_cache.path_for("j1", detail=False).is_file()
    assert pdf_cache.path_for("j1", detail=True).is_file()


async def test_segunda_requisicao_em_10_min_nao_regenera_o_pdf(
    web: AsyncClient,
    jobs: InMemoryJobRepository,
    pages: InMemoryPageRepository,
    pdf_cache: PdfCache,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Criterio da T-004.5: verificado por mtime (e pela contagem de geracoes)."""
    await _seed(jobs, pages)
    spy = _RenderSpy()
    monkeypatch.setattr(pdf_report, "render_job_report", spy)

    primeira = await web.get("/jobs/j1/export?format=pdf")
    arquivo = pdf_cache.path_for("j1", detail=False)
    mtime = arquivo.stat().st_mtime_ns
    segunda = await web.get("/jobs/j1/export?format=pdf")

    assert arquivo.stat().st_mtime_ns == mtime
    assert segunda.content == primeira.content
    assert spy.calls == 1


async def test_pdf_vencido_e_regenerado(
    web: AsyncClient,
    jobs: InMemoryJobRepository,
    pages: InMemoryPageRepository,
    pdf_cache: PdfCache,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    await _seed(jobs, pages)
    spy = _RenderSpy()
    monkeypatch.setattr(pdf_report, "render_job_report", spy)
    await web.get("/jobs/j1/export?format=pdf")
    arquivo = pdf_cache.path_for("j1", detail=False)
    onze_minutos_atras = arquivo.stat().st_mtime - 11 * 60
    os.utime(arquivo, (onze_minutos_atras, onze_minutos_atras))

    await web.get("/jobs/j1/export?format=pdf")

    assert spy.calls == 2
    assert arquivo.stat().st_mtime > onze_minutos_atras


async def test_pdf_de_job_em_andamento_nao_entra_no_cache(
    web: AsyncClient,
    jobs: InMemoryJobRepository,
    pages: InMemoryPageRepository,
    pdf_cache: PdfCache,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Um retrato parcial nao pode ficar congelado 10 min enquanto o job grava paginas."""
    await _seed(jobs, pages, status=JobStatus.ANALYZING)
    spy = _RenderSpy()
    monkeypatch.setattr(pdf_report, "render_job_report", spy)

    await web.get("/jobs/j1/export?format=pdf")
    await web.get("/jobs/j1/export?format=pdf")

    assert spy.calls == 2
    assert not pdf_cache.path_for("j1", detail=False).exists()


async def test_excluir_job_remove_os_pdfs_em_cache(
    web: AsyncClient,
    jobs: InMemoryJobRepository,
    pages: InMemoryPageRepository,
    pdf_cache: PdfCache,
) -> None:
    await _seed(jobs, pages)
    await web.get("/jobs/j1/export?format=pdf")
    await web.get("/jobs/j1/export?format=pdf&detail=true")
    assert pdf_cache.path_for("j1", detail=False).is_file()

    response = await web.post("/jobs/j1/delete")

    assert response.status_code == 303
    assert not pdf_cache.path_for("j1", detail=False).exists()
    assert not pdf_cache.path_for("j1", detail=True).exists()


async def test_pdf_de_job_inexistente_da_404(web: AsyncClient) -> None:
    assert (await web.get("/jobs/nao-existe/export?format=pdf")).status_code == 404


async def test_dashboard_tem_botao_de_pdf_ao_lado_de_csv_e_json(
    web: AsyncClient, jobs: InMemoryJobRepository, pages: InMemoryPageRepository
) -> None:
    await _seed(jobs, pages)

    corpo = (await web.get("/jobs/j1")).text

    assert "Exportar PDF" in corpo
    assert 'href="/jobs/j1/export?format=pdf"' in corpo
    assert 'href="/jobs/j1/export?format=pdf&amp;detail=true"' in corpo
    assert corpo.index("Exportar CSV") < corpo.index("Exportar JSON") < corpo.index("Exportar PDF")


# --------------------------------------------------------------------- SSE


async def test_sse_envia_estado_e_encerra_em_terminal(
    web: AsyncClient, jobs: InMemoryJobRepository, pages: InMemoryPageRepository
) -> None:
    """CA-001.6: evento com o payload do job e `retry: 3000`."""
    await _seed(jobs, pages)

    async with web.stream("GET", "/jobs/j1/status") as response:
        corpo = "".join([bloco async for bloco in response.aiter_text()])

    assert response.status_code == 200
    assert "retry: 3000" in corpo
    assert '"status": "completed"' in corpo
    assert '"processed_pages": 2' in corpo


async def test_sse_de_job_inexistente_da_404(web: AsyncClient) -> None:
    assert (await web.get("/jobs/nao-existe/status")).status_code == 404


async def test_sobre_o_score_explica_a_diferenca(web: AsyncClient) -> None:
    """CA-001.5b: o rotulo linka para esta pagina."""
    response = await web.get("/sobre-o-score")

    assert response.status_code == 200
    assert "Position-Adjusted Word" in response.text  # quebra de linha no HTML
    assert "182.1" in response.text or "182,1" in response.text


# -------------------------------------------------------------------- SSRF


async def test_analyze_rejeita_host_privado_com_400(
    web_app: FastAPI, web: AsyncClient, jobs: InMemoryJobRepository, queue: SpyQueue
) -> None:
    """CA-001.2: host que resolve para IP privado e barrado com 400, antes de criar job."""
    from geo_analyzer.interface.deps import get_host_resolver

    web_app.dependency_overrides[get_host_resolver] = lambda: StubResolver(
        {"interno.exemplo": ("10.0.0.5",)}
    )

    response = await web.post("/analyze", data={"url": "https://interno.exemplo/"})

    assert response.status_code == 400
    assert jobs.jobs == {}
    assert queue.notified == 0


async def test_analyze_rejeita_loopback_e_link_local(
    web_app: FastAPI, web: AsyncClient, jobs: InMemoryJobRepository
) -> None:
    """Loopback e o endereco de metadados de nuvem sao os alvos classicos de SSRF."""
    from geo_analyzer.interface.deps import get_host_resolver

    web_app.dependency_overrides[get_host_resolver] = lambda: StubResolver(
        {"127.0.0.1": ("127.0.0.1",), "169.254.169.254": ("169.254.169.254",)}
    )

    for alvo in ("http://127.0.0.1:8000/admin", "http://169.254.169.254/latest/meta-data/"):
        response = await web.post("/analyze", data={"url": alvo})
        assert response.status_code == 400, alvo

    assert jobs.jobs == {}


async def test_analyze_de_host_que_nao_resolve_da_400(
    web_app: FastAPI, web: AsyncClient, jobs: InMemoryJobRepository
) -> None:
    """DNS que falha nunca libera a requisicao."""
    from geo_analyzer.interface.deps import get_host_resolver

    web_app.dependency_overrides[get_host_resolver] = lambda: StubResolver(
        {"nao-existe.invalid": ()}, default=()
    )

    response = await web.post("/analyze", data={"url": "https://nao-existe.invalid/"})

    assert response.status_code == 400
    assert jobs.jobs == {}


async def test_allow_private_hosts_libera_a_intranet_no_analyze(
    jobs: InMemoryJobRepository,
    pages: InMemoryPageRepository,
    activity: InMemoryActivityLog,
    queue: SpyQueue,
) -> None:
    """ALLOW_PRIVATE_HOSTS=true e a unica valvula de escape (CA-001.2)."""
    from geo_analyzer.interface.deps import get_host_resolver

    app = create_app(
        Settings(
            DATABASE_URL="postgresql+asyncpg://geo:geo@127.0.0.1:5433/geo_test",
            ALLOW_PRIVATE_HOSTS=True,
            _env_file=None,  # type: ignore[call-arg]
        )
    )
    app.dependency_overrides[get_job_repository] = lambda: jobs
    app.dependency_overrides[get_page_repository] = lambda: pages
    app.dependency_overrides[get_schedule_repository] = lambda: schedules
    app.dependency_overrides[get_rewrite_repository] = lambda: rewrites
    app.dependency_overrides[get_queue_notifier] = lambda: queue
    app.dependency_overrides[get_pdf_cache] = lambda: pdf_cache
    app.dependency_overrides[get_activity_log] = lambda: activity
    app.dependency_overrides[get_host_resolver] = lambda: StubResolver(
        {"interno.exemplo": ("10.0.0.5",)}
    )

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.post("/analyze", data={"url": "https://interno.exemplo/"})

    assert response.status_code == 303
    assert len(jobs.jobs) == 1


async def test_sse_entrega_a_sequencia_de_eventos_ate_completed(
    web_app: FastAPI, web: AsyncClient, jobs: InMemoryJobRepository
) -> None:
    """T-001.13: o cliente ve o job avancar, nao so o estado final.

    O repositorio devolve um estado diferente a cada leitura, simulando o job
    progredindo enquanto o stream esta aberto.

    O job tem `pages_list`: e um job de selecao automatica (CA-006.4), que passa
    por `selecting` sem parar. Sem isso o stream encerraria ali, com o evento de
    redirect da CA-006.5 — comportamento verificado em outro teste.
    """
    from geo_analyzer.interface.api import routes as api_routes

    base = Job(
        id="j1",
        url=SITE,
        status=JobStatus.PENDING,
        total_pages=2,
        auto_select=True,
        pages_list=(f"{SITE}a", f"{SITE}b"),
    )
    sequencia = [
        base,
        base.transition_to(JobStatus.DISCOVERING),
        base.transition_to(JobStatus.DISCOVERING).transition_to(JobStatus.SELECTING),
    ]
    crawling = sequencia[-1].transition_to(JobStatus.CRAWLING)
    analisando = crawling.transition_to(JobStatus.ANALYZING)
    sequencia += [
        crawling,
        analisando,
        dataclasses.replace(analisando, processed_pages=1),
        dataclasses.replace(analisando, processed_pages=2),
        dataclasses.replace(analisando, processed_pages=2).transition_to(JobStatus.COMPLETED),
    ]
    leituras = iter(sequencia)

    async def avancando(job_id: str) -> Job:
        return next(leituras, sequencia[-1])

    jobs.get = avancando  # type: ignore[method-assign]
    web_app.dependency_overrides[api_routes.JobRepositoryDep.__metadata__[0].dependency] = lambda: (
        jobs
    )

    async with web.stream("GET", "/jobs/j1/status") as response:
        corpo = "".join([bloco async for bloco in response.aiter_text()])

    status_recebidos = [
        json.loads(linha.removeprefix("data: "))["status"]
        for linha in corpo.splitlines()
        if linha.startswith("data: ")
    ]

    # a rota le o job uma vez para o 404 antes de abrir o stream: esse estado
    # (`pending`) e consumido pela checagem, nao emitido
    assert status_recebidos == [
        "discovering",
        "selecting",
        "crawling",
        "analyzing",
        "analyzing",
        "analyzing",
        "completed",
    ]
    assert corpo.count("retry: 3000") == len(status_recebidos)


async def test_sse_manda_o_cliente_para_a_selecao_de_paginas(
    web: AsyncClient, jobs: InMemoryJobRepository
) -> None:
    """CA-006.5 / T-006.7: o cliente de teste recebe o evento de redirect."""
    await jobs.add(Job(id="j1", url=SITE, status=JobStatus.SELECTING))

    async with web.stream("GET", "/jobs/j1/status") as response:
        corpo = "".join([bloco async for bloco in response.aiter_text()])

    linhas = corpo.splitlines()
    assert "event: redirect" in linhas
    destino = next(
        json.loads(linha.removeprefix("data: "))
        for linha in linhas[linhas.index("event: redirect") :]
        if linha.startswith("data: ")
    )
    assert destino == {"url": "/jobs/j1/select-pages"}
    # o estado tambem vai, antes do redirect: a tela fica correta de qualquer jeito
    primeiro = next(linha for linha in linhas if linha.startswith("data: "))
    estado = json.loads(primeiro.removeprefix("data: "))
    assert estado["status"] == "selecting"
    assert estado["awaiting_selection"] is True


async def test_sse_nao_manda_redirect_em_job_de_selecao_automatica(
    web: AsyncClient, jobs: InMemoryJobRepository
) -> None:
    """CA-006.4: o job automatico passa por `selecting` sem parar."""
    await jobs.add(
        Job(
            id="j1",
            url=SITE,
            status=JobStatus.SELECTING,
            auto_select=True,
            pages_list=(f"{SITE}a",),
        )
        .transition_to(JobStatus.CRAWLING)
        .transition_to(JobStatus.ANALYZING)
        .transition_to(JobStatus.COMPLETED)
    )

    async with web.stream("GET", "/jobs/j1/status") as response:
        corpo = "".join([bloco async for bloco in response.aiter_text()])

    assert "event: redirect" not in corpo.splitlines()


# ------------------------------------------------------- worker ausente


class _Heartbeats:
    def __init__(self, idade: float | None) -> None:
        self.idade = idade

    async def seconds_since_last_beat(self) -> float | None:
        return self.idade


class _HeartbeatsQuebrado:
    async def seconds_since_last_beat(self) -> float | None:
        raise ConnectionError("banco fora")


def _app_worker(web_app: FastAPI, *, embutido: bool, heartbeats: object) -> FastAPI:
    from geo_analyzer.interface.deps import get_settings, get_worker_heartbeats

    base = web_app.state.settings
    web_app.dependency_overrides[get_settings] = lambda: settings_with(
        base, RUN_EMBEDDED_WORKER=embutido
    )
    web_app.dependency_overrides[get_worker_heartbeats] = lambda: heartbeats
    return web_app


@pytest.mark.parametrize(
    ("embutido", "heartbeats", "aviso"),
    [
        (False, _Heartbeats(None), True),  # nenhum worker
        (False, _Heartbeats(61.0), True),  # worker parado
        (False, _Heartbeats(5.0), False),  # worker vivo
        (True, _Heartbeats(None), False),  # o proprio web processa
        (False, _HeartbeatsQuebrado(), False),  # banco fora: outro problema
    ],
)
async def test_banner_de_worker_ausente(
    web_app: FastAPI,
    jobs: InMemoryJobRepository,
    embutido: bool,
    heartbeats: object,
    aviso: bool,
) -> None:
    """CA-005.3: `RUN_EMBEDDED_WORKER=false` e nenhum heartbeat nos ultimos 60s."""
    await jobs.add(Job(id="j1", url=SITE, status=JobStatus.PENDING))
    app = _app_worker(web_app, embutido=embutido, heartbeats=heartbeats)

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        for pagina in ("/", "/jobs/j1/progress", "/sobre-o-score"):
            corpo = (await client.get(pagina)).text
            assert ('id="worker-missing"' in corpo) is aviso, pagina


# ------------------------------------------------------- historico (CA-007.1)


async def _execucao(
    jobs: InMemoryJobRepository,
    pages: InMemoryPageRepository,
    job_id: str,
    *,
    dia: int,
    score: float | None,
    url: str = SITE,
    profile: str = "geral",
) -> Job:
    job = await jobs.add(
        Job(
            id=job_id,
            url=url,
            status=JobStatus.COMPLETED,
            weight_profile=profile,
            total_pages=1,
            processed_pages=1,
            created_at=datetime(2026, 12, dia, 9, 0, tzinfo=UTC),
        )
    )
    if score is not None:
        await pages.add(
            Page(
                id=f"{job_id}-p",
                job_id=job_id,
                url=f"{url}a",
                geo_score=score,
                badge=Badge.from_score(score),
            )
        )
    return job


async def test_historico_lista_execucoes_com_delta_e_sparkline(
    web: AsyncClient, jobs: InMemoryJobRepository, pages: InMemoryPageRepository
) -> None:
    await _execucao(jobs, pages, "h1", dia=1, score=60.0)
    await _execucao(jobs, pages, "h2", dia=2, score=72.0)

    response = await web.get("/history", params={"url": SITE})
    corpo = response.text

    assert response.status_code == 200
    assert "+12.0" in corpo
    assert "<svg" in corpo
    assert 'data-job="h2"' in corpo
    assert 'data-job="h1"' in corpo


async def test_historico_de_uma_execucao_nao_mostra_delta(
    web: AsyncClient, jobs: InMemoryJobRepository, pages: InMemoryPageRepository
) -> None:
    await _execucao(jobs, pages, "h1", dia=1, score=60.0)

    corpo = (await web.get("/history", params={"url": SITE})).text

    assert "+" not in _celula_delta(corpo, "h1")


async def test_historico_normaliza_a_url_pedida(
    web: AsyncClient, jobs: InMemoryJobRepository, pages: InMemoryPageRepository
) -> None:
    """O botao 📈 manda a URL do job, mas o endereco pode ser digitado."""
    await _execucao(jobs, pages, "h1", dia=1, score=60.0)

    response = await web.get("/history", params={"url": "https://SITE.com"})

    assert response.status_code == 200
    assert 'data-job="h1"' in response.text


async def test_historico_de_site_sem_execucao_responde_200(web: AsyncClient) -> None:
    response = await web.get("/history", params={"url": "https://vazio.com/"})

    assert response.status_code == 200
    assert "Nenhuma execução para este site ainda." in response.text


async def test_historico_exige_a_url(web: AsyncClient) -> None:
    assert (await web.get("/history")).status_code == 422


async def test_lista_de_recentes_tem_botao_de_historico(
    web: AsyncClient, jobs: InMemoryJobRepository
) -> None:
    """CA-007.1: botao 📈 na lista de analises recentes."""
    await jobs.add(Job(id="j1", url=SITE, status=JobStatus.COMPLETED))

    corpo = (await web.get("/")).text

    assert "📈" in corpo
    assert "/history?url=" in corpo


def _celula_delta(corpo: str, job_id: str) -> str:
    """A linha da tabela de historico do job, para olhar so a coluna Δ."""
    inicio = corpo.index(f'data-job="{job_id}"')
    return corpo[inicio : corpo.index("</tr>", inicio)]


# ------------------------------------------------------- comparacao (CA-007.2)


async def test_comparacao_mostra_melhoras_regressoes_e_tabela(
    web: AsyncClient, jobs: InMemoryJobRepository, pages: InMemoryPageRepository
) -> None:
    await jobs.add(
        Job(
            id="ant",
            url=SITE,
            status=JobStatus.COMPLETED,
            created_at=datetime(2026, 12, 1, 9, 0, tzinfo=UTC),
        )
    )
    await jobs.add(
        Job(
            id="atual",
            url=SITE,
            status=JobStatus.COMPLETED,
            created_at=datetime(2026, 12, 2, 9, 0, tzinfo=UTC),
        )
    )
    for job_id, melhor, pior in (("ant", 50.0, 90.0), ("atual", 80.0, 40.0)):
        await pages.add(
            Page(
                id=f"{job_id}-m",
                job_id=job_id,
                url=f"{SITE}melhorou",
                geo_score=melhor,
                badge=Badge.from_score(melhor),
            )
        )
        await pages.add(
            Page(
                id=f"{job_id}-p",
                job_id=job_id,
                url=f"{SITE}piorou",
                geo_score=pior,
                badge=Badge.from_score(pior),
            )
        )

    response = await web.get("/jobs/atual/compare")
    corpo = response.text

    assert response.status_code == 200
    assert "+30.0" in corpo
    assert "-50.0" in corpo
    assert 'data-kind="changed"' in corpo
    assert "/jobs/ant" in corpo


async def test_comparacao_classifica_pagina_nova_e_removida(
    web: AsyncClient, jobs: InMemoryJobRepository, pages: InMemoryPageRepository
) -> None:
    await _execucao(jobs, pages, "ant", dia=1, score=60.0)
    await jobs.add(
        Job(
            id="atual",
            url=SITE,
            status=JobStatus.COMPLETED,
            created_at=datetime(2026, 12, 2, 9, 0, tzinfo=UTC),
        )
    )
    await pages.add(
        Page(
            id="atual-nova",
            job_id="atual",
            url=f"{SITE}nova",
            geo_score=70.0,
            badge=Badge.YELLOW,
        )
    )

    corpo = (await web.get("/jobs/atual/compare")).text

    assert 'data-kind="new"' in corpo
    assert 'data-kind="removed"' in corpo


async def test_comparacao_sem_execucao_anterior_explica_em_200(
    web: AsyncClient, jobs: InMemoryJobRepository, pages: InMemoryPageRepository
) -> None:
    """O job existe: "nao ha com que comparar" e informacao, nao erro."""
    await _execucao(jobs, pages, "so-esse", dia=1, score=60.0)

    response = await web.get("/jobs/so-esse/compare")

    assert response.status_code == 200
    assert 'id="no-previous"' in response.text


async def test_comparacao_de_job_inexistente_e_404(web: AsyncClient) -> None:
    assert (await web.get("/jobs/fantasma/compare")).status_code == 404


async def test_dashboard_de_job_em_andamento_nao_oferece_comparacao(
    web: AsyncClient, jobs: InMemoryJobRepository, pages: InMemoryPageRepository
) -> None:
    """Job em andamento ainda nao gravou as paginas dele: a comparacao
    apresentaria o site anterior inteiro como "removido"."""
    await _execucao(jobs, pages, "concluido", dia=1, score=60.0)
    await jobs.add(
        Job(
            id="rodando",
            url=SITE,
            status=JobStatus.CRAWLING,
            created_at=datetime(2026, 12, 2, 9, 0, tzinfo=UTC),
        )
    )

    corpo = (await web.get("/jobs/rodando")).text

    assert 'id="compare-link"' not in corpo


async def test_dashboard_mostra_comparar_so_com_execucao_anterior(
    web: AsyncClient, jobs: InMemoryJobRepository, pages: InMemoryPageRepository
) -> None:
    """CA-007.2: o botao "↔ Comparar" aparece quando ha execucao anterior."""
    await _execucao(jobs, pages, "primeiro", dia=1, score=60.0)

    sozinho = (await web.get("/jobs/primeiro")).text
    assert 'id="compare-link"' not in sozinho

    await _execucao(jobs, pages, "segundo", dia=2, score=70.0)
    acompanhado = (await web.get("/jobs/segundo")).text
    assert 'id="compare-link"' in acompanhado
    assert "/jobs/segundo/compare" in acompanhado


# -------------------------------------------------------- regressao (CA-007.3)


async def test_dashboard_mostra_banner_de_regressao_com_link_para_a_comparacao(
    web: AsyncClient, jobs: InMemoryJobRepository, pages: InMemoryPageRepository
) -> None:
    await _execucao(jobs, pages, "ant", dia=1, score=80.0)
    await jobs.add(
        Job(
            id="atual",
            url=SITE,
            status=JobStatus.COMPLETED,
            created_at=datetime(2026, 12, 2, 9, 0, tzinfo=UTC),
            regression_note=RegressionNote(
                previous_job_id="ant", previous_score=80.0, current_score=60.0
            ),
        )
    )

    corpo = (await web.get("/jobs/atual")).text
    banner = _banner(corpo, "regression")

    assert "📉" in banner
    assert "20.0" in banner
    assert "/jobs/atual/compare" in banner


async def test_dashboard_sem_regressao_nao_mostra_o_banner(
    web: AsyncClient, jobs: InMemoryJobRepository, pages: InMemoryPageRepository
) -> None:
    await _seed(jobs, pages)

    assert 'id="regression"' not in (await web.get("/jobs/j1")).text


# ------------------------------------------------------ agendamentos (CA-007.4)


def _agendamento(
    schedule_id: str = "s1",
    *,
    site: str = SITE,
    frequency: Frequency = Frequency.WEEKLY,
    active: bool = True,
) -> ScheduledAnalysis:
    return ScheduledAnalysis(
        id=schedule_id,
        site_url=site,
        frequency=frequency,
        next_run_at=datetime(2026, 12, 20, 3, 0, tzinfo=UTC),
        active=active,
        created_at=datetime(2026, 12, 10, 3, 0, tzinfo=UTC),
    )


async def test_tela_de_agendamentos_lista_e_oferece_as_frequencias(
    web: AsyncClient, schedules: InMemoryScheduleRepository
) -> None:
    await schedules.add(_agendamento())

    response = await web.get("/schedules")
    corpo = response.text

    assert response.status_code == 200
    assert 'data-schedule="s1"' in corpo
    for frequency in Frequency:
        assert f'value="{frequency.value}"' in corpo


async def test_tela_de_agendamentos_sem_nenhum(web: AsyncClient) -> None:
    assert "Nenhum agendamento ainda." in (await web.get("/schedules")).text


async def test_criar_agendamento_grava_e_redireciona(
    web: AsyncClient, schedules: InMemoryScheduleRepository
) -> None:
    response = await web.post(
        "/schedules", data={"url": "https://exemplo.com", "frequency": "daily"}
    )

    assert response.status_code == 303
    assert response.headers["location"] == "/schedules"
    criado = next(iter(schedules.schedules.values()))
    assert criado.site_url == "https://exemplo.com/"
    assert criado.frequency is Frequency.DAILY
    assert criado.auto_select is True


async def test_criar_agendamento_rejeita_host_privado(
    web_app: FastAPI, web: AsyncClient, schedules: InMemoryScheduleRepository
) -> None:
    """CA-001.2: o agendamento dispara crawl sozinho; validar depois seria tarde."""
    web_app.dependency_overrides[get_host_resolver] = lambda: StubResolver(
        {"interno": ("127.0.0.1",)}
    )

    response = await web.post("/schedules", data={"url": "http://interno/", "frequency": "daily"})

    assert response.status_code == 400
    assert 'id="schedule-error"' in response.text
    assert schedules.schedules == {}


async def test_criar_agendamento_rejeita_frequencia_invalida(
    web: AsyncClient, schedules: InMemoryScheduleRepository
) -> None:
    response = await web.post(
        "/schedules", data={"url": "https://exemplo.com", "frequency": "hourly"}
    )

    assert response.status_code == 400
    assert 'id="schedule-error"' in response.text
    assert schedules.schedules == {}


async def test_segundo_agendamento_do_mesmo_site_volta_com_erro_inline(
    web: AsyncClient, schedules: InMemoryScheduleRepository
) -> None:
    await schedules.add(_agendamento(site="https://exemplo.com/"))

    response = await web.post(
        "/schedules", data={"url": "https://exemplo.com", "frequency": "daily"}
    )

    assert response.status_code == 400
    assert 'id="schedule-error"' in response.text
    assert len(schedules.schedules) == 1


async def test_pausar_e_retomar_agendamento(
    web: AsyncClient, schedules: InMemoryScheduleRepository
) -> None:
    await schedules.add(_agendamento())

    pausa = await web.post("/schedules/s1/toggle")
    assert pausa.status_code == 303
    assert schedules.schedules["s1"].active is False

    await web.post("/schedules/s1/toggle")
    assert schedules.schedules["s1"].active is True


async def test_excluir_agendamento(web: AsyncClient, schedules: InMemoryScheduleRepository) -> None:
    await schedules.add(_agendamento())

    response = await web.post("/schedules/s1/delete")

    assert response.status_code == 303
    assert schedules.schedules == {}


async def test_excluir_agendamento_inexistente_e_404(web: AsyncClient) -> None:
    assert (await web.post("/schedules/fantasma/delete")).status_code == 404


async def test_pausar_agendamento_inexistente_e_404(web: AsyncClient) -> None:
    assert (await web.post("/schedules/fantasma/toggle")).status_code == 404


async def test_toda_pagina_leva_ao_agendamento(web: AsyncClient) -> None:
    assert 'href="/schedules"' in (await web.get("/")).text


# ------------------------------------------- perfil de peso nas telas da fase 7


async def test_historico_repete_o_perfil_da_ultima_execucao_ao_reanalisar(
    web: AsyncClient, jobs: InMemoryJobRepository, pages: InMemoryPageRepository
) -> None:
    """Reanalisar no perfil default quebraria a serie da propria tela."""
    await _execucao(jobs, pages, "hp1", dia=1, score=60.0, profile="factual")

    corpo = (await web.get("/history", params={"url": SITE})).text

    assert '<input type="hidden" name="weight_profile" value="factual">' in corpo


async def test_historico_avisa_quando_a_serie_mistura_perfis(
    web: AsyncClient, jobs: InMemoryJobRepository, pages: InMemoryPageRepository
) -> None:
    await _execucao(jobs, pages, "hp2", dia=1, score=60.0, profile="geral")
    await _execucao(jobs, pages, "hp3", dia=2, score=70.0, profile="factual")

    corpo = (await web.get("/history", params={"url": SITE})).text

    assert 'id="history-mixed-profiles"' in corpo


async def test_historico_de_perfil_unico_nao_avisa_nada(
    web: AsyncClient, jobs: InMemoryJobRepository, pages: InMemoryPageRepository
) -> None:
    await _execucao(jobs, pages, "hp4", dia=1, score=60.0)
    await _execucao(jobs, pages, "hp5", dia=2, score=70.0)

    corpo = (await web.get("/history", params={"url": SITE})).text

    assert 'id="history-mixed-profiles"' not in corpo
    assert 'id="history-truncated"' not in corpo


async def test_comparacao_avisa_quando_os_perfis_diferem(
    web: AsyncClient, jobs: InMemoryJobRepository, pages: InMemoryPageRepository
) -> None:
    await _execucao(jobs, pages, "cp1", dia=1, score=60.0, profile="geral")
    await _execucao(jobs, pages, "cp2", dia=2, score=70.0, profile="factual")

    corpo = (await web.get("/jobs/cp2/compare")).text

    assert 'id="profile-mismatch"' in corpo


async def test_comparacao_do_mesmo_perfil_nao_avisa(
    web: AsyncClient, jobs: InMemoryJobRepository, pages: InMemoryPageRepository
) -> None:
    await _execucao(jobs, pages, "cp3", dia=1, score=60.0)
    await _execucao(jobs, pages, "cp4", dia=2, score=70.0)

    corpo = (await web.get("/jobs/cp4/compare")).text

    assert 'id="profile-mismatch"' not in corpo


async def test_historico_truncado_avisa_que_ha_execucoes_de_fora(
    web: AsyncClient,
    jobs: InMemoryJobRepository,
    pages: InMemoryPageRepository,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """CA-007.1 mostra as mais recentes, nao a vida toda do site."""
    monkeypatch.setattr(routes, "HISTORY_LIMIT", 2)
    for indice in range(3):
        await _execucao(jobs, pages, f"ht{indice}", dia=indice + 1, score=60.0)

    corpo = (await web.get("/history", params={"url": SITE})).text

    assert 'id="history-truncated"' in corpo
    assert corpo.count("data-job=") == 2


async def test_erro_ao_agendar_preserva_a_periodicidade_escolhida(
    web: AsyncClient, schedules: InMemoryScheduleRepository
) -> None:
    """Quem errou o endereco nao tem por que reescolher "mensal" no select."""
    await schedules.add(_agendamento(site="https://exemplo.com/"))

    response = await web.post(
        "/schedules", data={"url": "https://exemplo.com", "frequency": "monthly"}
    )

    assert response.status_code == 400
    assert '<option value="monthly" selected>' in response.text


async def test_erro_de_periodicidade_invalida_nao_marca_opcao_nenhuma(
    web: AsyncClient, schedules: InMemoryScheduleRepository
) -> None:
    response = await web.post(
        "/schedules", data={"url": "https://exemplo.com", "frequency": "hourly"}
    )

    assert response.status_code == 400
    assert "selected" not in response.text


async def test_historico_e_comparacao_concordam_sobre_o_mesmo_job(
    web: AsyncClient, jobs: InMemoryJobRepository, pages: InMemoryPageRepository
) -> None:
    """CA-007.1 e CA-007.2 nao podem dar deltas de sinais opostos.

    Com um job interrompido no meio da serie, o historico ja pontuou a media
    parcial dele e dizia "+18.0" onde a comparacao — que so olha job
    `completed` — dizia "-2.0" para a mesma execucao.
    """
    await _execucao(jobs, pages, "hc1", dia=1, score=60.0)
    await jobs.add(
        Job(
            id="hc2",
            url=SITE,
            status=JobStatus.CRAWLING,
            created_at=datetime(2026, 12, 2, 9, 0, tzinfo=UTC),
        )
    )
    await pages.add(Page(id="hc2-p", job_id="hc2", url=f"{SITE}a", geo_score=40.0, badge=Badge.RED))
    await _execucao(jobs, pages, "hc3", dia=3, score=58.0)

    historico = (await web.get("/history", params={"url": SITE})).text
    comparacao = (await web.get("/jobs/hc3/compare")).text

    assert "-2.0" in historico
    assert "+18.0" not in historico
    assert "-2.0" in comparacao
    assert "/jobs/hc1" in comparacao


# ------------------------------------------------ plano de acao (SPEC-008)


class _StubRewriteLlm:
    """Gateway de LLM dublado para a rota de reescrita."""

    def __init__(self, *, enabled: bool = True, after: str = "Reescrito com cuidado.") -> None:
        self._enabled = enabled
        self._after = after
        self.calls = 0

    @property
    def enabled(self) -> bool:
        return self._enabled

    async def evaluate_criterion(self, **kwargs: object) -> object:  # pragma: no cover
        raise AssertionError("rota de reescrita nao avalia criterio")

    async def summarize_page(self, **kwargs: object) -> str:  # pragma: no cover
        raise AssertionError("rota de reescrita nao resume pagina")

    async def suggest_rewrite(
        self,
        *,
        criterion: CriterionName,
        page_url: str,
        content_excerpt: str,
        retry: bool = False,
    ) -> RewriteDraft:
        self.calls += 1
        return RewriteDraft(before="Trecho da pagina.", after=self._after)


def _stub_fetcher_factory(text: str = "Trecho da pagina. Segue o corpo do artigo.") -> object:
    """Fabrica usada no lugar do `HttpxHtmlFetcher` da rota: nada sai na rede."""

    class _Fetcher:
        def __init__(self, settings: Settings) -> None:
            self.settings = settings

        async def fetch(self, url: str) -> FetchedPage:
            return FetchedPage(url=url, content=page_content(url=url, text=text))

        async def fetch_many(self, urls: list[str]) -> list[FetchedPage]:
            return [await self.fetch(url) for url in urls]

        async def aclose(self) -> None:
            return None

    return _Fetcher


async def test_detalhe_mostra_plano_de_acao_priorizado(
    web: AsyncClient, jobs: InMemoryJobRepository, pages: InMemoryPageRepository
) -> None:
    """CA-008.1 — recomendacoes ordenadas, com esforco e delta do paper."""
    await _seed(jobs, pages)

    corpo = (await web.get("/jobs/j1/pages/p1")).text

    assert 'id="action-plan"' in corpo
    assert "Plano de ação (critérios do estudo GEO)" in corpo
    assert "peso do critério × (100 − score)" in corpo
    assert "esforço" in corpo
    assert "+42.6% em Position-Adjusted Word Count" in corpo


async def test_detalhe_mostra_score_potencial_com_ressalva(
    web: AsyncClient, jobs: InMemoryJobRepository, pages: InMemoryPageRepository
) -> None:
    """CA-008.3 — "score estimado" com a ressalva da secao 5.3."""
    await _seed(jobs, pages)

    corpo = (await web.get("/jobs/j1/pages/p1")).text

    assert 'id="potential-score"' in corpo
    assert "score estimado" in corpo
    assert "estimativa" in corpo
    assert "§5.3 do paper" in corpo


async def test_detalhe_mostra_aviso_de_rank_desconhecido(
    web: AsyncClient, jobs: InMemoryJobRepository, pages: InMemoryPageRepository
) -> None:
    """CA-008.4 — sem rank informado, a tabela completa por posicao."""
    await _seed(jobs, pages)

    corpo = (await web.get("/jobs/j1/pages/p1")).text

    assert 'id="rank-advice"' in corpo
    assert "Cite Sources" in corpo
    assert "-30,3%" in corpo
    assert "+115,1%" in corpo


async def test_detalhe_com_rank_no_topo_avisa_perda(
    web: AsyncClient, jobs: InMemoryJobRepository, pages: InMemoryPageRepository
) -> None:
    await _seed(jobs, pages)
    await pages.set_rank("p1", 1)

    corpo = (await web.get("/jobs/j1/pages/p1")).text

    assert "Seu conteúdo já está no topo" in corpo
    # o aviso nunca oculta o plano (CA-008.4)
    assert 'id="action-plan"' in corpo


async def test_post_rank_grava_e_redireciona(
    web: AsyncClient, jobs: InMemoryJobRepository, pages: InMemoryPageRepository
) -> None:
    await _seed(jobs, pages)

    response = await web.post("/jobs/j1/pages/p1/rank", data={"current_rank": "5"})

    assert response.status_code == 303
    assert response.headers["location"] == "/jobs/j1/pages/p1"
    guardada = await pages.get("p1")
    assert guardada is not None and guardada.current_rank == 5


async def test_post_rank_invalido_vira_desconhecido(
    web: AsyncClient, jobs: InMemoryJobRepository, pages: InMemoryPageRepository
) -> None:
    await _seed(jobs, pages)
    await pages.set_rank("p1", 3)

    await web.post("/jobs/j1/pages/p1/rank", data={"current_rank": "99"})

    guardada = await pages.get("p1")
    assert guardada is not None and guardada.current_rank is None


async def test_post_rank_de_pagina_de_outro_job_da_404(
    web: AsyncClient, jobs: InMemoryJobRepository, pages: InMemoryPageRepository
) -> None:
    await _seed(jobs, pages)
    await jobs.add(Job(id="j2", url="https://outro.com/"))

    resposta = await web.post("/jobs/j2/pages/p1/rank", data={"current_rank": "1"})

    assert resposta.status_code == 404


async def test_botao_de_reescrita_desabilitado_sem_chave(
    web: AsyncClient, jobs: InMemoryJobRepository, pages: InMemoryPageRepository
) -> None:
    """CA-008.2 — sem OPENROUTER_API_KEY o botao vem desabilitado com tooltip."""
    await _seed(jobs, pages)

    corpo = (await web.get("/jobs/j1/pages/p1")).text

    assert 'id="rewrite-button"' in corpo
    assert "disabled" in corpo
    assert "OPENROUTER_API_KEY" in corpo
    assert "Sugestões nunca inventam dados" in corpo


async def test_post_rewrite_gera_e_exibe_antes_depois(
    web_app: FastAPI,
    web: AsyncClient,
    jobs: InMemoryJobRepository,
    pages: InMemoryPageRepository,
    rewrites: InMemoryRewriteSuggestionRepository,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """CA-008.2 — sugestao persistida e exibida em modo antes/depois."""
    await _seed(jobs, pages)
    llm = _StubRewriteLlm()
    web_app.dependency_overrides[get_llm_gateway] = lambda: llm
    monkeypatch.setattr(routes, "HttpxHtmlFetcher", _stub_fetcher_factory())

    response = await web.post("/jobs/j1/pages/p1/rewrite")

    assert response.status_code == 200
    assert llm.calls > 0
    assert "Trecho da pagina." in response.text
    assert "Reescrito com cuidado." in response.text
    assert rewrites.by_page["p1"]


async def test_post_rewrite_descarta_sugestao_fabricada(
    web_app: FastAPI,
    web: AsyncClient,
    jobs: InMemoryJobRepository,
    pages: InMemoryPageRepository,
    rewrites: InMemoryRewriteSuggestionRepository,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """CA-008.5 — dado inventado nao chega a ser gravado nem exibido."""
    await _seed(jobs, pages)
    llm = _StubRewriteLlm(after="Hoje 73% dos leitores concordam, diz o instituto.")
    web_app.dependency_overrides[get_llm_gateway] = lambda: llm
    monkeypatch.setattr(routes, "HttpxHtmlFetcher", _stub_fetcher_factory())

    response = await web.post("/jobs/j1/pages/p1/rewrite")

    assert response.status_code == 200
    assert "descartada(s)" in response.text
    assert "73%" not in response.text
    assert rewrites.by_page["p1"] == []


async def test_post_rewrite_sem_chave_avisa_sem_chamar_o_llm(
    web_app: FastAPI,
    web: AsyncClient,
    jobs: InMemoryJobRepository,
    pages: InMemoryPageRepository,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    await _seed(jobs, pages)
    llm = _StubRewriteLlm(enabled=False)
    web_app.dependency_overrides[get_llm_gateway] = lambda: llm
    monkeypatch.setattr(routes, "HttpxHtmlFetcher", _stub_fetcher_factory())

    response = await web.post("/jobs/j1/pages/p1/rewrite")

    assert response.status_code == 200
    assert "OPENROUTER_API_KEY" in response.text
    assert llm.calls == 0


async def test_post_rewrite_sem_chave_nao_apaga_as_sugestoes_gravadas(
    web_app: FastAPI,
    web: AsyncClient,
    jobs: InMemoryJobRepository,
    pages: InMemoryPageRepository,
    rewrites: InMemoryRewriteSuggestionRepository,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Geracao que nem chegou a rodar nao substituiu nada: a tela mantem o que ha."""
    await _seed(jobs, pages)
    await rewrites.add(
        RewriteSuggestion(
            id="s1",
            page_id="p1",
            target=CriterionName.CITE_SOURCES,
            before="Trecho antigo.",
            after="Trecho melhorado.",
        )
    )
    web_app.dependency_overrides[get_llm_gateway] = lambda: _StubRewriteLlm(enabled=False)
    monkeypatch.setattr(routes, "HttpxHtmlFetcher", _stub_fetcher_factory())

    corpo = (await web.post("/jobs/j1/pages/p1/rewrite")).text

    assert "OPENROUTER_API_KEY" in corpo
    assert "Trecho melhorado." in corpo
    assert rewrites.by_page["p1"]


async def test_detalhe_de_pagina_com_erro_nao_mostra_plano_de_acao(
    web: AsyncClient, jobs: InMemoryJobRepository, pages: InMemoryPageRepository
) -> None:
    """Sem análise não há critério: o plano dessa página seria inventado."""
    await _seed(jobs, pages)

    corpo = (await web.get("/jobs/j1/pages/p2")).text

    assert "Falha no download" in corpo
    assert 'id="action-plan"' not in corpo
    assert 'id="potential-score"' not in corpo
    assert 'id="rank-advice"' not in corpo
    assert 'id="rewrite"' not in corpo


async def test_post_rewrite_em_pagina_com_erro_nao_chama_o_llm(
    web_app: FastAPI,
    web: AsyncClient,
    jobs: InMemoryJobRepository,
    pages: InMemoryPageRepository,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    await _seed(jobs, pages)
    llm = _StubRewriteLlm()
    web_app.dependency_overrides[get_llm_gateway] = lambda: llm
    monkeypatch.setattr(routes, "HttpxHtmlFetcher", _stub_fetcher_factory())

    resposta = await web.post("/jobs/j1/pages/p2/rewrite")

    assert resposta.status_code == 200
    assert llm.calls == 0


async def test_post_rewrite_com_criterio_gera_so_aquele(
    web_app: FastAPI,
    web: AsyncClient,
    jobs: InMemoryJobRepository,
    pages: InMemoryPageRepository,
    rewrites: InMemoryRewriteSuggestionRepository,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """CA-008.2 — cada critério GEO é alcançável, um por vez."""
    await _seed(jobs, pages)
    llm = _StubRewriteLlm()
    web_app.dependency_overrides[get_llm_gateway] = lambda: llm
    monkeypatch.setattr(routes, "HttpxHtmlFetcher", _stub_fetcher_factory())

    resposta = await web.post(
        "/jobs/j1/pages/p1/rewrite", data={"target": CriterionName.UNIQUE_WORDS.value}
    )

    assert resposta.status_code == 200
    assert [item.target for item in rewrites.by_page["p1"]] == [CriterionName.UNIQUE_WORDS]
    assert llm.calls == 1


async def test_post_rewrite_com_criterio_desconhecido_da_400(
    web_app: FastAPI,
    web: AsyncClient,
    jobs: InMemoryJobRepository,
    pages: InMemoryPageRepository,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    await _seed(jobs, pages)
    web_app.dependency_overrides[get_llm_gateway] = lambda: _StubRewriteLlm()
    monkeypatch.setattr(routes, "HttpxHtmlFetcher", _stub_fetcher_factory())

    resposta = await web.post("/jobs/j1/pages/p1/rewrite", data={"target": "nao-existe"})

    assert resposta.status_code == 400


async def test_post_rewrite_revalida_a_politica_de_url(
    web_app: FastAPI,
    web: AsyncClient,
    jobs: InMemoryJobRepository,
    pages: InMemoryPageRepository,
    rewrites: InMemoryRewriteSuggestionRepository,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """CA-001.2 no fetch da reescrita: o DNS do host pode ter mudado desde a análise."""
    await _seed(jobs, pages)
    llm = _StubRewriteLlm()
    web_app.dependency_overrides[get_llm_gateway] = lambda: llm
    web_app.dependency_overrides[get_host_resolver] = lambda: StubResolver(default=("127.0.0.1",))
    monkeypatch.setattr(routes, "HttpxHtmlFetcher", _stub_fetcher_factory())

    resposta = await web.post("/jobs/j1/pages/p1/rewrite")

    assert resposta.status_code == 200
    assert "não passa mais na política de URL" in resposta.text
    assert llm.calls == 0
    assert rewrites.by_page.get("p1") in (None, [])


# ------------------------------------------------------ benchmark (SPEC-009)


async def _benchmark_pronto(
    benchmarks: InMemoryBenchmarkRepository,
    jobs: InMemoryJobRepository,
    pages: InMemoryPageRepository,
) -> None:
    """Um benchmark com referência e um concorrente, os dois já analisados."""
    await _seed(jobs, pages)  # job j1 do SITE, concluído
    await jobs.add(
        Job(
            id="j2",
            url="https://rival.com/",
            status=JobStatus.COMPLETED,
            created_at=datetime(2026, 12, 10, 9, 0, tzinfo=UTC),
        )
    )
    await pages.add(
        Page(
            id="p-rival",
            job_id="j2",
            url="https://rival.com/a",
            title="Rival",
            word_count=500,
            geo_score=88.0,
            badge=Badge.GREEN,
        ),
        [
            CriterionResult(
                name=CriterionName.CITE_SOURCES, score=95.0, passed=True, details="rival"
            )
        ],
    )
    await benchmarks.add(
        Benchmark(
            id="b1",
            name="Meu benchmark",
            reference_url=SITE,
            reference_job_id="j1",
            created_at=datetime(2026, 12, 14, 9, 0, tzinfo=UTC),
        )
    )
    await benchmarks.add_competitor(
        BenchmarkCompetitor(
            id="c1",
            benchmark_id="b1",
            url="https://rival.com/",
            job_id="j2",
            created_at=datetime(2026, 12, 14, 9, 5, tzinfo=UTC),
        )
    )


async def test_lista_de_benchmarks_mostra_contagem_de_concorrentes(
    web: AsyncClient,
    benchmarks: InMemoryBenchmarkRepository,
    jobs: InMemoryJobRepository,
    pages: InMemoryPageRepository,
) -> None:
    """CA-009.1: listagem global, sem escopo de usuário."""
    await _benchmark_pronto(benchmarks, jobs, pages)

    response = await web.get("/benchmarks")

    assert response.status_code == 200
    assert 'data-benchmark="b1"' in response.text
    assert "Meu benchmark" in response.text


async def test_lista_vazia_explica(web: AsyncClient) -> None:
    assert "Nenhum benchmark ainda." in (await web.get("/benchmarks")).text


async def test_formulario_novo_pre_popula_a_referencia(web: AsyncClient) -> None:
    """CA-009.3: é o link 🏆 do dashboard que chega aqui."""
    response = await web.get("/benchmarks/new", params={"url": SITE})

    assert response.status_code == 200
    assert f'value="{SITE}"' in response.text


async def test_dashboard_tem_o_link_de_benchmark(
    web: AsyncClient, jobs: InMemoryJobRepository, pages: InMemoryPageRepository
) -> None:
    """T-009.7: o link pré-popula a URL de referência."""
    await _seed(jobs, pages)

    corpo = (await web.get("/jobs/j1")).text

    assert 'id="benchmark-link"' in corpo
    assert "/benchmarks/new?url=" in corpo


async def test_navbar_tem_benchmarks(web: AsyncClient) -> None:
    assert '<a class="underline" href="/benchmarks">Benchmarks</a>' in (await web.get("/")).text


async def test_criar_benchmark_de_site_novo_enfileira_job(
    web: AsyncClient,
    benchmarks: InMemoryBenchmarkRepository,
    jobs: InMemoryJobRepository,
    queue: SpyQueue,
) -> None:
    """CA-009.1 — critério de conclusão da T-009.2."""
    response = await web.post("/benchmarks", data={"url": "https://novo.com", "name": "Novo"})

    assert response.status_code == 303
    criado = next(iter(benchmarks.benchmarks.values()))
    assert response.headers["location"] == f"/benchmarks/{criado.id}"
    assert len(jobs.jobs) == 1
    assert next(iter(jobs.jobs.values())).status is JobStatus.PENDING
    assert queue.notified == 1


async def test_criar_benchmark_de_site_analisado_nao_enfileira(
    web: AsyncClient,
    benchmarks: InMemoryBenchmarkRepository,
    jobs: InMemoryJobRepository,
    pages: InMemoryPageRepository,
    queue: SpyQueue,
) -> None:
    await _seed(jobs, pages)

    response = await web.post("/benchmarks", data={"url": SITE, "name": ""})

    assert response.status_code == 303
    assert len(jobs.jobs) == 1  # só o job que já existia
    assert queue.notified == 0


async def test_criar_benchmark_com_url_bloqueada_devolve_400(
    web_app: FastAPI, web: AsyncClient, benchmarks: InMemoryBenchmarkRepository
) -> None:
    """CA-001.2: a criação pode disparar um crawl, então a URL é checada aqui."""
    web_app.dependency_overrides[get_host_resolver] = lambda: StubResolver(default=("127.0.0.1",))

    response = await web.post("/benchmarks", data={"url": "http://interno/", "name": "x"})

    assert response.status_code == 400
    assert 'id="benchmark-error"' in response.text
    assert benchmarks.benchmarks == {}


async def test_relatorio_mostra_tabela_gaps_oportunidades_e_vantagens(
    web: AsyncClient,
    benchmarks: InMemoryBenchmarkRepository,
    jobs: InMemoryJobRepository,
    pages: InMemoryPageRepository,
) -> None:
    """CA-009.2 e CA-009.3 verificadas no HTML."""
    await _benchmark_pronto(benchmarks, jobs, pages)

    response = await web.get("/benchmarks/b1")
    corpo = response.text

    assert response.status_code == 200
    assert 'id="benchmark-table"' in corpo
    assert 'data-criterion="cite_sources"' in corpo
    assert 'id="opportunities"' in corpo
    assert 'id="advantages"' in corpo
    assert PROXY_LABEL in corpo


async def test_relatorio_colore_as_barras_por_faixa(
    web: AsyncClient,
    benchmarks: InMemoryBenchmarkRepository,
    jobs: InMemoryJobRepository,
    pages: InMemoryPageRepository,
) -> None:
    """CA-009.2: verde ≥ 65, amarelo ≥ 40, vermelho abaixo."""
    await _benchmark_pronto(benchmarks, jobs, pages)

    corpo = (await web.get("/benchmarks/b1")).text

    assert "bg-emerald-500" in corpo  # o concorrente tem 95 em cite_sources
    assert "bg-slate-300" in corpo  # critérios sem medição


async def test_relatorio_acompanha_concorrente_em_andamento(
    web: AsyncClient,
    benchmarks: InMemoryBenchmarkRepository,
    jobs: InMemoryJobRepository,
    pages: InMemoryPageRepository,
) -> None:
    """CA-009.2: status em tempo real, com link para a tela de progresso."""
    await _benchmark_pronto(benchmarks, jobs, pages)
    await jobs.add(
        Job(
            id="j3",
            url="https://lento.com/",
            status=JobStatus.CRAWLING,
            created_at=datetime(2026, 12, 14, 9, 10, tzinfo=UTC),
        )
    )
    await benchmarks.add_competitor(
        BenchmarkCompetitor(
            id="c2",
            benchmark_id="b1",
            url="https://lento.com/",
            job_id="j3",
            created_at=datetime(2026, 12, 14, 9, 10, tzinfo=UTC),
        )
    )

    corpo = (await web.get("/benchmarks/b1")).text

    assert 'id="benchmark-pending"' in corpo
    assert 'hx-trigger="every' in corpo
    assert "/jobs/j3/progress" in corpo


async def test_relatorio_sem_concorrente_explica(
    web: AsyncClient,
    benchmarks: InMemoryBenchmarkRepository,
    jobs: InMemoryJobRepository,
    pages: InMemoryPageRepository,
) -> None:
    await _seed(jobs, pages)
    await benchmarks.add(
        Benchmark(id="b2", name="Sozinho", reference_url=SITE, reference_job_id="j1")
    )

    corpo = (await web.get("/benchmarks/b2")).text

    assert 'id="benchmark-incomparable"' in corpo
    assert 'id="benchmark-table"' not in corpo


async def test_relatorio_de_benchmark_inexistente_e_404(web: AsyncClient) -> None:
    assert (await web.get("/benchmarks/nao-existe")).status_code == 404


async def test_adicionar_concorrente_enfileira_e_redireciona(
    web: AsyncClient,
    benchmarks: InMemoryBenchmarkRepository,
    jobs: InMemoryJobRepository,
    pages: InMemoryPageRepository,
    queue: SpyQueue,
) -> None:
    """CA-009.1: cadastra e analisa em background."""
    await _benchmark_pronto(benchmarks, jobs, pages)

    response = await web.post("/benchmarks/b1/competitors", data={"url": "https://outro.com"})

    assert response.status_code == 303
    assert response.headers["location"] == "/benchmarks/b1"
    assert len(await benchmarks.list_competitors("b1")) == 2
    assert queue.notified == 1


async def test_adicionar_concorrente_com_url_bloqueada_devolve_400(
    web_app: FastAPI,
    web: AsyncClient,
    benchmarks: InMemoryBenchmarkRepository,
    jobs: InMemoryJobRepository,
    pages: InMemoryPageRepository,
) -> None:
    await _benchmark_pronto(benchmarks, jobs, pages)
    web_app.dependency_overrides[get_host_resolver] = lambda: StubResolver(default=("127.0.0.1",))

    response = await web.post("/benchmarks/b1/competitors", data={"url": "http://interno/"})

    assert response.status_code == 400
    assert 'id="benchmark-error"' in response.text
    assert len(await benchmarks.list_competitors("b1")) == 1


async def test_adicionar_concorrente_repetido_devolve_400(
    web: AsyncClient,
    benchmarks: InMemoryBenchmarkRepository,
    jobs: InMemoryJobRepository,
    pages: InMemoryPageRepository,
) -> None:
    await _benchmark_pronto(benchmarks, jobs, pages)

    response = await web.post("/benchmarks/b1/competitors", data={"url": "https://rival.com/"})

    assert response.status_code == 400
    assert 'id="benchmark-error"' in response.text
    assert len(await benchmarks.list_competitors("b1")) == 1


async def test_adicionar_concorrente_em_benchmark_inexistente_e_404(
    web: AsyncClient,
) -> None:
    response = await web.post(
        "/benchmarks/nao-existe/competitors", data={"url": "https://outro.com"}
    )

    assert response.status_code == 404


async def test_excluir_concorrente(
    web: AsyncClient,
    benchmarks: InMemoryBenchmarkRepository,
    jobs: InMemoryJobRepository,
    pages: InMemoryPageRepository,
) -> None:
    await _benchmark_pronto(benchmarks, jobs, pages)

    response = await web.post("/benchmarks/b1/competitors/c1/delete")

    assert response.status_code == 303
    assert await benchmarks.list_competitors("b1") == []
    assert "j2" in jobs.jobs  # o job do concorrente continua sendo uma análise


async def test_excluir_concorrente_inexistente_e_404(
    web: AsyncClient,
    benchmarks: InMemoryBenchmarkRepository,
    jobs: InMemoryJobRepository,
    pages: InMemoryPageRepository,
) -> None:
    await _benchmark_pronto(benchmarks, jobs, pages)

    assert (await web.post("/benchmarks/b1/competitors/nao-existe/delete")).status_code == 404


async def test_excluir_benchmark_leva_os_concorrentes(
    web: AsyncClient,
    benchmarks: InMemoryBenchmarkRepository,
    jobs: InMemoryJobRepository,
    pages: InMemoryPageRepository,
) -> None:
    await _benchmark_pronto(benchmarks, jobs, pages)

    response = await web.post("/benchmarks/b1/delete")

    assert response.status_code == 303
    assert response.headers["location"] == "/benchmarks"
    assert benchmarks.benchmarks == {}
    assert benchmarks.competitors == {}


async def test_excluir_benchmark_inexistente_e_404(web: AsyncClient) -> None:
    assert (await web.post("/benchmarks/nao-existe/delete")).status_code == 404


async def test_export_pdf_do_benchmark(
    web: AsyncClient,
    benchmarks: InMemoryBenchmarkRepository,
    jobs: InMemoryJobRepository,
    pages: InMemoryPageRepository,
) -> None:
    """CA-009.4: sempre disponível, sem verificação de plano."""
    await _benchmark_pronto(benchmarks, jobs, pages)

    response = await web.get("/benchmarks/b1/export")

    assert response.status_code == 200
    assert response.headers["content-type"] == "application/pdf"
    assert "geo-analyzer-benchmark-b1.pdf" in response.headers["content-disposition"]
    assert response.content.startswith(b"%PDF-")


async def test_export_pdf_de_benchmark_inexistente_e_404(web: AsyncClient) -> None:
    assert (await web.get("/benchmarks/nao-existe/export")).status_code == 404


# --------------------------------- benchmark com sites já analisados (CA-009.1)


async def test_form_novo_oferece_os_sites_ja_analisados(
    web: AsyncClient, jobs: InMemoryJobRepository, pages: InMemoryPageRepository
) -> None:
    """A tela diz, e mostra, quais sites entram sem nova análise."""
    await _seed(jobs, pages)

    corpo = (await web.get("/benchmarks/new")).text

    assert f'data-analyzed-url="{SITE}"' in corpo
    assert "já analisou" in corpo
    assert "sem nova análise" in corpo


async def test_form_novo_sem_analise_nao_mostra_a_lista(web: AsyncClient) -> None:
    corpo = (await web.get("/benchmarks/new")).text

    assert "data-analyzed-sites" not in corpo
    assert 'id="reference-url"' in corpo


async def test_tela_do_benchmark_oferece_sites_ja_analisados(
    web: AsyncClient,
    benchmarks: InMemoryBenchmarkRepository,
    jobs: InMemoryJobRepository,
    pages: InMemoryPageRepository,
) -> None:
    """O formulário de concorrente explica o reaproveitamento e lista os candidatos."""
    await _benchmark_pronto(benchmarks, jobs, pages)
    await jobs.add(
        Job(
            id="j9",
            url="https://terceiro.com/",
            status=JobStatus.COMPLETED,
            created_at=datetime(2026, 12, 11, 9, 0, tzinfo=UTC),
            finished_at=datetime(2026, 12, 11, 9, 30, tzinfo=UTC),
        )
    )

    corpo = (await web.get("/benchmarks/b1")).text

    assert 'data-analyzed-url="https://terceiro.com/"' in corpo
    assert "entra na hora" in corpo
    assert 'id="competitor-url"' in corpo


async def test_tela_do_benchmark_nao_oferece_quem_ja_esta_nela(
    web: AsyncClient,
    benchmarks: InMemoryBenchmarkRepository,
    jobs: InMemoryJobRepository,
    pages: InMemoryPageRepository,
) -> None:
    """Oferecer a referência ou um concorrente já cadastrado é oferecer erro."""
    await _benchmark_pronto(benchmarks, jobs, pages)

    corpo = (await web.get("/benchmarks/b1")).text

    assert f'data-analyzed-url="{SITE}"' not in corpo
    assert 'data-analyzed-url="https://rival.com/"' not in corpo


async def test_concorrente_ja_analisado_nao_enfileira_nem_acorda_o_worker(
    web: AsyncClient,
    benchmarks: InMemoryBenchmarkRepository,
    jobs: InMemoryJobRepository,
    pages: InMemoryPageRepository,
    queue: SpyQueue,
) -> None:
    """O caso pedido: comparar sites que já foram analisados, sem novo crawl."""
    await _benchmark_pronto(benchmarks, jobs, pages)
    await jobs.add(
        Job(
            id="j9",
            url="https://terceiro.com/",
            status=JobStatus.COMPLETED,
            created_at=datetime(2026, 12, 11, 9, 0, tzinfo=UTC),
        )
    )
    antes = len(jobs.jobs)

    response = await web.post("/benchmarks/b1/competitors", data={"url": "https://terceiro.com/"})

    assert response.status_code == 303
    assert len(jobs.jobs) == antes, "nenhum job novo"
    assert queue.notified == 0
    competidores = await benchmarks.list_competitors("b1")
    assert competidores[-1].job_id == "j9"


async def test_marcar_analisar_de_novo_enfileira(
    web: AsyncClient,
    benchmarks: InMemoryBenchmarkRepository,
    jobs: InMemoryJobRepository,
    pages: InMemoryPageRepository,
    queue: SpyQueue,
) -> None:
    await _benchmark_pronto(benchmarks, jobs, pages)
    await jobs.add(
        Job(
            id="j9",
            url="https://terceiro.com/",
            status=JobStatus.COMPLETED,
            created_at=datetime(2026, 12, 11, 9, 0, tzinfo=UTC),
        )
    )
    antes = len(jobs.jobs)

    response = await web.post(
        "/benchmarks/b1/competitors",
        data={"url": "https://terceiro.com/", "reanalyze": "true"},
    )

    assert response.status_code == 303
    assert len(jobs.jobs) == antes + 1
    assert queue.notified == 1


async def test_criar_benchmark_com_analisar_de_novo_enfileira(
    web: AsyncClient,
    benchmarks: InMemoryBenchmarkRepository,
    jobs: InMemoryJobRepository,
    pages: InMemoryPageRepository,
    queue: SpyQueue,
) -> None:
    await _seed(jobs, pages)

    response = await web.post("/benchmarks", data={"url": SITE, "name": "", "reanalyze": "true"})

    assert response.status_code == 303
    assert len(jobs.jobs) == 2
    assert queue.notified == 1


async def test_card_do_participante_mostra_a_data_da_analise(
    web: AsyncClient,
    benchmarks: InMemoryBenchmarkRepository,
    jobs: InMemoryJobRepository,
    pages: InMemoryPageRepository,
) -> None:
    """Análise reaproveitada pode ser antiga: a data tem de estar à vista."""
    await _benchmark_pronto(benchmarks, jobs, pages)

    corpo = (await web.get("/benchmarks/b1")).text

    assert "análise de" in corpo


async def test_formulario_de_concorrente_fica_fora_do_bloco_atualizado(
    web: AsyncClient,
    benchmarks: InMemoryBenchmarkRepository,
    jobs: InMemoryJobRepository,
    pages: InMemoryPageRepository,
) -> None:
    """O poll troca `#benchmark-report` inteiro: formulário lá dentro perderia o
    endereço digitado e a caixa marcada a cada 5 segundos."""
    await _benchmark_pronto(benchmarks, jobs, pages)
    await jobs.add(
        Job(
            id="j3",
            url="https://lento.com/",
            status=JobStatus.CRAWLING,
            created_at=datetime(2026, 12, 14, 9, 10, tzinfo=UTC),
        )
    )
    await benchmarks.add_competitor(
        BenchmarkCompetitor(
            id="c2",
            benchmark_id="b1",
            url="https://lento.com/",
            job_id="j3",
            created_at=datetime(2026, 12, 14, 9, 10, tzinfo=UTC),
        )
    )

    corpo = (await web.get("/benchmarks/b1")).text

    assert 'hx-trigger="every' in corpo, "o acompanhamento está ligado neste cenário"
    assert not _dentro_de(corpo, "benchmark-report", "competitor-url")
    # o que muda com a análise continua dentro do bloco trocado
    assert _dentro_de(corpo, "benchmark-report", "benchmark-table")


def _dentro_de(corpo: str, ancestral_id: str, filho_id: str) -> bool:
    """O elemento `filho_id` está dentro de `ancestral_id` na árvore do HTML?

    Contar `</div>` não serve: a pergunta é de aninhamento, e o documento tem
    dezenas de divs equilibradas entre os dois pontos.
    """
    from html.parser import HTMLParser

    class Arvore(HTMLParser):
        def __init__(self) -> None:
            super().__init__(convert_charrefs=True)
            self.pilha: list[str | None] = []
            self.dentro = False

        def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
            if tag in {"input", "br", "img", "meta", "link", "hr"}:
                if dict(attrs).get("id") == filho_id and ancestral_id in self.pilha:
                    self.dentro = True
                return
            identificador = dict(attrs).get("id")
            if identificador == filho_id and ancestral_id in self.pilha:
                self.dentro = True
            self.pilha.append(identificador)

        def handle_endtag(self, tag: str) -> None:
            if tag not in {"input", "br", "img", "meta", "link", "hr"} and self.pilha:
                self.pilha.pop()

    arvore = Arvore()
    arvore.feed(corpo)
    return arvore.dentro


async def test_adicionar_a_propria_referencia_como_concorrente_devolve_400(
    web: AsyncClient,
    benchmarks: InMemoryBenchmarkRepository,
    jobs: InMemoryJobRepository,
    pages: InMemoryPageRepository,
) -> None:
    await _benchmark_pronto(benchmarks, jobs, pages)
    antes = len(jobs.jobs)

    response = await web.post("/benchmarks/b1/competitors", data={"url": SITE})

    assert response.status_code == 400
    assert 'id="benchmark-error"' in response.text
    assert len(await benchmarks.list_competitors("b1")) == 1
    assert len(jobs.jobs) == antes


# ------------------------------------------- Fase 10: anotacoes e acompanhamento


async def test_notas_aparecem_em_ordem_cronologica(
    web: AsyncClient,
    jobs: InMemoryJobRepository,
    pages: InMemoryPageRepository,
) -> None:
    """CA-010.1: `POST .../notes` grava e a lista sai da mais antiga para a mais nova."""
    await _seed(jobs, pages)

    primeira = await web.post(
        "/jobs/j1/pages/p1/notes", data={"body": "primeira observacao", "back": "notes"}
    )
    await web.post("/jobs/j1/pages/p1/notes", data={"body": "segunda observacao", "back": "notes"})
    corpo = (await web.get("/jobs/j1/pages/p1/notes")).text

    assert primeira.status_code == 303
    assert primeira.headers["location"] == "/jobs/j1/pages/p1/notes"
    assert corpo.index("primeira observacao") < corpo.index("segunda observacao")


async def test_nota_vazia_devolve_400_e_nao_grava(
    web: AsyncClient,
    jobs: InMemoryJobRepository,
    pages: InMemoryPageRepository,
    notes: InMemoryPageNoteRepository,
) -> None:
    """Linha em branco na lista cronologica nao informa nada."""
    await _seed(jobs, pages)

    response = await web.post("/jobs/j1/pages/p1/notes", data={"body": "   "})

    assert response.status_code == 400
    assert "não pode ficar vazia" in response.text
    assert notes.by_page.get("p1", []) == []


async def test_post_de_nota_volta_para_o_detalhe_por_padrao(
    web: AsyncClient,
    jobs: InMemoryJobRepository,
    pages: InMemoryPageRepository,
) -> None:
    """O destino vem de um mapa fechado, nunca do campo recebido."""
    await _seed(jobs, pages)

    response = await web.post("/jobs/j1/pages/p1/notes", data={"body": "nota", "back": "detail"})

    assert response.headers["location"] == "/jobs/j1/pages/p1#notes"


async def test_back_forjado_nao_vira_redirecionamento_aberto(
    web: AsyncClient,
    jobs: InMemoryJobRepository,
    pages: InMemoryPageRepository,
) -> None:
    """A unica borda sem autenticacao do app nao pode mandar para fora dele."""
    await _seed(jobs, pages)

    response = await web.post(
        "/jobs/j1/pages/p1/notes", data={"body": "nota", "back": "https://malicioso.exemplo/"}
    )

    assert response.headers["location"] == "/jobs/j1/pages/p1#notes"


async def test_excluir_nota(
    web: AsyncClient,
    jobs: InMemoryJobRepository,
    pages: InMemoryPageRepository,
    notes: InMemoryPageNoteRepository,
) -> None:
    await _seed(jobs, pages)
    await web.post("/jobs/j1/pages/p1/notes", data={"body": "some"})
    (nota,) = notes.by_page["p1"]

    response = await web.post(f"/jobs/j1/pages/p1/notes/{nota.id}/delete")

    assert response.status_code == 303
    assert notes.by_page["p1"] == []


async def test_excluir_nota_inexistente_e_404(
    web: AsyncClient,
    jobs: InMemoryJobRepository,
    pages: InMemoryPageRepository,
) -> None:
    await _seed(jobs, pages)

    assert (await web.post("/jobs/j1/pages/p1/notes/nao-existe/delete")).status_code == 404


async def test_notas_de_pagina_de_outro_job_sao_404(
    web: AsyncClient,
    jobs: InMemoryJobRepository,
    pages: InMemoryPageRepository,
) -> None:
    """A pagina precisa ser **daquele** job, como no resto das rotas aninhadas."""
    await _seed(jobs, pages)
    await jobs.add(Job(id="j2", url=SITE, status=JobStatus.COMPLETED))

    assert (await web.get("/jobs/j2/pages/p1/notes")).status_code == 404


async def test_detalhe_mostra_as_anotacoes_da_pagina(
    web: AsyncClient,
    jobs: InMemoryJobRepository,
    pages: InMemoryPageRepository,
) -> None:
    """A CA-010.1 pede lembrar do contexto na proxima analise: o bloco fica no detalhe."""
    await _seed(jobs, pages)
    await web.post("/jobs/j1/pages/p1/notes", data={"body": "cliente nao quer mudar o titulo"})

    corpo = (await web.get("/jobs/j1/pages/p1")).text

    assert 'id="notes"' in corpo
    assert "cliente nao quer mudar o titulo" in corpo


async def test_status_de_recomendacao_persiste_ao_recarregar(
    web: AsyncClient,
    jobs: InMemoryJobRepository,
    pages: InMemoryPageRepository,
    rec_status: InMemoryRecommendationStatusRepository,
) -> None:
    """CA-010.2: o status e por `(page_id, criterion)` e sobrevive ao reload."""
    await _seed(jobs, pages)

    response = await web.post(
        "/jobs/j1/pages/p1/rec-status",
        data={"criterion": "cite_sources", "status": "em andamento"},
    )
    recarregada = await web.get("/jobs/j1/pages/p1")

    assert response.status_code == 303
    assert response.headers["location"] == "/jobs/j1/pages/p1#action-plan"
    gravado = rec_status.by_page["p1"][CriterionName.CITE_SOURCES]
    assert gravado.status.value == "em andamento"
    assert 'value="em andamento" selected' in recarregada.text


async def test_status_desconhecido_devolve_400(
    web: AsyncClient,
    jobs: InMemoryJobRepository,
    pages: InMemoryPageRepository,
    rec_status: InMemoryRecommendationStatusRepository,
) -> None:
    """Cair no default apagaria uma marca de "concluída" sem avisar quem a pos."""
    await _seed(jobs, pages)

    response = await web.post(
        "/jobs/j1/pages/p1/rec-status", data={"criterion": "cite_sources", "status": "feito"}
    )

    assert response.status_code == 400
    assert rec_status.by_page == {}


async def test_criterio_desconhecido_devolve_400(
    web: AsyncClient,
    jobs: InMemoryJobRepository,
    pages: InMemoryPageRepository,
) -> None:
    await _seed(jobs, pages)

    response = await web.post(
        "/jobs/j1/pages/p1/rec-status", data={"criterion": "nao_existe", "status": "pendente"}
    )

    assert response.status_code == 400


async def test_dashboard_mostra_contagem_agregada_por_status(
    web: AsyncClient,
    jobs: InMemoryJobRepository,
    pages: InMemoryPageRepository,
) -> None:
    """CA-010.2: contagem agregada das recomendacoes marcadas no job."""
    await _seed(jobs, pages)
    await web.post(
        "/jobs/j1/pages/p1/rec-status", data={"criterion": "cite_sources", "status": "concluída"}
    )

    corpo = (await web.get("/jobs/j1")).text

    assert 'id="rec-status-counts"' in corpo
    assert 'data-status="concluída" class="text-lg font-semibold">1' in corpo


async def test_dashboard_sem_marcas_nao_mostra_o_bloco(
    web: AsyncClient,
    jobs: InMemoryJobRepository,
    pages: InMemoryPageRepository,
) -> None:
    await _seed(jobs, pages)

    assert 'id="rec-status-counts"' not in (await web.get("/jobs/j1")).text


async def test_relatorio_estatico_traz_resumo_plano_status_e_anotacoes(
    web: AsyncClient,
    jobs: InMemoryJobRepository,
    pages: InMemoryPageRepository,
) -> None:
    """CA-010.3: tudo em uma pagina so."""
    await _seed(jobs, pages)
    await web.post("/jobs/j1/pages/p1/notes", data={"body": "anotacao do relatorio"})
    await web.post(
        "/jobs/j1/pages/p1/rec-status", data={"criterion": "cite_sources", "status": "concluída"}
    )

    response = await web.get("/jobs/j1/report")
    corpo = response.text

    assert response.status_code == 200
    assert "Relatório de análise GEO" in corpo
    assert f"{SITE}a" in corpo
    assert "anotacao do relatorio" in corpo
    assert "concluída" in corpo
    assert PROXY_LABEL in corpo


async def test_relatorio_para_download_e_autocontido(
    web: AsyncClient,
    jobs: InMemoryJobRepository,
    pages: InMemoryPageRepository,
) -> None:
    """CA-010.3: CSS embutido, sem CDN e sem JS — tem de abrir sem rede."""
    await _seed(jobs, pages)

    response = await web.get("/jobs/j1/report?download=1")
    corpo = response.text

    assert response.status_code == 200
    assert "attachment" in response.headers["content-disposition"]
    assert "geo-analyzer-relatorio-j1.html" in response.headers["content-disposition"]
    assert corpo.lstrip().startswith("<!doctype html>")
    assert "<style>" in corpo
    assert "<script" not in corpo
    assert "cdn." not in corpo
    assert "unpkg" not in corpo
    assert 'src="http' not in corpo
    assert 'href="http' not in corpo


async def test_nao_existe_rota_de_compartilhamento(
    web: AsyncClient,
    jobs: InMemoryJobRepository,
    pages: InMemoryPageRepository,
) -> None:
    """CA-010.3: nenhum link publico, nenhum token — o arquivo e o compartilhamento.

    O relatorio baixado tambem nao aponta de volta para este servidor: ele e
    aberto por quem nao tem acesso a ele, e um link quebrado em cada secao so
    atrapalharia a leitura.
    """
    await _seed(jobs, pages)

    for rota in ("/jobs/j1/share", "/jobs/j1/report/share", "/share/j1"):
        assert (await web.get(rota)).status_code == 404

    arquivo = (await web.get("/jobs/j1/report?download=1")).text
    assert "token" not in arquivo.lower()
    assert "/jobs/j1/report" not in arquivo


async def test_relatorio_de_job_inexistente_e_404(web: AsyncClient) -> None:
    assert (await web.get("/jobs/nao-existe/report")).status_code == 404


async def test_activity_lista_as_acoes_mais_recentes_primeiro(
    web: AsyncClient,
    jobs: InMemoryJobRepository,
    pages: InMemoryPageRepository,
    activity: InMemoryActivityLog,
) -> None:
    """CA-010.4: a lista das ultimas acoes, com data e hora."""
    await _seed(jobs, pages)
    await web.post(
        "/jobs/j1/pages/p1/rec-status", data={"criterion": "cite_sources", "status": "concluída"}
    )
    await web.get("/jobs/j1/export?format=csv")

    corpo = (await web.get("/activity")).text

    assert corpo.index("exportação") < corpo.index("status de recomendação alterado")
    assert [entry.action for entry in activity.entries] == [
        ActivityAction.REC_STATUS_CHANGED,
        ActivityAction.EXPORTED,
    ]


async def test_activity_vazio_explica(web: AsyncClient) -> None:
    assert 'id="activity-empty"' in (await web.get("/activity")).text


async def test_cada_acao_registrada_gera_exatamente_uma_linha(
    web: AsyncClient,
    jobs: InMemoryJobRepository,
    pages: InMemoryPageRepository,
    activity: InMemoryActivityLog,
) -> None:
    """Criterio da T-010.5: uma acao, uma linha — nunca duas, nunca nenhuma."""
    await _seed(jobs, pages)

    await web.post("/analyze", data={"url": "https://exemplo.com"})
    await web.post("/schedules", data={"url": "https://exemplo.com", "frequency": "weekly"})
    # `em andamento`, e nao `pendente`: recomendacao sem marca ja esta pendente,
    # entao enviar esse valor nao altera status nenhum e nao gera linha.
    await web.post(
        "/jobs/j1/pages/p1/rec-status",
        data={"criterion": "cite_sources", "status": "em andamento"},
    )
    await web.get("/jobs/j1/export?format=json")
    await web.get("/jobs/j1/report?download=1")
    await web.post("/jobs/j1/delete")

    assert activity.actions() == [
        ActivityAction.JOB_CREATED,
        ActivityAction.SCHEDULE_CREATED,
        ActivityAction.REC_STATUS_CHANGED,
        ActivityAction.EXPORTED,
        ActivityAction.EXPORTED,
        ActivityAction.JOB_DELETED,
    ]


async def test_abrir_o_relatorio_na_tela_nao_entra_no_log(
    web: AsyncClient,
    jobs: InMemoryJobRepository,
    pages: InMemoryPageRepository,
    activity: InMemoryActivityLog,
) -> None:
    """Ler a propria analise no app nao e uma acao sobre ela.

    Um registro por carga de pagina afogaria a lista das ultimas 200.
    """
    await _seed(jobs, pages)

    await web.get("/jobs/j1/report")

    assert activity.entries == []


async def test_agendamento_recusado_nao_entra_no_log(
    web: AsyncClient,
    schedules: InMemoryScheduleRepository,
    activity: InMemoryActivityLog,
) -> None:
    """O `POST` barrado pela chave unica nao criou nada que valha registrar."""
    await web.post("/schedules", data={"url": "https://exemplo.com", "frequency": "weekly"})
    await web.post("/schedules", data={"url": "https://exemplo.com", "frequency": "weekly"})

    assert activity.actions() == [ActivityAction.SCHEDULE_CREATED]


async def test_excluir_job_registra_a_url_antes_de_apagar(
    web: AsyncClient,
    jobs: InMemoryJobRepository,
    pages: InMemoryPageRepository,
    activity: InMemoryActivityLog,
) -> None:
    """Depois da exclusao nao ha de onde tirar a URL, e o log precisa dela."""
    await _seed(jobs, pages)

    await web.post("/jobs/j1/delete")

    (registro,) = activity.entries
    assert registro.action is ActivityAction.JOB_DELETED
    assert registro.details["url"] == SITE


async def test_nota_vazia_do_detalhe_reexibe_o_detalhe(
    web: AsyncClient,
    jobs: InMemoryJobRepository,
    pages: InMemoryPageRepository,
) -> None:
    """CA-010.1: a tela reexibida e aquela de onde o formulario veio.

    Quem escreveu no detalhe nao pode receber de volta a tela de anotacoes, com
    o plano de acao sumido e o erro no lugar dele.
    """
    await _seed(jobs, pages)

    response = await web.post("/jobs/j1/pages/p1/notes", data={"body": "", "back": "detail"})

    assert response.status_code == 400
    assert "não pode ficar vazia" in response.text
    assert 'id="action-plan"' in response.text


async def test_nota_vazia_da_tela_de_notas_reexibe_a_tela_de_notas(
    web: AsyncClient,
    jobs: InMemoryJobRepository,
    pages: InMemoryPageRepository,
) -> None:
    await _seed(jobs, pages)

    response = await web.post("/jobs/j1/pages/p1/notes", data={"body": "", "back": "notes"})

    assert response.status_code == 400
    assert 'id="action-plan"' not in response.text


async def test_status_reenviado_igual_nao_vira_linha_de_log(
    web: AsyncClient,
    jobs: InMemoryJobRepository,
    pages: InMemoryPageRepository,
    activity: InMemoryActivityLog,
) -> None:
    """CA-010.4 registra **alteracao** de status: reenviar o mesmo valor nao alterou nada.

    Duplo clique ou F5 na tela nao pode empurrar para fora das ultimas 200 as
    acoes que de fato mudaram alguma coisa.
    """
    await _seed(jobs, pages)
    dados = {"criterion": "cite_sources", "status": "em andamento"}

    await web.post("/jobs/j1/pages/p1/rec-status", data=dados)
    await web.post("/jobs/j1/pages/p1/rec-status", data=dados)

    assert activity.actions() == [ActivityAction.REC_STATUS_CHANGED]


async def test_log_de_status_guarda_o_valor_anterior(
    web: AsyncClient,
    jobs: InMemoryJobRepository,
    pages: InMemoryPageRepository,
    activity: InMemoryActivityLog,
) -> None:
    """Sem o anterior, "status alterado" nao diz o que mudou."""
    await _seed(jobs, pages)

    await web.post(
        "/jobs/j1/pages/p1/rec-status",
        data={"criterion": "cite_sources", "status": "em andamento"},
    )
    await web.post(
        "/jobs/j1/pages/p1/rec-status",
        data={"criterion": "cite_sources", "status": "concluída"},
    )

    primeiro, segundo = activity.entries
    assert primeiro.details["previous"] == "pendente"
    assert segundo.details["previous"] == "em andamento"
    assert segundo.details["status"] == "concluída"


async def test_relatorio_le_os_criterios_em_uma_consulta_por_job(
    web: AsyncClient,
    jobs: InMemoryJobRepository,
    pages: InMemoryPageRepository,
) -> None:
    """CA-010.3: um documento do job inteiro nao faz uma consulta por pagina.

    Um site de 200 paginas custava 200 idas ao banco em sequencia para montar
    um relatorio so.
    """
    await _seed(jobs, pages)
    chamadas: list[str] = []
    original = pages.results_for_page

    async def espiao(page_id: str) -> dict[CriterionName, CriterionResult]:
        chamadas.append(page_id)
        return await original(page_id)

    pages.results_for_page = espiao  # type: ignore[method-assign]

    corpo = (await web.get("/jobs/j1/report")).text

    assert chamadas == []
    assert "3 fontes externas" in corpo


async def test_nota_longa_demais_e_recusada_sem_truncar(
    web: AsyncClient,
    jobs: InMemoryJobRepository,
    pages: InMemoryPageRepository,
    notes: InMemoryPageNoteRepository,
) -> None:
    """Cortar no limite devolveria a tela dizendo que deu certo, com metade do texto fora."""
    from geo_analyzer.interface.web.routes import NOTE_MAX_CHARS

    await _seed(jobs, pages)

    response = await web.post(
        "/jobs/j1/pages/p1/notes", data={"body": "a" * (NOTE_MAX_CHARS + 1), "back": "notes"}
    )

    assert response.status_code == 400
    assert str(NOTE_MAX_CHARS) in response.text
    assert notes.by_page.get("p1", []) == []


async def test_nota_no_limite_exato_e_aceita(
    web: AsyncClient,
    jobs: InMemoryJobRepository,
    pages: InMemoryPageRepository,
    notes: InMemoryPageNoteRepository,
) -> None:
    from geo_analyzer.interface.web.routes import NOTE_MAX_CHARS

    await _seed(jobs, pages)

    response = await web.post(
        "/jobs/j1/pages/p1/notes", data={"body": "a" * NOTE_MAX_CHARS, "back": "notes"}
    )

    assert response.status_code == 303
    (nota,) = notes.by_page["p1"]
    assert len(nota.body) == NOTE_MAX_CHARS


async def test_anotacao_com_html_sai_escapada_no_app_e_no_arquivo(
    web: AsyncClient,
    jobs: InMemoryJobRepository,
    pages: InMemoryPageRepository,
) -> None:
    """O arquivo autocontido vai por e-mail para um cliente: nada do que foi digitado vira marcação.

    O relatório é aberto fora do app, em qualquer navegador, e a anotação é o
    único campo de texto livre que entra nele.
    """
    await _seed(jobs, pages)
    await web.post(
        "/jobs/j1/pages/p1/notes",
        data={"body": "<script>alert('x')</script> & <b>negrito</b>"},
    )

    detalhe = (await web.get("/jobs/j1/pages/p1")).text
    arquivo = (await web.get("/jobs/j1/report?download=1")).text

    for corpo in (detalhe, arquivo):
        assert "<script>alert" not in corpo
        assert "&lt;script&gt;alert" in corpo
        assert "<b>negrito</b>" not in corpo


async def test_titulo_de_pagina_com_html_sai_escapado_no_arquivo(
    web: AsyncClient,
    jobs: InMemoryJobRepository,
    pages: InMemoryPageRepository,
) -> None:
    """O título vem do site analisado, que o app não controla."""
    await jobs.add(Job(id="j9", url=SITE, status=JobStatus.COMPLETED))
    await pages.add(
        Page(
            id="p9",
            job_id="j9",
            url=f"{SITE}x",
            title="<script>alert('t')</script>",
            word_count=10,
            geo_score=50.0,
            badge=Badge.YELLOW,
        ),
        [],
    )

    arquivo = (await web.get("/jobs/j9/report?download=1")).text

    assert "<script>alert" not in arquivo
    assert "&lt;script&gt;alert" in arquivo


async def test_status_tambem_existe_na_recomendacao_de_remocao(
    web: AsyncClient,
    jobs: InMemoryJobRepository,
    pages: InMemoryPageRepository,
    rec_status: InMemoryRecommendationStatusRepository,
) -> None:
    """O anti-padrão entra no plano como "Remover" e também é trabalho a acompanhar.

    Ele é o único critério fora dos oito pontuáveis que vira recomendação, e
    passa pelo mesmo `select` de status — se faltasse rótulo ou classe de cor
    para ele, a tela quebraria em vez de ficar sem o campo.
    """
    await jobs.add(Job(id="j8", url=SITE, status=JobStatus.COMPLETED))
    await pages.add(
        Page(
            id="p8",
            job_id="j8",
            url=f"{SITE}stuffing",
            title="Página com stuffing",
            word_count=300,
            geo_score=40.0,
            badge=Badge.RED,
        ),
        [
            # score baixo = severidade alta: a leitura do anti-padrão é
            # invertida, e só acima de SEVERITY_FAIL_THRESHOLD ele vira
            # recomendação de remoção.
            CriterionResult(
                name=CriterionName.KEYWORD_STUFFING,
                score=20.0,
                passed=False,
                details="repetição excessiva de 'oferta'",
            )
        ],
    )

    detalhe = (await web.get("/jobs/j8/pages/p8")).text
    response = await web.post(
        "/jobs/j8/pages/p8/rec-status",
        data={"criterion": "keyword_stuffing", "status": "concluída"},
    )

    assert 'id="status-keyword_stuffing"' in detalhe
    assert response.status_code == 303
    assert rec_status.by_page["p8"][CriterionName.KEYWORD_STUFFING].status.value == "concluída"


async def test_relatorio_de_job_em_andamento_mostra_o_que_ja_existe(
    web: AsyncClient,
    jobs: InMemoryJobRepository,
    pages: InMemoryPageRepository,
) -> None:
    """O relatório não é privilégio de job concluído, como o PDF da CA-004.2.

    Ele diz o status do job no cabeçalho, então o leitor sabe que o retrato é
    parcial — recusar seria esconder o que já foi analisado.
    """
    await _seed(jobs, pages, status=JobStatus.ANALYZING)

    response = await web.get("/jobs/j1/report")

    assert response.status_code == 200
    assert "analyzing" in response.text


# ------------------------------------------- SPEC-013: cancelamento manual

CANCELAVEIS = (
    JobStatus.PENDING,
    JobStatus.DISCOVERING,
    JobStatus.SELECTING,
    JobStatus.QUEUED_DOMAIN_LIMIT,
    JobStatus.CRAWLING,
    JobStatus.ANALYZING,
)


@pytest.mark.parametrize("status", CANCELAVEIS)
async def test_cancelar_redireciona_para_o_dashboard(
    web: AsyncClient, jobs: InMemoryJobRepository, status: JobStatus
) -> None:
    """CA-013.1 — cada status ativo cancela e volta para o resultado do job."""
    await jobs.add(Job(id="j1", url=SITE, status=status))

    resposta = await web.post("/jobs/j1/cancel")

    assert resposta.status_code == 303
    assert resposta.headers["location"] == "/jobs/j1"
    assert jobs.jobs["j1"].status is JobStatus.CANCELLED
    assert jobs.jobs["j1"].cancelled_at is not None


@pytest.mark.parametrize("status", [JobStatus.COMPLETED, JobStatus.FAILED, JobStatus.CANCELLED])
async def test_cancelar_job_terminal_devolve_400(
    web: AsyncClient, jobs: InMemoryJobRepository, status: JobStatus
) -> None:
    """CA-013.1 — `400` para job que ja terminou."""
    await jobs.add(Job(id="j1", url=SITE, status=status))

    resposta = await web.post("/jobs/j1/cancel")

    assert resposta.status_code == 400
    assert jobs.jobs["j1"].status is status


async def test_cancelar_job_inexistente_devolve_404(web: AsyncClient) -> None:
    assert (await web.post("/jobs/fantasma/cancel")).status_code == 404


async def test_progresso_de_job_ativo_tem_botao_cancelar(
    web: AsyncClient, jobs: InMemoryJobRepository
) -> None:
    """CA-013.3 — o botao existe enquanto o job esta ativo."""
    await jobs.add(Job(id="j1", url=SITE, status=JobStatus.CRAWLING))

    corpo = (await web.get("/jobs/j1/progress")).text

    assert 'action="/jobs/j1/cancel"' in corpo
    assert _escondido(_banner(corpo, "cancelled-notice"))


async def test_progresso_de_job_cancelado_mostra_a_mensagem(
    web: AsyncClient, jobs: InMemoryJobRepository
) -> None:
    """CA-013.3 — "Análise cancelada pelo usuário" no lugar do andamento."""
    await jobs.add(Job(id="j1", url=SITE, status=JobStatus.CANCELLED))

    corpo = (await web.get("/jobs/j1/progress")).text

    assert "Análise cancelada pelo usuário" in corpo
    assert not _escondido(_banner(corpo, "cancelled-notice"))
    assert 'action="/jobs/j1/cancel"' not in corpo


async def test_lista_marca_o_job_cancelado_com_badge_cinza(
    web: AsyncClient, jobs: InMemoryJobRepository
) -> None:
    """CA-013.3 — badge cinza "Cancelado", nem falha nem aviso."""
    await jobs.add(Job(id="j1", url=SITE, status=JobStatus.CANCELLED))

    corpo = (await web.get("/")).text

    assert "bg-slate-200" in corpo
    assert ">Cancelado</span>" in corpo
    assert "🔴" not in corpo


async def test_status_sse_de_job_cancelado_encerra_o_stream(
    web: AsyncClient, jobs: InMemoryJobRepository
) -> None:
    """CA-013.3 — a tela recebe `cancelled` e para de esperar progresso."""
    await jobs.add(Job(id="j1", url=SITE, status=JobStatus.CANCELLED))

    resposta = await web.get("/jobs/j1/status")

    assert resposta.status_code == 200
    assert '"status": "cancelled"' in resposta.text


# ------------------------------------------- SPEC-012: espera pelo dominio


def test_payload_do_sse_anuncia_a_espera_por_slot() -> None:
    """CA-012.2 — a frase vai **no stream**, com o dominio do job.

    Verificado no payload, e nao abrindo o stream: o job em espera por slot nao
    e terminal e nao encerra o SSE — ele sai dessa espera sozinho, quando outro
    worker liberar o dominio —, entao ler a resposta ate o fim seguraria o teste
    por minutos. O dicionario abaixo e exatamente o que o stream emite a cada
    mudanca de estado.
    """
    esperando = Job(id="j1", url=SITE, status=JobStatus.QUEUED_DOMAIN_LIMIT)

    payload = api_routes._snapshot(esperando)

    assert payload["status"] == "queued_domain_limit"
    assert payload["domain_wait_message"] == "Aguardando slot de crawl para site.com..."


def test_payload_do_sse_sem_espera_nao_tem_aviso() -> None:
    """Fora da espera o campo e `None`, e a tela apaga o aviso sozinha."""
    rodando = Job(id="j1", url=SITE, status=JobStatus.CRAWLING, total_pages=1)

    assert api_routes._snapshot(rodando)["domain_wait_message"] is None


async def test_progresso_mostra_a_espera_por_slot(
    web: AsyncClient, jobs: InMemoryJobRepository
) -> None:
    """CA-012.2 — quem abre a tela com o job ja parado tambem ve o motivo."""
    await jobs.add(Job(id="j1", url=SITE, status=JobStatus.QUEUED_DOMAIN_LIMIT))

    corpo = (await web.get("/jobs/j1/progress")).text

    assert "Aguardando slot de crawl para site.com..." in corpo
    assert not _escondido(_banner(corpo, "domain-wait"))
    assert "na fila do domínio" in corpo


# ------------------------------------- SPEC-014: deduplicacao e idempotencia


async def test_dois_posts_seguidos_criam_um_job_so(
    web: AsyncClient, jobs: InMemoryJobRepository, activity: InMemoryActivityLog
) -> None:
    """CA-014.1 — o segundo POST reaproveita o job ativo e avisa."""
    primeiro = await web.post("/analyze", data={"url": SITE})
    segundo = await web.post("/analyze", data={"url": SITE})

    assert primeiro.status_code == 303
    assert segundo.status_code == 303
    assert segundo.headers["location"] == f"{primeiro.headers['location']}?dedup=true"
    assert len(jobs.jobs) == 1
    # Nada aconteceu: nenhum job novo, nenhuma linha no log.
    assert len(activity.entries) == 1


async def test_tela_do_job_reaproveitado_explica_o_porque(
    web: AsyncClient, jobs: InMemoryJobRepository
) -> None:
    """CA-014.1 — o texto literal da CA na tela de progresso."""
    await jobs.add(Job(id="j1", url=SITE, status=JobStatus.CRAWLING))

    corpo = (await web.get("/jobs/j1/progress?dedup=true")).text

    assert "Uma análise recente já está em andamento para esse site." in corpo
    assert (await web.get("/jobs/j1/progress")).text.count("dedup-notice") == 0


async def test_job_terminado_nao_impede_reanalise(
    web: AsyncClient, jobs: InMemoryJobRepository
) -> None:
    """CA-014.1 — a deduplicacao e de job **ativo**, nao de site ja analisado."""
    await jobs.add(Job(id="j1", url=SITE, status=JobStatus.COMPLETED, created_at=datetime.now(UTC)))

    resposta = await web.post("/analyze", data={"url": SITE})

    assert resposta.status_code == 303
    assert "dedup" not in resposta.headers["location"]
    assert len(jobs.jobs) == 2


async def test_dedup_compara_a_url_normalizada(
    web: AsyncClient, jobs: InMemoryJobRepository
) -> None:
    """CA-014.1 — `site.com` e `https://site.com/` sao o mesmo pedido."""
    await web.post("/analyze", data={"url": "site.com"})
    segundo = await web.post("/analyze", data={"url": "https://site.com/"})

    assert "dedup=true" in segundo.headers["location"]
    assert len(jobs.jobs) == 1


async def test_sites_diferentes_nao_se_deduplicam(
    web: AsyncClient, jobs: InMemoryJobRepository
) -> None:
    await web.post("/analyze", data={"url": SITE})
    await web.post("/analyze", data={"url": "https://outro.com/"})

    assert len(jobs.jobs) == 2


async def test_mesma_chave_de_idempotencia_dez_vezes_cria_um_job(
    web: AsyncClient, jobs: InMemoryJobRepository
) -> None:
    """CA-014.2 — a repeticao devolve o job original, com o header de replay."""
    cabecalho = {"Idempotency-Key": "11111111-1111-1111-1111-111111111111"}

    primeira = await web.post("/analyze", data={"url": SITE}, headers=cabecalho)
    repeticoes = [
        await web.post("/analyze", data={"url": SITE}, headers=cabecalho) for _ in range(9)
    ]

    assert len(jobs.jobs) == 1
    assert "Idempotency-Replayed" not in primeira.headers
    for resposta in repeticoes:
        assert resposta.status_code == 303
        assert resposta.headers["Idempotency-Replayed"] == "true"
        assert resposta.headers["location"] == primeira.headers["location"]


async def test_chave_diferente_cria_job_novo(web: AsyncClient, jobs: InMemoryJobRepository) -> None:
    """CA-014.2 — a chave e do pedido, nao do site: outra chave e outro pedido.

    Com chave, a janela de 5 minutos da CA-014.1 nao se aplica: quem envia
    `Idempotency-Key` esta dizendo qual pedido e qual, e a dedup por tempo
    existe justamente para quem nao diz.
    """
    await web.post("/analyze", data={"url": SITE}, headers={"Idempotency-Key": "a"})
    await web.post("/analyze", data={"url": SITE}, headers={"Idempotency-Key": "b"})

    assert len(jobs.jobs) == 2


async def test_chave_de_job_excluido_e_liberada(
    web: AsyncClient,
    jobs: InMemoryJobRepository,
    idempotency: InMemoryIdempotencyKeys,
) -> None:
    """A chave nao pode apontar para sempre para um job que nao existe mais."""
    primeira = await web.post("/analyze", data={"url": SITE}, headers={"Idempotency-Key": "k"})
    job_id = primeira.headers["location"].split("/")[2]
    await jobs.delete(job_id)

    segunda = await web.post("/analyze", data={"url": SITE}, headers={"Idempotency-Key": "k"})

    assert segunda.status_code == 303
    assert "Idempotency-Replayed" not in segunda.headers
    assert segunda.headers["location"] != primeira.headers["location"]
    assert await idempotency.job_for("k", within_secs=3600) is not None


async def test_chave_longa_demais_e_recusada(web: AsyncClient, jobs: InMemoryJobRepository) -> None:
    """Truncar faria duas chaves diferentes virarem a mesma."""
    resposta = await web.post(
        "/analyze", data={"url": SITE}, headers={"Idempotency-Key": "x" * 256}
    )

    assert resposta.status_code == 400
    assert jobs.jobs == {}


async def test_url_invalida_com_chave_nao_grava_a_chave(
    web: AsyncClient, idempotency: InMemoryIdempotencyKeys
) -> None:
    """A validacao vem antes: chave nova com URL recusada continua livre."""
    resposta = await web.post(
        "/analyze", data={"url": "nao-e-url::"}, headers={"Idempotency-Key": "k"}
    )

    assert resposta.status_code == 400
    assert await idempotency.job_for("k", within_secs=3600) is None
