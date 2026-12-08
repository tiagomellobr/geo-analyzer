"""Rotas HTML (T-001.12, T-001.14 a T-001.16, T-001.18).

Rotas finas: validam entrada, chamam caso de uso ou query e renderizam. Nenhuma
regra de negocio vive aqui.

Sem autenticacao por desenho (premissa global 2): nao ha login, sessao nem
`user_id`. A protecao de exposicao e externa (proxy reverso, VPN, firewall) ou
pela `API_KEY`.
"""

from __future__ import annotations

import asyncio
import uuid
from datetime import UTC, datetime
from typing import Annotated
from urllib.parse import urlsplit

from fastapi import APIRouter, Depends, Form, HTTPException, Query, Request
from fastapi.responses import HTMLResponse, RedirectResponse

from geo_analyzer.application.errors import JobNotAwaitingSelection, JobNotFound
from geo_analyzer.application.queries.dashboard import build_dashboard
from geo_analyzer.application.queries.select_pages import build_select_pages
from geo_analyzer.application.queries.worker_health import WorkerHealth, classify_worker
from geo_analyzer.application.use_cases.select_pages import SelectPagesUseCase
from geo_analyzer.domain.criteria.catalog import (
    PAPER_DELTA_SUM,
    antipattern_names,
    informative_names,
    scored_names,
)
from geo_analyzer.domain.criteria.profiles import DEFAULT_PROFILE, available_profiles
from geo_analyzer.domain.entities.job import Job, JobStatus
from geo_analyzer.domain.errors import EmptySelection, UrlPolicyError
from geo_analyzer.interface.deadline import within
from geo_analyzer.interface.deps import (
    HostResolverDep,
    JobRepositoryDep,
    PageRepositoryDep,
    PdfCacheDep,
    QueueNotifierDep,
    SettingsDep,
    WorkerHeartbeatsDep,
)
from geo_analyzer.interface.templating import build_templates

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
    ("all", "todas"),
    ("green", "verdes"),
    ("yellow", "amarelas"),
    ("red", "vermelhas"),
    ("error", "com erro"),
)

SORT_LABELS: tuple[tuple[str, str], ...] = (
    ("score_desc", "maior score"),
    ("score_asc", "menor score"),
    ("url", "URL"),
)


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
    queue: QueueNotifierDep,
    settings: SettingsDep,
    resolver: HostResolverDep,
    url: Annotated[str, Form()],
    weight_profile: Annotated[str, Form()] = DEFAULT_PROFILE,
    auto_select: Annotated[bool, Form()] = False,
) -> HTMLResponse | RedirectResponse:
    """Cria o job como `pending` e volta; quem o processa e o worker (CA-005.3).

    A checagem de SSRF da CA-001.2 acontece **aqui**, apos resolver o DNS: host
    privado, loopback, link-local ou que nao resolve devolve 400 e nenhum job e
    criado. A descoberta valida de novo, porque e ela que ve as URLs do sitemap.

    `auto_select=true` pula a tela de selecao (CA-006.4). A escolha vai gravada
    no job porque quem descobre e o worker, possivelmente em outro processo.
    """
    profile = weight_profile if weight_profile in available_profiles() else DEFAULT_PROFILE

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
    if queue is not None:
        queue.notify()
    return RedirectResponse(f"/jobs/{job.id}/progress", status_code=303)


@router.get("/jobs/{job_id}/progress")
async def progress(request: Request, job_id: str, jobs: JobRepositoryDep) -> HTMLResponse:
    job = await _require_job(jobs, job_id)
    return templates.TemplateResponse(
        request,
        "progress.html",
        {
            "job": job,
            "steps": STEPS,
            "step_order": [step for step, _ in STEPS],
            "status_labels": STATUS_LABELS,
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


@router.get("/jobs/{job_id}")
async def dashboard(
    request: Request,
    job_id: str,
    jobs: JobRepositoryDep,
    pages: PageRepositoryDep,
    filter: Annotated[str, Query()] = "all",
    sort: Annotated[str, Query()] = "score_desc",
    page: Annotated[int, Query(ge=1)] = 1,
) -> HTMLResponse:
    """CA-001.7. Contadores e top 5 vem da query, calculados antes do filtro."""
    job = await _require_job(jobs, job_id)
    view = build_dashboard(
        job,
        await pages.list_for_job(job_id),
        badge_filter=filter,
        sort=sort,
        page=page,
        skipped=await jobs.list_skipped(job_id),
    )
    return templates.TemplateResponse(
        request,
        "dashboard.html",
        {"view": view, "filters": BADGE_FILTER_LABELS, "sorts": SORT_LABELS},
    )


@router.get("/jobs/{job_id}/pages/{page_id}")
async def page_detail(
    request: Request,
    job_id: str,
    page_id: str,
    jobs: JobRepositoryDep,
    pages: PageRepositoryDep,
) -> HTMLResponse:
    """CA-001.8: score por criterio, recomendacao e evidencias."""
    job = await _require_job(jobs, job_id)
    found = await pages.get(page_id)
    if found is None or found.job_id != job_id:
        raise HTTPException(status_code=404, detail="pagina nao encontrada")

    results = await pages.results_for_page(page_id)
    groups = (
        ("Critérios do estudo GEO", [results[n] for n in scored_names() if n in results]),
        ("Anti-padrão", [results[n] for n in antipattern_names() if n in results]),
        (
            "SEO clássico (fora do GEO Score)",
            [results[n] for n in informative_names() if n in results],
        ),
    )
    return templates.TemplateResponse(
        request, "page_detail.html", {"job": job, "page": found, "groups": groups}
    )


@router.post("/jobs/{job_id}/delete")
async def delete_job(
    job_id: str, jobs: JobRepositoryDep, pdf_cache: PdfCacheDep
) -> RedirectResponse:
    """CA-001.10: exclusao em cascata; paginas e criterios caem com o job.

    Os PDFs do job em cache (CA-004.2) saem junto: dado de job excluido nao
    fica no disco esperando a poda.
    """
    if not await jobs.delete(job_id):
        raise HTTPException(status_code=404, detail="job nao encontrado")
    await asyncio.to_thread(pdf_cache.invalidate, job_id)
    return RedirectResponse("/", status_code=303)


# ----------------------------------------------------------------- internals


async def _validate(raw: str, *, resolver: HostResolverDep, settings: SettingsDep) -> str:
    """Normaliza, resolve o host e aplica a politica de URL do dominio.

    Levanta `UrlPolicyError` — a rota traduz em 400 com a mensagem do dominio.
    """
    from geo_analyzer.domain import url_policy

    normalized = url_policy.normalize_url(raw)
    host = urlsplit(normalized).hostname or ""
    resolved = await resolver.resolve(host) if host else ()
    url_policy.validate_url(
        normalized,
        resolved_ips=resolved,
        allow_private_hosts=settings.ALLOW_PRIVATE_HOSTS,
    )
    return normalized


def _elsewhere(job: Job) -> RedirectResponse:
    """Para onde mandar quem pediu a selecao de um job que nao a espera."""
    destination = f"/jobs/{job.id}" if job.status.is_terminal else f"/jobs/{job.id}/progress"
    return RedirectResponse(destination, status_code=303)


async def _require_job(jobs: JobRepositoryDep, job_id: str) -> Job:
    job = await jobs.get(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="job nao encontrado")
    return job
