"""View model do benchmark competitivo (T-009.4, CA-009.2 e CA-009.3).

Funcao pura: recebe a referencia e os concorrentes ja medidos — cada um com a
media de cada criterio no seu job — e devolve a tabela comparativa, os gaps, as
oportunidades e as vantagens. Por ser pura, as tres regras que a CA-009.3 fixa
ficam testaveis sem HTTP e sem banco.

Tres decisoes que o modulo aplica e que vale enunciar:

1. **A comparacao e por criterio, nao por GEO Score.** O score de dois jobs com
   perfis de peso diferentes nao se compara (regra firmada na Fase 7: a
   amplitude entre perfis passa do limiar de regressao), mas o score de **um
   criterio** e 0-100 cru, sem peso nenhum — a nota de `cite_sources` significa
   a mesma coisa nos dois lados. E por isso que a tabela comparativa e honesta
   mesmo entre jobs de perfis distintos, e o GEO Score medio aparece como
   contexto, com aviso quando os perfis divergem.

2. **Gap so existe contra concorrente medido.** `gap = melhor_concorrente -
   referencia` (CA-009.2) exige os dois lados. Concorrente cujo job ainda roda,
   falhou ou foi excluido nao entra no calculo nem como zero: ele nao e um
   concorrente ruim, e um concorrente desconhecido. Benchmark sem nenhum
   concorrente medido nao produz oportunidade nem vantagem.

3. **O anti-padrao fica fora da tabela de gaps.** `keyword_stuffing` nao tem
   peso e sua leitura e invertida (quanto maior a severidade, pior). Mistura-lo
   as oito linhas em que "maior e melhor" faria a mesma coluna significar duas
   coisas opostas; ele aparece em bloco separado, como a CA-009.2 pede.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from urllib.parse import urlsplit

from geo_analyzer.domain.criteria.catalog import CATALOG, scored_names
from geo_analyzer.domain.criteria.keyword_stuffing import SEVERITY_FAIL_THRESHOLD
from geo_analyzer.domain.criteria.profiles import DEFAULT_PROFILE, weights_for
from geo_analyzer.domain.entities.criterion import CriterionName
from geo_analyzer.domain.entities.job import JobStatus
from geo_analyzer.domain.entities.page import Badge

GAP_THRESHOLD = 10.0
"""Acima disso o criterio vira oportunidade de melhoria (CA-009.3).

Dez pontos em um criterio de 0-100 e uma diferenca que se ve no conteudo, nao
ruido de medicao entre duas paginas parecidas."""

ADVANTAGE_MIN_SCORE = 55.0
"""Score minimo da referencia para o criterio contar como vantagem (CA-009.3).

Liderar com 20 contra 15 nao e vantagem: e um criterio que os dois ignoram."""

BAR_GREEN = 65.0
BAR_YELLOW = 40.0
"""Faixas das barras de progresso da tabela comparativa (CA-009.2).

Sao as faixas **da barra**, nao as do `Badge` (80/50): aqui a barra qualifica um
criterio isolado, e nao o GEO Score da pagina. Um criterio em 70 ja e um bom
criterio; uma pagina com GEO Score 70 ainda e `Regular`."""

ACTIONS: Mapping[CriterionName, str] = {
    CriterionName.QUOTATION_ADDITION: (
        "Inclua citações diretas entre aspas, cada uma atribuída a quem falou. "
        "É o método de maior ganho medido no estudo."
    ),
    CriterionName.STATISTICS_ADDITION: (
        "Acrescente números verificáveis ao texto — percentuais, volumes, séries "
        "temporais — sempre com a fonte do dado ao lado."
    ),
    CriterionName.FLUENCY_OPTIMIZATION: (
        "Reescreva períodos longos em frases curtas e diretas, com conectivos "
        "explícitos entre parágrafos."
    ),
    CriterionName.CITE_SOURCES: (
        "Referencie fontes externas com link para o original. É o critério de "
        "menor esforço entre os de peso alto."
    ),
    CriterionName.TECHNICAL_TERMS: (
        "Nomeie os conceitos do assunto pelo termo técnico correto, em vez de "
        "descrevê-los por aproximação."
    ),
    CriterionName.EASY_TO_UNDERSTAND: (
        "Explique os termos no primeiro uso e reduza a carga de jargão por parágrafo."
    ),
    CriterionName.AUTHORITATIVE_TONE: (
        "Afirme com segurança o que o conteúdo sustenta, evitando hedge "
        '("talvez", "pode ser que") onde há base para afirmar.'
    ),
    CriterionName.UNIQUE_WORDS: (
        "Varie o vocabulário em vez de repetir os mesmos termos. Retorno baixo: "
        "o próprio estudo classifica o método como não-performante."
    ),
}
"""Acao especifica sugerida por criterio (CA-009.3).

