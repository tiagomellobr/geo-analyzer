"""Criterios de analise: identidade, natureza e resultado."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum


class CriterionName(StrEnum):
    """Os 13 criterios avaliados.

    Os 8 primeiros sao os metodos do paper com ganho positivo de PAWC; o
    `keyword_stuffing` e o unico metodo que piorou a visibilidade; os 4 ultimos
    sao heuristicas de SEO classico nao avaliadas pelo estudo.
    """

    # Pontuaveis (metodos do paper, Tabela 1)
    QUOTATION_ADDITION = "quotation_addition"
    STATISTICS_ADDITION = "statistics_addition"
    FLUENCY_OPTIMIZATION = "fluency_optimization"
    CITE_SOURCES = "cite_sources"
    TECHNICAL_TERMS = "technical_terms"
    EASY_TO_UNDERSTAND = "easy_to_understand"
    AUTHORITATIVE_TONE = "authoritative_tone"
    UNIQUE_WORDS = "unique_words"

    # Anti-padrao (unico metodo do paper com delta negativo)
    KEYWORD_STUFFING = "keyword_stuffing"

    # Informativos (fora do estudo e fora do score)
    CONTENT_STRUCTURE = "content_structure"
    METADATA_QUALITY = "metadata_quality"
    SCHEMA_MARKUP = "schema_markup"
    CONTENT_DEPTH = "content_depth"


class CriterionKind(StrEnum):
    """Como o criterio participa do GEO Score."""

    SCORED = "scored"
    """Entra na soma ponderada."""

    ANTIPATTERN = "antipattern"
    """Nao soma: penaliza o score quando detectado."""

    INFORMATIVE = "informative"
    """Nao entra no score; exibido como diagnostico."""


@dataclass(frozen=True, slots=True)
class CriterionResult:
    """Resultado da avaliacao de um criterio em uma pagina.

    `score` e sempre 0-100 e sempre "maior e melhor" — inclusive para o
    anti-padrao, onde 100 significa "nenhum stuffing detectado". Quem precisa da
    leitura invertida usa `severity`.
    """

    name: CriterionName
    score: float
    passed: bool
    details: str
    evidence: tuple[str, ...] = field(default=())

    def __post_init__(self) -> None:
        if not 0.0 <= self.score <= 100.0:
            raise ValueError(
                f"score de {self.name} deve ficar entre 0 e 100, recebido {self.score}"
            )

    @property
    def severity(self) -> float:
        """Leitura invertida do score, em 0-1. Usada pelo anti-padrao."""
        return (100.0 - self.score) / 100.0

    @property
    def gap(self) -> float:
        """Quanto falta para 100. Base da priorizacao de recomendacoes (T-008.1)."""
        return 100.0 - self.score
