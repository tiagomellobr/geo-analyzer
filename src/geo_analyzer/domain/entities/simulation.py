"""Simulacao de visibilidade: entidades e ciclo de vida (SPEC-022).

Uma simulacao e uma pergunta (`query`), cinco fontes numeradas e `N` respostas
geradas por um motor generativo sobre elas. O que ela mede nao e caracteristica
de conteudo, como o GEO Score: e **quanto da resposta gerada veio de cada
fonte**, que e a metrica do paper.

O ciclo de vida e menor que o de um job de analise porque nao ha descoberta nem
selecao de paginas: a simulacao nasce `pending` com as fontes ja escolhidas pelo
usuario, o worker a assume, baixa as fontes, gera as respostas e pontua.

Cada rodada (`VariantLabel`) e uma passada completa sobre as mesmas fontes. A
rodada seguinte e pedida depois, pela comparacao antes/depois (CA-022.6), e
reaproveita as quatro fontes concorrentes **sem baixa-las de novo** — manter as
outras fontes identicas e o desenho experimental do paper, nao uma otimizacao.
"""

from __future__ import annotations

import hashlib
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import datetime
from enum import StrEnum
from types import MappingProxyType

from geo_analyzer.domain.errors import InvalidStatusTransition
from geo_analyzer.domain.metrics.comparison import VariantLabel

MAX_SOURCES = 5
"""Fontes de uma simulacao: o alvo mais quatro concorrentes, como no paper."""
MAX_COMPETITORS = MAX_SOURCES - 1

SIMULATION_LEASE_SECS = 900
"""Validade do lease de uma simulacao assumida: 15 minutos.

Tres vezes o lease de um job de analise porque a unidade de trabalho e outra:
uma simulacao sao `SIM_NUM_ANSWERS` geracoes mais as rubricas, todas chamadas de
LLM em serie, e uma engine lenta nao pode fazer a simulacao parecer abandonada.
"""


class SimulationStatus(StrEnum):
    """Estados de uma simulacao (CA-022.1, CA-022.7)."""

    DRAFT = "draft"
    """Montada e orcada, esperando a confirmacao explicita do usuario."""
    PENDING = "pending"
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"

    @property
    def is_terminal(self) -> bool:
        return self in {SimulationStatus.COMPLETED, SimulationStatus.FAILED}

    @property
    def is_active(self) -> bool:
        return self in {SimulationStatus.PENDING, SimulationStatus.RUNNING}


_ALLOWED: Mapping[SimulationStatus, frozenset[SimulationStatus]] = MappingProxyType(
    {
        SimulationStatus.DRAFT: frozenset({SimulationStatus.PENDING, SimulationStatus.FAILED}),
        SimulationStatus.PENDING: frozenset({SimulationStatus.RUNNING, SimulationStatus.FAILED}),
        SimulationStatus.RUNNING: frozenset({SimulationStatus.COMPLETED, SimulationStatus.FAILED}),
        # Concluida volta para `pending` ao receber uma rodada nova (CA-022.6):
        # a comparacao antes/depois e pedida depois que a original terminou.
        SimulationStatus.COMPLETED: frozenset({SimulationStatus.PENDING}),
        SimulationStatus.FAILED: frozenset({SimulationStatus.PENDING}),
    }
)


class SubjectiveMetric(StrEnum):
    """As 7 rubricas de Subjective Impression do estudo (CA-022.5)."""

    RELEVANCE = "relevance"
    INFLUENCE = "influence"
    UNIQUENESS = "uniqueness"
    DIVERSITY = "diversity"
    FOLLOW_UP = "follow_up"
    SUBJ_POSITION = "subj_position"
    SUBJ_COUNT = "subj_count"


SUBJECTIVE_LABELS: Mapping[SubjectiveMetric, str] = MappingProxyType(
    {
        SubjectiveMetric.RELEVANCE: "Relevância da citação para a pergunta",
        SubjectiveMetric.INFLUENCE: "Influência da citação na resposta",
        SubjectiveMetric.UNIQUENESS: "Unicidade dentro da resposta",
        SubjectiveMetric.DIVERSITY: "Diversidade de ideias",
        SubjectiveMetric.FOLLOW_UP: "Chance de o leitor clicar para saber mais",
        SubjectiveMetric.SUBJ_POSITION: "Posição subjetiva (chance de ser encontrada)",
        SubjectiveMetric.SUBJ_COUNT: "Quantidade percebida de conteúdo da fonte",
    }
)
"""Nome de cada rubrica na UI, traduzido do nome do estudo (tabela da CA-022.5)."""

