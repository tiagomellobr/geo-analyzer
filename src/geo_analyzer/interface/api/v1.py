"""API REST local em `/api/v1` (SPEC-015).

Pensada para automacao: pipeline de CI/CD, script de publicacao do CMS, cron do
proprio usuario. Nao ha contas nem tokens por usuario (premissa global 2) — a
protecao e a chave unica opcional da CA-015.1.

As rotas sao finas, como as da UI: validam a entrada, chamam o mesmo caso de uso
que a tela chama e traduzem o resultado. Nenhuma regra de negocio nasce aqui, e
e por isso que criar um job pela API e criar pela tela dao o mesmo job.
"""

from __future__ import annotations

import logging
import uuid
from datetime import UTC, datetime
from typing import Annotated

from fastapi import APIRouter, Depends, Header, Query, Request, Response

from geo_analyzer.application.errors import JobAlreadyFinished, JobNotFound
from geo_analyzer.application.use_cases.cancel_job import CancelJobUseCase
from geo_analyzer.domain.criteria.profiles import DEFAULT_PROFILE, available_profiles
from geo_analyzer.domain.entities.activity import ActivityAction, ActivityEntity
from geo_analyzer.domain.entities.job import Job, JobStatus
from geo_analyzer.domain.errors import UrlPolicyError
from geo_analyzer.interface.api.errors import (
    INVALID_REQUEST,
    JOB_ALREADY_FINISHED,
    JOB_NOT_COMPLETED,
    NOT_FOUND,
    RATE_LIMITED,
    ApiError,
)
from geo_analyzer.interface.api.ratelimit import (
    RATE_LIMITED_MESSAGE,
    UNKNOWN_CLIENT,
    SlidingWindowLimiter,
)
from geo_analyzer.interface.api.schemas import (
    MAX_LIMIT,
    CreateJobRequest,
    CreateJobResponse,
    JobListResponse,
    JobResponse,
    JobResultsResponse,
    error_examples,
    job_response,
    page_response,
)
from geo_analyzer.interface.api.security import ApiKeyDep
from geo_analyzer.interface.deps import (
    ActivityLogDep,
    HostResolverDep,
    IdempotencyKeysDep,
    JobRepositoryDep,
    PageRepositoryDep,
    QueueNotifierDep,
    SettingsDep,
)
from geo_analyzer.interface.url_check import validate_crawl_url

logger = logging.getLogger(__name__)

IDEMPOTENCY_HEADER = "Idempotency-Key"
IDEMPOTENCY_REPLAYED_HEADER = "Idempotency-Replayed"
IDEMPOTENCY_KEY_MAX_CHARS = 255
IDEMPOTENCY_WINDOW_SECS = 24 * 3600.0
"""Janela de 24h da CA-014.2, a mesma que `POST /analyze` aplica."""

LONG_IDEMPOTENCY_KEY_ERROR = f"Idempotency-Key acima de {IDEMPOTENCY_KEY_MAX_CHARS} caracteres."


async def enforce_rate_limit(request: Request) -> None:
    """Barra a requisicao que passou de `API_RATE_LIMIT` no ultimo minuto (CA-015.9).

    Dependencia do router inteiro, e nao de cada rota: o limite protege a API, e
    uma rota nova nascer de fora dele seria o tipo de esquecimento que so
    aparece em producao.
    """
    limiter: SlidingWindowLimiter = request.app.state.api_rate_limiter
    verdict = limiter.check(_client_of(request))
    if verdict.allowed:
        return
    raise ApiError(
        status_code=429,
        code=RATE_LIMITED,
        message=RATE_LIMITED_MESSAGE.format(limit=limiter.limit),
        headers={"Retry-After": str(verdict.retry_after_secs)},
    )


def _client_of(request: Request) -> str:
    """IP de origem.

    `proxy_headers=True` no uvicorn ja reescreve `client` atras de um reverse
    proxy, entao nao se le `X-Forwarded-For` aqui: ler o header direto deixaria
    qualquer cliente escolher o proprio balde de rate limit.
    """
    return request.client.host if request.client else UNKNOWN_CLIENT


router = APIRouter(prefix="/api/v1", tags=["jobs"], dependencies=[Depends(enforce_rate_limit)])
"""Sem `include_in_schema=False`: e esta a API que a OpenAPI documenta (CA-015.8)."""


# ------------------------------------------------------------------ criar


