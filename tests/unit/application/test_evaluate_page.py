"""T-002.5 — fallback heuristico no caso de uso (CA-002.2, CA-002.6).

Sem rede e sem banco: o `LlmGateway` e um duplo de teste.
"""

from __future__ import annotations

from collections.abc import Mapping

import pytest

from geo_analyzer.application.use_cases.evaluate_page import (
    AI_DISABLED_WARNING,
    SUBJECTIVE_CRITERIA,
    EvaluatePageUseCase,
)
from geo_analyzer.domain.criteria import evaluate_all
from geo_analyzer.domain.criteria.score import calculate_geo_score
from geo_analyzer.domain.entities.criterion import CriterionName
from geo_analyzer.domain.ports.llm import LlmEvaluation, LlmUnavailable
from tests.builders import page_content

TEXT = (
    "Segundo a pesquisa do IBGE, 70% dos leitores abandonam textos longos. "
    "Portanto, a estrutura importa. No entanto, poucos autores medem isso. "
    "A taxa de retencao cresceu 2x apos a reescrita."
)


class FakeLlm:
    """Gateway de LLM controlado pelo teste."""

    def __init__(
        self,
        *,
        enabled: bool = True,
        scores: Mapping[CriterionName, float] | None = None,
        failing: frozenset[CriterionName] = frozenset(),
    ) -> None:
        self._enabled = enabled
        self._scores = scores or {}
        self._failing = failing
        self.calls: list[CriterionName] = []

    @property
    def enabled(self) -> bool:
        return self._enabled

    async def evaluate_criterion(
        self, *, criterion: CriterionName, page_url: str, content_excerpt: str
    ) -> LlmEvaluation:
        self.calls.append(criterion)
        if criterion in self._failing:
            raise LlmUnavailable("timeout de 30s na chamada ao LLM")
        return LlmEvaluation(
            score=self._scores.get(criterion, 90.0),
            recommendation=f"recomendacao do LLM para {criterion.value}",
        )

    async def summarize_page(
        self, *, page_url: str, title: str | None, scores: Mapping[CriterionName, float]
    ) -> str:
        return "resumo"


def content() -> object:
    return page_content(text=TEXT)


async def test_sem_gateway_tudo_heuristico_com_aviso() -> None:
    """CA-002.2: sem chave, o job conclui e a UI recebe o aviso exato da spec."""
    evaluation = await EvaluatePageUseCase().execute(content())  # type: ignore[arg-type]

    assert evaluation.llm_used is False
    assert evaluation.warnings == (AI_DISABLED_WARNING,)
    assert len(evaluation.results) == len(CriterionName)
    assert evaluation.results == evaluate_all(content())  # type: ignore[arg-type]
    assert evaluation.score.value == pytest.approx(
        calculate_geo_score(evaluate_all(content())).value  # type: ignore[arg-type]
    )


async def test_gateway_desabilitado_equivale_a_ausencia() -> None:
    llm = FakeLlm(enabled=False)

    evaluation = await EvaluatePageUseCase(llm).execute(content())  # type: ignore[arg-type]

    assert llm.calls == []
    assert evaluation.warnings == (AI_DISABLED_WARNING,)


async def test_llm_substitui_apenas_os_quatro_subjetivos() -> None:
    llm = FakeLlm(scores=dict.fromkeys(SUBJECTIVE_CRITERIA, 95.0))
    heuristic = evaluate_all(content())  # type: ignore[arg-type]

    evaluation = await EvaluatePageUseCase(llm).execute(content())  # type: ignore[arg-type]

    assert sorted(llm.calls) == sorted(SUBJECTIVE_CRITERIA)
    assert evaluation.llm_criteria == SUBJECTIVE_CRITERIA
    assert evaluation.warnings == ()
    for criterion in SUBJECTIVE_CRITERIA:
        result = evaluation.results[criterion]
        assert result.score == 95.0
        assert result.details == f"recomendacao do LLM para {criterion.value}"
        assert result.passed is True
    for criterion in CriterionName:
        if criterion not in SUBJECTIVE_CRITERIA:
            assert evaluation.results[criterion] == heuristic[criterion]


async def test_evidencias_da_heuristica_sobrevivem_ao_llm() -> None:
    """O LLM da score e texto; as evidencias destacadas vem da heuristica."""
    heuristic = evaluate_all(content())  # type: ignore[arg-type]
    criterion = CriterionName.FLUENCY_OPTIMIZATION
    assert heuristic[criterion].evidence  # pre-condicao do teste

    evaluation = await EvaluatePageUseCase(FakeLlm()).execute(content())  # type: ignore[arg-type]

    assert evaluation.results[criterion].evidence == heuristic[criterion].evidence


