"""T-018.1 e T-018.3 — as metricas e quem as alimenta (SPEC-018).

Aqui ficam as metricas de **evento**, que nascem de alguem ter visto algo
acontecer: a inferencia de LLM, o acerto de cache, o fallback heuristico e a
duracao do job. As recalculadas por consulta ao banco (CA-018.4) sao exercidas
em `tests/integration/test_observability.py`, onde ha banco.
"""

from __future__ import annotations

import json
from collections.abc import Iterator
from typing import Any

import httpx
import pytest
import respx

from geo_analyzer.application.use_cases.evaluate_page import EvaluatePageUseCase
from geo_analyzer.domain.entities.criterion import CriterionName
from geo_analyzer.domain.ports.llm import LlmEvaluation, LlmUnavailable
from geo_analyzer.domain.ports.metrics import NullMetrics
from geo_analyzer.infrastructure import metrics
from geo_analyzer.infrastructure.llm.cache import CachedLlmGateway, InMemoryLlmCacheStore
from geo_analyzer.infrastructure.llm.openrouter import OpenRouterGateway
from geo_analyzer.settings import Settings
from tests.builders import page_content

BASE_URL = "https://openrouter.test/api/v1"
CHAT_URL = f"{BASE_URL}/chat/completions"


@pytest.fixture(autouse=True)
def registry_limpo() -> Iterator[None]:
    """Cada teste comeca com contadores zerados."""
    metrics.reset()
    yield
    metrics.reset()


def _settings(**overrides: Any) -> Settings:
    values: dict[str, Any] = {
        "DATABASE_URL": "postgresql+asyncpg://u:p@localhost:5432/db",
        "OPENROUTER_API_KEY": "sk-test-123",
        "OPENROUTER_BASE_URL": BASE_URL,
        "OPENROUTER_MODEL": "modelo/teste",
        "LLM_CONCURRENCY": 2,
        "LLM_MAX_CONTENT_CHARS": 500,
        "RUN_EMBEDDED_WORKER": False,
    }
    values.update(overrides)
    return Settings(_env_file=None, **values)  # type: ignore[call-arg]


def _reply(score: float = 80.0, usage: dict[str, int] | None = None) -> dict[str, Any]:
    body = json.dumps({"score": score, "recommendation": "Siga assim."})
    payload: dict[str, Any] = {"choices": [{"message": {"role": "assistant", "content": body}}]}
    if usage is not None:
        payload["usage"] = usage
    return payload


def _series(name: str, **labels: str) -> float:
    """Valor de uma serie do registry, ou 0.0 se ela nao existir."""
    value = metrics.METRICS.registry.get_sample_value(name, labels or None)
    return 0.0 if value is None else float(value)


async def _evaluate(gateway: Any) -> Any:
    return await gateway.evaluate_criterion(
        criterion=CriterionName.FLUENCY_OPTIMIZATION,
        page_url="https://exemplo.com/artigo",
        content_excerpt="Um texto qualquer.",
    )


class TestSeriesNascemEmZero:
    """T-018.3: a serie existe antes do primeiro evento, para o alerta ter dado."""

    def test_todo_outcome_de_llm_aparece_zerado(self) -> None:
        for outcome in metrics.LLM_OUTCOMES:
            assert _series("geo_llm_requests_total", outcome=outcome) == 0.0

    def test_as_duas_direcoes_de_token_aparecem_zeradas(self) -> None:
        for direction in metrics.TOKEN_DIRECTIONS:
            assert _series("geo_llm_tokens_total", direction=direction) == 0.0


