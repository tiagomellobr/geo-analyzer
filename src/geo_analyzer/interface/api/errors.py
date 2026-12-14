"""Formato unico de erro da API (CA-015.7).

Toda falha de `/api/v1` sai como `{"error": "codigo_snake_case", "message": "..."}`,
com o status coerente. Os handlers ficam registrados no app inteiro mas so agem
sobre o prefixo da API: as rotas HTML continuam respondendo com a pagina de erro
do FastAPI, e um `404` de `/jobs/<id>` nao pode virar JSON de repente.
"""

from __future__ import annotations

import logging
from collections.abc import Mapping

from fastapi import HTTPException, Request
from fastapi.exception_handlers import (
    http_exception_handler,
    request_validation_exception_handler,
)
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.responses import Response

logger = logging.getLogger(__name__)

API_PREFIX = "/api/v1"
API_VERSION = "1"
API_VERSION_HEADER = "X-API-Version"

UNAUTHORIZED = "unauthorized"
NOT_FOUND = "not_found"
INVALID_REQUEST = "invalid_request"
JOB_NOT_COMPLETED = "job_not_completed"
JOB_ALREADY_FINISHED = "job_already_finished"
RATE_LIMITED = "rate_limited"
INTERNAL_ERROR = "internal_error"

UNEXPECTED_MESSAGE = "erro interno; consulte o log do servidor"

STATUS_CODES: dict[int, str] = {
    400: INVALID_REQUEST,
    401: UNAUTHORIZED,
    404: NOT_FOUND,
    409: JOB_NOT_COMPLETED,
    422: INVALID_REQUEST,
    429: RATE_LIMITED,
    500: INTERNAL_ERROR,
}
"""Codigo default por status, para o erro que nao trouxe um codigo proprio."""


class ApiError(Exception):
    """Erro da API com codigo proprio.

    Existe porque o `detail` de `HTTPException` e uma string so: a CA-015.7 pede
    um codigo estavel **e** uma mensagem legivel, e derivar o codigo da
    mensagem seria fragil por acento e por reescrita de texto.

    Excecao comum, e nao `dataclass(frozen=True, slots=True)`: o Starlette zera
    `__traceback__` da excecao ao trata-la, e uma dataclass congelada com slots
    recusa essa atribuicao — o erro da API viraria um `TypeError` 500.
    """

    def __init__(
        self,
        *,
        status_code: int,
        code: str,
        message: str,
        headers: Mapping[str, str] | None = None,
    ) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.code = code
        self.message = message
        self.headers = headers
        """Cabecalhos da resposta, como o `Retry-After` do `429` (CA-015.9)."""


def error_payload(code: str, message: str) -> dict[str, str]:
    return {"error": code, "message": message}


def error_response(
    status_code: int, code: str, message: str, headers: Mapping[str, str] | None = None
) -> JSONResponse:
    return JSONResponse(
        error_payload(code, message),
        status_code=status_code,
        headers={API_VERSION_HEADER: API_VERSION, **dict(headers or {})},
    )


def is_api_request(request: Request) -> bool:
    return request.url.path.startswith(API_PREFIX)


async def handle_api_error(request: Request, exc: Exception) -> Response:
    """`ApiError` -> JSON padronizado. Fora da API tambem: ela so e levantada la."""
    assert isinstance(exc, ApiError)  # noqa: S101 - registrado so para este tipo
    return error_response(exc.status_code, exc.code, exc.message, exc.headers)


async def handle_http_exception(request: Request, exc: Exception) -> Response:
    """`HTTPException` dentro de `/api/v1` ganha o formato da CA-015.7."""
    assert isinstance(exc, HTTPException)  # noqa: S101 - registrado so para este tipo
    if not is_api_request(request):
        return await http_exception_handler(request, exc)
    code = STATUS_CODES.get(exc.status_code, INTERNAL_ERROR)
    response = error_response(exc.status_code, code, str(exc.detail))
    for name, value in (exc.headers or {}).items():
        response.headers[name] = value
    return response


async def handle_unexpected_error(request: Request, exc: Exception) -> Response:
    """Falha nao prevista dentro de `/api/v1` vira `500` no formato da CA-015.7.

    Fora da API a excecao e **relancada**: a UI continua com a pagina de erro do
    FastAPI, e engolir o erro aqui esconderia o traceback de quem desenvolve.

    A mensagem nao carrega o texto da excecao de proposito. Ela pode conter
    caminho de arquivo, SQL ou trecho de configuracao, e a API e a borda que um
    script expoe para fora; o detalhe fica no log, que ja registra o traceback.
    """
    if not is_api_request(request):
        raise exc
    logger.exception("falha nao tratada em %s", request.url.path)
    return error_response(500, INTERNAL_ERROR, UNEXPECTED_MESSAGE)


async def handle_validation_error(request: Request, exc: Exception) -> Response:
    """Corpo ou query invalidos viram `400`, e nao o `422` do FastAPI.

    A CA-015.7 lista `400` para input invalido e nao menciona `422`; quem chama
    a API de um script trata uma faixa de erro so para "mandei errado".
    """
    assert isinstance(exc, RequestValidationError)  # noqa: S101 - registrado so para este tipo
    if not is_api_request(request):
        return await request_validation_exception_handler(request, exc)
    return error_response(400, INVALID_REQUEST, _first_problem(exc))


def _first_problem(exc: RequestValidationError) -> str:
    """Uma linha legivel: campo + motivo do primeiro erro.

    Primeiro e nao todos: a mensagem e para humano ler no terminal, e o detalhe
    completo do pydantic (com `ctx`, `input` e `url`) nao ajuda quem so digitou
    a URL errada.
    """
    problems = exc.errors()
    if not problems:
        return "requisicao invalida"
    first = problems[0]
    campo = ".".join(str(part) for part in first.get("loc", ()) if part != "body") or "corpo"
    return f"{campo}: {first.get('msg', 'valor invalido')}"
