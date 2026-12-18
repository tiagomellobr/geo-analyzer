"""Rotas HTML (T-001.12, T-001.14 a T-001.16, T-001.18).

Rotas finas: validam entrada, chamam caso de uso ou query e renderizam. Nenhuma
regra de negocio vive aqui.

Sem autenticacao por desenho (premissa global 2): nao ha login, sessao nem
`user_id`. A protecao de exposicao e externa (proxy reverso, VPN, firewall) ou
pela `API_KEY`.
"""

from __future__ import annotations

import asyncio
import platform
import uuid
from collections.abc import Sequence
from datetime import UTC, datetime
from typing import Annotated
from urllib.parse import urlencode

from fastapi import APIRouter, Depends, Form, Header, HTTPException, Query, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response

from geo_analyzer.application.errors import (
    BenchmarkNotFound,
    JobAlreadyFinished,
    JobNotAwaitingSelection,
    JobNotFinished,
    JobNotFound,
    PageNotFound,
)
from geo_analyzer.application.queries.action_plan import build_action_plan
from geo_analyzer.application.queries.benchmark import GapAnalysis, host_label
from geo_analyzer.application.queries.dashboard import build_dashboard
from geo_analyzer.application.queries.history import build_history
from geo_analyzer.application.queries.select_pages import build_select_pages
from geo_analyzer.application.queries.simulation import SimulationReport, build_simulation_report
from geo_analyzer.application.queries.static_report import (
    STATUS_ORDER,
    build_static_report,
    status_of,
)
from geo_analyzer.application.queries.system_health import (
    FAILED_LIMIT,
    build_system_report,
    describe_llm,
)
from geo_analyzer.application.queries.worker_health import WorkerHealth, classify_worker
from geo_analyzer.application.use_cases.add_pages import AddPagesUseCase
from geo_analyzer.application.use_cases.benchmarks import (
    AddCompetitorUseCase,
    BuildBenchmarkReportUseCase,
    CreateBenchmarkUseCase,
    competitor_counts,
)
from geo_analyzer.application.use_cases.cancel_job import CancelJobUseCase
from geo_analyzer.application.use_cases.compare_jobs import CompareJobsUseCase, is_comparable
from geo_analyzer.application.use_cases.detect_regression import DetectRegressionUseCase
from geo_analyzer.application.use_cases.generate_rewrite import (
    GenerateRewriteUseCase,
    RewriteOutcome,
)
from geo_analyzer.application.use_cases.remove_page import RemovePagesUseCase
from geo_analyzer.application.use_cases.schedules import CreateScheduleUseCase
from geo_analyzer.application.use_cases.select_pages import SelectPagesUseCase
from geo_analyzer.application.use_cases.simulations import (
    AddVariantUseCase,
    ConfirmSimulationUseCase,
    CreateSimulationUseCase,
    SimulationNotFound,
    active_metrics,
)
from geo_analyzer.domain import url_policy
from geo_analyzer.domain.criteria.catalog import (
    PAPER_DELTA_SUM,
    antipattern_names,
    scored_names,
)
from geo_analyzer.domain.criteria.profiles import DEFAULT_PROFILE, available_profiles
from geo_analyzer.domain.entities.activity import ACTION_LABELS, ActivityAction, ActivityEntity
from geo_analyzer.domain.entities.annotation import PageNote, parse_status
from geo_analyzer.domain.entities.benchmark import Benchmark
from geo_analyzer.domain.entities.criterion import CriterionName
from geo_analyzer.domain.entities.job import Job, JobStatus
from geo_analyzer.domain.entities.page import Page
from geo_analyzer.domain.entities.schedule import Frequency, parse_frequency
from geo_analyzer.domain.entities.simulation import (
    MAX_COMPETITORS,
    MAX_SOURCES,
    NO_API_KEY_NOTICE,
    SUBJECTIVE_LABELS,
    SUBJECTIVE_SHORT_LABELS,
    WORD_COUNT_NOTE,
    Simulation,
    SimulationStatus,
    estimate_cost,
    honesty_notice,
)
from geo_analyzer.domain.entities.webhook import (
    DELIVERY_HISTORY,
    EVENT_LABELS,
    MAX_ATTEMPTS,
    SUBSCRIBABLE_EVENTS,
    Webhook,
    WebhookEvent,
    new_secret,
    parse_event,
)
from geo_analyzer.domain.errors import (
    CompetitorAlreadyExists,
    CompetitorIsReference,
    EmptySelection,
    InvalidSimulationSources,
    NoWebhookEvents,
    ScheduleAlreadyExists,
    SimulationNotConfirmed,
    SimulationUnavailable,
    UnknownFrequency,
    UnknownWebhookEvent,
    UrlPolicyError,
)
from geo_analyzer.domain.metrics.comparison import WITHIN_NOISE_LABEL, VariantLabel
from geo_analyzer.domain.ports.repositories import (
    JobRepository,
    PageRepository,
    RecommendationStatusRepository,
)
from geo_analyzer.domain.rank_advice import parse_rank, rank_options
from geo_analyzer.infrastructure.http.fetcher import HttpxHtmlFetcher
from geo_analyzer.infrastructure.pdf import benchmark as pdf_benchmark
from geo_analyzer.infrastructure.svg.sparkline import render_sparkline
from geo_analyzer.interface.deadline import within
from geo_analyzer.interface.deps import (
    ActivityLogDep,
    BenchmarkRepositoryDep,
    HostResolverDep,
    IdempotencyKeysDep,
    JobRepositoryDep,
    LlmGatewayDep,
    NoteRepositoryDep,
    PageRepositoryDep,
    PdfCacheDep,
    QueueNotifierDep,
    RecStatusRepositoryDep,
    RewriteRepositoryDep,
    RobotsPolicyDep,
    ScheduleRepositoryDep,
    SettingsDep,
    SimulationQueueDep,
    SimulationRepositoryDep,
    SystemStatsDep,
    WebhookDispatcherDep,
    WebhookRepositoryDep,
    WorkerHeartbeatsDep,
)
from geo_analyzer.interface.mcp.asgi import MCP_PATH
from geo_analyzer.interface.mcp.catalog import select_tools
from geo_analyzer.interface.secret_reveal import OneShotSecrets
from geo_analyzer.interface.templating import build_templates
from geo_analyzer.interface.url_check import validate_crawl_url
from geo_analyzer.settings import Settings
from geo_analyzer.version import app_version

WORKER_PROBE_TIMEOUT_SECS = 2.0


async def flag_missing_worker(
    request: Request, settings: SettingsDep, heartbeats: WorkerHeartbeatsDep
) -> None:
    """CA-005.3: sem worker embutido e sem heartbeat nos ultimos 60s, a UI avisa.

    O resultado vai em `request.state.worker_missing`, lido pelo `base.html`.
    Falha ao consultar nao vira aviso: banco fora e outro problema, com outra
    mensagem (`/healthz`), e a pagina nao pode cair por causa do banner.
    """
    request.state.worker_missing = False
    if settings.RUN_EMBEDDED_WORKER or heartbeats is None:
        return
    try:
        age = await within(heartbeats.seconds_since_last_beat(), seconds=WORKER_PROBE_TIMEOUT_SECS)
    except Exception:  # noqa: BLE001
        return
    request.state.worker_missing = classify_worker(age) is not WorkerHealth.OK


router = APIRouter(include_in_schema=False, dependencies=[Depends(flag_missing_worker)])
templates = build_templates()

RECENT_JOBS = 20

STEPS: tuple[tuple[str, str], ...] = (
    (JobStatus.DISCOVERING.value, "descobrindo"),
    (JobStatus.SELECTING.value, "selecionando"),
    (JobStatus.CRAWLING.value, "baixando"),
    (JobStatus.ANALYZING.value, "analisando"),
    (JobStatus.COMPLETED.value, "pronto"),
)
"""Os 5 passos da CA-006.5. `pending` nao e passo: o job ainda nao começou, e o
rótulo de status (`STATUS_LABELS`) é que diz que ele está na fila."""

STATUS_LABELS: dict[str, str] = {
    JobStatus.PENDING.value: "na fila",
    JobStatus.DISCOVERING.value: "descobrindo URLs",
    JobStatus.SELECTING.value: "aguardando seleção de páginas",
    JobStatus.QUEUED_DOMAIN_LIMIT.value: "na fila do domínio",
    JobStatus.CRAWLING.value: "baixando páginas",
    JobStatus.ANALYZING.value: "analisando",
    JobStatus.COMPLETED.value: "concluído",
    JobStatus.FAILED.value: "falhou",
    JobStatus.CANCELLED.value: "cancelado",
}
"""Rótulo legível de cada status, para a linha de texto da tela de progresso."""

BADGE_FILTER_LABELS: tuple[tuple[str, str], ...] = (
    ("all", "Todas"),
    ("green", "Bom"),
    ("yellow", "Regular"),
    ("red", "Ruim"),
    ("error", "Com erro"),
)

SORT_LABELS: tuple[tuple[str, str], ...] = (
    ("score_desc", "maior score"),
    ("score_asc", "menor score"),
    ("url", "URL"),
)

BLOCKED_URL_WARNING = (
    "A página não foi baixada para reescrita porque o endereço dela não passa "
    "mais na política de URL: {reason}"
)
"""CA-001.2 aplicada ao fetch da reescrita, que acontece muito depois da análise."""

HISTORY_LIMIT = 100
"""Execucoes mostradas no historico de um dominio (CA-007.1). Alem disso a
tabela deixa de ser legivel e a sparkline, de ter forma."""

FREQUENCY_LABELS: tuple[tuple[str, str], ...] = tuple(
    (item.value, item.label) for item in Frequency
)

ANALYZED_SITES_LIMIT = 50
"""Sites ja analisados oferecidos nas telas de benchmark (CA-009.1). Alem disso a
lista deixa de ser escolhivel e vira rolagem."""

SIMULATIONS_LIMIT = 50
"""Simulacoes no historico de `GET /simulations` (CA-022.9). Mesmo criterio do
`ANALYZED_SITES_LIMIT`: alem disso a tabela deixa de ser escaneavel."""

SIMULATION_STATUS_LABELS: dict[str, str] = {
    SimulationStatus.DRAFT.value: "aguardando confirmação de custo",
    SimulationStatus.PENDING.value: "na fila",
    SimulationStatus.RUNNING.value: "gerando respostas",
    SimulationStatus.COMPLETED.value: "concluída",
    SimulationStatus.FAILED.value: "falhou",
}
"""Rotulo legivel de cada status de simulacao, nas telas e no SSE (SPEC-022)."""

ACTIVITY_LIMIT = 200
"""Acoes listadas em `GET /activity` (CA-010.4). O log nao e paginado: ele
existe para lembrar o que foi feito nos ultimos dias, nao para auditoria."""

NOTE_MAX_CHARS = 4000
"""Tamanho maximo de uma anotacao (CA-010.1). O campo e texto livre, mas um
`POST` de megabytes nao e anotacao — e um jeito de encher o banco pela borda
que nao tem autenticacao (premissa global 2)."""

