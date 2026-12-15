"""T-019.2 a T-019.4 — tracing opcional (SPEC-019).

O OpenTelemetry e um **extra** (`pip install -e ".[tracing]"`): sem ele
instalado estes testes sao pulados, que e a prova viva da CA-019.2 — o resto da
suite roda inteira sem o pacote.
"""

from __future__ import annotations

import json
import logging
from collections.abc import Iterator
from io import StringIO
from typing import Any

import pytest

from geo_analyzer.observability import logging_setup, tracing
from geo_analyzer.settings import Settings
from tests.builders import settings_with

otel = pytest.importorskip(
    "opentelemetry.sdk.trace", reason='extra opcional: pip install -e ".[tracing]"'
)


@pytest.fixture
def exportador() -> Iterator[Any]:
    """Liga o tracing contra um exportador em memoria, sem rede nem coletor."""
    from opentelemetry.sdk.resources import Resource
    from opentelemetry.sdk.trace import TracerProvider
    from opentelemetry.sdk.trace.export import SimpleSpanProcessor
    from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

    memoria = InMemorySpanExporter()
    provider = TracerProvider(resource=Resource.create({"service.name": tracing.SERVICE_NAME}))
    provider.add_span_processor(SimpleSpanProcessor(memoria))
    tracing._tracer = provider.get_tracer(tracing.SERVICE_NAME)
    tracing._provider = provider
    yield memoria
    tracing.shutdown()


class TestDesligado:
    """CA-019.2 — sem `OTLP_ENDPOINT`, nenhum exportador e o overhead e nulo."""

    def test_sem_endpoint_nao_monta_nada(self, settings: Settings) -> None:
        assert settings.OTLP_ENDPOINT == ""
        assert tracing.configure_tracing(settings) is False
        assert tracing.enabled() is False

    def test_span_desligado_e_um_contexto_vazio(self) -> None:
        tracing.shutdown()
        with tracing.span("analyze_job", job_id="x") as atual:
            assert atual is None

    def test_sem_tracing_nao_ha_ids_para_correlacionar(self) -> None:
        tracing.shutdown()
        assert tracing.current_ids() is None

    def test_endpoint_vazio_com_espacos_tambem_conta_como_ausente(self, settings: Settings) -> None:
        assert tracing.configure_tracing(settings_with(settings, OTLP_ENDPOINT="   ")) is False


class TestSpans:
    """CA-019.1 — um span por subsistema, com atributos e status."""

    def test_span_registra_nome_e_atributos(self, exportador: Any) -> None:
        with tracing.span("crawl_page", url="https://e.com/a"):
            pass

        (span,) = exportador.get_finished_spans()
        assert span.name == "crawl_page"
        assert span.attributes["url"] == "https://e.com/a"

    def test_atributo_none_e_omitido(self, exportador: Any) -> None:
        with tracing.span("crawl_page", url="https://e.com/a", titulo=None):
            pass

        (span,) = exportador.get_finished_spans()
        assert "titulo" not in span.attributes

    def test_sub_spans_ficam_sob_o_span_raiz(self, exportador: Any) -> None:
        with tracing.span("analyze_job", job_id="job-1"):
            with tracing.span("discover_urls"):
                pass
            with tracing.span("crawl_page", url="https://e.com/a"):
                pass

        por_nome = {span.name: span for span in exportador.get_finished_spans()}
        raiz = por_nome["analyze_job"]
        assert por_nome["discover_urls"].parent.span_id == raiz.context.span_id
        assert por_nome["crawl_page"].parent.span_id == raiz.context.span_id

    def test_excecao_marca_o_span_como_erro_e_continua_subindo(self, exportador: Any) -> None:
        from opentelemetry.trace import StatusCode

        with pytest.raises(ValueError, match="quebrou"), tracing.span("analyze_page"):
            raise ValueError("quebrou")

        (span,) = exportador.get_finished_spans()
        assert span.status.status_code is StatusCode.ERROR
        assert span.events, "a excecao e registrada no span"


class TestCorrelacaoComLogs:
    """CA-019.3 — com tracing ativo, o log JSON carrega `trace_id`/`span_id`."""

    @pytest.fixture
    def saida(self, settings: Settings) -> Iterator[StringIO]:
        root = logging.getLogger()
        handlers, level = list(root.handlers), root.level
        handler = logging_setup.configure_logging(settings_with(settings, LOG_FORMAT="json"))
        buffer = StringIO()
        handler.setStream(buffer)  # type: ignore[attr-defined]
        yield buffer
        logging_setup.reset_for_tests()
        root.handlers[:] = handlers
        root.setLevel(level)

    def test_log_dentro_de_um_span_carrega_os_ids(self, exportador: Any, saida: StringIO) -> None:
        with tracing.span("analyze_job", job_id="job-1"):
            logging.getLogger("geo_analyzer.teste").info("andando")

        evento = json.loads(saida.getvalue().strip())
        assert len(evento["trace_id"]) == 32
        assert len(evento["span_id"]) == 16

    def test_fora_de_span_os_campos_nao_aparecem(self, exportador: Any, saida: StringIO) -> None:
        """Zeros no lugar de ids reais poluiriam a busca por trace."""
        logging.getLogger("geo_analyzer.teste").info("subindo")
        assert "trace_id" not in json.loads(saida.getvalue().strip())


class TestMontagem:
    """CA-019.2 — `OTLP_ENDPOINT` definido monta o pipeline; falha nao derruba."""

    def test_pacote_ausente_vira_aviso_e_segue_sem_tracing(
        self, settings: Settings, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
    ) -> None:
        def _sem_pacote(endpoint: str) -> tuple[Any, Any]:
            raise ImportError("no module named opentelemetry")

        monkeypatch.setattr(tracing, "_build_provider", _sem_pacote)
        tracing.shutdown()
        caplog.set_level("WARNING")

        ligado = tracing.configure_tracing(settings_with(settings, OTLP_ENDPOINT="http://x:4318"))

        assert ligado is False
        assert "pip install" in caplog.text

    def test_falha_de_montagem_nao_derruba_o_processo(
        self, settings: Settings, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        def _explode(endpoint: str) -> tuple[Any, Any]:
            raise RuntimeError("coletor inalcancavel")

        monkeypatch.setattr(tracing, "_build_provider", _explode)
        tracing.shutdown()

        assert (
            tracing.configure_tracing(settings_with(settings, OTLP_ENDPOINT="http://x:4318"))
            is False
        )
        assert tracing.enabled() is False

    def test_service_name_e_o_do_produto(self) -> None:
        assert tracing.SERVICE_NAME == "geo-analyzer"