SUBJECTIVE_SHORT_LABELS: Mapping[SubjectiveMetric, str] = MappingProxyType(
    {
        SubjectiveMetric.RELEVANCE: "relevância",
        SubjectiveMetric.INFLUENCE: "influência",
        SubjectiveMetric.UNIQUENESS: "unicidade",
        SubjectiveMetric.DIVERSITY: "diversidade",
        SubjectiveMetric.FOLLOW_UP: "clique",
        SubjectiveMetric.SUBJ_POSITION: "posição",
        SubjectiveMetric.SUBJ_COUNT: "quantidade",
    }
)
"""Rotulo curto para o cabecalho da tabela, onde o nome inteiro nao cabe.

Existe porque a tabela tem uma coluna por rubrica: sem ele o cabecalho mostraria
o valor do enum (`subj_position`), que e nome de dado, nao texto de tela. O nome
completo continua no `title` de cada coluna.
"""

MIN_SOURCES_FOR_CALIBRATION = 3
"""Abaixo disto a calibracao da CA-022.5 nao acrescenta informacao nenhuma.

Levar duas notas para a media e a variancia do PAWC devolve, por construcao, os
**proprios** valores de PAWC: com duas amostras os escores z sao sempre `-1` e
`+1`. A coluna existiria repetindo a primeira, e quem a lesse concluiria que as
rubricas confirmam o PAWC quando elas apenas nao tinham como discordar.
"""

OBJECTIVE_METRICS: tuple[str, ...] = ("pawc", "word_count")
"""Metricas calculadas, nao pontuadas: Eq. 3 (principal) e Eq. 2 (secundaria)."""

PAWC_METRIC = "pawc"
WORD_COUNT_METRIC = "word_count"

HONESTY_NOTICE = (
    "engine simulada: {model}. Não é medição do Perplexity, ChatGPT Search ou Google AI Overviews."
)
"""Texto literal da CA-022.8, exibido em **todo** resultado de simulacao."""

WORD_COUNT_NOTE = (
    "A contagem de palavras segue a definição do estudo: só tokens com mais de "
    "2 caracteres entram em |s| (divergência B.5 do Apêndice B)."
)
"""Nota da CA-022.4 sobre a contagem peculiar, exibida junto das métricas."""

NO_API_KEY_NOTICE = (
    "Simulação de visibilidade indisponível: ela exige OPENROUTER_API_KEY. "
    "Esta é a única funcionalidade sem fallback heurístico — não há como medir "
    "a resposta de um motor generativo sem chamar um."
)
"""Explicacao da CA-022.7 quando nao ha chave configurada."""


def honesty_notice(model: str) -> str:
    """Rotulo de honestidade com o modelo que de fato respondeu (CA-022.8)."""
    return HONESTY_NOTICE.format(model=model or "desconhecido")


@dataclass(frozen=True, slots=True)
class SimulationSource:
    """Uma das fontes apresentadas ao motor.

    `idx` e a posicao na lista numerada do prompt (0-based aqui, `[idx + 1]` no
    texto), espelhando o `sugg_idx` do `geo-bench`: e por indice que o estudo
    identifica a fonte otimizada, e nao por URL.

    `content` fica guardado porque a rodada da variante precisa das outras
    quatro fontes **identicas** (CA-022.6); baixa-las de novo arriscaria
    comparar com um site que mudou no meio do experimento.
    """

    id: str
    simulation_id: str
    idx: int
    url: str
    content: str = ""
    content_hash: str = ""
    is_target: bool = False
    variant_label: VariantLabel = VariantLabel.ORIGINAL
    fetch_error: str | None = None
    created_at: datetime | None = None

    @property
    def marker(self) -> str:
        """Como esta fonte e citada no texto da resposta: `[1]`, `[2]`..."""
        return f"[{self.idx + 1}]"

    @property
    def ok(self) -> bool:
        return bool(self.content.strip()) and self.fetch_error is None

    def with_content(self, content: str, *, max_chars: int) -> SimulationSource:
        """Grava o conteudo truncado em `max_chars` e o hash dele (CA-022.1)."""
        body = content[: max(0, max_chars)]
        return replace(self, content=body, content_hash=content_fingerprint(body), fetch_error=None)

    def with_error(self, error: str) -> SimulationSource:
        return replace(self, content="", content_hash="", fetch_error=error)