EMPTY_NOTE_ERROR = "A anotação não pode ficar vazia."
LONG_NOTE_ERROR = (
    f"A anotação passou de {NOTE_MAX_CHARS} caracteres. Encurte o texto ou divida em duas notas."
)
"""Recusar e melhor que truncar: cortar no limite devolveria a tela dizendo que
deu certo, com metade do que a pessoa escreveu jogada fora em silencio."""

DEDUP_WINDOW_SECS = 5 * 60
"""Janela da deduplicacao do `POST /analyze` (CA-014.1): 5 minutos.

Conta do *inicio* do job, nao do fim: o que a CA recusa e a segunda submissao do
mesmo formulario (duplo clique, F5, botao de voltar), e uma analise que ja
terminou dentro da janela nao impede reanalisar — ela saiu do filtro de ativos.
"""

DEDUP_NOTICE = "Uma análise recente já está em andamento para esse site."
"""Texto literal da CA-014.1, exibido na tela de progresso do job reaproveitado."""

CANCELLED_NOTICE = "Análise cancelada pelo usuário"
"""Texto literal da CA-013.3, no lugar do spinner da tela de progresso."""

NOTHING_TO_ADD = "Informe ao menos uma URL para adicionar."
"""Envio de inclusão manual sem nenhuma URL (CA-006.6)."""

NOTHING_TO_REMOVE = "Marque ao menos uma página para remover."
"""Envio de remoção sem nenhuma caixa marcada (CA-001.11)."""

PAGES_ALREADY_GONE = "Nenhuma das páginas marcadas está mais nesta análise — alguém já as removeu."
"""Lote inteiro já removido (outra aba, outro envio) — nada a fazer (CA-001.11)."""

IDEMPOTENCY_HEADER = "Idempotency-Key"
IDEMPOTENCY_REPLAYED_HEADER = "Idempotency-Replayed"
IDEMPOTENCY_WINDOW_SECS = 24 * 3600
"""Validade de uma `Idempotency-Key` (CA-014.2). A limpeza e da SPEC-021."""

IDEMPOTENCY_KEY_MAX_CHARS = 255
"""Tamanho da coluna. Chave maior e recusada, nao truncada: duas chaves
diferentes cortadas no mesmo prefixo virariam a mesma chave, e a segunda
requisicao receberia de volta o job da primeira."""

LONG_IDEMPOTENCY_KEY_ERROR = (
    f"O cabeçalho {IDEMPOTENCY_HEADER} passou de {IDEMPOTENCY_KEY_MAX_CHARS} caracteres."
)

EMPTY_EVENTS_ERROR = "Marque pelo menos um evento: um webhook sem evento nunca seria chamado."
DISPATCHER_OFFLINE_ERROR = (
    "O envio de webhooks não está montado neste processo; suba o app com o lifespan."
)
"""Só acontece sem o lifespan (teste): em produção o dispatcher nasce com o app."""

BENCHMARK_POLL_SECS = 5
"""Intervalo com que a tela do benchmark se atualiza enquanto ha job em andamento
(CA-009.2). Mais curto que isso so consulta o banco mais vezes: o passo de um
job e de segundos, nao de milissegundos."""


@router.get("/")
async def home(request: Request, jobs: JobRepositoryDep, settings: SettingsDep) -> HTMLResponse:
    """CA-001.10: as 20 analises mais recentes."""
    return templates.TemplateResponse(
        request,
        "index.html",
        {
            "jobs": await jobs.list_recent(limit=RECENT_JOBS),
            "profiles": available_profiles(),
            "current_profile": settings.WEIGHT_PROFILE,
        },
    )


@router.get("/sobre-o-score")
async def about_score(request: Request) -> HTMLResponse:
    """Explicacao linkada pelo rotulo de proxy (CA-001.5b)."""
    return templates.TemplateResponse(
        request, "about_score.html", {"paper_delta_sum": PAPER_DELTA_SUM}
    )


@router.post("/analyze", response_model=None)
async def analyze(
    request: Request,
    jobs: JobRepositoryDep,
    activity: ActivityLogDep,
    queue: QueueNotifierDep,
    settings: SettingsDep,
    resolver: HostResolverDep,
    idempotency: IdempotencyKeysDep,
    url: Annotated[str, Form()],
    weight_profile: Annotated[str, Form()] = DEFAULT_PROFILE,
    auto_select: Annotated[bool, Form()] = False,
    idempotency_key: Annotated[str | None, Header(alias=IDEMPOTENCY_HEADER)] = None,
) -> HTMLResponse | RedirectResponse:
    """Cria o job como `pending` e volta; quem o processa e o worker (CA-005.3).

    A checagem de SSRF da CA-001.2 acontece **aqui**, apos resolver o DNS: host
    privado, loopback, link-local ou que nao resolve devolve 400 e nenhum job e
    criado. A descoberta valida de novo, porque e ela que ve as URLs do sitemap.

    `auto_select=true` pula a tela de selecao (CA-006.4). A escolha vai gravada
    no job porque quem descobre e o worker, possivelmente em outro processo.

    Dois guardas impedem que o mesmo pedido vire dois jobs:

    - `Idempotency-Key` repetida nas ultimas 24h devolve o job daquela chave,
      com `Idempotency-Replayed: true` (CA-014.2). A validacao da URL acontece
      antes, para que uma chave nova com URL invalida nao fique gravada;
    - sem a chave, um job **ativo** para a mesma URL criado nos ultimos 5
      minutos e reaproveitado, com `?dedup=true` na tela de progresso
      (CA-014.1). A URL comparada e a normalizada, nao a digitada: `exemplo.com`
      e `https://exemplo.com/` sao a mesma analise.
    """
    profile = weight_profile if weight_profile in available_profiles() else DEFAULT_PROFILE
    chave = (idempotency_key or "").strip() or None
    if chave is not None and len(chave) > IDEMPOTENCY_KEY_MAX_CHARS:
        raise HTTPException(status_code=400, detail=LONG_IDEMPOTENCY_KEY_ERROR)

    try:
        normalized = await _validate(url, resolver=resolver, settings=settings)
    except UrlPolicyError as exc:
        return templates.TemplateResponse(
            request,
            "index.html",
            {
                "jobs": await jobs.list_recent(limit=RECENT_JOBS),
                "profiles": available_profiles(),
                "current_profile": settings.WEIGHT_PROFILE,
                "error": str(exc),
                "url": url,
                "auto_select": auto_select,
            },
            status_code=400,
        )

    if chave is not None and idempotency is not None:
        repetida = await _replayed_job(jobs, idempotency, chave)
        if repetida is not None:
            return _progress_redirect(repetida, replayed=True)
    elif (
        recente := await jobs.active_for_url(normalized, within_secs=DEDUP_WINDOW_SECS)
    ) is not None:
        # CA-014.1: nenhum job novo, nenhuma linha no log — nada aconteceu alem
        # de o usuario ter clicado duas vezes.
        return _progress_redirect(recente, dedup=True)

    job = await jobs.add(
        Job(
            id=str(uuid.uuid4()),
            url=normalized,
            status=JobStatus.PENDING,
            weight_profile=profile,
            auto_select=auto_select,
            created_at=datetime.now(UTC),
        )
    )
    if chave is not None and idempotency is not None:
        # Grava a chave depois do `add`: `remember` devolve o job que vale, que e
        # o de outra requisicao se ela gravou a mesma chave primeiro. Nesse caso
        # este job fica orfao na lista (criado e nunca processado seria pior:
        # dois jobs rodando o mesmo crawl), entao ele e removido antes de
        # redirecionar para o original.
        vencedor = await idempotency.remember(chave, job_id=job.id)
        if vencedor != job.id:
            await jobs.delete(job.id)
            original = await jobs.get(vencedor)
            if original is not None:
                return _progress_redirect(original, replayed=True)
    # CA-010.4: uma linha por analise criada. Registrado depois do `add`, nao
    # antes: um job que nao chegou a ser gravado nao aconteceu, e o log existe
    # para contar o que aconteceu.
    await _log_job_created(activity, job, origin="manual")
    if queue is not None:
        queue.notify()
    # Sem `replayed`: a chave foi usada agora pela primeira vez, e este job e
    # original. `Idempotency-Replayed: true` so sai na repeticao dela.
    return _progress_redirect(job)


@router.get("/jobs/{job_id}/progress")
async def progress(
    request: Request,
    job_id: str,
    jobs: JobRepositoryDep,
    dedup: Annotated[bool, Query()] = False,
) -> HTMLResponse:
    """Tela de acompanhamento. `?dedup=true` anuncia o reaproveitamento (CA-014.1)."""
    job = await _require_job(jobs, job_id)
    return templates.TemplateResponse(
        request,
        "progress.html",
        {
            "job": job,
            "steps": STEPS,
            "step_order": [step for step, _ in STEPS],
            "status_labels": STATUS_LABELS,
            "dedup_notice": DEDUP_NOTICE if dedup else None,
            "cancelled_notice": CANCELLED_NOTICE,
        },
    )


@router.get("/jobs/{job_id}/select-pages", response_model=None)
async def select_pages_form(
    request: Request,
    job_id: str,
    jobs: JobRepositoryDep,
    settings: SettingsDep,
) -> HTMLResponse | RedirectResponse:
    """CA-006.3: todas as URLs descobertas, com limite, contador e busca.

    Job que nao espera selecao nao tem tela: ou ja esta analisando, e o lugar e
    a tela de progresso, ou terminou, e o lugar e o resultado.
    """
    job = await _require_job(jobs, job_id)
    if not job.awaiting_selection:
        return _elsewhere(job)
    return templates.TemplateResponse(
        request,
        "select_pages.html",
        {
            "view": build_select_pages(
                job,
                await jobs.list_discovered(job_id),
                limit=settings.MAX_PAGES_PER_JOB,
            )
        },
    )


@router.post("/jobs/{job_id}/select-pages", response_model=None)
async def submit_pages(
    request: Request,
    job_id: str,
    jobs: JobRepositoryDep,
    queue: QueueNotifierDep,
    settings: SettingsDep,
    urls: Annotated[list[str] | None, Form()] = None,
) -> HTMLResponse | RedirectResponse:
    """CA-006.3: grava a selecao (truncada no limite) e enfileira a analise.

    Nenhuma caixa marcada nao envia o campo: ausente e vazio sao o mesmo erro.
    """
    chosen = urls or []
    use_case = SelectPagesUseCase(jobs=jobs, settings=settings)
    try:
        await use_case.execute(job_id, chosen)
    except JobNotFound as exc:
        raise HTTPException(status_code=404, detail="job nao encontrado") from exc
    except JobNotAwaitingSelection:
        return _elsewhere(await _require_job(jobs, job_id))
    except EmptySelection as exc:
        job = await _require_job(jobs, job_id)
        return templates.TemplateResponse(
            request,
            "select_pages.html",
            {
                "view": build_select_pages(
                    job,
                    await jobs.list_discovered(job_id),
                    limit=settings.MAX_PAGES_PER_JOB,
                    selected=chosen,
                    error=str(exc),
                )
            },
            status_code=400,
        )

    if queue is not None:
        queue.notify()
    return RedirectResponse(f"/jobs/{job_id}/progress", status_code=303)


