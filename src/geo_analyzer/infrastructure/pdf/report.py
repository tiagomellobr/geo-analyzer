"""Relatorio PDF de um job com ReportLab (T-004.4, CA-004.2).

Sem browser, Chrome nem Puppeteer: o PDF e desenhado direto pelo ReportLab.

Estrutura:

1. **Capa** — URL do site, data da analise, GEO Score medio com badge,
   contadores e o rotulo de proxy (CA-001.5b: nenhum export sai sem ele);
2. **Como funciona a analise** (so com `?detail=true`) — o que o estudo mediu,
   de onde sai cada peso, a penalidade do anti-padrao e o que o score nao e
   (CA-004.3). Vem logo depois da capa: quem le o detalhe le a metodologia
   antes dos numeros;
3. **Tabela de paginas** — uma linha por pagina, score decrescente, falhas no fim;
4. **Uma secao por pagina** (so com `?detail=true`) — score, resumo da IA
   (CA-004.1) e os criterios agrupados como no detalhe da UI.

A fonte DejaVu Sans vai embutida no pacote (`fonts/`) e e registrada
explicitamente: as fontes padrao do PDF (Helvetica etc.) nao cobrem a
acentuacao do portugues de forma confiavel.

Este modulo recebe o `JobReport` pronto e nao consulta nada. A funcao
`render_job_report` e sincrona e pesada: a rota a chama via `asyncio.to_thread`.
"""

from __future__ import annotations

import io
from collections.abc import Iterable
from datetime import UTC, datetime
from functools import lru_cache
from pathlib import Path
from typing import Any, Final
from xml.sax.saxutils import escape

from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen.canvas import Canvas
from reportlab.platypus import (
    KeepTogether,
    PageBreak,
    Paragraph,
    SimpleDocTemplate,
    Spacer,
    Table,
    TableStyle,
)
from reportlab.platypus.flowables import Flowable

from geo_analyzer.application.queries.report import (
    JobReport,
    MethodologyCriterion,
    ReportMethodology,
    ReportPage,
)
from geo_analyzer.domain.entities.page import Badge

FONTS_DIR: Final = Path(__file__).parent / "fonts"
FONT: Final = "DejaVuSans"
FONT_BOLD: Final = "DejaVuSans-Bold"

BADGE_LABELS: Final[dict[Badge, str]] = {
    Badge.GREEN: "Bom",
    Badge.YELLOW: "Regular",
    Badge.RED: "Ruim",
}
BADGE_COLORS: Final[dict[Badge, colors.Color]] = {
    Badge.GREEN: colors.HexColor("#047857"),
    Badge.YELLOW: colors.HexColor("#b45309"),
    Badge.RED: colors.HexColor("#be123c"),
}
MUTED: Final = colors.HexColor("#64748b")
BORDER: Final = colors.HexColor("#cbd5e1")
HEADER_BG: Final = colors.HexColor("#f1f5f9")
AI_BG: Final = colors.HexColor("#f5f3ff")
AI_BORDER: Final = colors.HexColor("#c4b5fd")

MARGIN: Final = 18 * mm


@lru_cache(maxsize=1)
def register_fonts() -> tuple[str, str]:
    """Registra a DejaVu Sans (regular e negrito) uma vez por processo."""
    pdfmetrics.registerFont(TTFont(FONT, str(FONTS_DIR / "DejaVuSans.ttf")))
    pdfmetrics.registerFont(TTFont(FONT_BOLD, str(FONTS_DIR / "DejaVuSans-Bold.ttf")))
    pdfmetrics.registerFontFamily(
        FONT, normal=FONT, bold=FONT_BOLD, italic=FONT, boldItalic=FONT_BOLD
    )
    return FONT, FONT_BOLD


