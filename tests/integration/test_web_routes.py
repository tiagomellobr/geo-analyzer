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
from pathlib import Path

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from geo_analyzer.domain.criteria.score import PROXY_LABEL
from geo_analyzer.domain.entities.criterion import CriterionName, CriterionResult
from geo_analyzer.domain.entities.job import Job, JobStatus
from geo_analyzer.domain.entities.page import Badge, Page
from geo_analyzer.domain.entities.skipped_url import SkippedUrl, SkipReason
from geo_analyzer.infrastructure.pdf import report as pdf_report
from geo_analyzer.infrastructure.pdf.cache import PdfCache
from geo_analyzer.interface.deps import (
    get_host_resolver,
    get_job_repository,
    get_page_repository,
    get_pdf_cache,
    get_queue_notifier,
    get_settings,
)
from geo_analyzer.main import create_app
from geo_analyzer.settings import Settings
from tests.builders import settings_with
from tests.doubles import InMemoryJobRepository, InMemoryPageRepository, StubResolver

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
def pdf_cache(tmp_path: Path) -> PdfCache:
    """Cache de PDF isolado por teste: nada vai para o temporario do sistema."""
    return PdfCache(tmp_path / "pdf-cache")


@pytest.fixture
def web_app(
    jobs: InMemoryJobRepository,
    pages: InMemoryPageRepository,
    queue: SpyQueue,
    pdf_cache: PdfCache,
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
    app.dependency_overrides[get_queue_notifier] = lambda: queue
    app.dependency_overrides[get_pdf_cache] = lambda: pdf_cache
    # resolver dublado por padrao: nenhum teste faz DNS de verdade
    app.dependency_overrides[get_host_resolver] = lambda: StubResolver()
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
    assert "SEO clássico (fora do GEO Score)" in corpo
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
    jobs: InMemoryJobRepository, pages: InMemoryPageRepository, queue: SpyQueue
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
    app.dependency_overrides[get_queue_notifier] = lambda: queue
    app.dependency_overrides[get_pdf_cache] = lambda: pdf_cache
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