@router.post("/jobs/{job_id}/add-pages", response_model=None)
async def add_pages(
    request: Request,
    job_id: str,
    jobs: JobRepositoryDep,
    resolver: HostResolverDep,
    robots: RobotsPolicyDep,
    settings: SettingsDep,
    manual_urls: Annotated[str, Form()] = "",
) -> HTMLResponse | RedirectResponse:
    """CA-006.6: acrescenta as URLs coladas a mao as paginas descobertas.

    Reexibe a propria tela de selecao, com as novas ja na lista e uma linha por
    URL recusada: o usuario corrige o que errou sem perder o que deu certo.
    Nenhuma URL entra sem passar pela politica de SSRF, pelo mesmo-site e pelo
    `robots.txt` — a validacao mora no use case, para que esta borda nao possa
    ser mais fraca que a descoberta.
    """
    use_case = AddPagesUseCase(jobs=jobs, resolver=resolver, robots=robots, settings=settings)
    try:
        result = await use_case.execute(job_id, [manual_urls])
    except JobNotFound as exc:
        raise HTTPException(status_code=404, detail="job nao encontrado") from exc
    except JobNotAwaitingSelection:
        return _elsewhere(await _require_job(jobs, job_id))

    job = await _require_job(jobs, job_id)
    return templates.TemplateResponse(
        request,
        "select_pages.html",
        {
            "view": build_select_pages(
                job,
                await jobs.list_discovered(job_id),
                limit=settings.MAX_PAGES_PER_JOB,
                added=result.added,
                rejected=result.rejected,
                error=NOTHING_TO_ADD if result.nothing_submitted else None,
            )
        },
        status_code=200 if result.added else 400,
    )


@router.get("/jobs/{job_id}")
async def dashboard(
    request: Request,
    job_id: str,
    jobs: JobRepositoryDep,
    pages: PageRepositoryDep,
    rec_status: RecStatusRepositoryDep,
    filter: Annotated[str, Query()] = "all",
    sort: Annotated[str, Query()] = "score_desc",
    page: Annotated[int, Query(ge=1)] = 1,
    removed: Annotated[int, Query(ge=0)] = 0,
) -> HTMLResponse:
    """CA-001.7. Contadores e top 5 vem da query, calculados antes do filtro.

    A execucao anterior e consultada aqui, e nao no template, porque e ela que
    decide se o botao "Comparar" da CA-007.2 existe. So job concluido tem
    anterior: num job em andamento a comparacao mostraria o site anterior
    inteiro como "removido", porque as paginas deste ainda nao existem.
    """
    return await _dashboard_response(
        request,
        await _require_job(jobs, job_id),
        jobs=jobs,
        pages=pages,
        rec_status=rec_status,
        badge_filter=filter,
        sort=sort,
        page=page,
        removed=removed,
    )


async def _dashboard_response(
    request: Request,
    job: Job,
    *,
    jobs: JobRepository,
    pages: PageRepository,
    rec_status: RecommendationStatusRepository,
    badge_filter: str,
    sort: str,
    page: int,
    removed: int = 0,
    remove_error: str | None = None,
    status_code: int = 200,
) -> HTMLResponse:
    """Monta a tela do job. Compartilhada pelo GET e pela remocao que volta com erro.

    Uma funcao so porque as duas precisam exatamente da mesma consulta: duplicar
    o `build_dashboard` deixaria a tela de erro sem os contadores, o top 5 ou o
    botao "Comparar" que o GET mostra.
    """
    comparison = CompareJobsUseCase(jobs=jobs, pages=pages)
    previous = await comparison.previous_of(job) if is_comparable(job) else None
    view = build_dashboard(
        job,
        await pages.list_for_job(job.id),
        badge_filter=badge_filter,
        sort=sort,
        page=page,
        skipped=await jobs.list_skipped(job.id),
        previous_job_id=previous.id if previous else None,
        rec_status_counts=await rec_status.counts_for_job(job.id),
    )
    return templates.TemplateResponse(
        request,
        "dashboard.html",
        {
            "view": view,
            "filters": BADGE_FILTER_LABELS,
            "sorts": SORT_LABELS,
            "status_order": STATUS_ORDER,
            "removed_count": max(0, removed),
            "remove_error": remove_error,
        },
        status_code=status_code,
    )


@router.post("/jobs/{job_id}/pages/delete", response_model=None)
async def delete_pages(
    request: Request,
    job_id: str,
    jobs: JobRepositoryDep,
    pages: PageRepositoryDep,
    rec_status: RecStatusRepositoryDep,
    activity: ActivityLogDep,
    pdf_cache: PdfCacheDep,
    settings: SettingsDep,
    page_ids: Annotated[list[str] | None, Form()] = None,
    filter: Annotated[str, Form()] = "all",
    sort: Annotated[str, Form()] = "score_desc",
    page: Annotated[int, Form()] = 1,
) -> HTMLResponse | RedirectResponse:
    """CA-001.11: remove do resultado as paginas marcadas, em definitivo.

    Em lote: a curadoria e feita olhando a tabela inteira, e uma remocao por vez
    custaria uma confirmacao e um recalculo por linha para chegar no mesmo
    lugar. Nenhuma caixa marcada nao envia o campo, e ai a tela volta com erro
    inline, como na selecao de paginas.

    Volta para o dashboard com o filtro, a ordenacao e a pagina da tabela que o
    usuario estava vendo: removida uma linha de um site de 200 paginas, cair na
    primeira pagina da lista sem filtro faria procurar tudo de novo.

    O PDF do job em cache e invalidado: um documento ja renderizado continuaria
    mostrando as paginas que acabaram de sair (CA-004.2).
    """
    chosen = page_ids or []
    use_case = RemovePagesUseCase(
        jobs=jobs,
        pages=pages,
        activity=activity,
        detect_regression=DetectRegressionUseCase(
            jobs=jobs, pages=pages, threshold=settings.REGRESSION_THRESHOLD
        ),
    )
    try:
        result = await use_case.execute(job_id, chosen)
    except JobNotFound as exc:
        raise HTTPException(status_code=404, detail="job nao encontrado") from exc
    except JobNotFinished as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except PageNotFound:
        job = await _require_job(jobs, job_id)
        return await _dashboard_response(
            request,
            job,
            jobs=jobs,
            pages=pages,
            rec_status=rec_status,
            badge_filter=filter,
            sort=sort,
            page=page,
            remove_error=NOTHING_TO_REMOVE if not chosen else PAGES_ALREADY_GONE,
            status_code=400,
        )

    await asyncio.to_thread(pdf_cache.invalidate, job_id)
    query = urlencode(
        {"filter": filter, "sort": sort, "page": max(1, page), "removed": result.count}
    )
    return RedirectResponse(f"/jobs/{job_id}?{query}", status_code=303)


@router.get("/jobs/{job_id}/pages/{page_id}")
async def page_detail(
    request: Request,
    job_id: str,
    page_id: str,
    jobs: JobRepositoryDep,
    pages: PageRepositoryDep,
    rewrites: RewriteRepositoryDep,
    notes: NoteRepositoryDep,
    rec_status: RecStatusRepositoryDep,
    llm: LlmGatewayDep,
) -> HTMLResponse:
    """CA-001.8: score por criterio, recomendacao e evidencias.

    A partir da Fase 8 a tela traz tambem o plano de acao da SPEC-008:
    recomendacoes priorizadas por impacto, score potencial estimado, aviso de
    posicao no ranking e as sugestoes de reescrita ja geradas.
    """
    job, found = await _require_page(jobs, pages, job_id, page_id)
    return await _render_page_detail(
        request,
        job=job,
        page=found,
        pages=pages,
        rewrites=rewrites,
        notes=notes,
        rec_status=rec_status,
        llm=llm,
    )


@router.post("/jobs/{job_id}/pages/{page_id}/rank", response_model=None)
async def set_page_rank(
    job_id: str,
    page_id: str,
    jobs: JobRepositoryDep,
    pages: PageRepositoryDep,
    current_rank: Annotated[str, Form()] = "",
) -> RedirectResponse:
    """CA-008.4: grava a posicao informada da pagina (1-5, ou desconhecida).

    Valor fora de 1-5 e vazio sao a mesma coisa: "nao informado". O campo e uma
    conveniencia para calibrar o aviso, nao um dado que valha recusar o POST.
    """
    await _require_page(jobs, pages, job_id, page_id)
    await pages.set_rank(page_id, parse_rank(current_rank))
    return RedirectResponse(f"/jobs/{job_id}/pages/{page_id}", status_code=303)


@router.post("/jobs/{job_id}/pages/{page_id}/rewrite", response_model=None)
async def rewrite_page(
    request: Request,
    job_id: str,
    page_id: str,
    jobs: JobRepositoryDep,
    pages: PageRepositoryDep,
    rewrites: RewriteRepositoryDep,
    notes: NoteRepositoryDep,
    rec_status: RecStatusRepositoryDep,
    llm: LlmGatewayDep,
    settings: SettingsDep,
    resolver: HostResolverDep,
    target: Annotated[str, Form()] = "",
) -> HTMLResponse:
    """CA-008.2: gera as sugestoes de reescrita da pagina, sob demanda.

    `target` vazio reescreve os criterios criticos de maior impacto; com um
    criterio, reescreve so aquele e preserva as sugestoes dos outros — e o que
    torna alcancavel "cada criterio GEO" sem gerar o plano inteiro de uma vez.

    Responde com a propria tela de detalhe reexibida, e nao com um 303: o
    resultado da geracao (sugestoes novas, ou o aviso de descarte da CA-008.5)
    precisa aparecer junto, e sem sessao nao ha onde guardar um aviso entre dois
    requests.

    Sem IA a resposta e 200 com o aviso, nao um erro: o botao ja chega
    desabilitado na tela, e um POST assim so acontece fora dela.
    """
    job, found = await _require_page(jobs, pages, job_id, page_id)

    try:
        chosen = _rewrite_target(target)
    except ValueError:
        raise HTTPException(status_code=400, detail="criterio desconhecido") from None

    # A pagina e baixada de novo aqui, e nao no momento da analise: a politica
    # de URL (CA-001.2) tem de valer tambem neste fetch. O endereco veio de uma
    # descoberta validada, mas isso pode ter sido ha meses — e o DNS do host
    # pode ter passado a apontar para um endereco privado desde entao.
    try:
        await _validate(found.url, resolver=resolver, settings=settings)
    except UrlPolicyError as exc:
        return await _render_page_detail(
            request,
            job=job,
            page=found,
            pages=pages,
            rewrites=rewrites,
            notes=notes,
            rec_status=rec_status,
            llm=llm,
            outcome=RewriteOutcome(warning=BLOCKED_URL_WARNING.format(reason=exc)),
        )

    fetcher = HttpxHtmlFetcher(settings)
    try:
        use_case = GenerateRewriteUseCase(llm=llm, fetcher=fetcher, suggestions=rewrites)
        outcome = await use_case.execute(
            found,
            await pages.results_for_page(page_id),
            profile=job.weight_profile,
            target=chosen,
        )
    finally:
        await fetcher.aclose()

    return await _render_page_detail(
        request,
        job=job,
        page=found,
        pages=pages,
        rewrites=rewrites,
        notes=notes,
        rec_status=rec_status,
        llm=llm,
        outcome=outcome,
    )


