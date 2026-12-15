"""Leitura do resultado de uma simulacao (CA-022.4 a CA-022.9).

Transforma respostas e notas cruas no que a tela mostra: uma linha por fonte com
PAWC e Word Count agregados nas `N` respostas, as sete rubricas, a media
calibrada e, quando ha rodada de comparacao, o ganho relativo da Eq. 4 com o
rotulo de ruido.

Tudo aqui e funcao pura sobre o que o repositorio devolveu — a tela nao faz
conta e nao decide o que e ruido: essas sao regras testadas, e o Jinja so as
exibe.
"""

from __future__ import annotations

import statistics
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from urllib.parse import urlsplit

from geo_analyzer.application.queries.benchmark import host_label
from geo_analyzer.domain.entities.simulation import (
    MIN_SOURCES_FOR_CALIBRATION,
    PAWC_METRIC,
    WORD_COUNT_METRIC,
    CostEstimate,
    Simulation,
    SimulationRun,
    SimulationScore,
    SimulationSource,
    SubjectiveMetric,
    estimate_cost,
    honesty_notice,
)
from geo_analyzer.domain.metrics.comparison import (
    Aggregate,
    Gain,
    VariantLabel,
    aggregate,
    relative_gain,
)
from geo_analyzer.domain.metrics.subjective import calibrate_to


@dataclass(frozen=True, slots=True)
class SourceView:
    """Uma fonte e o que ela conseguiu na rodada."""

    idx: int
    url: str
    is_target: bool
    marker: str
    content_hash: str
    """Hash do conteudo medido, exigido pela CA-022.8 para reprodutibilidade.

    Vai para a tela, e nao so para o banco: e ele que diz se a fonte de hoje e a
    mesma de uma simulacao de semanas atras — duas medicoes da "mesma" URL com
    hashes diferentes mediram paginas diferentes, e sem o hash exibido nao ha
    como saber disso olhando o relatorio.
    """
    fetch_error: str | None
    pawc: Aggregate
    """Metrica principal (Eq. 3), media e desvio nas `N` respostas."""
    word_count: Aggregate
    """Metrica secundaria (Eq. 2), mesma agregacao."""
    rubrics: Mapping[SubjectiveMetric, float | None]
    rubric_mean: float | None
    """Media bruta 1-5 das rubricas pontuadas; `None` sem nenhuma nota."""
    calibrated_mean: float | None
    """A mesma media na escala do PAWC (§3.4 do paper, CA-022.5)."""

    @property
    def cited(self) -> bool:
        return self.pawc.mean > 0

    @property
    def host(self) -> str:
        """Host da fonte, que e o que distingue uma das outras na tabela."""
        return host_label(self.url)

    @property
    def path(self) -> str:
        """Caminho da URL, exibido em segundo plano ao lado do host.

        Separar os dois e o que permite a tabela encolher sem perder a
        identificacao: o host cabe sempre, e o caminho e o que cede espaco.
        """
        parts = urlsplit(self.url)
        caminho = parts.path or "/"
        if parts.query:
            caminho = f"{caminho}?{parts.query}"
        return caminho

    @property
    def share_percent(self) -> float:
        """PAWC em pontos percentuais, para a largura da barra da tabela."""
        return max(0.0, min(100.0, self.pawc.mean * 100))