class TestInferencias:
    """CA-018.2 — `geo_llm_requests_total{outcome}` e `geo_llm_tokens_total`."""

    @respx.mock
    async def test_inferencia_boa_conta_success_e_os_tokens(self) -> None:
        respx.post(CHAT_URL).mock(
            return_value=httpx.Response(
                200, json=_reply(usage={"prompt_tokens": 120, "completion_tokens": 30})
            )
        )
        gateway = OpenRouterGateway(_settings())

        await _evaluate(gateway)
        await gateway.aclose()

        assert _series("geo_llm_requests_total", outcome="success") == 1.0
        assert _series("geo_llm_tokens_total", direction="prompt") == 120.0
        assert _series("geo_llm_tokens_total", direction="completion") == 30.0

    @respx.mock
    async def test_resposta_sem_usage_nao_quebra_a_inferencia(self) -> None:
        """O provedor nao e obrigado a mandar contagem de tokens."""
        respx.post(CHAT_URL).mock(return_value=httpx.Response(200, json=_reply()))
        gateway = OpenRouterGateway(_settings())

        await _evaluate(gateway)
        await gateway.aclose()

        assert _series("geo_llm_requests_total", outcome="success") == 1.0
        assert _series("geo_llm_tokens_total", direction="prompt") == 0.0

    @respx.mock
    async def test_inferencia_que_falha_conta_error_uma_vez_so(self) -> None:
        """As retentativas da CA-002.6 sao a mesma inferencia, nao tres."""
        respx.post(CHAT_URL).mock(return_value=httpx.Response(401, json={"error": "nao"}))
        gateway = OpenRouterGateway(_settings())

        with pytest.raises(LlmUnavailable):
            await _evaluate(gateway)
        await gateway.aclose()

        assert _series("geo_llm_requests_total", outcome="error") == 1.0
        assert _series("geo_llm_requests_total", outcome="success") == 0.0

    async def test_acerto_de_cache_nao_conta_como_success(self) -> None:
        """CA-018.2: o cache existe para mostrar a inferencia que **nao** foi paga."""

        class Gateway:
            enabled = True
            chamadas = 0

            async def evaluate_criterion(self, **kwargs: Any) -> LlmEvaluation:
                type(self).chamadas += 1
                metrics.observe_llm("success")
                return LlmEvaluation(score=70.0, recommendation="ok")

        cached = CachedLlmGateway(
            Gateway(),  # type: ignore[arg-type]
            InMemoryLlmCacheStore(),
            model="modelo/teste",
            max_content_chars=500,
        )

        await _evaluate(cached)
        await _evaluate(cached)

        assert _series("geo_llm_requests_total", outcome="success") == 1.0
        assert _series("geo_llm_requests_total", outcome="cache_hit") == 1.0


class TestFallback:
    """CA-018.2 — `outcome="fallback"` e o criterio que voltou para a heuristica."""

    async def test_criterio_que_cai_na_heuristica_conta_fallback(self) -> None:
        class Indisponivel:
            enabled = True

            async def evaluate_criterion(self, **kwargs: Any) -> LlmEvaluation:
                raise LlmUnavailable("timeout")

        caso = EvaluatePageUseCase(
            Indisponivel(),  # type: ignore[arg-type]
            llm_criteria=(CriterionName.FLUENCY_OPTIMIZATION, CriterionName.TECHNICAL_TERMS),
            metrics=metrics.METRICS,
        )

        avaliacao = await caso.execute(page_content())

        assert len(avaliacao.llm_fallback_criteria) == 2
        assert _series("geo_llm_requests_total", outcome="fallback") == 2.0

    async def test_sem_sink_o_caso_de_uso_nao_mede_nada(self) -> None:
        """`NullMetrics` e o default: teste de dominio nao monta metrica."""

        class Indisponivel:
            enabled = True

            async def evaluate_criterion(self, **kwargs: Any) -> LlmEvaluation:
                raise LlmUnavailable("timeout")

        caso = EvaluatePageUseCase(
            Indisponivel(),  # type: ignore[arg-type]
            llm_criteria=(CriterionName.FLUENCY_OPTIMIZATION,),
        )

        await caso.execute(page_content())

        assert _series("geo_llm_requests_total", outcome="fallback") == 0.0

    def test_null_metrics_aceita_a_chamada_e_nao_faz_nada(self) -> None:
        assert NullMetrics().llm_fallback(criterion="x") is None


