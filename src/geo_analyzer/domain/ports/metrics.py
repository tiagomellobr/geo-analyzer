"""Porta de metricas (SPEC-018).

O nucleo nao conhece Prometheus. Quando um caso de uso tem um fato que so ele
sabe — "este criterio caiu na heuristica" —, ele o conta por esta porta, e a
implementacao de verdade vive em `infrastructure/metrics.py`.

A porta e minima de proposito. Quase toda metrica da SPEC-018 e observavel de
fora do nucleo:

- `geo_jobs_total`, `geo_pages_analyzed_total` e `geo_queue_pending_jobs` sao
  **consultados no banco** na hora da coleta (CA-018.4), e nao contados aqui;
- `geo_job_duration_seconds` e medido pelo `AnalysisRunner`, na borda;
- `geo_llm_requests_total{success|cache_hit|error}` e `geo_llm_tokens_total` sao
  contados dentro do gateway de LLM e do cache dele.

Sobra `fallback`: o momento em que a avaliacao **desiste** do LLM e usa a
heuristica. Esse momento nao existe em lugar nenhum fora do caso de uso — do
lado de fora, um erro de LLM e um criterio avaliado por heuristica sao
indistinguiveis —, e por isso ele entra por uma porta em vez de por um import.
"""

from __future__ import annotations

from typing import Protocol


class MetricsSink(Protocol):
    """Para onde o nucleo manda o que so ele observa."""

    def llm_fallback(self, *, criterion: str) -> None:
        """Um criterio tentou o LLM e terminou na heuristica (CA-018.2)."""
        ...


class NullMetrics:
    """Sink que nao mede nada: o default de todo caso de uso.

    Existe para que um teste de dominio nao precise montar metrica nenhuma e
    para que um processo sem `METRICS_ENABLED` nao pague por contadores que
    ninguem vai ler.
    """

    __slots__ = ()

    def llm_fallback(self, *, criterion: str) -> None:
        return None
