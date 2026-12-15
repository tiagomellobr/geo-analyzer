"""Cache de inferencias de LLM (CA-002.5).

Reanalisar a mesma pagina com o mesmo modelo e o mesmo prompt nao deve custar
tokens de novo. O cache e um decorador de `LlmGateway`: quem chama nao sabe se a
resposta veio da rede ou do banco.

A chave e `(url_hash, criterion, model, prompt_hash)`. `prompt_hash` cobre o
texto do prompt e a `PROMPT_VERSION`, de modo que mudar a rubrica de um criterio
invalida o cache sem precisar de migracao nem de limpeza manual.
"""

from __future__ import annotations

import hashlib
import logging
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Protocol

from geo_analyzer.domain.entities.criterion import CriterionName
from geo_analyzer.domain.ports.llm import (
    LlmEvaluation,
    LlmGateway,
    LlmUnavailable,
    RewriteDraft,
)
from geo_analyzer.infrastructure import metrics
from geo_analyzer.infrastructure.llm import prompts

logger = logging.getLogger(__name__)

CachedResponse = Mapping[str, object]


@dataclass(frozen=True, slots=True)
class LlmCacheKey:
    """Identidade de uma inferencia, igual ao indice unico da tabela."""

    url_hash: str
    criterion: str
    model: str
    prompt_hash: str


def hash_url(url: str) -> str:
    """Hash da URL: a chave nao precisa guardar a URL em claro."""
    return hashlib.sha256(url.strip().encode("utf-8")).hexdigest()


class LlmCacheStore(Protocol):
    """Armazenamento do cache. A implementacao SQL vive em `sql_cache.py`."""

    async def get(self, key: LlmCacheKey) -> CachedResponse | None: ...

    async def put(self, key: LlmCacheKey, response: CachedResponse) -> None: ...


class InMemoryLlmCacheStore:
    """Cache de processo. Util em testes e em execucoes sem banco."""

    def __init__(self) -> None:
        self._entries: dict[LlmCacheKey, CachedResponse] = {}

    async def get(self, key: LlmCacheKey) -> CachedResponse | None:
        return self._entries.get(key)

    async def put(self, key: LlmCacheKey, response: CachedResponse) -> None:
        self._entries[key] = dict(response)

    def __len__(self) -> int:
        return len(self._entries)


class CachedLlmGateway:
    """`LlmGateway` que consulta o cache antes de chamar o gateway interno.

    `LLM_CACHE_ENABLED=false` desliga apenas a **leitura** (CA-002.5): as
    respostas continuam sendo gravadas, para que desligar o cache em
    desenvolvimento nao deixe a tabela desatualizada.
    """

    def __init__(
        self,
        inner: LlmGateway,
        store: LlmCacheStore,
        *,
        model: str,
        max_content_chars: int,
        read_enabled: bool = True,
    ) -> None:
        self._inner = inner
        self._store = store
        self._model = model
        self._max_chars = max_content_chars
        self._read_enabled = read_enabled

    @property
    def enabled(self) -> bool:
        return self._inner.enabled

    async def evaluate_criterion(
        self,
        *,
        criterion: CriterionName,
        page_url: str,
        content_excerpt: str,
    ) -> LlmEvaluation:
        key = self._key(criterion=criterion, page_url=page_url, content_excerpt=content_excerpt)

        if self._read_enabled:
            hit = await self._read(key)
            if hit is not None:
                # CA-018.2: o acerto de cache e uma inferencia *servida*, nao
                # uma inferencia *paga*. Conta-la como `success` esconderia
                # exatamente o que o cache existe para mostrar.
                metrics.observe_llm("cache_hit")
                return hit

        evaluation = await self._inner.evaluate_criterion(
            criterion=criterion,
            page_url=page_url,
            content_excerpt=content_excerpt,
        )
        await self._write(key, evaluation)
        return evaluation

    async def summarize_page(
        self,
        *,
        page_url: str,
        title: str | None,
        scores: Mapping[CriterionName, float],
    ) -> str:
        """Sem cache: o resumo depende dos scores da execucao (SPEC-004)."""
        return await self._inner.summarize_page(page_url=page_url, title=title, scores=scores)

    async def suggest_rewrite(
        self,
        *,
        criterion: CriterionName,
        page_url: str,
        content_excerpt: str,
        retry: bool = False,
    ) -> RewriteDraft:
        """Sem cache, de proposito (CA-008.2).

        A reescrita e pedida sob demanda, por clique, e servir a sugestao
        anterior do cache faria o botao "gerar de novo" nao gerar nada — ainda
        por cima na re-solicitacao da CA-008.5, que existe justamente para
        obter uma resposta **diferente** da recusada.
        """
        return await self._inner.suggest_rewrite(
            criterion=criterion,
            page_url=page_url,
            content_excerpt=content_excerpt,
            retry=retry,
        )

    # ------------------------------------------------------------- internals

    def _key(self, *, criterion: CriterionName, page_url: str, content_excerpt: str) -> LlmCacheKey:
        messages = prompts.build_criterion_messages(
            criterion=criterion,
            page_url=page_url,
            content=content_excerpt,
            max_chars=self._max_chars,
        )
        return LlmCacheKey(
            url_hash=hash_url(page_url),
            criterion=criterion.value,
            model=self._model,
            prompt_hash=prompts.fingerprint(messages),
        )

    async def _read(self, key: LlmCacheKey) -> LlmEvaluation | None:
        """Falha de cache nunca derruba a analise: o pior caso e chamar a API."""
        try:
            stored = await self._store.get(key)
        except Exception as exc:  # noqa: BLE001 - cache e opcional por design
            logger.warning("leitura do cache de LLM falhou (%s): seguindo sem cache", exc)
            return None
        if stored is None:
            return None
        try:
            return LlmEvaluation(
                score=float(stored["score"]),  # type: ignore[arg-type]
                recommendation=str(stored["recommendation"]),
            )
        except (KeyError, TypeError, ValueError) as exc:
            logger.warning("entrada de cache de LLM invalida (%s): reavaliando", exc)
            return None

    async def _write(self, key: LlmCacheKey, evaluation: LlmEvaluation) -> None:
        try:
            await self._store.put(
                key,
                {"score": evaluation.score, "recommendation": evaluation.recommendation},
            )
        except Exception as exc:  # noqa: BLE001 - cache e opcional por design
            logger.warning("gravacao no cache de LLM falhou (%s): resultado nao cacheado", exc)


__all__ = [
    "CachedLlmGateway",
    "InMemoryLlmCacheStore",
    "LlmCacheKey",
    "LlmCacheStore",
    "LlmUnavailable",
    "hash_url",
]