@dataclass(frozen=True, slots=True)
class SimulationRun:
    """Uma resposta gerada, crua, com as citacoes alucinadas registradas."""

    id: str
    simulation_id: str
    variant_label: VariantLabel
    answer_index: int
    raw_answer: str
    hallucinated: tuple[int, ...] = ()
    """Numeros citados fora da faixa `1..n`, descartados (CA-022.3)."""
    created_at: datetime | None = None


@dataclass(frozen=True, slots=True)
class SimulationScore:
    """Valor de uma metrica para uma fonte em uma resposta."""

    run_id: str
    source_idx: int
    metric: str
    value: float
    id: str = ""


@dataclass(frozen=True, slots=True)
class Simulation:
    """Uma simulacao de visibilidade e o estado dela.

    Imutavel, como o `Job`: as transicoes devolvem instancia nova, e isso mantem
    a regra de ciclo de vida testavel sem banco.
    """

    id: str
    query: str
    model: str
    judge_model: str
    temperature: float
    num_answers: int
    weight_profile: str = "geral"
    subjective_metrics: tuple[SubjectiveMetric, ...] = ()
    status: SimulationStatus = SimulationStatus.DRAFT
    pending_variant: VariantLabel = VariantLabel.ORIGINAL
    """Qual rodada o worker deve executar quando assumir esta simulacao."""
    processed_answers: int = 0
    total_answers: int = 0
    attempts: int = 0
    locked_until: datetime | None = None
    lock_token: str | None = None
    cache_key: str = ""
    """Chave da CA-022.9: `(query, fontes, modelo, temperatura, N)`."""
    error_message: str | None = None
    created_at: datetime | None = None
    started_at: datetime | None = None
    finished_at: datetime | None = None

    @property
    def progress_percent(self) -> int:
        if self.total_answers <= 0:
            return 0
        return min(100, int(self.processed_answers * 100 / self.total_answers))

    @property
    def notice(self) -> str:
        """Rotulo de honestidade desta simulacao (CA-022.8)."""
        return honesty_notice(self.model)

    @property
    def awaiting_confirmation(self) -> bool:
        """Orcada e parada, esperando o usuario confirmar o custo (CA-022.7)."""
        return self.status is SimulationStatus.DRAFT

    def transition_to(
        self,
        status: SimulationStatus,
        *,
        now: datetime | None = None,
        error_message: str | None = None,
    ) -> Simulation:
        if status not in _ALLOWED[self.status]:
            raise InvalidStatusTransition(
                f"transicao invalida: {self.status.value} -> {status.value}"
            )
        changes: dict[str, object] = {"status": status}
        if status is SimulationStatus.RUNNING:
            changes["started_at"] = now
        if status.is_terminal:
            changes["finished_at"] = now
            changes["locked_until"] = None
            changes["lock_token"] = None
        if error_message is not None:
            changes["error_message"] = error_message
        return replace(self, **changes)  # type: ignore[arg-type]

    def confirmed(self, *, now: datetime | None = None) -> Simulation:
        """Usuario confirmou o custo: a simulacao entra na fila (CA-022.7)."""
        return replace(
            self.transition_to(SimulationStatus.PENDING, now=now),
            total_answers=self.num_answers,
            processed_answers=0,
        )

    def claimed(self, *, now: datetime | None = None) -> Simulation:
        """Assumida por um worker: sai da fila e conta mais uma tentativa."""
        return replace(
            self.transition_to(SimulationStatus.RUNNING, now=now),
            attempts=self.attempts + 1,
            processed_answers=0,
            total_answers=self.num_answers,
            error_message=None,
        )

    def with_round(self, variant: VariantLabel, *, now: datetime | None = None) -> Simulation:
        """Agenda outra rodada sobre as mesmas fontes (CA-022.6)."""
        return replace(
            self.transition_to(SimulationStatus.PENDING, now=now),
            pending_variant=variant,
            processed_answers=0,
            total_answers=self.num_answers,
            error_message=None,
            finished_at=None,
        )

    def answered(self) -> Simulation:
        """Mais uma resposta gerada: avanca o progresso."""
        return replace(self, processed_answers=min(self.total_answers, self.processed_answers + 1))

    def leased(self, *, token: str, until: datetime) -> Simulation:
        return replace(self, lock_token=token, locked_until=until)

    def lease_released(self) -> Simulation:
        return replace(self, lock_token=None, locked_until=None)

    def attempts_exhausted(self, max_attempts: int) -> bool:
        return max_attempts > 0 and self.attempts >= max_attempts

    def with_cache_key(self, key: str) -> Simulation:
        return replace(self, cache_key=key)

    def calls_per_round(self, *, num_sources: int) -> int:
        """Chamadas de LLM de uma rodada (CA-022.7)."""
        return self.num_answers + len(self.subjective_metrics) * max(0, num_sources)