@router.post(
    "/jobs",
    response_model=CreateJobResponse,
    status_code=202,
    summary="Cria uma analise",
    responses=error_examples(
        (400, "URL invalida ou bloqueada pela politica de SSRF"),
        (401, "chave de API ausente ou invalida"),
        (429, "limite de requisicoes por minuto excedido"),
    ),
)
async def create_job(
    body: CreateJobRequest,
    response: Response,
    _: ApiKeyDep,
    jobs: JobRepositoryDep,
    activity: ActivityLogDep,
    queue: QueueNotifierDep,
    settings: SettingsDep,
    resolver: HostResolverDep,
    idempotency: IdempotencyKeysDep,
    idempotency_key: Annotated[str | None, Header(alias=IDEMPOTENCY_HEADER)] = None,
) -> CreateJobResponse:
    """Enfileira a analise e devolve `202` com o job (CA-015.2).

    A rota so grava o job como `pending` e volta; quem o processa e o worker
    (CA-011.1). `auto_select=false` deixa o job parado em `selecting`, para a
    escolha de paginas pela UI.

    `Idempotency-Key` repetida nas ultimas 24h devolve `200` com o job original
    e o cabecalho `Idempotency-Replayed: true`, sem criar outro (CA-014.2) — e
    o par de codigos que a rota de formulario nao tem como dar, porque ela
    responde `303` nos dois casos.

    A deduplicacao por URL dos 5 minutos (CA-014.1) **nao** vale aqui: ela
    existe para o clique duplo no formulario, e um script que pede duas
    analises do mesmo site de proposito deve receber duas. Quem quer a garantia
    em um retry manda a chave.
    """
    chave = (idempotency_key or "").strip() or None
    if chave is not None and len(chave) > IDEMPOTENCY_KEY_MAX_CHARS:
        raise ApiError(status_code=400, code=INVALID_REQUEST, message=LONG_IDEMPOTENCY_KEY_ERROR)

    try:
        normalized = await validate_crawl_url(
            body.url, resolver=resolver, allow_private_hosts=settings.ALLOW_PRIVATE_HOSTS
        )
    except UrlPolicyError as exc:
        raise ApiError(status_code=400, code=INVALID_REQUEST, message=str(exc)) from exc

    if chave is not None and idempotency is not None:
        repetido = await _replayed_job(jobs, idempotency, chave)
        if repetido is not None:
            return _replay(repetido, response)

    perfil = body.weight_profile or settings.WEIGHT_PROFILE
    if perfil not in available_profiles():
        perfil = DEFAULT_PROFILE
    job = await jobs.add(
        Job(
            id=str(uuid.uuid4()),
            url=normalized,
            status=JobStatus.PENDING,
            weight_profile=perfil,
            auto_select=body.auto_select,
            created_at=datetime.now(UTC),
        )
    )
    if chave is not None and idempotency is not None:
        # Mesma corrida tratada em `POST /analyze`: quem perde o INSERT da chave
        # remove o proprio job e devolve o de quem ganhou. Dois jobs rodando o
        # mesmo crawl seria pior que um job orfao na lista.
        vencedor = await idempotency.remember(chave, job_id=job.id)
        if vencedor != job.id:
            await jobs.delete(job.id)
            original = await jobs.get(vencedor)
            if original is not None:
                return _replay(original, response)

    await activity.record(
        ActivityAction.JOB_CREATED,
        ActivityEntity.JOB,
        job.id,
        details={"url": job.url, "weight_profile": job.weight_profile, "origin": "api"},
    )
    if queue is not None:
        queue.notify()
    return _created(job)


# ------------------------------------------------------------------ consultar


