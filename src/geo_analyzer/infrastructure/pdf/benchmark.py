"""PDF do benchmark competitivo com ReportLab (T-009.6, CA-009.4).

Estrutura, na ordem que a CA-009.4 pede:

1. **Capa** — nome do benchmark, site de referencia, participantes, GEO Score
   medio de cada um e o rotulo de proxy (CA-001.5b: nenhum export sai sem ele);
2. **Tabela comparativa** — uma linha por criterio pontuavel, uma coluna por
   participante e a coluna de gap, na mesma ordem da tela (maior gap primeiro);
3. **Analise de gaps** — oportunidades com a acao sugerida (CA-009.3), vantagens
   e o bloco separado do anti-padrao.

O modulo recebe a `GapAnalysis` pronta e nao consulta nada, como o
`pdf/report.py` faz com o `JobReport`. As cores, a fonte embutida e os helpers de
formatacao sao reaproveitados de la: dois relatorios do mesmo produto com
tipografia diferente seriam dois produtos.

`render_benchmark_report` e sincrona e pesada: a rota a chama via
`asyncio.to_thread`. Diferente do PDF de job, **nao ha cache** — o conteudo muda
a cada concorrente cadastrado e a cada analise que termina, e o `PdfCache` e
chaveado e invalidado por `job_id`, que aqui nao identifica o documento.
"""

from __future__ import annotations

import io
from datetime import datetime
from typing import Any

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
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

from geo_analyzer.application.queries.benchmark import (
    ADVANTAGE_MIN_SCORE,
    BAR_GREEN,
    BAR_YELLOW,
    GAP_THRESHOLD,
    CriterionGap,
    GapAnalysis,
    Participant,
)
from geo_analyzer.domain.criteria.score import PROXY_LABEL
from geo_analyzer.domain.entities.benchmark import Benchmark
from geo_analyzer.domain.entities.page import Badge
from geo_analyzer.infrastructure.pdf.report import (
    BADGE_COLORS,
    BORDER,
    FONT,
    HEADER_BG,
    MARGIN,
    MUTED,
    _badge_markup,
    _date,
    _num,
    _score,
    _styles,
    _text,
    register_fonts,
)

GAP_COLOR = BADGE_COLORS[Badge.RED]
LEAD_COLOR = BADGE_COLORS[Badge.GREEN]


def render_benchmark_report(
    benchmark: Benchmark, analysis: GapAnalysis, generated_at: datetime
) -> bytes:
    """Bytes do PDF. Sincrono e CPU-bound: chame via `asyncio.to_thread`."""
    register_fonts()
    styles = _benchmark_styles()
    buffer = io.BytesIO()
    doc = SimpleDocTemplate(
        buffer,
        pagesize=A4,
        leftMargin=MARGIN,
        rightMargin=MARGIN,
        topMargin=MARGIN,
        bottomMargin=MARGIN + 6 * mm,
        title=f"Benchmark GEO — {benchmark.name}",
        author="GEO Analyzer",
        subject=f"GEO Score: {PROXY_LABEL}",
        creator="GEO Analyzer (ReportLab)",
        # Sem isto, o canvas abre cada folha em Helvetica e o PDF passa a
        # referenciar uma fonte nao embutida, mesmo sem nenhum texto nela.
        initialFontName=FONT,
    )

    story: list[Flowable] = [
        *_cover(benchmark, analysis, generated_at, styles),
        PageBreak(),
        *_comparison(analysis, styles),
        *_gap_analysis(analysis, styles),
    ]

    def footer(canvas: Canvas, document: Any) -> None:
        canvas.saveState()
        canvas.setFont(FONT, 7.5)
        canvas.setFillColor(MUTED)
        y = MARGIN / 2
        canvas.drawString(MARGIN, y, f"GEO Analyzer — benchmark {benchmark.name}"[:110])
        canvas.drawRightString(A4[0] - MARGIN, y, f"página {canvas.getPageNumber()}")
        canvas.drawCentredString(A4[0] / 2, y - 9, f"GEO Score: {PROXY_LABEL}")
        canvas.restoreState()

    doc.build(story, onFirstPage=footer, onLaterPages=footer)
    return buffer.getvalue()


# ------------------------------------------------------------------ secoes


def _cover(
    benchmark: Benchmark,
    analysis: GapAnalysis,
    generated_at: datetime,
    styles: dict[str, ParagraphStyle],
) -> list[Flowable]:
    flow: list[Flowable] = [
        Spacer(1, 28 * mm),
        Paragraph("Benchmark competitivo", styles["cover_title"]),
        Spacer(1, 4 * mm),
        Paragraph(_text(benchmark.name), styles["cover_url"]),
        Spacer(1, 2 * mm),
        Paragraph(
            f"Referência: {_text(benchmark.reference_url)}",
            styles["cover_meta"],
        ),
        Spacer(1, 14 * mm),
        _participants_table(analysis, styles),
        Spacer(1, 8 * mm),
        Paragraph(_text(f"GEO Score: {PROXY_LABEL}"), styles["cover_meta"]),
        Paragraph(f"Relatório gerado em {_date(generated_at)}", styles["cover_meta"]),
    ]
    if analysis.mixed_profiles:
        flow += [
            Spacer(1, 6 * mm),
            Paragraph(
                "Aviso: os participantes foram analisados em perfis de peso diferentes "
                f"({_text(', '.join(analysis.profiles))}). A comparação por critério "
                "continua válida — critério não leva peso —, mas o GEO Score médio não "
                "se compara entre eles.",
                styles["warn"],
            ),
        ]
    if not analysis.comparable:
        flow += [
            Spacer(1, 6 * mm),
            Paragraph(
                "Aviso: ainda não há os dois lados da comparação. É preciso uma análise "
                "concluída da referência e de pelo menos um concorrente.",
                styles["warn"],
            ),
        ]
    return flow