def render_job_report(report: JobReport) -> bytes:
    """Bytes do PDF. Sincrono e CPU-bound: chame via `asyncio.to_thread`."""
    register_fonts()
    styles = _styles()
    buffer = io.BytesIO()
    doc = SimpleDocTemplate(
        buffer,
        pagesize=A4,
        leftMargin=MARGIN,
        rightMargin=MARGIN,
        topMargin=MARGIN,
        bottomMargin=MARGIN + 6 * mm,
        title=f"Relatório GEO — {report.site_url}",
        author="GEO Analyzer",
        subject=f"GEO Score: {report.proxy_label}",
        creator="GEO Analyzer (ReportLab)",
        # Sem isto, o canvas abre cada folha em Helvetica e o PDF passa a
        # referenciar uma fonte nao embutida, mesmo sem nenhum texto nela.
        initialFontName=FONT,
    )

    story: list[Flowable] = [*_cover(report, styles), PageBreak()]
    if report.detail:
        story.extend(_methodology(report.methodology, styles))
        story.append(PageBreak())
    story.extend(_pages_table(report, styles))
    if report.detail:
        for page in report.pages:
            story.append(PageBreak())
            story.extend(_page_section(page, styles))

    def footer(canvas: Canvas, document: Any) -> None:
        canvas.saveState()
        canvas.setFont(FONT, 7.5)
        canvas.setFillColor(MUTED)
        y = MARGIN / 2
        canvas.drawString(MARGIN, y, f"GEO Analyzer — {report.site_url}"[:110])
        canvas.drawRightString(A4[0] - MARGIN, y, f"página {canvas.getPageNumber()}")
        canvas.drawCentredString(A4[0] / 2, y - 9, f"GEO Score: {report.proxy_label}")
        canvas.restoreState()

    doc.build(story, onFirstPage=footer, onLaterPages=footer)
    return buffer.getvalue()


# ------------------------------------------------------------------ secoes


def _cover(report: JobReport, styles: dict[str, ParagraphStyle]) -> list[Flowable]:
    badge = report.average_badge
    score = "—" if report.average_score is None else f"{report.average_score:.1f}"
    badge_text = BADGE_LABELS[badge] if badge else "sem páginas analisadas"
    badge_color = BADGE_COLORS[badge] if badge else MUTED

    flow: list[Flowable] = [
        Spacer(1, 30 * mm),
        Paragraph("Relatório GEO", styles["cover_title"]),
        Spacer(1, 4 * mm),
        Paragraph(_text(report.site_url), styles["cover_url"]),
        Spacer(1, 2 * mm),
        Paragraph(f"Análise de {_date(report.analyzed_at)}", styles["cover_meta"]),
        Spacer(1, 18 * mm),
        Paragraph("GEO Score médio", styles["cover_meta"]),
        Paragraph(score, styles["cover_score"]),
        Paragraph(
            f'<font color="{badge_color.hexval().replace("0x", "#")}">● {badge_text}</font>',
            styles["cover_badge"],
        ),
        Spacer(1, 4 * mm),
        Paragraph(_text(f"GEO Score: {report.proxy_label}"), styles["cover_meta"]),
        Spacer(1, 14 * mm),
        _facts_table(report, styles),
    ]
    if report.error_message:
        flow += [
            Spacer(1, 6 * mm),
            Paragraph(_text(f"Falha: {report.error_message}"), styles["alert"]),
        ]
    if report.warning_message:
        flow += [
            Spacer(1, 6 * mm),
            Paragraph(_text(f"Aviso: {report.warning_message}"), styles["warn"]),
        ]
    return flow


def _facts_table(report: JobReport, styles: dict[str, ParagraphStyle]) -> Table:
    rows = [
        ("Páginas", str(report.total_pages)),
        ("Analisadas", str(report.analyzed_count)),
        ("Falhas de download", str(report.error_count)),
        ("URLs ignoradas na descoberta", str(report.skipped_count)),
        ("Perfil de peso", report.weight_profile),
        ("Status do job", report.status),
        ("Relatório gerado em", _date(report.generated_at)),
    ]
    table = Table(
        [
            [Paragraph(_text(k), styles["cell_muted"]), Paragraph(_text(v), styles["cell"])]
            for k, v in rows
        ],
        colWidths=[60 * mm, 60 * mm],
        hAlign="CENTER",
    )
    table.setStyle(
        TableStyle(
            [
                # sem isto, a Table seleciona Helvetica na celula (nao embutida)
                ("FONTNAME", (0, 0), (-1, -1), FONT),
                ("LINEBELOW", (0, 0), (-1, -2), 0.25, BORDER),
                ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                ("TOPPADDING", (0, 0), (-1, -1), 3),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 3),
            ]
        )
    )
    return table


