"""Porta de inferencia por LLM.

O dominio nao conhece OpenRouter, modelos nem HTTP: so o contrato "avalie este
criterio e devolva score com recomendacao".
"""

from __future__ import annotations

from collections.abc import Mapping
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


class LlmUnavailable(Exception):
    """LLM indisponivel ou resposta inutilizavel. Quem chama usa a heuristica."""