def _participants_table(analysis: GapAnalysis, styles: dict[str, ParagraphStyle]) -> Table:
    header = [
        Paragraph(h, styles["cell_head"])
        for h in ("Participante", "Papel", "Analisado em", "Score médio", "Badge")
    ]
    body = [
        [
            Paragraph(_participant_cell(participant), styles["cell"]),
            Paragraph("referência" if index == 0 else "concorrente", styles["cell_muted"]),
            Paragraph(_date(participant.analyzed_at), styles["cell_muted"]),
            Paragraph(_score(participant.average_score), styles["cell_num"]),
            Paragraph(_badge_markup(participant.badge), styles["cell"]),
        ]
        for index, participant in enumerate((analysis.reference, *analysis.competitors))
    ]
    width = A4[0] - 2 * MARGIN
    table = Table([header, *body], colWidths=[width - 112 * mm, 24 * mm, 40 * mm, 24 * mm, 24 * mm])
    table.setStyle(_grid())
    return table


def _participant_cell(participant: Participant) -> str:
    cell = f"<b>{_text(participant.label)}</b>"
    cell += f"<br/><font size='7' color='#64748b'>{_text(participant.url)}</font>"
    if not participant.measured:
        estado = (
            "análise em andamento"
            if participant.running
            else "análise sem resultado"
            if participant.failed
            else "sem análise"
        )
        cell += f"<br/><font size='7' color='#b45309'>{estado}</font>"
    return cell


def _comparison(analysis: GapAnalysis, styles: dict[str, ParagraphStyle]) -> list[Flowable]:
    flow: list[Flowable] = [
        Paragraph("Comparação por critério", styles["h1"]),
        Spacer(1, 2 * mm),
        Paragraph(
            "Nota de 0 a 100 por critério, média das páginas analisadas de cada site. "
            "<b>Gap</b> = melhor concorrente − referência; ordenado pelo maior gap. "
            "A nota de um critério não depende do perfil de peso — só o GEO Score médio "
            "da capa depende.",
            styles["small"],
        ),
        Spacer(1, 4 * mm),
    ]
    if not analysis.comparable:
        return [
            *flow,
            Paragraph("Ainda não há os dois lados para comparar.", styles["body"]),
            Spacer(1, 6 * mm),
        ]

    rotulos = ["Critério", "Peso", f"{analysis.reference.label} (você)"]
    rotulos += [participant.label for participant in analysis.competitors]
    rotulos.append("Gap")
    header = [Paragraph(_text(rotulo), styles["cell_head"]) for rotulo in rotulos]

    body = [
        [
            Paragraph(_criterion_cell(row), styles["cell"]),
            Paragraph(f"{_num(row.weight * 100, 0)}%", styles["cell_num"]),
            Paragraph(_bar_markup(row.reference_score), styles["cell_num"]),
            *(Paragraph(_bar_markup(item.score), styles["cell_num"]) for item in row.competitors),
            Paragraph(_gap_markup(row), styles["cell_num"]),
        ]
        for row in analysis.criteria
    ]

    width = A4[0] - 2 * MARGIN
    fixas = 14 * mm + 18 * mm  # peso + gap
    colunas = 1 + len(analysis.competitors)
    nota = min(24 * mm, (width - fixas - 40 * mm) / colunas)
    criterio = width - fixas - nota * colunas
    table = Table(
        [header, *body],
        colWidths=[criterio, 14 * mm, *([nota] * colunas), 18 * mm],
        repeatRows=1,
    )
    table.setStyle(_grid())
    flow.append(table)
    flow += [Spacer(1, 3 * mm), Paragraph(_text(f"GEO Score: {PROXY_LABEL}"), styles["small"])]
    return flow