@dataclass(frozen=True, slots=True)
class RoundView:
    """Uma rodada completa: as respostas geradas e as fontes medidas."""

    variant: VariantLabel
    sources: tuple[SourceView, ...]
    runs: tuple[SimulationRun, ...]
    expected_answers: int
    """Quantas respostas a rodada pediu (`SIM_NUM_ANSWERS`).

    Fica ao lado das que vieram porque geracao falha sem derrubar a rodada: sem
    o esperado na tela, uma rodada de 2 respostas em 5 pareceria normal, e o
    desvio-padrao dela seria lido como se tivesse a mesma base das outras.
    """
    hallucinations: int
    """Citacoes descartadas por apontarem fonte inexistente (CA-022.3)."""

    @property
    def answers(self) -> int:
        return len(self.runs)

    @property
    def missing_answers(self) -> int:
        """Respostas pedidas que o motor nao devolveu nesta rodada."""
        return max(0, self.expected_answers - len(self.runs))

    @property
    def judged_sources(self) -> int:
        """Fontes que receberam ao menos uma nota de rubrica."""
        return sum(1 for source in self.sources if source.rubric_mean is not None)

    @property
    def calibration_is_informative(self) -> bool:
        """A media calibrada diz algo que o PAWC ja nao diga? (CA-022.5)

        Com menos de tres fontes julgadas ela **nao** diz: levar duas notas para
        a media e a variancia do PAWC devolve os proprios valores do PAWC, e a
        coluna apareceria repetindo a anterior como se as rubricas tivessem
        confirmado a medicao. A tela mostra o aviso no lugar dos numeros.
        """
        return self.judged_sources >= MIN_SOURCES_FOR_CALIBRATION

    @property
    def target(self) -> SourceView | None:
        for source in self.sources:
            if source.is_target:
                return source
        return None

    @property
    def noise(self) -> float:
        """Desvio-padrao do PAWC da fonte alvo entre as respostas (CA-022.2)."""
        alvo = self.target
        return alvo.pawc.stdev if alvo is not None else 0.0


@dataclass(frozen=True, slots=True)
class SimulationReport:
    """O relatorio inteiro de uma simulacao."""

    simulation: Simulation
    rounds: tuple[RoundView, ...]
    gain: Gain | None
    """Eq. 4 entre a rodada original e a variante; `None` sem variante."""
    control_noise: float | None
    """Desvio medido pela rodada `identity`, quando ela existe (CA-022.6)."""
    estimate: CostEstimate
    notice: str
    """Rotulo de honestidade da CA-022.8, em todo resultado."""

    @property
    def original(self) -> RoundView | None:
        return self.round_for(VariantLabel.ORIGINAL)

    @property
    def variant(self) -> RoundView | None:
        return self.round_for(VariantLabel.VARIANT)

    @property
    def control(self) -> RoundView | None:
        return self.round_for(VariantLabel.IDENTITY)

    @property
    def hallucinations(self) -> int:
        return sum(round_.hallucinations for round_ in self.rounds)

    def round_for(self, variant: VariantLabel) -> RoundView | None:
        for round_ in self.rounds:
            if round_.variant is variant:
                return round_
        return None


def build_simulation_report(
    simulation: Simulation,
    sources: Mapping[VariantLabel, Sequence[SimulationSource]],
    runs: Sequence[SimulationRun],
    scores: Mapping[str, Sequence[SimulationScore]],
    *,
    max_source_chars: int,
) -> SimulationReport:
    """Monta o relatorio a partir do que o repositorio devolveu.

    O ganho da Eq. 4 compara a **fonte alvo** nas duas rodadas, e nao a media de
    todas: o experimento do paper otimiza uma fonte, e a variacao das outras e
    consequencia da mesma resposta ter mudado, nao resultado da reescrita.
    """
    rounds = tuple(
        _build_round(
            variant,
            list(sources.get(variant, ())),
            runs,
            scores,
            expected_answers=simulation.num_answers,
        )
        for variant in VariantLabel
        if sources.get(variant)
    )
    report_rounds = tuple(round_ for round_ in rounds if round_.runs or round_.sources)

    control = next((r for r in report_rounds if r.variant is VariantLabel.IDENTITY), None)
    original = next((r for r in report_rounds if r.variant is VariantLabel.ORIGINAL), None)
    variant = next((r for r in report_rounds if r.variant is VariantLabel.VARIANT), None)

    control_noise = _control_noise(original, control)
    gain = None
    if original is not None and variant is not None:
        antes, depois = original.target, variant.target
        if antes is not None and depois is not None:
            gain = relative_gain(before=antes.pawc, after=depois.pawc, control_noise=control_noise)

    num_sources = len(sources.get(VariantLabel.ORIGINAL, ())) or len(
        next(iter(sources.values()), ())
    )
    return SimulationReport(
        simulation=simulation,
        rounds=report_rounds,
        gain=gain,
        control_noise=control_noise,
        estimate=estimate_cost(
            simulation, num_sources=num_sources, max_source_chars=max_source_chars
        ),
        notice=honesty_notice(simulation.model),
    )