def _methodology(about: ReportMethodology, styles: dict[str, ParagraphStyle]) -> list[Flowable]:
    """Secao "Como funciona a analise" (CA-004.3), com os numeros do catalogo.

    Replica no PDF o que a pagina "Sobre o GEO Score" explica na UI: o que o
    estudo mediu, de onde sai cada peso, por que o anti-padrao penaliza e por
    que quatro criterios ficam fora do score.
    """
    flow: list[Flowable] = [
        Paragraph("Como funciona a análise", styles["h1"]),
        Spacer(1, 3 * mm),
        Paragraph(
            "Esta análise aplica os métodos do estudo <i>GEO: Generative Engine "
            "Optimization</i> (Aggarwal et al., KDD '24). O paper testou "
            f"{about.method_count} estratégias de otimização de conteúdo: cada uma foi "
            "aplicada por um LLM a uma única fonte entre as cinco primeiras do Google "
            "para uma consulta, e o ganho foi medido pelo quanto aquela fonte passou a "
            "ser citada na resposta de um motor generativo.",
            styles["body"],
        ),
        Spacer(1, 2.5 * mm),
        Paragraph(
            "A métrica do estudo é o <b>Position-Adjusted Word Count (PAWC)</b>: quanto "
            "do texto da fonte aparece na resposta gerada, com peso maior para o que "
            "aparece mais no início. A fonte sem otimização marca "
            f"{_num(about.paper_baseline_pawc)}; a coluna <b>Δ PAWC</b> abaixo é o ganho "
            "de cada método sobre essa referência.",
            styles["body"],
        ),
        Spacer(1, 5 * mm),
    ]
    flow += _block(
        f"Os {len(about.scored)} critérios que compõem o GEO Score",
        styles,
        _methodology_table(about, styles),
        Spacer(1, 2 * mm),
        Paragraph(
            "Peso de cada critério = Δ PAWC do método ÷ "
            f"{_num(about.paper_delta_sum)} (soma dos ganhos positivos da Tabela 1), "
            "renormalizado para somar 1,00. Os pesos saem do estudo; a agregação em um "
            "número único de 0 a 100 é construção deste produto, não do paper. "
            + _profile_sentence(about),
            styles["small"],
        ),
    )
    flow += _caveats(about, styles)
    flow += _block(
        "Anti-padrão: o que piora a visibilidade",
        styles,
        *(
            # A nota do catalogo ja traz o delta medido: repetir aqui diria o
            # mesmo numero duas vezes na mesma frase.
            Paragraph(
                f"<b>{_text(criterion.label)}</b> — {_text(criterion.note)} Nunca aparece "
                "como recomendação: quando detectado, desconta do score.",
                styles["body"],
            )
            for criterion in about.antipattern
        ),
        Spacer(1, 2 * mm),
        Paragraph(
            "GEO Score = soma ponderada × (1 − "
            f"{_num(about.stuffing_penalty_factor, 2)} × severidade do stuffing), com "
            "severidade entre 0 e 1: desconto máximo de "
            f"{_num(about.stuffing_penalty_factor * 100)}% do score.",
            styles["small"],
        ),
    )
    flow += _block(
        "SEO clássico: fora do GEO Score",
        styles,
        Paragraph(
            f"{_join(criterion.label for criterion in about.informative)} são heurísticas "
            "de SEO tradicional que o estudo <b>não avaliou</b>. Aparecem no relatório como "
            "diagnóstico informativo e nunca somam ao score: a única técnica de SEO clássico "
            "que o paper testou — keyword stuffing — foi justamente a que reduziu a "
            "visibilidade, então incluir as outras no score seria apresentar palpite como "
            "resultado medido.",
            styles["body"],
        ),
    )
    flow += _block(
        "Como ler os números",
        styles,
        Paragraph(
            f"Cada página recebe um GEO Score de 0 a 100: {_band(Badge.GREEN, '80 a 100')} · "
            f"{_band(Badge.YELLOW, '50 a 79')} · {_band(Badge.RED, '0 a 49')}. A capa traz a "
            "média das páginas analisadas; páginas que não baixaram não entram na média.",
            styles["body"],
        ),
    )
    flow += _block(
        "O que este score não é",
        styles,
        Paragraph(
            f"O GEO Score é um <b>{_text(about.proxy_label)}</b>: ele mede o quanto o "
            "conteúdo da página aplica os métodos que o estudo mediu como eficazes. Medir "
            "PAWC exigiria executar consultas em um motor generativo e inspecionar as "
            "respostas, o que esta análise não faz. Score alto não garante citação por "
            "nenhum motor generativo.",
            styles["body"],
        ),
    )
    return flow


