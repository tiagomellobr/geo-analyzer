"""Sparkline do historico, montada como string SVG no servidor (T-007.3).

Sem Chart.js e sem JavaScript nenhum, por restricao tecnica da SPEC-007: a
pagina de historico e HTML que funciona com script desligado.

Funcao pura: recebe scores e devolve `<svg>`. Nao conhece job, banco nem
template, o que a torna testavel por inspecao do proprio markup.

Duas decisoes de escala:

- **dominio fixo 0-100.** O GEO Score ja mora nessa faixa, e normalizar pelo
  min/max dos pontos faria uma variacao de 2 pontos parecer um despencamento.
  De graca, isso tambem resolve o caso de todos os scores iguais, que numa
  escala relativa dividiria por zero;
- **cor por badge.** Cada ponto recebe a cor do badge do seu proprio score
  (CA-001.5), entao a linha mostra tambem *em que faixa* o site andou, nao so
  a direcao.
"""

from __future__ import annotations

from collections.abc import Sequence
from html import escape

from geo_analyzer.domain.entities.page import Badge

WIDTH = 240.0
HEIGHT = 48.0
PADDING = 5.0
"""Margem interna: sem ela o circulo de um score 0 ou 100 sairia cortado."""
RADIUS = 2.6
SCORE_MIN = 0.0
SCORE_MAX = 100.0

BADGE_COLORS: dict[Badge, str] = {
    Badge.GREEN: "#16a34a",
    Badge.YELLOW: "#d97706",
    Badge.RED: "#dc2626",
}
LINE_COLOR = "#64748b"

EMPTY_LABEL = "Sem execucoes com score"


def render_sparkline(
    scores: Sequence[float],
    *,
    width: float = WIDTH,
    height: float = HEIGHT,
    label: str | None = None,
) -> str:
    """SVG da serie `scores`, do mais antigo ao mais recente.

    Serie vazia devolve um SVG com so o texto de ausencia — devolver string
    vazia obrigaria o template a decidir, e a decisao e sempre a mesma.
    Um unico ponto nao tem linha: desenha o circulo no centro.
    """
    title = escape(label or _default_label(scores))
    header = (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {_n(width)} {_n(height)}" '
        f'width="{_n(width)}" height="{_n(height)}" role="img" '
        f'aria-label="{title}" class="sparkline">'
        f"<title>{title}</title>"
    )
    if not scores:
        return (
            f"{header}"
            f'<text x="{_n(width / 2)}" y="{_n(height / 2 + 4)}" text-anchor="middle" '
            f'font-size="10" fill="{LINE_COLOR}">{escape(EMPTY_LABEL)}</text>'
            f"</svg>"
        )

    points = _points(scores, width=width, height=height)
    body = ""
    if len(points) > 1:
        path = " ".join(f"{_n(x)},{_n(y)}" for x, y in points)
        body += (
            f'<polyline fill="none" stroke="{LINE_COLOR}" stroke-width="1.5" '
            f'stroke-linejoin="round" stroke-linecap="round" points="{path}"/>'
        )
    for (x, y), score in zip(points, scores, strict=True):
        color = BADGE_COLORS[Badge.from_score(score)]
        body += f'<circle cx="{_n(x)}" cy="{_n(y)}" r="{_n(RADIUS)}" fill="{color}"/>'
    return f"{header}{body}</svg>"


def _points(
    scores: Sequence[float], *, width: float, height: float
) -> tuple[tuple[float, float], ...]:
    usable_w = max(1.0, width - 2 * PADDING)
    usable_h = max(1.0, height - 2 * PADDING)
    step = usable_w / (len(scores) - 1) if len(scores) > 1 else 0.0
    return tuple(
        (
            PADDING + index * step if len(scores) > 1 else width / 2,
            PADDING + (1 - _unit(score)) * usable_h,
        )
        for index, score in enumerate(scores)
    )


def _unit(score: float) -> float:
    """Score na faixa 0-1, com o dominio fixo 0-100 e recorte nas pontas."""
    clamped = min(SCORE_MAX, max(SCORE_MIN, score))
    return (clamped - SCORE_MIN) / (SCORE_MAX - SCORE_MIN)


def _default_label(scores: Sequence[float]) -> str:
    if not scores:
        return EMPTY_LABEL
    return (
        f"Historico de GEO Score: {len(scores)} execucao(oes), "
        f"de {scores[0]:.1f} a {scores[-1]:.1f}"
    )


def _n(value: float) -> str:
    """Numero curto e estavel no markup: 5.0 vira `5`, 23.456 vira `23.46`."""
    rounded = round(value, 2)
    return str(int(rounded)) if rounded == int(rounded) else f"{rounded:g}"
