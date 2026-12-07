"""Resumo da pagina gerado pelo LLM (T-004.2, CA-004.1).

Ao final da analise de cada pagina, os scores dos 8 criterios pontuaveis e o
titulo viram um paragrafo de 3 a 5 frases para quem escreve o conteudo.

O resumo e opcional por natureza: sem `OPENROUTER_API_KEY`, com o modelo fora
ou com o LLM falhando, o caso de uso devolve `None`, a coluna
`pages.llm_summary` fica NULL e a UI simplesmente nao mostra o card. Nenhuma
falha aqui reprova a pagina nem o job.
"""

from __future__ import annotations

import logging
from collections.abc import Mapping

from geo_analyzer.domain.criteria.catalog import scored_names
from geo_analyzer.domain.entities.criterion import CriterionName, CriterionResult
from geo_analyzer.domain.ports.llm import LlmGateway, LlmUnavailable

logger = logging.getLogger(__name__)


class GenerateLlmSummaryUseCase:
    """Gera o resumo textual de uma pagina ja avaliada."""

    def __init__(self, llm: LlmGateway | None) -> None:
        self._llm = llm

    @property
    def enabled(self) -> bool:
        """False sem gateway ou sem chave: nem vale tentar."""
        return self._llm is not None and self._llm.enabled

    async def execute(
        self,
        *,
        page_url: str,
        title: str | None,
        results: Mapping[CriterionName, CriterionResult],
    ) -> str | None:
        """O resumo, ou `None` quando nao ha IA ou ela falhou."""
        if self._llm is None or not self._llm.enabled:
            return None

        scores = {name: results[name].score for name in scored_names() if name in results}
        if not scores:
            return None

        try:
            return await self._llm.summarize_page(page_url=page_url, title=title, scores=scores)
        except LlmUnavailable as exc:
            logger.warning("resumo de IA indisponivel para %s (%s): seguindo sem", page_url, exc)
            return None