@router.get(
    "/jobs",
    response_model=JobListResponse,
    summary="Lista analises",
    responses=error_examples((401, "chave de API ausente ou invalida")),
)
async def list_jobs(
    _: ApiKeyDep,
    jobs: JobRepositoryDep,
    site: Annotated[str | None, Query(description="Host do site, ex.: exemplo.com")] = None,
    status: Annotated[JobStatus | None, Query(description="Filtra por status")] = None,
    limit: Annotated[
        int, Query(ge=1, description=f"Maximo {MAX_LIMIT}; acima disso e truncado")
    ] = 20,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> JobListResponse:
    """Jobs do filtro, do mais recente para o mais antigo (CA-015.4).

    `limit` acima de 100 e **truncado**, nao recusado: um script que pede 500
    quer "o maximo possivel", e devolver erro para isso so faria o usuario
    adivinhar o teto.
    """
    page = await jobs.search(site=site, status=status, limit=min(limit, MAX_LIMIT), offset=offset)
    return JobListResponse(total=page.total, items=[job_response(job) for job in page.items])


@router.get(
    "/jobs/{job_id}",
    response_model=JobResponse,
    summary="Estado de uma analise",
    responses=error_examples(
        (401, "chave de API ausente ou invalida"),
        (404, "nenhum job com esse id"),
    ),
)
async def get_job(_: ApiKeyDep, job_id: str, jobs: JobRepositoryDep) -> JobResponse:
    """Status e contadores do job (CA-015.3)."""
    return job_response(await _require_job(jobs, job_id))


@router.get(
    "/jobs/{job_id}/results",
    response_model=JobResultsResponse,
    summary="Resultado de uma analise concluida",
    responses=error_examples(
        (401, "chave de API ausente ou invalida"),
        (404, "nenhum job com esse id"),
        (409, "o job ainda nao concluiu"),
    ),
)
async def job_results(
    _: ApiKeyDep,
    job_id: str,
    jobs: JobRepositoryDep,
    pages: PageRepositoryDep,
) -> JobResultsResponse:
    """Paginas e criterios do job (CA-015.5).

    Job nao concluido devolve `409`, e nao um resultado parcial: um pipeline que
    leia metade das paginas como se fosse o total tomaria a decisao errada sem
    ter como perceber. "Concluido" aqui e `completed` — `failed` e `cancelled`
    tambem nao entregam resultado por esta rota, e o motivo esta em
    `GET /api/v1/jobs/{id}`.
    """
    job = await _require_job(jobs, job_id)
    if job.status is not JobStatus.COMPLETED:
        raise ApiError(
            status_code=409,
            code=JOB_NOT_COMPLETED,
            message=f"job esta em '{job.status.value}'; o resultado so existe quando ele conclui",
        )
    found = list(await pages.list_for_job(job_id))
    results = await pages.results_for_job(job_id)
    return JobResultsResponse(
        job=job_response(job),
        pages=[page_response(page, dict(results.get(page.id, {}))) for page in found],
    )


# ------------------------------------------------------------------ cancelar


@router.post(
    "/jobs/{job_id}/cancel",
    response_model=JobResponse,
    summary="Cancela uma analise em andamento",
    responses=error_examples(
        (400, "o job ja esta em estado terminal"),
        (401, "chave de API ausente ou invalida"),
        (404, "nenhum job com esse id"),
    ),
)
async def cancel_job(_: ApiKeyDep, job_id: str, jobs: JobRepositoryDep) -> JobResponse:
    """Marca o job como `cancelled` (CA-015.6).

    Reaproveita o caso de uso da tela: o cancelamento e uma marca no banco que o
    worker le entre as paginas (CA-013.2), e nao uma ordem direta ao processo
    que esta analisando.
    """
    try:
        return job_response(await CancelJobUseCase(jobs=jobs).execute(job_id))
    except JobNotFound as exc:
        raise _not_found(job_id) from exc
    except JobAlreadyFinished as exc:
        raise ApiError(status_code=400, code=JOB_ALREADY_FINISHED, message=str(exc)) from exc


# ------------------------------------------------------------------ internals


def _created(job: Job) -> CreateJobResponse:
    return CreateJobResponse(job_id=job.id, status=job.status, status_url=f"/api/v1/jobs/{job.id}")


def _replay(job: Job, response: Response) -> CreateJobResponse:
    """`200` + `Idempotency-Replayed: true` para a repeticao da chave (CA-014.2)."""
    response.status_code = 200
    response.headers[IDEMPOTENCY_REPLAYED_HEADER] = "true"
    return _created(job)


async def _replayed_job(
    jobs: JobRepositoryDep, idempotency: IdempotencyKeysDep, key: str
) -> Job | None:
    """O job daquela chave, se ela vale e o job ainda existe (CA-014.2).

    Chave que aponta para job excluido e liberada, como no `POST /analyze`: sem
    job original para devolver, mante-la faria toda repeticao apontar para algo
    que nao existe mais.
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


async def _require_job(jobs: JobRepositoryDep, job_id: str) -> Job:
    job = await jobs.get(job_id)
    if job is None:
        raise _not_found(job_id)
    return job


def _not_found(job_id: str) -> ApiError:
    return ApiError(status_code=404, code=NOT_FOUND, message=f"nenhum job com o id '{job_id}'")