@router.get("/history")
async def history(
    request: Request,
    jobs: JobRepositoryDep,
    pages: PageRepositoryDep,
    url: Annotated[str, Query()],
) -> HTMLResponse:
    """CA-007.1: as execucoes do dominio, com delta e sparkline.

    A tela mostra as `HISTORY_LIMIT` mais recentes, nao a vida toda do site: um
    site reanalisado diariamente passa de mil execucoes em tres anos, e a tabela
    inteira nem caberia na pagina. A view sabe que bateu no teto e avisa.

    A URL e normalizada antes da consulta (o botao 📈 manda a do job, mas o
    endereco pode ser digitado) e **nao** passa pela checagem de SSRF: aqui
    nao sai requisicao nenhuma para o site, so uma leitura do banco.
    """
    from geo_analyzer.domain import url_policy

    try:
        site_url = url_policy.normalize_url(url)
    except UrlPolicyError:
        site_url = url

    found = list(await jobs.list_by_site(site_url, limit=HISTORY_LIMIT))
    view = build_history(
        site_url,
        found,
        await pages.average_scores([job.id for job in found]),
        limit=HISTORY_LIMIT,
    )
    return templates.TemplateResponse(
        request,
        "history.html",
        {"view": view, "sparkline": render_sparkline(view.scores)},
    )


@router.get("/jobs/{job_id}/compare")
async def compare(
    request: Request,
    job_id: str,
    jobs: JobRepositoryDep,
    pages: PageRepositoryDep,
) -> HTMLResponse:
    """CA-007.2: comparacao com a execucao `completed` imediatamente anterior.

    Sem execucao anterior a resposta e 200 com a tela explicando, nao 404: o
    job existe, e "ainda nao ha com que comparar" e uma informacao, nao um erro.
    """
    job = await _require_job(jobs, job_id)
    view = await CompareJobsUseCase(jobs=jobs, pages=pages).execute(job_id)
    return templates.TemplateResponse(request, "compare.html", {"view": view, "job": job})


@router.get("/schedules")
async def schedules_page(
    request: Request,
    schedules: ScheduleRepositoryDep,
    settings: SettingsDep,
) -> HTMLResponse:
    """CA-007.4: lista os agendamentos e o formulario de criacao."""
    return templates.TemplateResponse(
        request,
        "schedules.html",
        {
            "schedules": await schedules.list_all(),
            "frequencies": FREQUENCY_LABELS,
            "embedded_worker": settings.RUN_EMBEDDED_WORKER,
        },
    )


@router.post("/schedules", response_model=None)
async def create_schedule(
    request: Request,
    schedules: ScheduleRepositoryDep,
    activity: ActivityLogDep,
    settings: SettingsDep,
    resolver: HostResolverDep,
    url: Annotated[str, Form()],
    frequency: Annotated[str, Form()] = Frequency.WEEKLY.value,
) -> HTMLResponse | RedirectResponse:
    """CA-007.4: cria o agendamento de um site.

    A URL passa pela mesma checagem de SSRF da `POST /analyze`: o agendamento
    vai disparar um crawl sozinho, de madrugada, sem ninguem olhando — e a
    ultima hora de descobrir que o endereco e proibido.
    """
    try:
        normalized = await _validate(url, resolver=resolver, settings=settings)
        chosen = parse_frequency(frequency)
    except (UrlPolicyError, UnknownFrequency) as exc:
        return await _schedules_with_error(
            request, schedules, settings, str(exc), url=url, frequency=frequency
        )

    try:
        schedule = await CreateScheduleUseCase(schedules=schedules).execute(normalized, chosen)
    except ScheduleAlreadyExists as exc:
        return await _schedules_with_error(
            request, schedules, settings, str(exc), url=url, frequency=chosen.value
        )

    # CA-010.4: so o agendamento que de fato nasceu entra no log — o `POST`
    # recusado pela chave unica nao criou nada.
    await activity.record(
        ActivityAction.SCHEDULE_CREATED,
        ActivityEntity.SCHEDULE,
        schedule.id,
        details={"url": schedule.site_url, "frequency": schedule.frequency.value},
    )
    return RedirectResponse("/schedules", status_code=303)


@router.post("/schedules/{schedule_id}/delete")
async def delete_schedule(
    schedule_id: str,
    schedules: ScheduleRepositoryDep,
    activity: ActivityLogDep,
) -> RedirectResponse:
    """CA-007.4. Excluir o agendamento nao toca nos jobs que ele criou."""
    found = await schedules.get(schedule_id)
    if not await schedules.delete(schedule_id):
        raise HTTPException(status_code=404, detail="agendamento nao encontrado")
    await activity.record(
        ActivityAction.SCHEDULE_DELETED,
        ActivityEntity.SCHEDULE,
        schedule_id,
        details={"url": found.site_url if found else ""},
    )
    return RedirectResponse("/schedules", status_code=303)


@router.post("/schedules/{schedule_id}/toggle")
async def toggle_schedule(schedule_id: str, schedules: ScheduleRepositoryDep) -> RedirectResponse:
    """CA-007.4: pausa ou retoma o agendamento (`ScheduledAnalysis.toggled`)."""
    schedule = await schedules.get(schedule_id)
    if schedule is None:
        raise HTTPException(status_code=404, detail="agendamento nao encontrado")
    await schedules.save(schedule.toggled(now=datetime.now(UTC)))
    return RedirectResponse("/schedules", status_code=303)


@router.get("/benchmarks")
async def benchmarks_page(request: Request, benchmarks: BenchmarkRepositoryDep) -> HTMLResponse:
    """CA-009.1: todos os benchmarks, sem escopo de usuario ou organizacao."""
    found = list(await benchmarks.list_all())
    return templates.TemplateResponse(
        request,
        "benchmarks.html",
        {"benchmarks": found, "counts": await competitor_counts(benchmarks, found)},
    )


@router.get("/benchmarks/new")
async def new_benchmark_form(
    request: Request, jobs: JobRepositoryDep, url: Annotated[str, Query()] = ""
) -> HTMLResponse:
    """CA-009.3: o link do dashboard chega aqui com a referencia pre-populada.

    A tela tambem oferece os sites que **ja tem analise concluida**: montar um
    benchmark sobre o que ja foi analisado e o caso comum, e digitar a URL de
    novo so para o app descobrir que ja a conhece nao ajuda ninguem.
    """
    return templates.TemplateResponse(
        request,
        "benchmark_new.html",
        {
            "url": url,
            "name": host_label(url) if url else "",
            "analyzed_sites": await jobs.list_analyzed_sites(limit=ANALYZED_SITES_LIMIT),
        },
    )


@router.post("/benchmarks", response_model=None)
async def create_benchmark(
    request: Request,
    benchmarks: BenchmarkRepositoryDep,
    jobs: JobRepositoryDep,
    activity: ActivityLogDep,
    queue: QueueNotifierDep,
    settings: SettingsDep,
    resolver: HostResolverDep,
    url: Annotated[str, Form()],
    name: Annotated[str, Form()] = "",
    reanalyze: Annotated[bool, Form()] = False,
) -> HTMLResponse | RedirectResponse:
    """CA-009.1: cria o benchmark reaproveitando a analise do site, se houver uma.

    Sem analise concluida — ou com `reanalyze=true` — enfileira uma.

    A URL passa pela checagem de SSRF da CA-001.2 pela mesma razao do
    `POST /schedules`: a criacao pode disparar um crawl, e e aqui que da para
    recusar o endereco antes de qualquer requisicao sair.
    """
    try:
        normalized = await _validate(url, resolver=resolver, settings=settings)
    except UrlPolicyError as exc:
        return templates.TemplateResponse(
            request,
            "benchmark_new.html",
            {
                "url": url,
                "name": name,
                "reanalyze": reanalyze,
                "analyzed_sites": await jobs.list_analyzed_sites(limit=ANALYZED_SITES_LIMIT),
                "error": str(exc),
            },
            status_code=400,
        )

    use_case = CreateBenchmarkUseCase(
        benchmarks=benchmarks, jobs=jobs, weight_profile=settings.WEIGHT_PROFILE
    )
    benchmark, job = await use_case.execute(name.strip(), normalized, reanalyze=reanalyze)
    if job is not None:
        await _log_job_created(activity, job, origin="benchmark")
        if queue is not None:
            queue.notify()
    return RedirectResponse(f"/benchmarks/{benchmark.id}", status_code=303)


@router.get("/benchmarks/{benchmark_id}")
async def benchmark_report(
    request: Request,
    benchmark_id: str,
    benchmarks: BenchmarkRepositoryDep,
    jobs: JobRepositoryDep,
    pages: PageRepositoryDep,
) -> HTMLResponse:
    """CA-009.2 e CA-009.3: tabela comparativa, gaps, oportunidades e vantagens."""
    return templates.TemplateResponse(
        request,
        "benchmark_report.html",
        await _benchmark_context(benchmarks, jobs, pages, benchmark_id),
    )


@router.post("/benchmarks/{benchmark_id}/competitors", response_model=None)
async def add_competitor(
    request: Request,
    benchmark_id: str,
    benchmarks: BenchmarkRepositoryDep,
    jobs: JobRepositoryDep,
    pages: PageRepositoryDep,
    activity: ActivityLogDep,
    queue: QueueNotifierDep,
    settings: SettingsDep,
    resolver: HostResolverDep,
    url: Annotated[str, Form()],
    reanalyze: Annotated[bool, Form()] = False,
) -> HTMLResponse | RedirectResponse:
    """CA-009.1: cadastra o concorrente reaproveitando a analise dele, se houver.

    Site sem analise concluida — ou `reanalyze=true` — entra com uma analise
    enfileirada em background.
    """
    try:
        normalized = await _validate(url, resolver=resolver, settings=settings)
    except UrlPolicyError as exc:
        return await _report_with_error(
            request, benchmarks, jobs, pages, benchmark_id, str(exc), url=url
        )

    use_case = AddCompetitorUseCase(
        benchmarks=benchmarks, jobs=jobs, weight_profile=settings.WEIGHT_PROFILE
    )
    try:
        _, job = await use_case.execute(benchmark_id, normalized, reanalyze=reanalyze)
    except BenchmarkNotFound as exc:
        raise HTTPException(status_code=404, detail="benchmark nao encontrado") from exc
    except (CompetitorAlreadyExists, CompetitorIsReference) as exc:
        return await _report_with_error(
            request, benchmarks, jobs, pages, benchmark_id, str(exc), url=url
        )

    # So acorda o worker quando ha o que processar: com a analise reaproveitada
    # nenhum job entrou na fila — e tambem nao ha job novo a registrar.
    if job is not None:
        await _log_job_created(activity, job, origin="benchmark")
        if queue is not None:
            queue.notify()
    return RedirectResponse(f"/benchmarks/{benchmark_id}", status_code=303)