def _gap_analysis(analysis: GapAnalysis, styles: dict[str, ParagraphStyle]) -> list[Flowable]:
    """Oportunidades, vantagens e o bloco separado do anti-padrao (CA-009.3)."""
    if not analysis.comparable:
        return []

    flow: list[Flowable] = [Spacer(1, 8 * mm), Paragraph("Análise de gaps", styles["h1"])]

    flow += [
        Spacer(1, 3 * mm),
        Paragraph(f"⚠ Oportunidades de melhoria ({len(analysis.opportunities)})", styles["h2"]),
        Paragraph(
            "Critérios em que o melhor concorrente lidera por mais de "
            f"{_num(GAP_THRESHOLD, 0)} pontos.",
            styles["small"],
        ),
        Spacer(1, 2 * mm),
    ]
    if analysis.opportunities:
        flow += [_opportunity_block(row, styles) for row in analysis.opportunities]
    else:
        flow.append(
            Paragraph(
                f"Nenhum critério com gap acima de {_num(GAP_THRESHOLD, 0)} pontos.",
                styles["body"],
            )
        )

    flow += [
        Spacer(1, 6 * mm),
        Paragraph(f"✓ Suas vantagens ({len(analysis.advantages)})", styles["h2"]),
        Paragraph(
            "Critérios em que a referência lidera com nota igual ou maior que "
            f"{_num(ADVANTAGE_MIN_SCORE, 0)}.",
            styles["small"],
        ),
        Spacer(1, 2 * mm),
    ]
    if analysis.advantages:
        flow += [
            Paragraph(
                f"<b>{_text(row.label)}</b> — você {_score(row.reference_score)}, melhor "
                f"concorrente {_score(row.best_score)} "
                f"<font color='{_hex(LEAD_COLOR)}'>({_delta(row.lead)})</font>",
                styles["body"],
            )
            for row in analysis.advantages
        ]
    else:
        flow.append(
            Paragraph(
                "Nenhum critério em que a referência lidere com nota igual ou maior que "
                f"{_num(ADVANTAGE_MIN_SCORE, 0)}.",
                styles["body"],
            )
        )

    flow += _stuffing(analysis, styles)
    return flow


def _opportunity_block(row: CriterionGap, styles: dict[str, ParagraphStyle]) -> Flowable:
    best = row.best
    rival = best.participant.label if best else "—"
    return KeepTogether(
        [
            Paragraph(
                f"<b>{_text(row.label)}</b> — gap "
                f"<font color='{_hex(GAP_COLOR)}'>{_delta(row.gap)}</font> "
                f"<font color='#64748b'>(você {_score(row.reference_score)} · "
                f"{_text(rival)} {_score(row.best_score)})</font>",
                styles["body"],
            ),
            Paragraph(_text(row.action), styles["detail"]),
        ]
    )


def _stuffing(analysis: GapAnalysis, styles: dict[str, ParagraphStyle]) -> list[Flowable]:
    participantes = analysis.stuffing_participants
    if not participantes:
        return []
    flow: list[Flowable] = [
        Spacer(1, 6 * mm),
        Paragraph("Anti-padrão: keyword stuffing", styles["h2"]),
        Paragraph(
            "Fora da tabela comparativa porque a leitura é invertida: aqui menor é melhor. "
            "É a única técnica do estudo que reduziu a visibilidade (−8,7% de PAWC).",
            styles["small"],
        ),
        Spacer(1, 2 * mm),
    ]
    flow += [
        Paragraph(
            f"<b>{_text(participant.label)}</b> — severidade média "
            f"{_num((participant.stuffing_severity or 0.0) * 100, 0)}%"
            + (
                f" <font color='{_hex(GAP_COLOR)}'>detectado</font>"
                if participant.stuffing_detected
                else ""
            ),
            styles["body"],
        )
        for participant in participantes
    ]
    return flow


# ------------------------------------------------------------------ helpers


def _benchmark_styles() -> dict[str, ParagraphStyle]:
    """Os estilos do relatorio de job, com um numero de celula alinhado a direita."""
    styles = _styles()
    styles["cell_num"] = ParagraphStyle(
        "bench_cell_num", parent=styles["cell"], fontName=FONT, fontSize=8.5
    )
    return styles


def _grid() -> TableStyle:
    return TableStyle(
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


def _criterion_cell(row: CriterionGap) -> str:
    label = _text(row.label)
    if row.has_caveat:
        label += " <font color='#b45309'>⚠</font>"
    return label


def _bar_markup(score: float | None) -> str:
    """A nota com o marcador de faixa, no lugar da barra da tela.

    Barra desenhada dentro de celula de tabela exigiria um flowable proprio por
    celula; o marcador colorido carrega a mesma informacao (verde/amarelo/
    vermelho) com a nota ao lado, que e o que o leitor do PDF compara.
    """
    if score is None:
        return "<font color='#94a3b8'>—</font>"
    if score >= BAR_GREEN:
        color = BADGE_COLORS[Badge.GREEN]
    elif score >= BAR_YELLOW:
        color = BADGE_COLORS[Badge.YELLOW]
    else:
        color = BADGE_COLORS[Badge.RED]
    return f"<font color='{_hex(color)}'>●</font> {score:.1f}"


def _gap_markup(row: CriterionGap) -> str:
    gap = row.gap
    if gap is None:
        return "<font color='#94a3b8'>—</font>"
    color = GAP_COLOR if gap > 0 else LEAD_COLOR
    return f"<font color='{_hex(color)}'>{_delta(gap)}</font>"


def _delta(value: float | None) -> str:
    """Diferenca com sinal explicito e sinal de menos tipografico."""
    if value is None:
        return "—"
    return f"{'+' if value >= 0 else '−'}{abs(value):.1f}"


def _hex(color: colors.Color) -> str:
    return color.hexval().replace("0x", "#")
