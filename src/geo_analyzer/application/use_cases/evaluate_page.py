"""Avaliacao de uma pagina: heuristicas + LLM nos criterios subjetivos.

CA-002.2 e CA-002.6. Este caso de uso e o ponto onde o LLM entra e,
principalmente, o ponto onde ele pode faltar sem consequencia:

- sem `OPENROUTER_API_KEY`, os 13 criterios usam a heuristica e o job conclui
  normalmente, com o aviso `AI_DISABLED_WARNING` para a UI;
- com chave, os 4 criterios subjetivos passam a vir do LLM; qualquer um que
  falhe (timeout, 429 esgotado, JSON invalido) mantem o valor heuristico e
  acrescenta um aviso. **Nenhuma falha de LLM reprova a pagina.**

O caso de uso depende apenas de portas (`LlmGateway`) e de funcoes puras do
dominio: nao conhece OpenRouter, httpx nem banco.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field

from geo_analyzer.domain.criteria import evaluate_all
from geo_analyzer.domain.criteria.profiles import DEFAULT_PROFILE
from geo_analyzer.domain.criteria.score import GeoScore, calculate_geo_score
from geo_analyzer.domain.entities.criterion import CriterionName, CriterionResult
from geo_analyzer.domain.entities.page import PageContent
from geo_analyzer.domain.ports.llm import LlmEvaluation, LlmGateway, LlmUnavailable
from geo_analyzer.domain.ports.metrics import MetricsSink, NullMetrics
from geo_analyzer.observability import tracing
from geo_analyzer.observability.logging_setup import log_context

logger = logging.getLogger(__name__)

SUBJECTIVE_CRITERIA: tuple[CriterionName, ...] = (
    CriterionName.FLUENCY_OPTIMIZATION,
    CriterionName.TECHNICAL_TERMS,
    CriterionName.EASY_TO_UNDERSTAND,
    CriterionName.AUTHORITATIVE_TONE,
)
"""Criterios que o LLM avalia melhor que uma heuristica (SPEC-002, contexto)."""

AI_DISABLED_WARNING = "Análise de IA desabilitada: configure OPENROUTER_API_KEY"
"""Texto exato da CA-002.2, exibido pela UI e reaproveitado nos exports."""


@dataclass(frozen=True, slots=True)
class PageEvaluation:
    """Resultado completo da avaliacao de uma pagina."""

    results: Mapping[CriterionName, CriterionResult]
    score: GeoScore
    llm_criteria: tuple[CriterionName, ...] = field(default=())
    """Criterios cujo score veio do LLM. Vazio em modo heuristico."""

    warnings: tuple[str, ...] = field(default=())

    llm_disabled: bool = False
    """IA desligada para o job inteiro (sem chave ou modelo inutilizavel)."""

    llm_fallback_criteria: tuple[CriterionName, ...] = field(default=())
    """Criterios que tentaram o LLM e cairam na heuristica nesta pagina.

    Quem agrega varias paginas precisa saber *o que* falhou, nao so que algo
    falhou: um job de 50 paginas nao pode virar 200 avisos de texto livre.
    """

    @property
    def llm_used(self) -> bool:
        return bool(self.llm_criteria)


class EvaluatePageUseCase:
    """Avalia uma pagina pelos 13 criterios, usando o LLM quando disponivel."""

    def __init__(
        self,
        llm: LlmGateway | None = None,
        *,
        profile: str = DEFAULT_PROFILE,
        llm_criteria: Sequence[CriterionName] = SUBJECTIVE_CRITERIA,
        disabled_warning: str = AI_DISABLED_WARNING,
        metrics: MetricsSink | None = None,
    ) -> None:
        self._llm = llm
        self._profile = profile
        self._llm_criteria = tuple(llm_criteria)
        self._metrics = metrics or NullMetrics()
        """Para onde vai o `fallback` da CA-018.2. Default: ninguem mede."""
        self._disabled_warning = disabled_warning
        """Motivo exibido quando nao ha IA. Chave ausente e o caso default
        (CA-002.2); modelo indisponivel traz o detalhe da verificacao de subida
        (CA-002.3), porque "configure OPENROUTER_API_KEY" seria mentira ali."""

    async def execute(self, content: PageContent, *, profile: str | None = None) -> PageEvaluation:
        results: dict[CriterionName, CriterionResult] = evaluate_all(content)

        if self._llm is None or not self._llm.enabled:
            return self._finish(
                results,
                profile=profile,
                warnings=(self._disabled_warning,),
                llm_disabled=True,
            )

        evaluated, warnings = await self._apply_llm(content, results)
        return self._finish(
            results,
            profile=profile,
            warnings=warnings,
            llm_criteria=evaluated,
            llm_fallback_criteria=tuple(c for c in self._llm_criteria if c not in evaluated),
        )

    # ------------------------------------------------------------- internals

    async def _apply_llm(
        self,
        content: PageContent,
        results: dict[CriterionName, CriterionResult],
    ) -> tuple[tuple[CriterionName, ...], tuple[str, ...]]:
        """Substitui os criterios subjetivos pelo veredito do LLM, onde der.

        As chamadas saem juntas; o limite de simultaneidade e do gateway
        (`LLM_CONCURRENCY`, CA-002.7), nao deste caso de uso.
        """
        assert self._llm is not None  # noqa: S101 - garantido por execute()

        outcomes = await asyncio.gather(
            *(self._evaluate_one(content, criterion) for criterion in self._llm_criteria),
            return_exceptions=False,
        )

        evaluated: list[CriterionName] = []
        warnings: list[str] = []
        for criterion, outcome in zip(self._llm_criteria, outcomes, strict=True):
            if isinstance(outcome, LlmEvaluation):
                results[criterion] = _merge(results.get(criterion), criterion, outcome)
                evaluated.append(criterion)
            else:
                warnings.append(
                    f"Critério {criterion.value} avaliado por heurística: IA indisponível "
                    f"({outcome})"
                )
        return tuple(evaluated), tuple(warnings)

    async def _evaluate_one(
        self, content: PageContent, criterion: CriterionName
    ) -> LlmEvaluation | str:
        """`LlmEvaluation` no sucesso; o motivo da falha, como texto, no erro.

        O span `llm_evaluate` (CA-019.1) e o contexto de log com `criterion`
        (CA-017.2) abrem aqui, e nao no gateway: e aqui que se sabe *de qual
        criterio* e a inferencia, que e o atributo que torna o trace legivel.
        """
        assert self._llm is not None  # noqa: S101 - garantido por execute()
        with (
            log_context(criterion=criterion.value, page_url=content.url),
            tracing.span("llm_evaluate", criterion=criterion.value, url=content.url),
        ):
            try:
                return await self._llm.evaluate_criterion(
                    criterion=criterion,
                    page_url=content.url,
                    content_excerpt=content.text,
                )
            except LlmUnavailable as exc:
                # CA-018.2: o `fallback` e contado aqui porque so aqui ele
                # existe — de fora, uma heuristica que substituiu o LLM e uma
                # heuristica qualquer.
                self._metrics.llm_fallback(criterion=criterion.value)
                logger.warning(
                    "LLM indisponivel para %s em %s (%s): usando a heuristica",
                    criterion.value,
                    content.url,
                    exc,
                )
                return str(exc)

    def _finish(
        self,
        results: Mapping[CriterionName, CriterionResult],
        *,
        profile: str | None,
        warnings: Sequence[str],
        llm_criteria: Sequence[CriterionName] = (),
        llm_disabled: bool = False,
        llm_fallback_criteria: Sequence[CriterionName] = (),
    ) -> PageEvaluation:
        return PageEvaluation(
            results=dict(results),
            score=calculate_geo_score(results, profile or self._profile),
            llm_criteria=tuple(llm_criteria),
            warnings=tuple(warnings),
            llm_disabled=llm_disabled,
            llm_fallback_criteria=tuple(llm_fallback_criteria),
        )


def _merge(
    heuristic: CriterionResult | None,
    criterion: CriterionName,
    evaluation: LlmEvaluation,
) -> CriterionResult:
    """Score e recomendacao do LLM; evidencias da heuristica, que as acha no texto."""
    return CriterionResult(
        name=criterion,
        score=evaluation.score,
        passed=evaluation.score >= 50.0,
        details=evaluation.recommendation,
        evidence=heuristic.evidence if heuristic else (),
    )