@router.post("/benchmarks/{benchmark_id}/competitors/{competitor_id}/delete")
async def delete_competitor(
    benchmark_id: str,
    competitor_id: str,
    benchmarks: BenchmarkRepositoryDep,
) -> RedirectResponse:
    """CA-009.1. Excluir o concorrente nao toca no job que analisou o site dele.

    O job continua na lista de analises, como qualquer outro: ele e uma analise
    de verdade, e o usuario pode te-lo aberto em outra aba.
    """
    if not await benchmarks.delete_competitor(benchmark_id, competitor_id):
        raise HTTPException(status_code=404, detail="concorrente nao encontrado")
    return RedirectResponse(f"/benchmarks/{benchmark_id}", status_code=303)


@router.post("/benchmarks/{benchmark_id}/delete")
async def delete_benchmark(
    benchmark_id: str, benchmarks: BenchmarkRepositoryDep
) -> RedirectResponse:
    """CA-009.1: exclusao em cascata; os concorrentes caem com o benchmark."""
    if not await benchmarks.delete(benchmark_id):
        raise HTTPException(status_code=404, detail="benchmark nao encontrado")
    return RedirectResponse("/benchmarks", status_code=303)


@router.get("/benchmarks/{benchmark_id}/export")
async def export_benchmark(
    benchmark_id: str,
    benchmarks: BenchmarkRepositoryDep,
    jobs: JobRepositoryDep,
    pages: PageRepositoryDep,
    activity: ActivityLogDep,
) -> Response:
    """CA-009.4: PDF com capa, tabela comparativa e analise de gaps.

    Sempre disponivel, sem verificacao de plano (premissa global 2: nao ha
    planos). **Sem cache**, ao contrario do PDF de job (CA-004.2): o conteudo do
    benchmark muda a cada concorrente cadastrado e a cada analise que termina, e
    o cache e chaveado e invalidado por `job_id`, que aqui nao identifica o
    documento.
    """
    benchmark, analysis = await _report(benchmarks, jobs, pages, benchmark_id)
    body = await asyncio.to_thread(
        pdf_benchmark.render_benchmark_report, benchmark, analysis, datetime.now(UTC)
    )
    # CA-010.4: exportacao entra no log, aqui como no export de job.
    await activity.record(
        ActivityAction.EXPORTED,
        ActivityEntity.BENCHMARK,
        benchmark_id,
        details={"format": "pdf", "name": benchmark.name},
    )
    return Response(
        content=body,
        media_type="application/pdf",
        headers={
            "Content-Disposition": (
                f'attachment; filename="geo-analyzer-benchmark-{benchmark_id}.pdf"'
            )
        },
    )


@router.post("/jobs/{job_id}/cancel", response_model=None)
async def cancel_job(job_id: str, jobs: JobRepositoryDep) -> RedirectResponse:
    """CA-013.1: cancela o job ativo e volta para o dashboard dele.

    Volta para o dashboard, e nao para a tela de progresso: o job parou, e o que
    interessa a partir dai e o que ele chegou a analisar antes de parar
    (CA-013.2). Job ja terminado devolve 400 — o botao nem aparece nesse caso, e
    um `POST` fora de hora nao pode reescrever `cancelled_at` de um job que
    concluiu.
    """
    try:
        await CancelJobUseCase(jobs=jobs).execute(job_id)
    except JobNotFound as exc:
        raise HTTPException(status_code=404, detail="job nao encontrado") from exc
    except JobAlreadyFinished as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return RedirectResponse(f"/jobs/{job_id}", status_code=303)


@router.post("/jobs/{job_id}/delete")
async def delete_job(
    job_id: str,
    jobs: JobRepositoryDep,
    activity: ActivityLogDep,
    pdf_cache: PdfCacheDep,
) -> RedirectResponse:
    """CA-001.10: exclusao em cascata; paginas e criterios caem com o job.

    Os PDFs do job em cache (CA-004.2) saem junto: dado de job excluido nao
    fica no disco esperando a poda.
    """
    # A URL e lida **antes** da exclusao: depois nao existe mais de onde
    # tira-la, e "análise excluída" sem dizer de qual site nao ajuda ninguem.
    # A linha do log sobrevive ao job de proposito (`activity_log` nao tem FK).
    found = await jobs.get(job_id)
    if not await jobs.delete(job_id):
        raise HTTPException(status_code=404, detail="job nao encontrado")
    await activity.record(
        ActivityAction.JOB_DELETED,
        ActivityEntity.JOB,
        job_id,
        details={"url": found.url if found else ""},
    )
    await asyncio.to_thread(pdf_cache.invalidate, job_id)
    return RedirectResponse("/", status_code=303)


# ------------------------------------------------------- SPEC-010: Fase 10


@router.get("/jobs/{job_id}/pages/{page_id}/notes")
async def page_notes(
    request: Request,
    job_id: str,
    page_id: str,
    jobs: JobRepositoryDep,
    pages: PageRepositoryDep,
    notes: NoteRepositoryDep,
) -> HTMLResponse:
    """CA-010.1: as anotacoes da pagina em ordem cronologica, com o formulario.

    Tela propria alem do bloco no detalhe da pagina: anotar e reler o historico
    de uma pagina e um trabalho em si, e no detalhe o bloco divide espaco com o
    plano de acao inteiro.
    """
    job, found = await _require_page(jobs, pages, job_id, page_id)
    return templates.TemplateResponse(
        request,
        "page_notes.html",
        {
            "job": job,
            "page": found,
            "notes": await notes.list_for_page(page_id),
            "back": "notes",
        },
    )


@router.post("/jobs/{job_id}/pages/{page_id}/notes", response_model=None)
async def add_page_note(
    request: Request,
    job_id: str,
    page_id: str,
    jobs: JobRepositoryDep,
    pages: PageRepositoryDep,
    notes: NoteRepositoryDep,
    rewrites: RewriteRepositoryDep,
    rec_status: RecStatusRepositoryDep,
    llm: LlmGatewayDep,
    body: Annotated[str, Form()] = "",
    back: Annotated[str, Form()] = "detail",
) -> HTMLResponse | RedirectResponse:
    """CA-010.1: grava a anotacao e volta para a tela de onde ela veio.

    Nota vazia (ou so espaco) e 400 com a tela reexibida, nao um registro em
    branco: uma linha vazia na lista cronologica nao informa nada e ainda
    empurra as outras para baixo.

    **A tela reexibida e aquela de onde o formulario veio**, pelo mesmo mapa
    fechado do redirecionamento: quem escreveu a nota no detalhe da pagina nao
    pode receber de volta uma tela diferente da que enviou, com o plano de acao
    sumido e o erro no lugar dele.

    Nota acima de `NOTE_MAX_CHARS` tambem e 400, e nao um corte silencioso no
    limite: truncar devolveria a tela dizendo que deu certo, com metade do
    texto jogada fora sem avisar ninguem.
    """
    job, found = await _require_page(jobs, pages, job_id, page_id)
    texto = body.strip()
    erro = _note_problem(texto)
    if erro is not None:
        if back == "notes":
            return templates.TemplateResponse(
                request,
                "page_notes.html",
                {
                    "job": job,
                    "page": found,
                    "notes": await notes.list_for_page(page_id),
                    "back": back,
                    "error": erro,
                },
                status_code=400,
            )
        return await _render_page_detail(
            request,
            job=job,
            page=found,
            pages=pages,
            rewrites=rewrites,
            notes=notes,
            rec_status=rec_status,
            llm=llm,
            note_error=erro,
            status_code=400,
        )

    await notes.add(PageNote(id=str(uuid.uuid4()), page_id=page_id, body=texto))
    return _back_to_page(job_id, page_id, back)


@router.post("/jobs/{job_id}/pages/{page_id}/notes/{note_id}/delete", response_model=None)
async def delete_page_note(
    job_id: str,
    page_id: str,
    note_id: str,
    jobs: JobRepositoryDep,
    pages: PageRepositoryDep,
    notes: NoteRepositoryDep,
    back: Annotated[str, Form()] = "detail",
) -> RedirectResponse:
    """CA-010.1: remove a anotacao **daquela** pagina."""
    await _require_page(jobs, pages, job_id, page_id)
    if not await notes.delete(page_id, note_id):
        raise HTTPException(status_code=404, detail="anotacao nao encontrada")
    return _back_to_page(job_id, page_id, back)


@router.post("/jobs/{job_id}/pages/{page_id}/rec-status", response_model=None)
async def set_rec_status(
    job_id: str,
    page_id: str,
    jobs: JobRepositoryDep,
    pages: PageRepositoryDep,
    rec_status: RecStatusRepositoryDep,
    activity: ActivityLogDep,
    criterion: Annotated[str, Form()],
    status: Annotated[str, Form()],
    back: Annotated[str, Form()] = "detail",
) -> RedirectResponse:
    """CA-010.2: grava o status operacional de `(page_id, criterion)`.

    Criterio ou status desconhecido e 400, nao um default silencioso: os dois
    campos vem de `select` fechados, entao so chegam errados por formulario
    montado a mao — e cair no default apagaria uma marca de "concluída" sem
    dizer nada a quem a tinha posto.
    """
    _, found = await _require_page(jobs, pages, job_id, page_id)
    try:
        chosen = CriterionName(criterion.strip())
        novo = parse_status(status)
    except ValueError:
        raise HTTPException(status_code=400, detail="critério ou status desconhecido") from None

    # O status atual e lido antes da gravacao porque a CA-010.4 registra
    # **alteracao** de status: um `POST` que reenvia o valor que ja estava la
    # (duplo clique, F5 na tela) nao mudou nada, e uma linha de log para ele
    # empurraria para fora da lista das ultimas 200 as acoes que mudaram algo.
    anterior = status_of(await rec_status.for_page(page_id), chosen)
    await rec_status.set_status(page_id, chosen, novo)
    if novo is not anterior:
        # O criterio e o valor novo vao nos detalhes: sem eles a lista diria so
        # "status alterado" e nao serviria para lembrar o que foi feito.
        await activity.record(
            ActivityAction.REC_STATUS_CHANGED,
            ActivityEntity.PAGE,
            page_id,
            details={
                "job_id": job_id,
                "criterion": chosen.value,
                "status": novo.value,
                "previous": anterior.value,
                "url": found.url,
            },
        )
    return _back_to_page(job_id, page_id, back, anchor="#action-plan")