@dataclass(frozen=True, slots=True)
class CostEstimate:
    """Custo previsto de uma rodada, mostrado **antes** de executar (CA-022.7).

    Tudo aqui e teto, nao previsao: `max_tokens` usa o truncamento maximo das
    fontes (`SIM_MAX_SOURCE_CHARS`), porque o conteudo real so e conhecido
    depois de baixar. Prometer menos do que pode custar seria pior que mostrar o
    limite superior.
    """

    answers: int
    rubrics: int
    sources: int
    model: str
    judge_model: str
    max_source_chars: int

    @property
    def generation_calls(self) -> int:
        return self.answers

    @property
    def judge_calls(self) -> int:
        return self.rubrics * self.sources

    @property
    def total_calls(self) -> int:
        """`SIM_NUM_ANSWERS` + (rubricas ativas x fontes), como pede a CA-022.7."""
        return self.generation_calls + self.judge_calls

    @property
    def max_tokens(self) -> int:
        """Teto de tokens da rodada, pela razao de 4 caracteres por token.

        Cada geracao le as `n` fontes inteiras; cada chamada de juiz le uma
        fonte e uma resposta. A resposta e estimada em `ANSWER_TOKENS`.
        """
        source_tokens = self.sources * self.max_source_chars // CHARS_PER_TOKEN
        generation = self.generation_calls * (
            source_tokens + PROMPT_OVERHEAD_TOKENS + ANSWER_TOKENS
        )
        judge_source = self.max_source_chars // CHARS_PER_TOKEN
        judging = self.judge_calls * (
            judge_source + ANSWER_TOKENS + PROMPT_OVERHEAD_TOKENS + JUDGE_ANSWER_TOKENS
        )
        return generation + judging


CHARS_PER_TOKEN = 4
"""Razao usada na estimativa de tokens: aproximacao padrao para texto latino."""
PROMPT_OVERHEAD_TOKENS = 400
"""Instrucoes fixas do prompt (system + formato), por chamada."""
ANSWER_TOKENS = 500
"""Tamanho tipico de uma resposta da engine, em tokens."""
JUDGE_ANSWER_TOKENS = 60
"""A resposta do juiz e um JSON com uma nota e uma justificativa curta."""


def estimate_cost(
    simulation: Simulation, *, num_sources: int, max_source_chars: int
) -> CostEstimate:
    """Orcamento de uma rodada da simulacao (CA-022.7)."""
    return CostEstimate(
        answers=simulation.num_answers,
        rubrics=len(simulation.subjective_metrics),
        sources=max(0, num_sources),
        model=simulation.model,
        judge_model=simulation.judge_model,
        max_source_chars=max(0, max_source_chars),
    )


def content_fingerprint(content: str) -> str:
    """Hash estavel do conteudo de uma fonte (CA-022.8: reprodutibilidade)."""
    return hashlib.sha256(content.encode("utf-8")).hexdigest()


def sources_fingerprint(sources: Sequence[SimulationSource]) -> str:
    """Hash do conjunto de fontes, **na ordem**.

    A ordem entra no hash de proposito: trocar a fonte alvo de posicao muda o
    decaimento posicional que o motor aplica a ela, logo e outra simulacao.
    """
    joined = "|".join(f"{source.idx}:{source.content_hash}" for source in sources)
    return hashlib.sha256(joined.encode("utf-8")).hexdigest()


def cache_key(
    *,
    query: str,
    sources_hash: str,
    model: str,
    temperature: float,
    num_answers: int,
) -> str:
    """Chave de cache da CA-022.9.

    Os cinco componentes sao exatamente os que mudam o resultado: a pergunta, o
    conteudo das fontes, o modelo, a temperatura e quantas respostas foram
    geradas. Nenhum deles pode ficar de fora — duas simulacoes com temperaturas
    diferentes medem engines diferentes.
    """
    payload = "␟".join(
        [query.strip().casefold(), sources_hash, model, f"{temperature:.4f}", str(num_answers)]
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()
