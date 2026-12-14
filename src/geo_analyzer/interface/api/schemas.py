"""Modelos de entrada e saida da API local (SPEC-015).

Pydantic, e nao dicionarios soltos: e o que faz a OpenAPI de `/api/docs`
descrever os campos (CA-015.8) e o que transforma um corpo errado em erro de
validacao antes de a rota rodar.

Os nomes dos campos sao os da SPEC, inclusive quando diferem dos da entidade:
a API e contrato publico e nao pode mudar porque um atributo interno mudou.
"""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Any

from pydantic import BaseModel, ConfigDict, Field

from geo_analyzer.domain.criteria.score import PROXY_LABEL, SCORE_TYPE
from geo_analyzer.domain.entities.criterion import CriterionName, CriterionResult
from geo_analyzer.domain.entities.job import Job, JobStatus
from geo_analyzer.domain.entities.page import Page

MAX_LIMIT = 100
"""Teto de `limit` na listagem (CA-015.4). Valor maior e truncado, nao recusado."""


class CreateJobRequest(BaseModel):
    """Corpo de `POST /api/v1/jobs` (CA-015.2)."""

    model_config = ConfigDict(extra="forbid")

    url: Annotated[str, Field(min_length=1, max_length=2048, examples=["https://exemplo.com"])]
    auto_select: Annotated[
        bool,
        Field(
            default=True,
            description=(
                "true analisa as primeiras paginas descobertas sem passar pela tela de "
                "selecao; false deixa o job em `selecting`, esperando a escolha pela UI"
            ),
        ),
    ] = True
    weight_profile: Annotated[
        str | None,
        Field(
            default=None,
            description="Perfil de pesos do score; ausente usa o WEIGHT_PROFILE do servidor",
        ),
    ] = None


class CreateJobResponse(BaseModel):
    """Resposta da criacao (CA-015.2) e da repeticao de uma `Idempotency-Key`."""

    job_id: str
    status: JobStatus
    status_url: str


class JobResponse(BaseModel):
    """Estado de um job (CA-015.3)."""

    job_id: str
    url: str
    status: JobStatus
    total_pages: int
    processed_pages: int
    created_at: datetime | None
    finished_at: datetime | None
    warning_message: str | None
    error_message: str | None


class JobListResponse(BaseModel):
    """Pagina da listagem (CA-015.4)."""

    total: int
    items: list[JobResponse]


class CriterionResponse(BaseModel):
    """Um criterio avaliado em uma pagina (CA-015.5)."""

    score: float
    passed: bool
    details: str


class PageResultResponse(BaseModel):
    """Uma pagina do resultado (CA-015.5)."""

    url: str
    geo_score: float | None
    word_count: int
    llm_summary: str | None
    criteria: dict[str, CriterionResponse]


class JobResultsResponse(BaseModel):
    """Resultado completo de um job concluido (CA-015.5).

    Traz a declaracao de proxy do score (CA-001.5b) como o export JSON: quem le
    o numero por API tem o mesmo direito de saber o que ele mede que quem o le
    na tela.
    """

    score_type: str = SCORE_TYPE
    score_disclaimer: str = PROXY_LABEL
    job: JobResponse
    pages: list[PageResultResponse]


class ErrorResponse(BaseModel):
    """Formato unico de erro (CA-015.7). Documentado para aparecer na OpenAPI."""

    error: str = Field(examples=["not_found"])
    message: str = Field(examples=["job nao encontrado"])


def job_response(job: Job) -> JobResponse:
    return JobResponse(
        job_id=job.id,
        url=job.url,
        status=job.status,
        total_pages=job.total_pages,
        processed_pages=job.processed_pages,
        created_at=job.created_at,
        finished_at=job.finished_at,
        warning_message=job.warning_message,
        error_message=job.error_message,
    )


def page_response(page: Page, results: dict[CriterionName, CriterionResult]) -> PageResultResponse:
    return PageResultResponse(
        url=page.url,
        geo_score=page.geo_score,
        word_count=page.word_count,
        llm_summary=page.llm_summary,
        criteria={
            name.value: CriterionResponse(
                score=result.score, passed=result.passed, details=result.details
            )
            for name, result in results.items()
        },
    )


def error_examples(*codes: tuple[int, str]) -> dict[int | str, dict[str, Any]]:
    """Declara os erros de uma rota na OpenAPI (CA-015.8)."""
    return {
        status: {"model": ErrorResponse, "description": description}
        for status, description in codes
    }