@router.get("/jobs/{job_id}/report", response_model=None)
async def static_report(
    request: Request,
    job_id: str,
    jobs: JobRepositoryDep,
    pages: PageRepositoryDep,
    notes: NoteRepositoryDep,
    rec_status: RecStatusRepositoryDep,
    activity: ActivityLogDep,
    download: Annotated[bool, Query()] = False,
) -> HTMLResponse | Response:
    """CA-010.3: o relatorio completo em uma pagina, ou como arquivo.

    `?download=1` devolve **HTML autocontido** — CSS embutido, sem CDN e sem
    JS —, para arquivar ou mandar por e-mail. Nao existe link publico nem token
    de compartilhamento: o compartilhamento e por arquivo, nao por URL deste
    servidor, que nao tem autenticacao nenhuma (premissa global 2).
    """
    job = await _require_job(jobs, job_id)
    found = list(await pages.list_for_job(job_id))
    view = build_static_report(
        job,
        found,
        await pages.results_for_job(job_id),
        generated_at=datetime.now(UTC),
        notes=await notes.list_for_job(job_id),
        statuses=await rec_status.for_job(job_id),
        skipped=await jobs.list_skipped(job_id),
    )
    context = {"view": view, "status_order": STATUS_ORDER}

    if not download:
        return templates.TemplateResponse(request, "report.html", context)

    # CA-010.4: baixar o arquivo e uma exportacao, e entra no log como as
    # outras. Abrir o relatorio na tela nao entra: ler a propria analise no app
    # nao e uma acao sobre ela, e um registro por carga de pagina afogaria a
    # lista das ultimas 200.
    await activity.record(
        ActivityAction.EXPORTED,
        ActivityEntity.JOB,
        job_id,
        details={"format": "html", "url": job.url},
    )
    body = templates.get_template("report_standalone.html").render({**context, "request": request})
    return Response(
        content=body,
        media_type="text/html; charset=utf-8",
        headers={
            "Content-Disposition": f'attachment; filename="geo-analyzer-relatorio-{job_id}.html"'
        },
    )


@router.get("/system")
async def system_page(
    request: Request, settings: SettingsDep, stats: SystemStatsDep
) -> HTMLResponse:
    """Painel de saude local (CA-020.1 a CA-020.5).

    Sem controle de acesso proprio, como toda rota do app: a protecao e a da
    rede (CA-005.8). O que a pagina mostra ja esta no `/healthz` e nos logs; o
    que ela acrescenta e nao precisar abrir nem um nem outro.
    """
    check = getattr(request.app.state, "model_check", None)
    report = await build_system_report(
        stats,
        llm=describe_llm(
            configured=settings.llm_enabled,
            model=getattr(check, "model", settings.OPENROUTER_MODEL),
            available=getattr(check, "available", None),
            checked=bool(getattr(check, "checked", False)),
        ),
        app_version=app_version(),
        python_version=platform.python_version(),
        # CA-020.5: `masked()` e a mesma funcao que o log de subida usa; a tela
        # nao tem uma segunda lista de "o que e segredo".
        config=settings.masked(),
    )
    return templates.TemplateResponse(
        request,
        "system.html",
        {
            "report": report,
            "failed_limit": FAILED_LIMIT,
            # CA-023.2/CA-023.8: o painel diz se o `/mcp` esta no ar e, quando
            # nao esta, por que — o motivo so existia no log da subida, que e
            # onde ninguem olha depois de a aplicacao ja estar rodando.
            "mcp": _mcp_panel(settings),
        },
    )


def _mcp_panel(settings: Settings) -> dict[str, object]:
    """Estado do transporte HTTP do MCP, para o painel de saude.

    Le o catalogo e nao o servidor montado: a pagina responde tambem no processo
    que subiu sem lifespan (teste) e diz o que *estaria* exposto, que e a
    pergunta de quem esta configurando o cliente.
    """
    enabled = settings.mcp_http_enabled
    specs = (
        select_tools(settings.mcp_tool_names, allow_simulation=settings.MCP_ALLOW_SIMULATION)
        if enabled
        else ()
    )
    return {
        "enabled": enabled,
        "reason": settings.mcp_disabled_reason,
        "path": MCP_PATH,
        "tools": [spec.name for spec in specs],
        "key_required": settings.mcp_key_required,
        "rate_limit": settings.MCP_RATE_LIMIT,
        "simulation": settings.MCP_ALLOW_SIMULATION,
    }


@router.get("/activity")
async def activity_page(request: Request, activity: ActivityLogDep) -> HTMLResponse:
    """CA-010.4: as ultimas 200 acoes, com data e hora.

    Sem coluna de autor: ha um unico operador (premissa global 2), e uma coluna
    sempre igual so mentiria sobre o que o sistema sabe.
    """
    return templates.TemplateResponse(
        request,
        "activity.html",
        {
            "entries": await activity.list_recent(limit=ACTIVITY_LIMIT),
            "limit": ACTIVITY_LIMIT,
            "action_labels": ACTION_LABELS,
        },
    )


# ----------------------------------------------------------------- internals


async def _log_job_created(activity: ActivityLogDep, job: Job, *, origin: str) -> None:
    """Uma linha de "análise criada" (CA-010.4), seja qual for a tela que a pediu.

    `origin` distingue o clique em "Analisar" do job que o benchmark enfileirou
    sozinho: na lista os dois sao analises criadas, mas so o segundo aparece
    sem ninguem ter digitado aquela URL.
    """
    await activity.record(
        ActivityAction.JOB_CREATED,
        ActivityEntity.JOB,
        job.id,
        details={"url": job.url, "weight_profile": job.weight_profile, "origin": origin},
    )


def _progress_redirect(
    job: Job, *, dedup: bool = False, replayed: bool = False
) -> RedirectResponse:
    """Manda para a tela de progresso do job, marcando por que ele e esse.

    `dedup=true` faz a tela exibir o aviso da CA-014.1; o header da CA-014.2 vai
    na resposta para quem chamou por script — o navegador segue o redirect e
    nunca o le, mas e nele que a repeticao da chave e verificavel.
    """
    destino = f"/jobs/{job.id}/progress"
    if dedup:
        destino = f"{destino}?dedup=true"
    headers = {IDEMPOTENCY_REPLAYED_HEADER: "true"} if replayed else None
    return RedirectResponse(destino, status_code=303, headers=headers)


async def _replayed_job(
    jobs: JobRepositoryDep, idempotency: IdempotencyKeysDep, key: str
) -> Job | None:
    """O job daquela `Idempotency-Key`, se ela vale e o job ainda existe.

    Chave que aponta para um job excluido e liberada: nao ha "job original" para
    devolver, e mante-la faria toda repeticao dela apontar para um job que nao
    existe mais.
    """
    if idempotency is None:
        return None
    job_id = await idempotency.job_for(key, within_secs=IDEMPOTENCY_WINDOW_SECS)
    if job_id is None:
        return None
    job = await jobs.get(job_id)
    if job is None:
        await idempotency.forget(key)
        return None
    return job


def _note_problem(texto: str) -> str | None:
    """Por que esta anotacao nao pode ser gravada, ou None quando pode (CA-010.1)."""
    if not texto:
        return EMPTY_NOTE_ERROR
    if len(texto) > NOTE_MAX_CHARS:
        return LONG_NOTE_ERROR
    return None


def _back_to_page(
    job_id: str, page_id: str, back: str, *, anchor: str = "#notes"
) -> RedirectResponse:
    """Para onde voltar depois de um POST de anotacao ou de status.

    O formulario diz de qual das duas telas veio (`notes` ou `detail`) e o
    destino sai deste mapa fechado, nunca da string recebida: montar o caminho
    com o valor do campo seria um redirecionamento aberto na unica borda do app
    que nao tem autenticacao.
    """
    if back == "notes":
        return RedirectResponse(f"/jobs/{job_id}/pages/{page_id}/notes", status_code=303)
    return RedirectResponse(f"/jobs/{job_id}/pages/{page_id}{anchor}", status_code=303)


async def _validate(raw: str, *, resolver: HostResolverDep, settings: SettingsDep) -> str:
    """Normaliza, resolve o host e aplica a politica de URL do dominio.

    Levanta `UrlPolicyError` — a rota traduz em 400 com a mensagem do dominio. A
    regra mora em `interface.url_check`, compartilhada com a API local
    (CA-015.2): as duas bordas tem de recusar exatamente as mesmas URLs.
    """
    return await validate_crawl_url(
        raw, resolver=resolver, allow_private_hosts=settings.ALLOW_PRIVATE_HOSTS
    )


async def _benchmark_context(
    benchmarks: BenchmarkRepositoryDep,
    jobs: JobRepositoryDep,
    pages: PageRepositoryDep,
    benchmark_id: str,
) -> dict[str, object]:
    """Contexto da tela do benchmark, usado pelo GET e pela reexibicao com erro.

    `analyzed_sites` traz os sites com analise concluida que ainda **nao** estao
    neste benchmark: oferecer a referencia ou um concorrente ja cadastrado seria
    oferecer um clique que so pode dar erro.
    """
    benchmark, analysis = await _report(benchmarks, jobs, pages, benchmark_id)
    presentes = {benchmark.reference_url, *(item.url for item in analysis.competitors)}
    return {
        "benchmark": benchmark,
        "view": analysis,
        "poll_secs": BENCHMARK_POLL_SECS,
        "status_labels": STATUS_LABELS,
        "analyzed_sites": [
            site
            for site in await jobs.list_analyzed_sites(limit=ANALYZED_SITES_LIMIT)
            if site.url not in presentes
        ],
    }


async def _report(
    benchmarks: BenchmarkRepositoryDep,
    jobs: JobRepositoryDep,
    pages: PageRepositoryDep,
    benchmark_id: str,
) -> tuple[Benchmark, GapAnalysis]:
    """O benchmark e a comparacao dele, ou 404."""
    use_case = BuildBenchmarkReportUseCase(benchmarks=benchmarks, jobs=jobs, pages=pages)
    try:
        return await use_case.execute(benchmark_id)
    except BenchmarkNotFound as exc:
        raise HTTPException(status_code=404, detail="benchmark nao encontrado") from exc


async def _report_with_error(
    request: Request,
    benchmarks: BenchmarkRepositoryDep,
    jobs: JobRepositoryDep,
    pages: PageRepositoryDep,
    benchmark_id: str,
    error: str,
    *,
    url: str,
) -> HTMLResponse:
    """Reexibe a tela do benchmark com a mensagem inline e 400.

    Devolve a URL digitada: quem errou o endereco do concorrente nao tem por que
    digita-lo de novo inteiro.
    """
    context = await _benchmark_context(benchmarks, jobs, pages, benchmark_id)
    return templates.TemplateResponse(
        request,
        "benchmark_report.html",
        {**context, "error": error, "url": url},
        status_code=400,
    )


async def _schedules_with_error(
    request: Request,
    schedules: ScheduleRepositoryDep,
    settings: SettingsDep,
    error: str,
    *,
    url: str,
    frequency: str,
) -> HTMLResponse:
    """Reexibe a tela de agendamentos com a mensagem inline e 400.

    Devolve a URL **e** a periodicidade escolhidas: quem errou o endereco nao
    tem por que reescolher "mensal" no `select`.
    """
    return templates.TemplateResponse(
        request,
        "schedules.html",
        {
            "schedules": await schedules.list_all(),
            "frequencies": FREQUENCY_LABELS,
            "embedded_worker": settings.RUN_EMBEDDED_WORKER,
            "error": error,
            "url": url,
            "frequency": frequency,
        },
        status_code=400,
    )


