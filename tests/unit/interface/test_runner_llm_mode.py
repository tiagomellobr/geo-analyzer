"""CA-002.3 — modelo inutilizavel significa modo heuristico de verdade.

Antes da Fase 1 a verificacao de modelo era inerte: nada consumia o gateway.
Com o job rodando, deixar o gateway ligado custaria 4 chamadas fadadas ao erro
por pagina. Estes testes fixam a decisao de desligar a IA nesse caso.
"""

from __future__ import annotations

from geo_analyzer.application.use_cases.evaluate_page import AI_DISABLED_WARNING
from geo_analyzer.bootstrap import llm_disabled_warning as _llm_disabled_warning
from geo_analyzer.domain.entities.criterion import CriterionName
from geo_analyzer.infrastructure.llm.availability import ModelCheck
from geo_analyzer.interface.runner import AnalysisRunner
from geo_analyzer.settings import Settings
from tests.builders import page_content
from tests.doubles import InMemoryJobRepository, InMemoryPageRepository

MODEL = "fornecedor/modelo"


def _settings() -> Settings:
    return Settings(
        DATABASE_URL="postgresql+asyncpg://geo:geo@127.0.0.1:5433/geo_test",
        _env_file=None,  # type: ignore[call-arg]
    )


class _AlwaysOnLlm:
    """Gateway que responderia a tudo. Se for chamado, o modo heuristico falhou."""

    def __init__(self) -> None:
        self.calls = 0

    @property
    def enabled(self) -> bool:
        return True

    async def evaluate_criterion(self, **kwargs: object) -> object:
        self.calls += 1
        raise AssertionError("gateway nao deveria ser consultado em modo heuristico")

    async def summarize_page(self, **kwargs: object) -> str:
        raise AssertionError("gateway nao deveria ser consultado em modo heuristico")


def test_modelo_indisponivel_desliga_a_ia() -> None:
    check = ModelCheck(
        model=MODEL, checked=True, available=False, detail=f"modelo {MODEL} nao esta na lista"
    )

    aviso = _llm_disabled_warning(check)

    assert aviso is not None
    assert MODEL in aviso
    assert "OPENROUTER_API_KEY" not in aviso


def test_verificacao_que_falhou_nao_condena_a_ia() -> None:
    """Rede fora na subida nao e o mesmo que modelo invalido: vale tentar."""
    check = ModelCheck(model=MODEL, checked=True, available=None, detail="sem rota")

    assert _llm_disabled_warning(check) is None


def test_modelo_ok_nao_desliga_a_ia() -> None:
    check = ModelCheck(model=MODEL, checked=True, available=True, detail="disponivel")

    assert _llm_disabled_warning(check) is None


def test_sem_chave_usa_o_aviso_padrao_da_ca_002_2() -> None:
    """Chave ausente: o gateway ja se declara desabilitado, texto padrao serve."""
    check = ModelCheck(model=MODEL, checked=False, available=None, detail="chave ausente")

    assert _llm_disabled_warning(check) is None


async def test_runner_com_motivo_nao_consulta_o_gateway() -> None:
    gateway = _AlwaysOnLlm()
    runner = AnalysisRunner(
        settings=_settings(),
        jobs=InMemoryJobRepository(),
        pages=InMemoryPageRepository(),
        llm=gateway,  # type: ignore[arg-type]
        llm_disabled_warning="Análise de IA desabilitada: modelo fora",
    )

    evaluation = await runner._build_evaluate().execute(
        page_content(text="Um texto de exemplo com uma frase so.")
    )

    assert gateway.calls == 0
    assert evaluation.llm_disabled is True
    assert evaluation.warnings == ("Análise de IA desabilitada: modelo fora",)
    assert evaluation.results[CriterionName.FLUENCY_OPTIMIZATION].score >= 0


async def test_runner_sem_motivo_usa_o_gateway() -> None:
    runner = AnalysisRunner(
        settings=_settings(),
        jobs=InMemoryJobRepository(),
        pages=InMemoryPageRepository(),
        llm=None,
    )

    evaluation = await runner._build_evaluate().execute(page_content(text="Texto."))

    assert evaluation.warnings == (AI_DISABLED_WARNING,)


def test_runner_com_motivo_nao_gera_resumo() -> None:
    """CA-002.3 vale tambem para o resumo (CA-004.1): modelo fora, nada de chamada."""
    runner = AnalysisRunner(
        settings=_settings(),
        jobs=InMemoryJobRepository(),
        pages=InMemoryPageRepository(),
        llm=_AlwaysOnLlm(),  # type: ignore[arg-type]
        llm_disabled_warning="Análise de IA desabilitada: modelo fora",
    )

    assert runner._build_summarize().enabled is False


def test_runner_sem_motivo_gera_resumo_com_o_gateway() -> None:
    runner = AnalysisRunner(
        settings=_settings(),
        jobs=InMemoryJobRepository(),
        pages=InMemoryPageRepository(),
        llm=_AlwaysOnLlm(),  # type: ignore[arg-type]
    )

    assert runner._build_summarize().enabled is True