async def test_criterio_que_falha_mantem_a_heuristica_e_avisa() -> None:
    """CA-002.6: tentativas esgotadas devolvem o score heuristico e seguem."""
    falha = CriterionName.AUTHORITATIVE_TONE
    llm = FakeLlm(failing=frozenset({falha}))
    heuristic = evaluate_all(content())  # type: ignore[arg-type]

    evaluation = await EvaluatePageUseCase(llm).execute(content())  # type: ignore[arg-type]

    assert evaluation.results[falha] == heuristic[falha]
    assert falha not in evaluation.llm_criteria
    assert len(evaluation.warnings) == 1
    assert falha.value in evaluation.warnings[0]
    assert "timeout" in evaluation.warnings[0]
    # Os outros tres continuam vindo do LLM: uma falha nao derruba os demais.
    assert len(evaluation.llm_criteria) == len(SUBJECTIVE_CRITERIA) - 1


async def test_llm_inteiro_fora_nao_impede_o_score() -> None:
    llm = FakeLlm(failing=frozenset(SUBJECTIVE_CRITERIA))

    evaluation = await EvaluatePageUseCase(llm).execute(content())  # type: ignore[arg-type]

    assert evaluation.llm_used is False
    assert len(evaluation.warnings) == len(SUBJECTIVE_CRITERIA)
    assert evaluation.results == evaluate_all(content())  # type: ignore[arg-type]
    assert 0.0 <= evaluation.score.value <= 100.0


async def test_score_usa_o_perfil_pedido() -> None:
    use_case = EvaluatePageUseCase(FakeLlm())

    geral = await use_case.execute(content(), profile="geral")  # type: ignore[arg-type]
    factual = await use_case.execute(content(), profile="factual")  # type: ignore[arg-type]

    assert geral.score.profile == "geral"
    assert factual.score.profile == "factual"
    assert factual.score.weights_used != geral.score.weights_used


async def test_score_do_llm_entra_no_geo_score() -> None:
    """O veredito do LLM precisa mover o score, nao so a tela de detalhe."""
    baixo = FakeLlm(scores=dict.fromkeys(SUBJECTIVE_CRITERIA, 0.0))
    alto = FakeLlm(scores=dict.fromkeys(SUBJECTIVE_CRITERIA, 100.0))

    com_baixo = await EvaluatePageUseCase(baixo).execute(content())  # type: ignore[arg-type]
    com_alto = await EvaluatePageUseCase(alto).execute(content())  # type: ignore[arg-type]

    assert com_alto.score.value > com_baixo.score.value


async def test_fallback_criteria_nomeia_o_que_caiu() -> None:
    """Quem agrega paginas precisa do que falhou, nao de texto livre."""
    falha = CriterionName.AUTHORITATIVE_TONE
    llm = FakeLlm(failing=frozenset({falha}))

    evaluation = await EvaluatePageUseCase(llm).execute(content())  # type: ignore[arg-type]

    assert evaluation.llm_fallback_criteria == (falha,)
    assert evaluation.llm_disabled is False


async def test_sem_falha_nao_ha_fallback_criteria() -> None:
    evaluation = await EvaluatePageUseCase(FakeLlm()).execute(content())  # type: ignore[arg-type]

    assert evaluation.llm_fallback_criteria == ()


async def test_todos_falhando_listam_os_quatro() -> None:
    llm = FakeLlm(failing=frozenset(SUBJECTIVE_CRITERIA))

    evaluation = await EvaluatePageUseCase(llm).execute(content())  # type: ignore[arg-type]

    assert sorted(evaluation.llm_fallback_criteria) == sorted(SUBJECTIVE_CRITERIA)
    assert evaluation.llm_disabled is False  # a IA existe; ela so nao respondeu


async def test_ia_ausente_marca_llm_disabled() -> None:
    evaluation = await EvaluatePageUseCase().execute(content())  # type: ignore[arg-type]

    assert evaluation.llm_disabled is True
    assert evaluation.llm_fallback_criteria == ()


async def test_motivo_customizado_substitui_o_texto_da_chave() -> None:
    """CA-002.3: modelo indisponivel nao deve pedir para configurar a chave."""
    motivo = "Análise de IA desabilitada: modelo x/y nao esta disponivel"

    evaluation = await EvaluatePageUseCase(None, disabled_warning=motivo).execute(
        content()  # type: ignore[arg-type]
    )

    assert evaluation.warnings == (motivo,)
    assert evaluation.llm_disabled is True
