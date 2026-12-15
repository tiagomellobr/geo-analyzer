"""Tracing distribuido opcional (SPEC-019).

Desligado por default e **mesmo** desligado: sem `OTLP_ENDPOINT` nada do
OpenTelemetry e importado, nenhum provider e montado e `span()` devolve um
contexto vazio (CA-019.2). Por isso os pacotes de tracing sao um extra do
`pyproject` (`pip install -e ".[tracing]"`) e nao uma dependencia: a instalacao
padrao nao os baixa, e o codigo que os chama continua valido sem eles.

Com `OTLP_ENDPOINT` definido monta-se um `TracerProvider` com
`service.name = "geo-analyzer"`, exportador OTLP e as instrumentacoes de
FastAPI, httpx e SQLAlchemy. Os spans do fluxo de analise (CA-019.1) sao
abertos por `span()` nos casos de uso; os ids do span corrente entram nos logs
JSON pelo filtro de contexto (CA-019.3).

Falha de montagem nunca derruba o processo: tracing e diagnostico, e um coletor
fora do ar nao pode impedir o app de analisar paginas.
"""

from __future__ import annotations

import logging
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

from geo_analyzer.settings import Settings

logger = logging.getLogger(__name__)

SERVICE_NAME = "geo-analyzer"
"""`service.name` dos spans exportados (CA-019.2)."""

MISSING_EXTRA = (
    "OTLP_ENDPOINT esta definido mas os pacotes de tracing nao estao instalados; "
    'rode: pip install -e ".[tracing]" (ou deixe OTLP_ENDPOINT vazio)'
)

_tracer: Any = None
"""Tracer do OpenTelemetry, ou None com o tracing desligado."""

_provider: Any = None
"""Guardado so para o `shutdown`, que esvazia a fila do exportador."""


def enabled() -> bool:
    return _tracer is not None


def configure_tracing(settings: Settings, *, app: Any = None, engine: Any = None) -> bool:
    """Monta o pipeline OTLP se houver endpoint. True quando o tracing ficou ativo.

    `app` e `engine` sao instrumentados quando informados; os dois sao opcionais
    porque o processo worker nao tem app FastAPI.
    """
    global _tracer, _provider
    endpoint = settings.OTLP_ENDPOINT.strip()
    if not endpoint:
        return False
    if _tracer is not None:
        return True
    try:
        _provider, _tracer = _build_provider(endpoint)
    except ImportError:
        logger.warning(MISSING_EXTRA)
        return False
    except Exception:  # noqa: BLE001 - coletor fora do ar nao derruba o app
        logger.exception("tracing: falha ao montar o pipeline OTLP; seguindo sem tracing")
        _tracer = _provider = None
        return False
    _instrument(app=app, engine=engine)
    logger.info("tracing: exportando spans para %s (service.name=%s)", endpoint, SERVICE_NAME)
    return True


def _build_provider(endpoint: str) -> tuple[Any, Any]:
    from opentelemetry import trace
    from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
    from opentelemetry.sdk.resources import Resource
    from opentelemetry.sdk.trace import TracerProvider
    from opentelemetry.sdk.trace.export import BatchSpanProcessor

    provider = TracerProvider(resource=Resource.create({"service.name": SERVICE_NAME}))
    provider.add_span_processor(BatchSpanProcessor(OTLPSpanExporter(endpoint=endpoint)))
    trace.set_tracer_provider(provider)
    return provider, trace.get_tracer(SERVICE_NAME)


def _instrument(*, app: Any, engine: Any) -> None:
    """Instrumentacoes automaticas. Cada uma falha por si, sem levar as outras."""
    if app is not None:
        _safely("fastapi", lambda: _instrument_fastapi(app))
    _safely("httpx", _instrument_httpx)
    if engine is not None:
        _safely("sqlalchemy", lambda: _instrument_sqlalchemy(engine))


def _instrument_fastapi(app: Any) -> None:
    from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor

    FastAPIInstrumentor.instrument_app(app)


def _instrument_httpx() -> None:
    from opentelemetry.instrumentation.httpx import HTTPXClientInstrumentor

    HTTPXClientInstrumentor().instrument()


def _instrument_sqlalchemy(engine: Any) -> None:
    from opentelemetry.instrumentation.sqlalchemy import SQLAlchemyInstrumentor

    # O engine async expoe o sincrono em `sync_engine`, que e o que a
    # instrumentacao sabe envolver.
    SQLAlchemyInstrumentor().instrument(engine=getattr(engine, "sync_engine", engine))


def _safely(name: str, action: Any) -> None:
    try:
        action()
    except Exception:  # noqa: BLE001 - instrumentacao e opcional, uma a uma
        logger.warning("tracing: instrumentacao de %s indisponivel", name, exc_info=True)


@contextmanager
def span(name: str, **attributes: Any) -> Iterator[Any]:
    """Abre um span, ou nao faz nada com o tracing desligado (CA-019.1).

    Atributo `None` e omitido: `crawl_page` sem titulo nao grava `title=None`.
    Excecao marca o span como erro e volta a subir — o span nunca engole nada.
    """
    if _tracer is None:
        yield None
        return
    with _tracer.start_as_current_span(name) as current:
        for key, value in attributes.items():
            if value is not None:
                current.set_attribute(key, value)
        try:
            yield current
        except Exception as exc:
            _mark_error(current, exc)
            raise


def _mark_error(current: Any, exc: BaseException) -> None:
    try:
        from opentelemetry.trace import Status, StatusCode

        current.record_exception(exc)
        current.set_status(Status(StatusCode.ERROR, str(exc)))
    except Exception:  # noqa: BLE001 - marcar o span nao pode mascarar o erro real
        logger.debug("tracing: nao foi possivel marcar o span como erro", exc_info=True)


def current_ids() -> tuple[str, str] | None:
    """`(trace_id, span_id)` em hexadecimal do span corrente (CA-019.3).

    None com o tracing desligado ou fora de qualquer span — e e esse None que
    mantem os campos fora do log JSON em vez de enche-los de zeros.
    """
    if _tracer is None:
        return None
    try:
        from opentelemetry import trace

        context = trace.get_current_span().get_span_context()
        if not context.is_valid:
            return None
        return f"{context.trace_id:032x}", f"{context.span_id:016x}"
    except Exception:  # noqa: BLE001 - diagnostico nunca quebra quem esta logando
        return None


def shutdown() -> None:
    """Esvazia a fila do exportador no encerramento do processo."""
    global _tracer, _provider
    if _provider is not None:
        try:
            _provider.shutdown()
        except Exception:  # noqa: BLE001
            logger.debug("tracing: falha no shutdown do provider", exc_info=True)
    _tracer = _provider = None
