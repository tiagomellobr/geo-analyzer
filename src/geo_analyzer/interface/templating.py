"""Configuracao do Jinja2 para a UI.

Os globais incluem o rotulo de proxy (CA-001.5b): qualquer template que mostre
score tem o texto a mao, e o `base.html` o exibe no rodape de toda pagina.
"""

from __future__ import annotations

from pathlib import Path

from fastapi.templating import Jinja2Templates

from geo_analyzer.domain.criteria.catalog import CATALOG
from geo_analyzer.domain.criteria.score import PROXY_LABEL, SCORE_TYPE
from geo_analyzer.domain.entities.criterion import CriterionKind

TEMPLATES_DIR = Path(__file__).parent / "templates"

BADGE_CLASSES = {
    "green": "bg-emerald-100 text-emerald-800 ring-emerald-600/20",
    "yellow": "bg-amber-100 text-amber-800 ring-amber-600/20",
    "red": "bg-rose-100 text-rose-800 ring-rose-600/20",
}

BADGE_LABELS = {
    "green": "Bom",
    "yellow": "Regular",
    "red": "Ruim",
}
"""Rotulo legivel de cada badge. O valor do enum (`green`/`yellow`/`red`)
continua sendo o dado (filtro, CSV, JSON, banco); a UI mostra este texto."""


def criterion_label(name: str) -> str:
    """Rotulo legivel do criterio, vindo do catalogo."""
    for criterion, spec in CATALOG.items():
        if criterion.value == name:
            return spec.label
    return name


def criterion_kind(name: str) -> str:
    for criterion, spec in CATALOG.items():
        if criterion.value == name:
            return spec.kind.value
    return CriterionKind.INFORMATIVE.value


def build_templates() -> Jinja2Templates:
    templates = Jinja2Templates(directory=str(TEMPLATES_DIR))
    templates.env.globals.update(
        PROXY_LABEL=PROXY_LABEL,
        SCORE_TYPE=SCORE_TYPE,
        BADGE_CLASSES=BADGE_CLASSES,
        BADGE_LABELS=BADGE_LABELS,
        criterion_label=criterion_label,
        criterion_kind=criterion_kind,
    )
    return templates
