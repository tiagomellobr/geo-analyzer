"""T-004.2 — `GenerateLlmSummaryUseCase` (CA-004.1). Sem rede, sem banco."""

from __future__ import annotations

from collections.abc import Mapping

from geo_analyzer.application.use_cases.generate_summary import GenerateLlmSummaryUseCase
from geo_analyzer.domain.criteria.catalog import scored_names
from geo_analyzer.domain.entities.criterion import CriterionName
from geo_analyzer.domain.ports.llm import LlmEvaluation, LlmUnavailable
from tests.builders import all_scored_at, results

URL = "https://exemplo.com/artigo"
RESUMO = (
    "A pagina cita boas fontes. Faltam estatisticas. "
    "O tom e seguro. Acrescente citacoes de especialistas."
)


class FakeSummaryLlm:
    """Gateway que registra o que recebeu e devolve um resumo fixo (ou falha)."""

    def __init__(self, *, enabled: bool = True, error: str | None = None) -> None:
        self._enabled = enabled
        self._error = error
        self.calls: list[dict[str, object]] = []

    @property
    def enabled(self) -> bool:
        return self._enabled

    async def evaluate_criterion(self, **kwargs: object) -> LlmEvaluation:
        raise AssertionError("o resumo nao avalia criterios")

    async def summarize_page(
        self,
        *,
        page_url: str,
        title: str | None,
        scores: Mapping[CriterionName, float],
    ) -> str:
        self.calls.append({"page_url": page_url, "title": title, "scores": dict(scores)})
        if self._error:
            raise LlmUnavailable(self._error)
        return RESUMO


async def test_com_gateway_devolve_o_resumo() -> None:
    llm = FakeSummaryLlm()
    use_case = GenerateLlmSummaryUseCase(llm)

    resumo = await use_case.execute(page_url=URL, title="Artigo", results=all_scored_at(70.0))

    assert resumo == RESUMO
    assert llm.calls[0]["page_url"] == URL
    assert llm.calls[0]["title"] == "Artigo"


async def test_envia_so_os_8_criterios_pontuaveis() -> None:
    """CA-004.1: o prompt leva os scores dos 8 pontuaveis, nao anti-padrao nem informativos."""
    llm = FakeSummaryLlm()
    entrada = all_scored_at(70.0) | results(content_depth=10, schema_markup=0)

    await GenerateLlmSummaryUseCase(llm).execute(page_url=URL, title=None, results=entrada)

    enviados = llm.calls[0]["scores"]
    assert isinstance(enviados, dict)
    assert tuple(enviados) == scored_names()
    assert len(enviados) == 8
    assert CriterionName.KEYWORD_STUFFING not in enviados
    assert CriterionName.CONTENT_DEPTH not in enviados


async def test_sem_gateway_devolve_none() -> None:
    """Sem chave, a coluna fica NULL (CA-004.1)."""
    use_case = GenerateLlmSummaryUseCase(None)

    assert use_case.enabled is False
    assert await use_case.execute(page_url=URL, title="x", results=all_scored_at(70.0)) is None


async def test_gateway_sem_chave_nao_e_chamado() -> None:
    llm = FakeSummaryLlm(enabled=False)
    use_case = GenerateLlmSummaryUseCase(llm)

    assert await use_case.execute(page_url=URL, title="x", results=all_scored_at(70.0)) is None
    assert llm.calls == []


async def test_falha_do_llm_vira_none_sem_propagar() -> None:
    """Nenhuma falha de LLM reprova a pagina: sem resumo, segue o job."""
    llm = FakeSummaryLlm(error="timeout de 30s")

    resumo = await GenerateLlmSummaryUseCase(llm).execute(
        page_url=URL, title="x", results=all_scored_at(70.0)
    )

    assert resumo is None
    assert len(llm.calls) == 1


async def test_sem_criterio_pontuavel_nao_chama_o_llm() -> None:
    llm = FakeSummaryLlm()

    resumo = await GenerateLlmSummaryUseCase(llm).execute(
        page_url=URL, title="x", results=results(content_depth=50)
    )

    assert resumo is None
    assert llm.calls == []