async def _render_page_detail(
    request: Request,
    *,
    job: Job,
    page: Page,
    pages: PageRepositoryDep,
    rewrites: RewriteRepositoryDep,
    notes: NoteRepositoryDep,
    rec_status: RecStatusRepositoryDep,
    llm: LlmGatewayDep,
    outcome: RewriteOutcome | None = None,
    note_error: str | None = None,
    status_code: int = 200,
) -> HTMLResponse:
    """Desenha o detalhe da pagina. Usada pelo GET e pelo POST de reescrita.

    As sugestoes sao sempre lidas do repositorio, inclusive logo apos a
    geracao: uma geracao que nao chegou a rodar (sem chave, pagina fora do ar)
    nao substituiu nada, e mostrar o resultado vazio dela esconderia da tela
    sugestoes que continuam gravadas.
    """
    results = await pages.results_for_page(page.id)
    stored = await rewrites.list_for_page(page.id)
    groups = (
        ("Critérios do estudo GEO", [results[n] for n in scored_names() if n in results]),
        ("Anti-padrão", [results[n] for n in antipattern_names() if n in results]),
    )
    view = build_action_plan(
        page,
        results,
        profile=job.weight_profile,
        suggestions=stored,
        llm_enabled=llm is not None and llm.enabled,
    )
    statuses = await rec_status.for_page(page.id)
    return templates.TemplateResponse(
        request,
        "page_detail.html",
        {
            "job": job,
            "page": page,
            "groups": groups,
            "view": view,
            "outcome": outcome,
            "rank_options": rank_options(),
            "notes": await notes.list_for_page(page.id),
            "status_of": lambda name: status_of(statuses, name),
            "status_order": STATUS_ORDER,
            "back": "detail",
            "error": note_error,
        },
        status_code=status_code,
    )


async def _require_page(
    jobs: JobRepositoryDep,
    pages: PageRepositoryDep,
    job_id: str,
    page_id: str,
) -> tuple[Job, Page]:
    """O job e a pagina, ou 404. A pagina precisa ser **daquele** job."""
    job = await _require_job(jobs, job_id)
    found = await pages.get(page_id)
    if found is None or found.job_id != job_id:
        raise HTTPException(status_code=404, detail="pagina nao encontrada")
    return job, found


def _rewrite_target(raw: str) -> CriterionName | None:
    """Le o criterio pedido no formulario. Vazio = os criticos de maior impacto.

    Nome que nao existe no catalogo levanta `ValueError`, e a rota traduz em
    400: ele so chega aqui por POST montado a mao, e silenciar isso mandaria o
    usuario de volta a uma tela que nao explica nada.
    """
    if not raw.strip():
        return None
    return CriterionName(raw.strip())


def _elsewhere(job: Job) -> RedirectResponse:
    """Para onde mandar quem pediu a selecao de um job que nao a espera."""
    destination = f"/jobs/{job.id}" if job.status.is_terminal else f"/jobs/{job.id}/progress"
    return RedirectResponse(destination, status_code=303)


async def _require_job(jobs: JobRepositoryDep, job_id: str) -> Job:
    job = await jobs.get(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="job nao encontrado")
    return job


# ------------------------------------------------------- SPEC-016: webhooks


@router.get("/settings/webhooks")
async def webhooks_page(
    request: Request,
    webhooks: WebhookRepositoryDep,
    settings: SettingsDep,
) -> HTMLResponse:
    """CA-016.1: lista os webhooks e o formulario de cadastro.

    O segredo recem-criado aparece aqui, **uma vez**: ele vem do deposito de
    leitura unica (`OneShotSecrets`), consumido nesta carga. Recarregar a pagina
    nao o reexibe, que e o que a CA pede.
    """
    return await _webhooks_html(request, webhooks, settings)


@router.post("/settings/webhooks", response_model=None)
async def create_webhook(
    request: Request,
    webhooks: WebhookRepositoryDep,
    settings: SettingsDep,
    url: Annotated[str, Form()],
    events: Annotated[list[str], Form()] = [],  # noqa: B006 - FastAPI le a lista do form
) -> HTMLResponse | RedirectResponse:
    """CA-016.1: cadastra o endpoint e gera o segredo de 32 bytes hex.

    A URL passa pela normalizacao de `url_policy` (esquema e host), mas **nao**
    pela checagem de SSRF: um receptor em `127.0.0.1` e o caso comum de uma
    automacao local, e e o proprio usuario que digita o endereco do proprio
    script. A protecao de SSRF existe para URLs que o crawler visita por conta
    de um sitemap, que e outra coisa.
    """
    try:
        destino = url_policy.normalize_url(url)
        escolhidos = _parse_events(events)
    except (UrlPolicyError, UnknownWebhookEvent, NoWebhookEvents) as exc:
        return await _webhooks_html(
            request, webhooks, settings, error=str(exc), url=url, events=events
        )

    secret = new_secret()
    webhook = await webhooks.add(
        Webhook(
            id=str(uuid.uuid4()),
            url=destino,
            events=escolhidos,
            secret=secret,
            created_at=datetime.now(UTC),
        )
    )
    _reveal(request).deposit(webhook.id, secret)
    return RedirectResponse("/settings/webhooks", status_code=303)


@router.post("/settings/webhooks/{webhook_id}/toggle")
async def toggle_webhook(webhook_id: str, webhooks: WebhookRepositoryDep) -> RedirectResponse:
    """CA-016.5: alterna `active`. Webhook inativo nao recebe eventos."""
    webhook = await _require_webhook(webhooks, webhook_id)
    await webhooks.save(webhook.toggled())
    return RedirectResponse("/settings/webhooks", status_code=303)


@router.post("/settings/webhooks/{webhook_id}/reactivate")
async def reactivate_webhook(webhook_id: str, webhooks: WebhookRepositoryDep) -> RedirectResponse:
    """CA-016.4: tira o webhook de `failing` e volta a enviar.

    Acao separada do `toggle` de proposito: reativar afirma que o problema do
    outro lado foi resolvido, e misturar as duas faria "retomar" apagar um aviso
    que ninguem leu.
    """
    webhook = await _require_webhook(webhooks, webhook_id)
    await webhooks.save(webhook.reactivated())
    return RedirectResponse(f"/settings/webhooks/{webhook_id}/deliveries", status_code=303)


@router.post("/settings/webhooks/{webhook_id}/test", response_model=None)
async def test_webhook(
    request: Request,
    webhook_id: str,
    webhooks: WebhookRepositoryDep,
    dispatcher: WebhookDispatcherDep,
    settings: SettingsDep,
) -> HTMLResponse | RedirectResponse:
    """CA-016.5: envia um `ping` sintetico e mostra o resultado.

    Entrega sincrona, diferente dos eventos de job: quem clicou esta olhando a
    tela e quer saber **agora** se a configuracao esta certa. O `ping` vai
    mesmo para um webhook inativo ou suspenso — e assim que se confere se o
    outro lado voltou antes de reativar.
    """
    webhook = await _require_webhook(webhooks, webhook_id)
    if dispatcher is None:
        return await _webhooks_html(request, webhooks, settings, error=DISPATCHER_OFFLINE_ERROR)
    await dispatcher.send_now(webhook, WebhookEvent.PING, _ping_payload(webhook))
    return RedirectResponse(f"/settings/webhooks/{webhook_id}/deliveries", status_code=303)


@router.post("/settings/webhooks/{webhook_id}/delete")
async def delete_webhook(webhook_id: str, webhooks: WebhookRepositoryDep) -> RedirectResponse:
    """Remove o webhook; as entregas dele caem por CASCADE."""
    if not await webhooks.delete(webhook_id):
        raise HTTPException(status_code=404, detail="webhook nao encontrado")
    return RedirectResponse("/settings/webhooks", status_code=303)


@router.get("/settings/webhooks/{webhook_id}/deliveries")
async def webhook_deliveries(
    request: Request, webhook_id: str, webhooks: WebhookRepositoryDep
) -> HTMLResponse:
    """CA-016.6: as ultimas 20 tentativas, da mais recente para a mais antiga."""
    webhook = await _require_webhook(webhooks, webhook_id)
    return templates.TemplateResponse(
        request,
        "webhook_deliveries.html",
        {
            "webhook": webhook,
            "deliveries": await webhooks.list_deliveries(webhook_id, limit=DELIVERY_HISTORY),
            "event_labels": EVENT_LABELS,
            "max_attempts": MAX_ATTEMPTS,
        },
    )


async def _webhooks_html(
    request: Request,
    webhooks: WebhookRepositoryDep,
    settings: SettingsDep,
    *,
    error: str | None = None,
    url: str | None = None,
    events: list[str] | None = None,
) -> HTMLResponse:
    """A tela de webhooks, com ou sem erro de formulario.

    Os segredos recem-criados sao consumidos aqui, na montagem: so quem carrega
    a tela logo depois do `POST` os ve, e uma unica vez (CA-016.1).
    """
    status_code = 400 if error else 200
    return templates.TemplateResponse(
        request,
        "webhooks.html",
        {
            "webhooks": await webhooks.list_all(),
            "subscribable": [(item.value, EVENT_LABELS[item]) for item in SUBSCRIBABLE_EVENTS],
            "new_secrets": _reveal(request).take_all(),
            "embedded_worker": settings.RUN_EMBEDDED_WORKER,
            "error": error,
            "url": url,
            "checked_events": events or [item.value for item in SUBSCRIBABLE_EVENTS],
        },
        status_code=status_code,
    )


def _parse_events(raw: list[str]) -> tuple[WebhookEvent, ...]:
    """Converte os checkboxes; levanta se vier lixo ou se vier vazio (CA-016.1)."""
    escolhidos = tuple(parse_event(value) for value in raw if value.strip())
    if not escolhidos:
        raise NoWebhookEvents(EMPTY_EVENTS_ERROR)
    return escolhidos


def _ping_payload(webhook: Webhook) -> dict[str, object]:
    """Corpo do evento de teste (CA-016.5).

    Mesma forma dos eventos de job — `event` e `timestamp` nos mesmos lugares —
    para que o receptor possa validar a assinatura e o parsing com ele, que e
    justamente o motivo de existir um teste.
    """
    return {
        "event": WebhookEvent.PING.value,
        "webhook_id": webhook.id,
        "timestamp": datetime.now(UTC).isoformat(),
    }


def _reveal(request: Request) -> OneShotSecrets:
    reveal: OneShotSecrets = request.app.state.webhook_secret_reveal
    return reveal


async def _require_webhook(webhooks: WebhookRepositoryDep, webhook_id: str) -> Webhook:
    webhook = await webhooks.get(webhook_id)
    if webhook is None:
        raise HTTPException(status_code=404, detail="webhook nao encontrado")
    return webhook


# ---------------------------------------------- SPEC-022: simulacao de visibilidade


