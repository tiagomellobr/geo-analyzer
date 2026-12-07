"""Porta de um criterio de analise."""

from __future__ import annotations

from typing import ClassVar, Protocol, runtime_checkable

from geo_analyzer.domain.entities.criterion import CriterionName, CriterionResult
from geo_analyzer.domain.entities.page import PageContent


@runtime_checkable
class Criterion(Protocol):
    """Avalia um aspecto do conteudo de uma pagina.

    Implementacoes sao puras: mesma entrada, mesma saida, sem I/O.
    """

    name: ClassVar[CriterionName]

    def evaluate(self, content: PageContent) -> CriterionResult:
        """Pontua o criterio de 0 a 100 sobre `content`."""
        ...
