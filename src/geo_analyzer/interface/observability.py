"""Borda HTTP da observabilidade: `GET /metrics` e o middleware de metricas.

A rota existe sempre e so **responde** com `METRICS_ENABLED=true` (CA-018.1).
Registrar condicionalmente daria o mesmo 404 ao cliente, mas tiraria a rota do
app montado em teste e faria o estado desligado deixar de ser testavel.

O middleware mede toda requisicao HTTP, inclusive as da UI: `geo_http_*` e
metrica de infraestrutura (CA-018.3), e limita-la a `/api/v1` esconderia
justamente as telas pesadas. O label `path` e o padrao da rota — nunca a URL
pedida —, pela restricao de cardinalidade da SPEC-018.
"""

from __future__ import annotations

import time
from typing import Any

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import Response
from starlette.responses import Response as StarletteResponse

from geo_analyzer.infrastructure import metrics
from geo_analyzer.interface.deps import SettingsDep, SystemStatsDep

router = APIRouter(include_in_schema=False)

METRICS_DISABLED_DETAIL = "metricas desabilitadas (METRICS_ENABLED=false)"


@router.get("/metrics")
async def prometheus_metrics(
    request: Request, settings: SettingsDep, stats: SystemStatsDep
) -> Response:
    """Exposicao Prometheus (CA-018.1).

    Antes de renderizar, os numeros que vivem no banco sao relidos (CA-018.4).
    Falha nessa leitura **nao** derruba a raspagem: as metricas de evento ainda
    valem, e publicar zeros no lugar de uma consulta que falhou seria pior que
    omitir as series — um grafico em zero parece um sistema parado, e nao um
    sistema sem leitura.
    """
    if not settings.METRICS_ENABLED:
        raise HTTPException(status_code=404, detail=METRICS_DISABLED_DETAIL)
    await refresh_snapshot(stats, engine=getattr(request.app.state, "engine", None))
    return Response(content=metrics.METRICS.render(), media_type=metrics.CONTENT_TYPE)


async def refresh_snapshot(stats: Any, *, engine: Any) -> bool:
    """Reconsulta o banco e atualiza o `DbSnapshot`. False se a consulta falhou."""
    if stats is None:
        metrics.METRICS.snapshot.clear()
        return False
    try:
        jobs_by_status = await stats.jobs_by_status()
        pages = await stats.count_pages()
        pending = await stats.count_ready()
    except Exception:  # noqa: BLE001 - banco fora nao pode derrubar a raspagem
        metrics.METRICS.snapshot.clear()
        return False
    metrics.METRICS.snapshot.update(
        jobs_by_status=jobs_by_status,
        pages_analyzed=pages,
        queue_pending=pending,
        db_pool_in_use=metrics.pool_in_use(engine) if engine is not None else 0,
    )
    return True


async def http_metrics_middleware(request: Request, call_next: Any) -> StarletteResponse:
    """`geo_http_requests_total` e `geo_http_request_duration_seconds` (CA-018.3).

    A medicao vale tambem para a resposta de erro: um `finally` garante que uma
    excecao nao tratada entre como `500` em vez de sumir da contagem — a taxa de
    erro so e util se o erro aparecer nela.
    """
    started = time.perf_counter()
    status = 500
    try:
        response: StarletteResponse = await call_next(request)
        status = response.status_code
        return response
    finally:
        metrics.METRICS.observe_http(
            method=request.method,
            # Lido depois do roteamento: e ai que o Starlette grava a rota
            # casada no scope.
            path=metrics.route_path(request.scope),
            status=status,
            duration_secs=time.perf_counter() - started,
        )
