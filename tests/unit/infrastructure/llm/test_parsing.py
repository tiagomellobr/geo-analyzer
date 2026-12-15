"""T-002.1 — leitura da resposta do LLM (CA-002.4)."""

from __future__ import annotations

import pytest

from geo_analyzer.domain.ports.llm import LlmUnavailable
from geo_analyzer.infrastructure.llm.parsing import (
    parse_evaluation,
    parse_rewrite,
    parse_summary,
)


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


# ------------------------------------------------- T-008.4: antes/depois


def test_reescrita() -> None:
    draft = parse_rewrite('{"before": "Frase antiga.", "after": "Frase nova."}')

    assert draft.before == "Frase antiga."
    assert draft.after == "Frase nova."


def test_reescrita_embutida_em_prosa() -> None:
    """Modelo sem `response_format` devolve o JSON no meio do texto."""
    draft = parse_rewrite('Claro! {"before": "a b", "after": "c d"} Espero ter ajudado.')

    assert (draft.before, draft.after) == ("a b", "c d")


def test_reescrita_vira_um_paragrafo_so() -> None:
    draft = parse_rewrite('{"before": "a\\n\\n b", "after": "c   d"}')

    assert draft.before == "a b"
    assert draft.after == "c d"


@pytest.mark.parametrize(
    "raw",
    [
        '{"after": "so o depois"}',
        '{"before": "so o antes"}',
        '{"before": "", "after": "x"}',
        '{"before": "x", "after": "   "}',
        '{"before": 7, "after": "x"}',
        "sem json nenhum",
    ],
)
def test_reescrita_incompleta_e_indisponibilidade(raw: str) -> None:
    with pytest.raises(LlmUnavailable):
        parse_rewrite(raw)


def test_reescrita_longa_e_cortada() -> None:
    from geo_analyzer.infrastructure.llm.parsing import MAX_REWRITE_CHARS

    draft = parse_rewrite('{"before": "' + "a" * 5000 + '", "after": "b"}')

    assert len(draft.before) == MAX_REWRITE_CHARS


# ---------------------------------------------------------- rubricas (CA-022.5)


def test_rubrica_completa() -> None:
    from geo_analyzer.infrastructure.llm.parsing import parse_rubric

    nota = parse_rubric('{"score": 4, "rationale": "A fonte sustenta a afirmacao."}')

    assert nota.value == 4.0
    assert nota.rationale == "A fonte sustenta a afirmacao."


def test_rubrica_fora_da_faixa_e_truncada_nao_recusada() -> None:
    """CA-022.5: `0` ou `9` ainda informam a direcao da avaliacao."""
    from geo_analyzer.infrastructure.llm.parsing import parse_rubric

    assert parse_rubric('{"score": 0, "rationale": "x"}').value == 1.0
    assert parse_rubric('{"score": 9, "rationale": "x"}').value == 5.0


def test_rubrica_nota_como_string_decimal() -> None:
    from geo_analyzer.infrastructure.llm.parsing import parse_rubric

    assert parse_rubric('{"score": "4,5", "rationale": "x"}').value == 4.5


@pytest.mark.parametrize(
    "raw",
    [
        '{"rationale": "sem nota"}',
        '{"score": null, "rationale": "x"}',
        '{"score": true, "rationale": "x"}',
        '{"score": "alta", "rationale": "x"}',
        '{"score": [4], "rationale": "x"}',
        "sem json nenhum",
    ],
)
def test_rubrica_sem_nota_e_indisponibilidade(raw: str) -> None:
    """Sem numero nao ha rubrica: inventar 3 seria fabricar medicao."""
    from geo_analyzer.infrastructure.llm.parsing import parse_rubric

    with pytest.raises(LlmUnavailable):
        parse_rubric(raw)


def test_rubrica_justificativa_longa_e_cortada() -> None:
    from geo_analyzer.infrastructure.llm.parsing import MAX_RATIONALE_CHARS, parse_rubric

    nota = parse_rubric('{"score": 3, "rationale": "' + "a" * 5000 + '"}')

    assert len(nota.rationale) == MAX_RATIONALE_CHARS