Texto de produto, nao do paper: a procedencia de cada metodo continua no
catalogo (`paper_note`), e e de la que a tela tira a ressalva."""


@dataclass(frozen=True, slots=True)
class Participant:
    """Um lado da comparacao: a referencia ou um concorrente.

    `averages` vazio significa "sem medicao" — job ainda rodando, job que falhou,
    job excluido ou site que nunca foi analisado. A diferenca entre esses casos
    esta em `job_status`, e e ela que a tela usa para mostrar o andamento.
    """

    label: str
    url: str
    job_id: str | None = None
    job_status: JobStatus | None = None
    averages: Mapping[CriterionName, float] = field(default_factory=dict)
    average_score: float | None = None
    """GEO Score medio do job, so para contexto: a comparacao e por criterio."""
    weight_profile: str | None = None
    analyzed_at: datetime | None = None
    """Quando a analise que fornece estes numeros terminou.

    A tela mostra a data porque o benchmark **reaproveita** a analise concluida
    mais recente do site: sem ela, numeros de meses atras ficariam
    indistinguiveis de numeros de agora, e quem le a tabela nao teria como saber
    que precisa reanalisar."""
    competitor_id: str | None = None
    """Id do cadastro, quando este participante e um concorrente."""

    @property
    def measured(self) -> bool:
        """Ha numeros para comparar deste lado?"""
        return bool(self.averages)

    @property
    def running(self) -> bool:
        """O job existe e ainda nao chegou a um estado terminal (CA-009.2)."""
        return self.job_id is not None and (
            self.job_status is not None and not self.job_status.is_terminal
        )

    @property
    def failed(self) -> bool:
        """Job terminou sem deixar medicao: falhou, foi cancelado ou nao analisou nada."""
        return self.job_status is not None and self.job_status.is_terminal and not self.measured

    @property
    def badge(self) -> Badge | None:
        return None if self.average_score is None else Badge.from_score(self.average_score)

    @property
    def stuffing_severity(self) -> float | None:
        """Severidade media do anti-padrao, 0-1. None sem medicao.

        Vem do `score` invertido, como `CriterionResult.severity`: o criterio e
        gravado em "maior e melhor" (100 = nenhum stuffing) e so a leitura do
        anti-padrao precisa do avesso.
        """
        score = self.averages.get(CriterionName.KEYWORD_STUFFING)
        return None if score is None else (100.0 - score) / 100.0

    @property
    def stuffing_detected(self) -> bool:
        """Severidade media acima do corte de reprovacao do criterio."""
        severity = self.stuffing_severity
        return severity is not None and severity >= SEVERITY_FAIL_THRESHOLD


@dataclass(frozen=True, slots=True)
class CompetitorScore:
    """A nota de um concorrente em um criterio. `score` None = sem medicao."""

    participant: Participant
    score: float | None

    @property
    def measured(self) -> bool:
        return self.score is not None


@dataclass(frozen=True, slots=True)
class CriterionGap:
    """Uma linha da tabela comparativa: a referencia, os concorrentes e o gap."""

    name: CriterionName
    label: str
    weight: float
    reference_score: float | None
    competitors: tuple[CompetitorScore, ...]
    paper_delta: float | None = None
    paper_note: str = ""

    @property
    def measured_competitors(self) -> tuple[CompetitorScore, ...]:
        return tuple(item for item in self.competitors if item.measured)

    @property
    def best(self) -> CompetitorScore | None:
        """O concorrente com a maior nota neste criterio, entre os medidos."""
        medidos = self.measured_competitors
        if not medidos:
            return None
        return max(medidos, key=lambda item: (item.score or 0.0, item.participant.label))

    @property
    def best_score(self) -> float | None:
        best = self.best
        return None if best is None else best.score

    @property
    def gap(self) -> float | None:
        """`melhor_concorrente - referencia` (CA-009.2). None sem os dois lados."""
        if self.reference_score is None or self.best_score is None:
            return None
        return self.best_score - self.reference_score

    @property
    def lead(self) -> float | None:
        """`referencia - melhor_concorrente`: o avesso do gap, usado nas vantagens."""
        gap = self.gap
        return None if gap is None else -gap

    @property
    def opportunity(self) -> bool:
        """Gap acima do limiar: o concorrente faz melhor e a diferenca importa."""
        gap = self.gap
        return gap is not None and gap > GAP_THRESHOLD

    @property
    def advantage(self) -> bool:
        """A referencia lidera o criterio e lidera com nota alta (CA-009.3)."""
        if self.reference_score is None or self.best_score is None:
            return False
        return (
            self.reference_score > self.best_score and self.reference_score >= ADVANTAGE_MIN_SCORE
        )

    @property
    def action(self) -> str:
        """Acao especifica sugerida para fechar o gap (CA-009.3)."""
        return ACTIONS.get(self.name, "")

    @property
    def has_caveat(self) -> bool:
        """O criterio tem ressalva propria no paper, alem do delta da Tabela 1."""
        from geo_analyzer.domain.criteria.catalog import default_paper_note

        if self.paper_delta is None:
            return False
        return self.paper_note != default_paper_note(self.paper_delta)


@dataclass(frozen=True, slots=True)
class GapAnalysis:
    """Tudo que a tela e o PDF do benchmark mostram, ja resolvido."""

    reference: Participant
    competitors: tuple[Participant, ...]
    criteria: tuple[CriterionGap, ...]
    """As oito linhas pontuaveis, da maior para a menor diferenca."""

    @property
    def opportunities(self) -> tuple[CriterionGap, ...]:
        """Criterios com gap acima do limiar, do maior gap para o menor."""
        return tuple(item for item in self.criteria if item.opportunity)

    @property
    def advantages(self) -> tuple[CriterionGap, ...]:
        """Criterios em que a referencia lidera com nota alta, da maior para a menor."""
        return tuple(
            sorted(
                (item for item in self.criteria if item.advantage),
                key=lambda item: (-(item.reference_score or 0.0), item.name.value),
            )
        )

    @property
    def measured_competitors(self) -> tuple[Participant, ...]:
        return tuple(item for item in self.competitors if item.measured)

    @property
    def running_competitors(self) -> tuple[Participant, ...]:
        """Concorrentes cujo job ainda esta em andamento (CA-009.2)."""
        return tuple(item for item in self.competitors if item.running)

    @property
    def pending(self) -> bool:
        """Falta alguma analise terminar? E o que liga o acompanhamento da tela."""
        return bool(self.running_competitors) or self.reference.running

    @property
    def comparable(self) -> bool:
        """Ha os dois lados para comparar?"""
        return self.reference.measured and bool(self.measured_competitors)

    @property
    def profiles(self) -> tuple[str, ...]:
        """Perfis de peso distintos entre os participantes medidos."""
        vistos: list[str] = []
        for item in (self.reference, *self.measured_competitors):
            if item.measured and item.weight_profile and item.weight_profile not in vistos:
                vistos.append(item.weight_profile)
        return tuple(vistos)

    @property
    def mixed_profiles(self) -> bool:
        """Mais de um perfil: o **GEO Score medio** nao se compara ponta a ponta.

        A tabela por criterio continua valendo — criterio nao leva peso. O aviso
        existe para a coluna de score medio, que leva.
        """
        return len(self.profiles) > 1

    @property
    def stuffing_participants(self) -> tuple[Participant, ...]:
        """Participantes medidos, para o bloco separado do anti-padrao (CA-009.2)."""
        return tuple(
            item
            for item in (self.reference, *self.competitors)
            if item.stuffing_severity is not None
        )


def build_gaps_and_opportunities(
    reference: Participant,
    competitors: Sequence[Participant],
    *,
    profile: str | None = None,
) -> GapAnalysis:
    """Monta a comparacao por criterio (CA-009.2) e a leitura dela (CA-009.3).

    `profile` so decide de qual perfil sai o **peso exibido** em cada linha —
    o peso nao entra em conta nenhuma aqui, e informativo. Ausente, usa o perfil
    da referencia, que e o site de quem le o relatorio.

    A ordenacao e por gap decrescente, com os criterios sem gap no fim na ordem
    de peso do catalogo: sem isso, um criterio em que ninguem foi medido
    apareceria no topo com `None` tratado como zero.
    """
    pesos = weights_for(profile or reference.weight_profile or DEFAULT_PROFILE)

    linhas = [
        CriterionGap(
            name=name,
            label=CATALOG[name].label,
            weight=pesos[name],
            reference_score=reference.averages.get(name),
            competitors=tuple(
                CompetitorScore(participant=item, score=item.averages.get(name))
                for item in competitors
            ),
            paper_delta=CATALOG[name].paper_delta,
            paper_note=CATALOG[name].paper_note,
        )
        for name in scored_names()
    ]

    return GapAnalysis(
        reference=reference,
        competitors=tuple(competitors),
        criteria=tuple(sorted(linhas, key=_gap_key)),
    )


def bar_class(score: float | None) -> str:
    """Cor da barra de progresso do criterio (CA-009.2).

    Mora aqui, e nao no template, porque os cortes sao regra da CA e precisam de
    teste; o Jinja so pergunta.
    """
    if score is None:
        return "bg-slate-300"
    if score >= BAR_GREEN:
        return "bg-emerald-500"
    if score >= BAR_YELLOW:
        return "bg-amber-500"
    return "bg-rose-500"


def host_label(url: str) -> str:
    """Rotulo curto de um participante: o host, sem `www.`, com porta nao padrao.

    A URL inteira estoura a largura da coluna em uma tabela com cinco
    participantes, e e o host que distingue concorrentes.

    A porta entra quando nao e a do esquema: dois participantes no mesmo host e
    portas diferentes — o caso de uma instalacao local servindo dois sites de
    teste — ficariam com rotulos identicos, e a tabela deixaria de dizer de quem
    e cada coluna.
    """
    parts = urlsplit(url)
    host = parts.hostname
    if not host:
        return url
    label = host.removeprefix("www.")
    default = {"http": 80, "https": 443}.get(parts.scheme)
    if parts.port is not None and parts.port != default:
        label = f"{label}:{parts.port}"
    return label


def _gap_key(item: CriterionGap) -> tuple[int, float, float, str]:
    """Gap decrescente; linhas sem gap depois, por peso decrescente."""
    gap = item.gap
    if gap is None:
        return (1, 0.0, -item.weight, item.name.value)
    return (0, -gap, -item.weight, item.name.value)
