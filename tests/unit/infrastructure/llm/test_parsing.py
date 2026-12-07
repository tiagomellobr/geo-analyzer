"""T-002.1 — leitura da resposta do LLM (CA-002.4)."""

from __future__ import annotations

import pytest

from geo_analyzer.domain.ports.llm import LlmUnavailable
from geo_analyzer.infrastructure.llm.parsing import parse_evaluation, parse_summary


def test_json_puro() -> None:
    evaluation = parse_evaluation('{"score": 72, "recommendation": "Divida os paragrafos."}')

    assert evaluation.score == 72.0
    assert evaluation.recommendation == "Divida os paragrafos."


def test_json_embutido_em_texto() -> None:
    """Modelo sem `response_format` devolve prosa em volta do objeto (CA-002.1)."""
    raw = 'Claro! Aqui esta:\n```json\n{"score": 50, "recommendation": "Adicione dados."}\n```'

    evaluation = parse_evaluation(raw)

    assert evaluation.score == 50.0
    assert evaluation.recommendation == "Adicione dados."


def test_score_como_string_decimal() -> None:
    assert parse_evaluation('{"score": "83,5", "recommendation": "ok"}').score == 83.5


@pytest.mark.parametrize(
    "raw",
    [
        "",
        "   ",
        "nao tenho como avaliar",
        "{isto nao e json}",
        '{"score": 72}',
        '{"recommendation": "falta o score"}',
        '{"score": null, "recommendation": "x"}',
        '{"score": true, "recommendation": "x"}',
        '{"score": "muito bom", "recommendation": "x"}',
        '{"score": 101, "recommendation": "x"}',
        '{"score": -1, "recommendation": "x"}',
        '{"score": 50, "recommendation": ""}',
        '{"score": 50, "recommendation": 42}',
        "[1, 2, 3]",
    ],
)
def test_resposta_invalida_vira_llm_unavailable(raw: str) -> None:
    """CA-002.4: JSON invalido ou score fora de 0-100 cai no fallback."""
    with pytest.raises(LlmUnavailable):
        parse_evaluation(raw)


def test_recomendacao_longa_e_truncada() -> None:
    evaluation = parse_evaluation('{"score": 10, "recommendation": "%s"}' % ("x" * 5000))

    assert len(evaluation.recommendation) == 1200


def test_resumo() -> None:
    assert parse_summary("```\nA pagina esta boa.\n```") == "A pagina esta boa."

    with pytest.raises(LlmUnavailable):
        parse_summary("   ")


def test_resumo_vira_um_paragrafo_so() -> None:
    assert (
        parse_summary("Primeira frase.\n\nSegunda   frase.\n") == "Primeira frase. Segunda frase."
    )


def test_resumo_longo_e_cortado() -> None:
    from geo_analyzer.infrastructure.llm.parsing import MAX_SUMMARY_CHARS

    resumo = parse_summary("palavra " * 1000)

    assert len(resumo) <= MAX_SUMMARY_CHARS + 1
    assert resumo.endswith("…")
