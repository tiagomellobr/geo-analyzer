"""Configuracao do Jinja2 para a UI.

Os globais incluem o rotulo de proxy (CA-001.5b): qualquer template que mostre
score tem o texto a mao, e o `base.html` o exibe no rodape de toda pagina.
"""

from __future__ import annotations

from datetime import datetime
from pathlib import Path

from fastapi.templating import Jinja2Templates

from geo_analyzer.application.queries.action_plan import (
    INFORMATIVE_BLOCK_NOTE,
    INFORMATIVE_BLOCK_TITLE,
)
from geo_analyzer.application.queries.benchmark import (
    ADVANTAGE_MIN_SCORE,
    GAP_THRESHOLD,
    bar_class,
)
from geo_analyzer.domain.criteria.catalog import CATALOG
from geo_analyzer.domain.criteria.score import PROXY_LABEL, SCORE_TYPE
from geo_analyzer.domain.entities.criterion import CriterionKind
from geo_analyzer.domain.fabrication import UI_NOTICE as FABRICATION_NOTICE

TEMPLATES_DIR = Path(__file__).parent / "templates"

BADGE_CLASSES = {
    "green": "bg-emerald-100 text-emerald-800 ring-emerald-600/20",
    "yellow": "bg-amber-100 text-amber-800 ring-amber-600/20",
    "red": "bg-rose-100 text-rose-800 ring-rose-600/20",
}

EFFORT_CLASSES = {
    "baixo": "bg-emerald-50 text-emerald-700 ring-emerald-600/20",
    "medio": "bg-amber-50 text-amber-700 ring-amber-600/20",
    "alto": "bg-rose-50 text-rose-700 ring-rose-600/20",
}
"""Esforco estimado de implementacao pelo usuario (CA-008.1)."""

EFFORT_LABELS = {
    "baixo": "esforço baixo",
    "medio": "esforço médio",
    "alto": "esforço alto",
}

REC_STATUS_CLASSES = {
    "pendente": "geo-status-pendente",
    "em andamento": "geo-status-andamento",
    "concluída": "geo-status-concluida",
}
"""Classe CSS de cada status no relatorio estatico (CA-010.3).

Chaveado pelo valor do enum, que e o rotulo literal da CA-010.2; o sufixo da
classe e sem acento porque ele vai dentro de um seletor CSS."""

REC_STATUS_BADGE_CLASSES = {
    "pendente": "bg-slate-100 text-slate-700 ring-slate-400/30",
    "em andamento": "bg-amber-100 text-amber-800 ring-amber-600/20",
    "concluída": "bg-emerald-100 text-emerald-800 ring-emerald-600/20",
}
"""Mesma escala de cor dos badges de score, para o status na UI (CA-010.2)."""

RANK_ADVICE_CLASSES = {
    "loss": "border-rose-300 bg-rose-50 text-rose-900",
    "gain": "border-emerald-300 bg-emerald-50 text-emerald-900",
    "neutral": "border-slate-300 bg-slate-50 text-slate-800",
    "unknown": "border-slate-300 bg-slate-50 text-slate-800",
}
"""CA-008.4: o aviso muda de cor com a faixa, porque muda de sinal."""

BADGE_LABELS = {
    "green": "Bom",
    "yellow": "Regular",
    "red": "Ruim",
}
"""Rotulo legivel de cada badge. O valor do enum (`green`/`yellow`/`red`)
continua sendo o dado (filtro, CSV, JSON, banco); a UI mostra este texto."""


WORKER_HEALTH_LABELS = {
    "ok": "recente",
    "stale": "parado há mais de 60s",
    "absent": "nenhum worker registrado",
    "unknown": "não foi possível consultar",
}
"""Texto do heartbeat no painel de saude (CA-020.1), por `WorkerHealth`."""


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


def criterion_effort(name: str) -> str:
    """Esforco estimado de implementacao do criterio, vindo do catalogo (CA-008.1)."""
    for criterion, spec in CATALOG.items():
        if criterion.value == name:
            return spec.effort
    return "medio"


def format_moment(moment: datetime | None) -> str:
    """Data e hora legiveis, ou travessao.

    Os instantes sao gravados em UTC e exibidos em UTC, com o sufixo explicito:
    o app e self-hosted e o fuso do navegador nao chega ao servidor, entao
    inventar um horario local seria pior que mostrar o verdadeiro.
    """
    if moment is None:
        return "—"
    return moment.strftime("%d/%m/%Y %H:%M UTC")


def format_points(points: float | None) -> str:
    """Impacto em pontos de GEO Score, sempre com uma casa."""
    if points is None:
        return "—"
    return f"{points:.1f}"


def format_percent(value: float | None) -> str:
    """Percentual do paper com sinal explicito (`+42,6%` / `-8,7%`)."""
    if value is None:
        return "—"
    return f"{value:+.1f}%".replace(".", ",")


def format_delta(delta: float | None) -> str:
    """Variacao com sinal explicito (`+3.2` / `-5.0`), ou travessao."""
    if delta is None:
        return "—"
    return f"{delta:+.1f}"


def format_impression(value: float | None) -> str:
    """Fracao de visibilidade (0-1) como percentual sem sinal (`12,3%`).

    PAWC e Word Count normalizados somam 1 entre as fontes (CA-022.4), entao a
    leitura natural e "que parte da resposta veio desta fonte" — percentual,
    nao a fracao crua. Sem sinal, ao contrario do ganho da Eq. 4.
    """
    if value is None:
        return "—"
    return f"{value * 100:.1f}%".replace(".", ",")


def format_tokens(value: int | None) -> str:
    """Contagem de tokens com separador de milhar (`73.000`).

    Um teto de custo e numero que o usuario le para decidir se executa; sem o
    separador, `73000` e `730000` sao a mesma mancha na tela.
    """
    if value is None:
        return "—"
    return f"{value:,}".replace(",", ".")


def build_templates() -> Jinja2Templates:
    templates = Jinja2Templates(directory=str(TEMPLATES_DIR))
    templates.env.globals.update(
        PROXY_LABEL=PROXY_LABEL,
        SCORE_TYPE=SCORE_TYPE,
        BADGE_CLASSES=BADGE_CLASSES,
        WORKER_HEALTH_LABELS=WORKER_HEALTH_LABELS,
        BADGE_LABELS=BADGE_LABELS,
        criterion_label=criterion_label,
        criterion_kind=criterion_kind,
        criterion_effort=criterion_effort,
        format_moment=format_moment,
        format_delta=format_delta,
        format_points=format_points,
        format_percent=format_percent,
        format_impression=format_impression,
        format_tokens=format_tokens,
        EFFORT_CLASSES=EFFORT_CLASSES,
        EFFORT_LABELS=EFFORT_LABELS,
        RANK_ADVICE_CLASSES=RANK_ADVICE_CLASSES,
        REC_STATUS_CLASSES=REC_STATUS_CLASSES,
        REC_STATUS_BADGE_CLASSES=REC_STATUS_BADGE_CLASSES,
        FABRICATION_NOTICE=FABRICATION_NOTICE,
        INFORMATIVE_TITLE=INFORMATIVE_BLOCK_TITLE,
        INFORMATIVE_NOTE=INFORMATIVE_BLOCK_NOTE,
        # CA-009.2/CA-009.3: a cor da barra e os cortes do benchmark sao regra
        # testada na query, nao condicional no Jinja.
        bar_class=bar_class,
        GAP_THRESHOLD=GAP_THRESHOLD,
        ADVANTAGE_MIN_SCORE=ADVANTAGE_MIN_SCORE,
    )
    return templates
