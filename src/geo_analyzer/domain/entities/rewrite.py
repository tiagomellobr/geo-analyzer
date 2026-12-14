"""Sugestao de reescrita de um trecho da pagina (SPEC-008)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from geo_analyzer.domain.entities.criterion import CriterionName


@dataclass(frozen=True, slots=True)
class RewriteSuggestion:
    """Um par antes/depois gerado sob demanda para um criterio (CA-008.2).

    `has_placeholder` nao e enfeite: ele diz que a sugestao contem lacuna
    marcada a preencher com fonte real (CA-008.5), e a UI precisa avisar antes
    que alguem publique o texto como esta.
    """

    id: str
    page_id: str
    target: CriterionName
    before: str
    after: str
    has_placeholder: bool = False
    created_at: datetime | None = None