class TestHttpELabels:
    """CA-018.3 e restricao de cardinalidade da SPEC-018."""

    def test_observa_contagem_e_duracao(self) -> None:
        metrics.METRICS.observe_http(
            method="GET", path="/jobs/{job_id}", status=200, duration_secs=0.3
        )

        assert (
            _series("geo_http_requests_total", method="GET", path="/jobs/{job_id}", status="200")
            == 1.0
        )
        assert (
            _series("geo_http_request_duration_seconds_count", method="GET", path="/jobs/{job_id}")
            == 1.0
        )

    def test_route_path_usa_o_padrao_da_rota_e_nao_a_url(self) -> None:
        class Rota:
            path = "/jobs/{job_id}"

        assert metrics.route_path({"route": Rota(), "path": "/jobs/abc-123"}) == "/jobs/{job_id}"

    def test_sem_rota_casada_o_path_vira_rotulo_fixo(self) -> None:
        """Um varredor de URLs criaria uma serie por caminho inventado."""
        assert metrics.route_path({"path": "/nao-existe-" + "x" * 50}) == "<desconhecido>"


class TestDuracaoDeJob:
    def test_observa_o_histograma(self) -> None:
        metrics.METRICS.observe_job(duration_secs=12.5)

        assert _series("geo_job_duration_seconds_count") == 1.0
        assert _series("geo_job_duration_seconds_sum") == 12.5


class TestUsage:
    @pytest.mark.parametrize(
        ("usage", "esperado"),
        [
            ({"prompt_tokens": 10, "completion_tokens": 5}, (10, 5)),
            ({"prompt_tokens": "x"}, (0, 0)),
            ({"prompt_tokens": -3}, (0, 0)),
            (None, (0, 0)),
            ("texto", (0, 0)),
        ],
    )
    def test_le_o_que_der_e_nao_levanta(self, usage: Any, esperado: tuple[int, int]) -> None:
        assert metrics.tokens_from_usage(usage) == esperado


class TestSnapshot:
    """CA-018.4 — sem leitura do banco, as series do banco nao saem."""

    def test_snapshot_sem_leitura_nao_publica_series(self) -> None:
        saida = metrics.METRICS.render().decode()
        assert "geo_jobs_total" not in saida
        assert "geo_queue_pending_jobs" not in saida

    def test_snapshot_atualizado_publica_os_valores_lidos(self) -> None:
        metrics.METRICS.snapshot.update(
            jobs_by_status={"completed": 7, "failed": 2},
            pages_analyzed=41,
            queue_pending=3,
            db_pool_in_use=1,
        )

        saida = metrics.METRICS.render().decode()

        assert _series("geo_jobs_total", status="completed") == 7.0
        assert _series("geo_jobs_total", status="failed") == 2.0
        assert _series("geo_jobs_total", status="cancelled") == 0.0
        assert _series("geo_pages_analyzed_total") == 41.0
        assert _series("geo_queue_pending_jobs") == 3.0
        assert _series("geo_db_pool_in_use") == 1.0
        assert "geo_jobs_total" in saida

    def test_pool_in_use_de_engine_que_nao_sabe_informar_vale_zero(self) -> None:
        assert metrics.pool_in_use(object()) == 0


class TestPoolDoBanco:
    """CA-018.3 — `geo_db_pool_in_use` sai do pool do SQLAlchemy."""

    def test_le_as_conexoes_em_uso_de_um_engine_de_verdade(self) -> None:
        from geo_analyzer.infrastructure.db.engine import create_engine

        engine = create_engine(_settings())
        try:
            assert metrics.pool_in_use(engine) == 0
        finally:
            engine.sync_engine.dispose()