def _block(heading: str, styles: dict[str, ParagraphStyle], *content: Flowable) -> list[Flowable]:
    """Subsecao da metodologia: o titulo nunca fica orfao no pe da folha."""
    return [KeepTogether([Paragraph(heading, styles["h2"]), *content]), Spacer(1, 5 * mm)]


def _methodology_table(about: ReportMethodology, styles: dict[str, ParagraphStyle]) -> Table:
    header = [Paragraph(h, styles["cell_head"]) for h in ("Critério", "Δ PAWC", "Peso no score")]
    body = [
        [
            Paragraph(_criterion_cell(criterion), styles["cell"]),
            Paragraph(_delta(criterion.paper_delta), styles["cell_num"]),
            Paragraph(f"{_num(criterion.weight * 100)}%", styles["cell_num"]),
        ]
        for criterion in about.scored
    ]
    width = A4[0] - 2 * MARGIN
    table = Table([header, *body], colWidths=[width - 60 * mm, 28 * mm, 32 * mm], repeatRows=1)
    table.setStyle(
        TableStyle(
            [
                # sem isto, a Table seleciona Helvetica na celula (nao embutida)
                ("FONTNAME", (0, 0), (-1, -1), FONT),
                ("BACKGROUND", (0, 0), (-1, 0), HEADER_BG),
                ("LINEBELOW", (0, 0), (-1, -1), 0.25, BORDER),
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
                ("TOPPADDING", (0, 0), (-1, -1), 4),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
            ]
        )
    )
    return table


def _criterion_cell(criterion: MethodologyCriterion) -> str:
    label = _text(criterion.label)
    if criterion.note:
        label += " <font color='#b45309'>⚠</font>"
    if criterion.boosted:
        label += "<br/><font size='7' color='#64748b'>reforçado pelo perfil de peso</font>"
    return label


def _caveats(about: ReportMethodology, styles: dict[str, ParagraphStyle]) -> list[Flowable]:
    """As ressalvas que o proprio paper faz sobre alguns metodos."""
    flagged = [criterion for criterion in about.scored if criterion.note]
    if not flagged:
        return []
    flow: list[Flowable] = [
        Spacer(1, 3 * mm),
        Paragraph("⚠ Ressalvas do próprio estudo", styles["h2"]),
    ]
    flow += [
        Paragraph(f"<b>{_text(criterion.label)}</b> — {_text(criterion.note)}", styles["detail"])
        for criterion in flagged
    ]
    return flow


def _profile_sentence(about: ReportMethodology) -> str:
    if about.profile_is_default:
        return (
            f"Perfil de peso deste relatório: <b>{_text(about.profile)}</b> "
            "(pesos puros do PAWC, sem reforço)."
        )
    return (
        f"Perfil de peso deste relatório: <b>{_text(about.profile)}</b> — os critérios "
        "marcados acima foram reforçados antes de os pesos serem renormalizados, porque a "
        "seção 5.1 do estudo mostra que o método mais eficaz varia com o tipo de conteúdo."
    )


def _band(badge: Badge, interval: str) -> str:
    color = BADGE_COLORS[badge].hexval().replace("0x", "#")
    return f"<font color='{color}'>● <b>{BADGE_LABELS[badge]}</b> {interval}</font>"


def _join(labels: Iterable[str]) -> str:
    """Lista em portugues: "a, b, c e d"."""
    items = [_text(label) for label in labels]
    if not items:
        return ""
    if len(items) == 1:
        return items[0]
    return f"{', '.join(items[:-1])} e {items[-1]}"