def _control_noise(original: RoundView | None, control: RoundView | None) -> float | None:
    """Ruido medido pelo controle `identity`: a diferenca que nao deveria existir.

    Rodar o mesmo conteudo duas vezes deveria dar o mesmo PAWC; o que sobra e
    variacao da engine. Tomamos o maior entre essa diferenca e o desvio interno
    das respostas de controle, porque as duas sao formas da mesma instabilidade
    e usar a menor subestimaria o piso de significancia.
    """
    if control is None:
        return None
    alvo_controle = control.target
    if alvo_controle is None:
        return None
    interno = alvo_controle.pawc.stdev
    if original is None or original.target is None:
        return interno
    return max(interno, abs(alvo_controle.pawc.mean - original.target.pawc.mean))


def _build_round(
    variant: VariantLabel,
    sources: Sequence[SimulationSource],
    runs: Sequence[SimulationRun],
    scores: Mapping[str, Sequence[SimulationScore]],
    *,
    expected_answers: int,
) -> RoundView:
    da_rodada = tuple(run for run in runs if run.variant_label is variant)
    por_fonte = _collect(da_rodada, scores)

    pawc_means: list[float] = []
    parciais: list[
        tuple[SimulationSource, Aggregate, Aggregate, dict[SubjectiveMetric, float | None]]
    ] = []
    for source in sources:
        coletado = por_fonte.get(source.idx, {})
        pawc = aggregate(coletado.get(PAWC_METRIC, []))
        contagem = aggregate(coletado.get(WORD_COUNT_METRIC, []))
        rubricas: dict[SubjectiveMetric, float | None] = {}
        for metric in SubjectiveMetric:
            valores = coletado.get(metric.value, [])
            rubricas[metric] = statistics.fmean(valores) if valores else None
        parciais.append((source, pawc, contagem, rubricas))
        pawc_means.append(pawc.mean)

    medias = [_mean_of(rubricas) for _, _, _, rubricas in parciais]
    calibradas = _calibrated(medias, pawc_means)

    vistas = tuple(
        SourceView(
            idx=source.idx,
            url=source.url,
            is_target=source.is_target,
            marker=source.marker,
            content_hash=source.content_hash,
            fetch_error=source.fetch_error,
            pawc=pawc,
            word_count=contagem,
            rubrics=rubricas,
            rubric_mean=medias[posicao],
            calibrated_mean=calibradas[posicao],
        )
        for posicao, (source, pawc, contagem, rubricas) in enumerate(parciais)
    )
    return RoundView(
        variant=variant,
        sources=vistas,
        runs=da_rodada,
        expected_answers=expected_answers,
        hallucinations=sum(len(run.hallucinated) for run in da_rodada),
    )


def _collect(
    runs: Sequence[SimulationRun], scores: Mapping[str, Sequence[SimulationScore]]
) -> dict[int, dict[str, list[float]]]:
    """Valores por `(fonte, metrica)` nas respostas da rodada."""
    coletado: dict[int, dict[str, list[float]]] = {}
    for run in runs:
        for score in scores.get(run.id, ()):
            coletado.setdefault(score.source_idx, {}).setdefault(score.metric, []).append(
                score.value
            )
    return coletado


def _mean_of(rubrics: Mapping[SubjectiveMetric, float | None]) -> float | None:
    valores = [value for value in rubrics.values() if value is not None]
    return statistics.fmean(valores) if valores else None


def _calibrated(
    means: Sequence[float | None], pawc_means: Sequence[float]
) -> tuple[float | None, ...]:
    """Medias de rubrica na escala do PAWC, preservando os `None`.

    A calibracao usa so as fontes que tem nota: incluir um zero por fonte nao
    julgada puxaria a media e a variancia da escala inteira, e a fonte que nao
    baixou passaria a influenciar a comparacao.
    """
    com_nota = [(i, value) for i, value in enumerate(means) if value is not None]
    if not com_nota:
        return tuple(None for _ in means)
    referencia = [pawc_means[i] for i, _ in com_nota]
    escalados = calibrate_to([value for _, value in com_nota], referencia)
    resultado: list[float | None] = [None] * len(means)
    for (indice, _), valor in zip(com_nota, escalados, strict=True):
        resultado[indice] = valor
    return tuple(resultado)
