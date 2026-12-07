"""Verificacao do modelo na subida (CA-002.3).

Uma chamada leve a `GET /models` diz, antes do primeiro job, se a chave vale e
se o `OPENROUTER_MODEL` configurado existe. O resultado vai para o log.

Regra dura: **o app nunca aborta a subida por causa disto**. Chave invalida,
modelo inexistente ou OpenRouter fora do ar sao `warning` + modo heuristico.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass

from geo_analyzer.domain.ports.llm import LlmUnavailable
from geo_analyzer.infrastructure.llm.openrouter import OpenRouterGateway

logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class ModelCheck:
    """Resultado da verificacao, pronto para log e para a UI."""

    model: str
    checked: bool
    """False quando nao ha chave: nada foi perguntado ao OpenRouter."""

    available: bool | None
    """None quando a verificacao em si falhou (rede, chave invalida)."""

    detail: str

    @property
    def usable(self) -> bool:
        """Vale tentar usar o LLM? Falha de verificacao nao condena o modelo."""
        return self.checked and self.available is not False


async def check_model(gateway: OpenRouterGateway) -> ModelCheck:
    """Verifica o modelo configurado e registra o resultado em log."""
    model = gateway.model

    if not gateway.enabled:
        detail = "OPENROUTER_API_KEY ausente: analise por LLM desabilitada (modo heuristico)"
        logger.info(detail)
        return ModelCheck(model=model, checked=False, available=None, detail=detail)

    try:
        models = await gateway.list_models()
    except LlmUnavailable as exc:
        detail = f"nao foi possivel verificar o modelo {model}: {exc}"
        logger.warning("%s; o app segue no ar e cai na heuristica se as chamadas falharem", detail)
        return ModelCheck(model=model, checked=True, available=None, detail=detail)

    if model in models:
        detail = f"modelo {model} disponivel ({len(models)} modelos na conta)"
        logger.info(detail)
        return ModelCheck(model=model, checked=True, available=True, detail=detail)

    detail = (
        f"modelo {model} nao esta na lista de {len(models)} modelos disponiveis "
        "para esta chave: as avaliacoes cairao na heuristica"
    )
    logger.warning(detail)
    return ModelCheck(model=model, checked=True, available=False, detail=detail)
