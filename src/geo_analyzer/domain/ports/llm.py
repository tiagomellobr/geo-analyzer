"""Porta de inferencia por LLM.

O dominio nao conhece OpenRouter, modelos nem HTTP: so o contrato "avalie este
criterio e devolva score com recomendacao".
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Protocol

from geo_analyzer.domain.entities.criterion import CriterionName


@dataclass(frozen=True, slots=True)
class LlmEvaluation:
    """Avaliacao de um criterio por LLM."""

    score: float
    recommendation: str

    def __post_init__(self) -> None:
        if not 0.0 <= self.score <= 100.0:
            raise ValueError(f"score do LLM deve ficar entre 0 e 100, recebido {self.score}")


@dataclass(frozen=True, slots=True)
class RewriteDraft:
    """Reescrita proposta pelo LLM para um trecho da pagina (CA-008.2).

    `before` e o trecho **copiado** da pagina, nao parafraseado: e ele que a
    guarda anti-fabricacao usa como ancora e que a UI mostra no modo
    antes/depois.
    """

    before: str
    after: str

    def __post_init__(self) -> None:
        if not self.before.strip() or not self.after.strip():
            raise ValueError("reescrita precisa de trecho original e de trecho proposto")


class LlmGateway(Protocol):
    """Inferencia textual.

    Implementacoes devem degradar com elegancia: timeout, erro ou resposta
    invalida levantam `LlmUnavailable`, e quem chama cai no fallback heuristico
    (CA-002.6). Nenhum job falha por ausencia de LLM.
    """

    @property
    def enabled(self) -> bool:
        """False quando nao ha chave configurada (CA-002.2)."""
        ...

    async def evaluate_criterion(
        self,
        *,
        criterion: CriterionName,
        page_url: str,
        content_excerpt: str,
    ) -> LlmEvaluation: ...

    async def summarize_page(
        self,
        *,
        page_url: str,
        title: str | None,
        scores: Mapping[CriterionName, float],
    ) -> str: ...

    async def suggest_rewrite(
        self,
        *,
        criterion: CriterionName,
        page_url: str,
        content_excerpt: str,
        retry: bool = False,
    ) -> RewriteDraft:
        """Sugere a reescrita de um trecho para elevar o criterio (CA-008.2).

        `retry=True` e a **unica** re-solicitacao permitida pela CA-008.5,
        feita depois de uma sugestao recusada pela guarda anti-fabricacao: o
        prompt reforca a proibicao de inventar dados.
        """
        ...


class LlmUnavailable(Exception):
    """LLM indisponivel ou resposta inutilizavel. Quem chama usa a heuristica."""


@dataclass(frozen=True, slots=True)
class RubricScore:
    """Nota de uma rubrica de Subjective Impression (CA-022.5).

    A nota chega truncada na faixa 1-5 por quem a leu; a justificativa e curta e
    existe para que o usuario possa conferir a nota contra o texto da rubrica,
    nunca para substituir o numero.
    """

    value: float
    rationale: str = ""


class SimulationEngine(Protocol):
    """Motor generativo simulado e juiz das rubricas (SPEC-022).

    Porta separada da `LlmGateway` de proposito: a avaliacao de criterio
    degrada para heuristica quando o LLM falha, e a simulacao **nao tem**
    fallback possivel (CA-022.7). Misturar as duas no mesmo contrato faria a
    simulacao parecer opcional para quem le o dominio.
    """

    @property
    def enabled(self) -> bool:
        """False sem `OPENROUTER_API_KEY`: a simulacao fica indisponivel."""
        ...

    @property
    def engine_model(self) -> str:
        """Modelo que responde como motor generativo (vai no rotulo da CA-022.8)."""
        ...

    @property
    def judge_model(self) -> str:
        """Modelo que pontua as rubricas (`SIM_JUDGE_MODEL`, CA-022.5)."""
        ...

    async def generate_answer(
        self,
        *,
        query: str,
        sources: Sequence[str],
        temperature: float,
    ) -> str:
        """Uma resposta do motor sobre as fontes numeradas. `LlmUnavailable` na falha."""
        ...

    async def judge_rubric(
        self,
        *,
        metric: str,
        query: str,
        answer: str,
        source_text: str,
        source_marker: str,
    ) -> RubricScore:
        """Pontua uma rubrica de uma fonte, de 1 a 5 (CA-022.5)."""
        ...