@router.get("/simulations")
async def simulations_page(
    request: Request,
    simulations: SimulationRepositoryDep,
    settings: SettingsDep,
    query: Annotated[str | None, Query()] = None,
    target: Annotated[str | None, Query()] = None,
) -> HTMLResponse:
    """Historico de simulacoes, filtravel por pergunta e por URL alvo (CA-022.9)."""
    encontradas = await simulations.list_recent(
        limit=SIMULATIONS_LIMIT, query=query, target_url=target
    )
    return templates.TemplateResponse(
        request,
        "simulations.html",
        {
            "simulations": encontradas,
            # A URL medida e o que distingue duas execucoes da mesma pergunta;
            # sem ela a lista obriga a abrir cada linha para saber qual e qual.
            "targets": await simulations.targets_for([item.id for item in encontradas]),
            "query": query or "",
            "target": target or "",
            "available": settings.llm_enabled,
            "unavailable_notice": NO_API_KEY_NOTICE,
            "status_labels": SIMULATION_STATUS_LABELS,
        },
    )


@router.get("/simulations/new")
async def new_simulation_form(
    request: Request, settings: SettingsDep, jobs: JobRepositoryDep
) -> HTMLResponse:
    """Formulario da simulacao, com o custo estimado **antes** de executar (CA-022.7)."""
    return templates.TemplateResponse(
        request, "simulation_new.html", await _simulation_form_context(settings, jobs)
    )


@router.post("/simulations", response_model=None)
async def create_simulation(
    request: Request,
    simulations: SimulationRepositoryDep,
    jobs: JobRepositoryDep,
    activity: ActivityLogDep,
    queue: SimulationQueueDep,
    settings: SettingsDep,
    resolver: HostResolverDep,
    query: Annotated[str, Form()],
    target_url: Annotated[str, Form()],
    competitor_urls: Annotated[list[str] | None, Form()] = None,
    confirm_cost: Annotated[bool, Form()] = False,
) -> HTMLResponse | RedirectResponse:
    """Monta a simulacao e a enfileira, se o custo foi confirmado (CA-022.1, CA-022.7).

    A validacao de SSRF da CA-001.2 vale aqui tambem: as fontes sao baixadas
    pelo mesmo crawler, e uma simulacao e um jeito de pedir ao servidor que
    busque cinco URLs. Host privado derruba o formulario inteiro, sem criar nada.

    `confirm_cost` ausente **nao** dispara nada: a CA-022.7 exige o ato
    explicito, e a tela volta com a estimativa e o erro inline.
    """
    informadas = [url for url in (competitor_urls or []) if url.strip()]
    try:
        alvo = await _validate(target_url, resolver=resolver, settings=settings)
        concorrentes = [
            await _validate(url, resolver=resolver, settings=settings) for url in informadas
        ]
    except UrlPolicyError as exc:
        return await _simulation_form_error(
            request, settings, jobs, str(exc), query, target_url, informadas
        )

    use_case = CreateSimulationUseCase(
        simulations=simulations, settings=settings, engine_enabled=settings.llm_enabled
    )
    try:
        simulation = await use_case.execute(
            query=query, target_url=alvo, competitor_urls=concorrentes
        )
    except SimulationUnavailable as exc:
        return await _simulation_form_error(
            request, settings, jobs, str(exc), query, target_url, informadas, status_code=409
        )
    except InvalidSimulationSources as exc:
        return await _simulation_form_error(
            request, settings, jobs, str(exc), query, target_url, informadas
        )

    if not confirm_cost:
        # Rascunho gravado, nada disparado: a tela da simulacao mostra o
        # orcamento e o botao de confirmar (CA-022.7).
        return RedirectResponse(f"/simulations/{simulation.id}", status_code=303)

    confirm = ConfirmSimulationUseCase(simulations=simulations, engine_enabled=settings.llm_enabled)
    await confirm.execute(simulation.id, confirmed=True)
    await activity.record(
        ActivityAction.SIMULATION_CREATED,
        ActivityEntity.SIMULATION,
        simulation.id,
        details={"query": simulation.query, "url": alvo, "model": simulation.model},
    )
    if queue is not None:
        queue.notify()
    return RedirectResponse(f"/simulations/{simulation.id}", status_code=303)


@router.post("/simulations/{simulation_id}/run", response_model=None)
async def run_simulation(
    simulation_id: str,
    simulations: SimulationRepositoryDep,
    activity: ActivityLogDep,
    queue: SimulationQueueDep,
    settings: SettingsDep,
    confirm_cost: Annotated[bool, Form()] = False,
) -> RedirectResponse:
    """Confirma o custo de um rascunho e o enfileira (CA-022.7)."""
    use_case = ConfirmSimulationUseCase(
        simulations=simulations, engine_enabled=settings.llm_enabled
    )
    try:
        simulation = await use_case.execute(simulation_id, confirmed=confirm_cost)
    except SimulationNotFound as exc:
        raise HTTPException(status_code=404, detail="simulacao nao encontrada") from exc
    except SimulationNotConfirmed as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except SimulationUnavailable as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    await activity.record(
        ActivityAction.SIMULATION_CREATED,
        ActivityEntity.SIMULATION,
        simulation.id,
        details={"query": simulation.query, "model": simulation.model},
    )
    if queue is not None:
        queue.notify()
    return RedirectResponse(f"/simulations/{simulation_id}", status_code=303)


@router.get("/simulations/{simulation_id}")
async def simulation_report(
    request: Request,
    simulation_id: str,
    simulations: SimulationRepositoryDep,
    settings: SettingsDep,
) -> HTMLResponse:
    """Resultado da simulacao, com o rotulo de honestidade (CA-022.8)."""
    report = await _simulation_report(simulations, simulation_id, settings)
    return templates.TemplateResponse(
        request,
        "simulation_report.html",
        {
            "report": report,
            "simulation": report.simulation,
            "status_labels": SIMULATION_STATUS_LABELS,
            "subjective_labels": SUBJECTIVE_LABELS,
            "subjective_short": SUBJECTIVE_SHORT_LABELS,
            "word_count_note": WORD_COUNT_NOTE,
            "available": settings.llm_enabled,
            "unavailable_notice": NO_API_KEY_NOTICE,
            "within_noise_label": WITHIN_NOISE_LABEL,
        },
    )


@router.post("/simulations/{simulation_id}/variant", response_model=None)
async def add_simulation_variant(
    simulation_id: str,
    simulations: SimulationRepositoryDep,
    queue: SimulationQueueDep,
    settings: SettingsDep,
    resolver: HostResolverDep,
    content: Annotated[str | None, Form()] = None,
    url: Annotated[str | None, Form()] = None,
    control: Annotated[bool, Form()] = False,
) -> RedirectResponse:
    """Roda a comparacao antes/depois, ou o controle `identity` (CA-022.6)."""
    endereco: str | None = None
    if url and url.strip():
        try:
            endereco = await _validate(url, resolver=resolver, settings=settings)
        except UrlPolicyError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    use_case = AddVariantUseCase(
        simulations=simulations, settings=settings, engine_enabled=settings.llm_enabled
    )
    try:
        await use_case.execute(
            simulation_id,
            variant=VariantLabel.IDENTITY if control else VariantLabel.VARIANT,
            content=content,
            url=endereco,
        )
    except SimulationNotFound as exc:
        raise HTTPException(status_code=404, detail="simulacao nao encontrada") from exc
    except InvalidSimulationSources as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except SimulationUnavailable as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    if queue is not None:
        queue.notify()
    return RedirectResponse(f"/simulations/{simulation_id}", status_code=303)


@router.post("/simulations/{simulation_id}/delete")
async def delete_simulation(
    simulation_id: str,
    simulations: SimulationRepositoryDep,
    activity: ActivityLogDep,
) -> RedirectResponse:
    """Apaga a simulacao e, em cascata, fontes, respostas e notas."""
    if not await simulations.delete(simulation_id):
        raise HTTPException(status_code=404, detail="simulacao nao encontrada")
    await activity.record(
        ActivityAction.SIMULATION_DELETED, ActivityEntity.SIMULATION, simulation_id, details={}
    )
    return RedirectResponse("/simulations", status_code=303)


async def _simulation_report(
    simulations: SimulationRepositoryDep, simulation_id: str, settings: SettingsDep
) -> SimulationReport:
    """O relatorio da simulacao, ou 404."""
    simulation = await simulations.get(simulation_id)
    if simulation is None:
        raise HTTPException(status_code=404, detail="simulacao nao encontrada")
    fontes = {
        variant: await simulations.list_sources(simulation_id, variant=variant)
        for variant in VariantLabel
    }
    return build_simulation_report(
        simulation,
        fontes,
        await simulations.list_runs(simulation_id),
        await simulations.scores_for(simulation_id),
        max_source_chars=settings.SIM_MAX_SOURCE_CHARS,
    )


async def _simulation_form_context(
    settings: SettingsDep,
    jobs: JobRepositoryDep,
    *,
    error: str | None = None,
    query: str = "",
    target_url: str = "",
    competitor_urls: Sequence[str] = (),
) -> dict[str, object]:
    """Contexto do formulario, com a estimativa de custo da CA-022.7.

    A estimativa e calculada com o numero **maximo** de fontes: ela aparece
    antes de o usuario terminar de preencher, e um orcamento que cresce
    enquanto se digita seria pior que o teto desde o inicio.
    """
    rascunho = Simulation(
        id="",
        query=query,
        model=settings.OPENROUTER_MODEL,
        judge_model=settings.judge_model,
        temperature=settings.SIM_TEMPERATURE,
        num_answers=settings.SIM_NUM_ANSWERS,
        subjective_metrics=active_metrics(settings),
    )
    return {
        "estimate": estimate_cost(
            rascunho,
            num_sources=MAX_SOURCES,
            max_source_chars=settings.SIM_MAX_SOURCE_CHARS,
        ),
        "notice": honesty_notice(settings.OPENROUTER_MODEL),
        "available": settings.llm_enabled,
        "unavailable_notice": NO_API_KEY_NOTICE,
        "subjective_labels": SUBJECTIVE_LABELS,
        "active_metrics": active_metrics(settings),
        "max_competitors": MAX_COMPETITORS,
        "competitor_slots": range(MAX_COMPETITORS),
        "analyzed_sites": await jobs.list_analyzed_sites(limit=ANALYZED_SITES_LIMIT),
        "error": error,
        "query": query,
        "target_url": target_url,
        "competitor_urls": list(competitor_urls),
    }


async def _simulation_form_error(
    request: Request,
    settings: SettingsDep,
    jobs: JobRepositoryDep,
    error: str,
    query: str,
    target_url: str,
    competitor_urls: Sequence[str],
    *,
    status_code: int = 400,
) -> HTMLResponse:
    """Reexibe o formulario com a mensagem inline, preservando o que foi digitado."""
    return templates.TemplateResponse(
        request,
        "simulation_new.html",
        await _simulation_form_context(
            settings,
            jobs,
            error=error,
            query=query,
            target_url=target_url,
            competitor_urls=competitor_urls,
        ),
        status_code=status_code,
    )
