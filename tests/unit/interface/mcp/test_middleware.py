"""T-023.5/T-023.8 — a ponte envelope -> protocolo (CA-023.5, CA-023.8)."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import pytest

from geo_analyzer.infrastructure import metrics
from geo_analyzer.interface.mcp.middleware import DEGRADADO, ERRO, OK, ToolObservability


@dataclass
class FakeCtx:
    """O minimo do `ServerRequestContext` que o middleware le."""

    method: str = "tools/call"
    params: dict[str, Any] | None = None


def _result(summary: str, **extras: Any) -> dict[str, Any]:
    estruturado: dict[str, Any] = {"summary": summary, "data": {}, "warnings": []}
    estruturado.update(extras)
    return {"content": [{"type": "text", "text": "{...}"}], "structuredContent": estruturado}


@pytest.fixture(autouse=True)
def _metricas_limpas() -> None:
    metrics.reset()


async def test_resumo_vira_o_primeiro_bloco_de_texto() -> None:
    """O modelo le o resumo mesmo em cliente que so mostra texto."""

    async def call_next(_: Any) -> dict[str, Any]:
        return _result("GEO Score 72,4 (amarelo).")

    saida = await ToolObservability()(FakeCtx(params={"name": "geo_analyze_text"}), call_next)
    assert isinstance(saida, dict)
    assert saida["content"][0]["text"] == "GEO Score 72,4 (amarelo)."
    assert len(saida["content"]) == 2


async def test_recusa_vira_is_error() -> None:
    """Sem isso o agente seguiria adiante com data nulo e inventaria o resto."""

    async def call_next(_: Any) -> dict[str, Any]:
        return _result("job nao concluido", error="job_not_completed")

    saida = await ToolObservability()(FakeCtx(params={"name": "geo_get_job_results"}), call_next)
    assert isinstance(saida, dict)
    assert saida["isError"] is True


async def test_sucesso_nao_marca_erro() -> None:
    async def call_next(_: Any) -> dict[str, Any]:
        return _result("tudo certo")

    saida = await ToolObservability()(FakeCtx(params={"name": "geo_guide"}), call_next)
    assert isinstance(saida, dict)
    assert "isError" not in saida or saida["isError"] is False


async def test_conta_a_chamada_por_tool_e_desfecho() -> None:
    async def call_next(_: Any) -> dict[str, Any]:
        return _result("ok")

    await ToolObservability()(FakeCtx(params={"name": "geo_guide"}), call_next)
    amostra = metrics.METRICS.render().decode("utf-8")
    assert 'geo_mcp_tool_calls_total{outcome="ok",tool="geo_guide"} 1.0' in amostra


async def test_resposta_com_aviso_conta_como_degradada() -> None:
    """IA fora do ar ou corte de contexto nao e erro, mas tambem nao e "ok"."""

    async def call_next(_: Any) -> dict[str, Any]:
        return _result("ok", warnings=["IA indisponivel"])

    saida = await ToolObservability()(FakeCtx(params={"name": "geo_analyze_text"}), call_next)
    assert isinstance(saida, dict)
    amostra = metrics.METRICS.render().decode("utf-8")
    assert f'outcome="{DEGRADADO}",tool="geo_analyze_text"' in amostra


async def test_excecao_e_contada_como_erro_e_propagada() -> None:
    async def call_next(_: Any) -> dict[str, Any]:
        raise RuntimeError("banco fora do ar")

    with pytest.raises(RuntimeError):
        await ToolObservability()(FakeCtx(params={"name": "geo_history"}), call_next)
    amostra = metrics.METRICS.render().decode("utf-8")
    assert f'outcome="{ERRO}",tool="geo_history"' in amostra


async def test_outros_metodos_passam_sem_toque() -> None:
    """`tools/list` e `initialize` nao tem envelope para reescrever."""
    marcador = {"tools": []}

    async def call_next(_: Any) -> dict[str, Any]:
        return marcador

    saida = await ToolObservability()(FakeCtx(method="tools/list"), call_next)
    assert saida is marcador
    assert OK  # desfecho usado so no caminho de tools/call