def _num(value: float, places: int = 1) -> str:
    """Numero com virgula decimal e sem zero final inutil (23,0% -> 23%)."""
    text = f"{value:.{places}f}".rstrip("0").rstrip(".")
    return (text or "0").replace(".", ",")


def _delta(value: float | None) -> str:
    """Ganho de PAWC com sinal explicito e sinal de menos tipografico."""
    if value is None:
        return "—"
    return f"{'+' if value > 0 else '−'}{_num(abs(value))}%"


def _pages_table(report: JobReport, styles: dict[str, ParagraphStyle]) -> list[Flowable]:
    flow: list[Flowable] = [Paragraph("Páginas analisadas", styles["h1"]), Spacer(1, 3 * mm)]
    if not report.pages:
        return [*flow, Paragraph("Nenhuma página neste job.", styles["body"])]

    header = [Paragraph(h, styles["cell_head"]) for h in ("Página", "Palavras", "Score", "Badge")]
    body = [
        [
            Paragraph(_page_cell(page), styles["cell"]),
            Paragraph(
                str(page.word_count) if page.fetch_error is None else "—", styles["cell_num"]
            ),
            Paragraph(_score(page.geo_score), styles["cell_num"]),
            Paragraph(_badge_markup(page.badge), styles["cell"]),
        ]
        for page in report.pages
    ]
    width = A4[0] - 2 * MARGIN
    table = Table(
        [header, *body],
        colWidths=[width - 66 * mm, 20 * mm, 18 * mm, 28 * mm],
        repeatRows=1,
    )
    table.setStyle(
        TableStyle(
            [
                # sem isto, a Table seleciona Helvetica na celula (nao embutida)
                ("FONTNAME", (0, 0), (-1, -1), FONT),
                ("BACKGROUND", (0, 0), (-1, 0), HEADER_BG),
                ("LINEBELOW", (0, 0), (-1, -1), 0.25, BORDER),
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
                ("TOPPADDING", (0, 0), (-1, -1), 4),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
            ]
        )
    )
    flow.append(table)
    flow += [
        Spacer(1, 3 * mm),
        Paragraph(_text(f"GEO Score: {report.proxy_label}"), styles["small"]),
    ]
    return flow


def _page_section(page: ReportPage, styles: dict[str, ParagraphStyle]) -> list[Flowable]:
    flow: list[Flowable] = [Paragraph(_text(page.heading), styles["h1"])]
    if page.title:
        flow.append(Paragraph(_text(page.url), styles["small"]))
    flow.append(Spacer(1, 4 * mm))
    if page.fetch_error:
        return [*flow, Paragraph(_text(f"Falha no download: {page.fetch_error}"), styles["alert"])]

    flow.append(
        Paragraph(
            f"<b>GEO Score {_score(page.geo_score)}</b> &nbsp; {_badge_markup(page.badge)}"
            f" &nbsp; <font color='#64748b'>{page.word_count} palavras</font>",
            styles["body"],
        )
    )
    if page.llm_summary:
        flow += [Spacer(1, 4 * mm), _summary_box(page.llm_summary, styles)]

    group: str | None = None
    for criterion in page.criteria:
        if criterion.group != group:
            group = criterion.group
            flow += [Spacer(1, 5 * mm), Paragraph(_text(group), styles["h2"])]
        flow.append(
            KeepTogether(
                [
                    Paragraph(
                        f"<b>{_text(criterion.label)}</b> — {criterion.score:.1f}"
                        f" <font color='{'#047857' if criterion.passed else '#be123c'}'>"
                        f"{'✓' if criterion.passed else '✗'}</font>",
                        styles["body"],
                    ),
                    Paragraph(_text(criterion.details), styles["detail"]),
                ]
            )
        )
    return flow


def _summary_box(summary: str, styles: dict[str, ParagraphStyle]) -> Table:
    box = Table(
        [
            [Paragraph("✦ Resumo da IA", styles["ai_title"])],
            [Paragraph(_text(summary), styles["body"])],
        ],
        colWidths=[A4[0] - 2 * MARGIN],
    )
    box.setStyle(
        TableStyle(
            [
                # sem isto, a Table seleciona Helvetica na celula (nao embutida)
                ("FONTNAME", (0, 0), (-1, -1), FONT),
                ("BACKGROUND", (0, 0), (-1, -1), AI_BG),
                ("BOX", (0, 0), (-1, -1), 0.5, AI_BORDER),
                ("LEFTPADDING", (0, 0), (-1, -1), 8),
                ("RIGHTPADDING", (0, 0), (-1, -1), 8),
                ("TOPPADDING", (0, 0), (-1, -1), 5),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
            ]
        )
    )
    return box


# ------------------------------------------------------------------ helpers


def _styles() -> dict[str, ParagraphStyle]:
    base = ParagraphStyle("base", fontName=FONT, fontSize=9.5, leading=13)
    return {
        "body": base,
        "detail": ParagraphStyle(
            "detail", parent=base, textColor=MUTED, leftIndent=8, spaceAfter=5
        ),
        "small": ParagraphStyle("small", parent=base, fontSize=7.5, leading=10, textColor=MUTED),
        "h1": ParagraphStyle("h1", parent=base, fontName=FONT_BOLD, fontSize=15, leading=19),
        "h2": ParagraphStyle(
            "h2", parent=base, fontName=FONT_BOLD, fontSize=9, textColor=MUTED, spaceAfter=3
        ),
        "cell": ParagraphStyle("cell", parent=base, fontSize=8.5, leading=11),
        "cell_num": ParagraphStyle("cell_num", parent=base, fontSize=8.5, leading=11),
        "cell_muted": ParagraphStyle("cell_muted", parent=base, fontSize=8.5, textColor=MUTED),
        "cell_head": ParagraphStyle(
            "cell_head", parent=base, fontName=FONT_BOLD, fontSize=8, textColor=MUTED
        ),
        "cover_title": ParagraphStyle(
            "cover_title",
            parent=base,
            fontName=FONT_BOLD,
            fontSize=26,
            leading=32,
            alignment=TA_CENTER,
        ),
        "cover_url": ParagraphStyle(
            "cover_url", parent=base, fontSize=12, leading=16, alignment=TA_CENTER
        ),
        "cover_meta": ParagraphStyle(
            "cover_meta", parent=base, textColor=MUTED, alignment=TA_CENTER
        ),
        "cover_score": ParagraphStyle(
            "cover_score",
            parent=base,
            fontName=FONT_BOLD,
            fontSize=44,
            leading=52,
            alignment=TA_CENTER,
        ),
        "cover_badge": ParagraphStyle(
            "cover_badge",
            parent=base,
            fontName=FONT_BOLD,
            fontSize=12,
            leading=16,
            alignment=TA_CENTER,
        ),
        "alert": ParagraphStyle("alert", parent=base, textColor=BADGE_COLORS[Badge.RED]),
        "warn": ParagraphStyle("warn", parent=base, textColor=BADGE_COLORS[Badge.YELLOW]),
        "ai_title": ParagraphStyle(
            "ai_title", parent=base, fontName=FONT_BOLD, textColor=colors.HexColor("#5b21b6")
        ),
    }


def _text(value: str) -> str:
    """Texto de terceiros (pagina, LLM) e dado: o markup do Paragraph e escapado."""
    return escape(value)


def _page_cell(page: ReportPage) -> str:
    title = _text(page.heading)
    if page.title:
        title += f"<br/><font size='7' color='#64748b'>{_text(page.url)}</font>"
    if page.fetch_error:
        title += f"<br/><font size='7' color='#be123c'>{_text(page.fetch_error)}</font>"
    return title


def _badge_markup(badge: Badge | None) -> str:
    if badge is None:
        return "—"
    color = BADGE_COLORS[badge].hexval().replace("0x", "#")
    return f"<font color='{color}'>● {BADGE_LABELS[badge]}</font>"


def _score(value: float | None) -> str:
    return "—" if value is None else f"{value:.1f}"


def _date(value: datetime | None) -> str:
    """Data em UTC, com o fuso escrito: o servidor pode nao estar no fuso do leitor."""
    if value is None:
        return "—"
    if value.tzinfo is not None:
        value = value.astimezone(UTC)
    return value.strftime("%d/%m/%Y %H:%M UTC")
