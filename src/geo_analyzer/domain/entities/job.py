"""Job de analise: ciclo de vida e transicoes validas.

O fluxo da CA-006.1 tem duas pausas possiveis: `selecting`, enquanto o usuario
escolhe as paginas (ou instantanea, com `auto_select`), e `queued_domain_limit`,
quando o dominio ja tem crawls demais (SPEC-012). As duas sao representadas por
status, nunca por flag solta, para que o SSE e a UI leiam um estado so.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import datetime
from enum import StrEnum
from types import MappingProxyType

from geo_analyzer.domain.entities.regression import RegressionNote
from geo_analyzer.domain.errors import EmptySelection, InvalidStatusTransition
from geo_analyzer.domain.url_policy import crawl_domain

JOB_LEASE_SECS = 300
"""Validade do lease de um job assumido: 5 minutos (CA-011.3).

Quem assume um job grava `locked_until = agora + isto` e o renova a cada
`JOB_HEARTBEAT_INTERVAL_SECS`. Worker morto para de renovar, o lease vence e
outro worker devolve o job para a fila.
"""

ATTEMPTS_EXHAUSTED = (
    "Job esgotou as {max_attempts} tentativas de processamento (MAX_JOB_ATTEMPTS) "
    "sem concluir. Nenhum worker vai assumi-lo de novo."
)
"""Mensagem do job reprovado por esgotamento de tentativas (CA-011.5)."""

DOMAIN_WAIT_MESSAGE = "Aguardando slot de crawl para {domain}..."
"""Texto literal da CA-012.2, emitido no SSE enquanto o job espera o slot."""


@dataclass(frozen=True, slots=True)
class AnalyzedSite:
    """Um site que ja tem analise concluida, para escolher sem digitar a URL.

    Existe porque montar um benchmark a partir do que ja foi analisado e o caso
    comum: quem acabou de analisar o proprio site e tres concorrentes nao deveria
    disparar quatro crawls de novo para compara-los.
    """

    url: str
    last_analyzed_at: datetime | None
    """Quando terminou a analise concluida mais recente deste site."""
    runs: int = 1
    """Quantas execucoes concluidas o site tem."""


@dataclass(frozen=True, slots=True)
class JobPage:
    """Uma pagina de resultados de busca de jobs (CA-015.4).

    `total` e a contagem do filtro inteiro, e nao de `items`: e ele que diz a
    quem chama a API se ainda ha proxima pagina. Vem junto com os itens, em uma
    estrutura so, porque contar e listar em chamadas separadas poderia devolver
    um total que nao corresponde a lista entregue.
    """

    total: int
    items: tuple[Job, ...] = ()


class JobStatus(StrEnum):
    """Estados do job (CA-006.1, CA-012.1, CA-013.1)."""

    PENDING = "pending"
    DISCOVERING = "discovering"
    SELECTING = "selecting"
    QUEUED_DOMAIN_LIMIT = "queued_domain_limit"
    CRAWLING = "crawling"
    ANALYZING = "analyzing"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"

    @property
    def is_terminal(self) -> bool:
        return self in _TERMINAL

    @property
    def is_active(self) -> bool:
        return not self.is_terminal

    def can_transition_to(self, target: JobStatus) -> bool:
        return target in ALLOWED_TRANSITIONS[self]


_TERMINAL = frozenset({JobStatus.COMPLETED, JobStatus.FAILED, JobStatus.CANCELLED})
_INTERRUPTIONS = frozenset({JobStatus.FAILED, JobStatus.CANCELLED})

ALLOWED_TRANSITIONS: Mapping[JobStatus, frozenset[JobStatus]] = MappingProxyType(
    {
        JobStatus.PENDING: frozenset({JobStatus.DISCOVERING}) | _INTERRUPTIONS,
        # `discovering -> queued_domain_limit`: o worker assume o job e so
        # entao descobre que o dominio esta no limite. A descoberta ja baixa
        # sitemap e robots.txt do site, e com `auto_select` o mesmo passo segue
        # direto para o crawl — esperar so a partir de `selecting` deixaria de
        # fora justamente o caminho automatico da CA-006.4.
        JobStatus.DISCOVERING: (
            frozenset({JobStatus.SELECTING, JobStatus.QUEUED_DOMAIN_LIMIT}) | _INTERRUPTIONS
        ),
        JobStatus.SELECTING: (
            frozenset({JobStatus.CRAWLING, JobStatus.QUEUED_DOMAIN_LIMIT}) | _INTERRUPTIONS
        ),
        JobStatus.QUEUED_DOMAIN_LIMIT: (
            frozenset({JobStatus.CRAWLING, JobStatus.PENDING}) | _INTERRUPTIONS
        ),
        JobStatus.CRAWLING: (
            frozenset({JobStatus.ANALYZING, JobStatus.QUEUED_DOMAIN_LIMIT}) | _INTERRUPTIONS
        ),
        # analyzing -> completed cobre tanto o sucesso limpo quanto a conclusao
        # com aviso (CA-003.2), que nao e falha.
        JobStatus.ANALYZING: frozenset({JobStatus.COMPLETED}) | _INTERRUPTIONS,
        JobStatus.COMPLETED: frozenset(),
        JobStatus.FAILED: frozenset(),
        JobStatus.CANCELLED: frozenset(),
    }
)


@dataclass(frozen=True, slots=True)
class Job:
    """Uma execucao de analise sobre um site.

    Imutavel: `transition_to` devolve uma nova instancia. Isso mantem a regra de
    ciclo de vida testavel e livre de efeito colateral.
    """

    id: str
    url: str
    status: JobStatus = JobStatus.PENDING
    weight_profile: str = "geral"
    auto_select: bool = False
    """Pula a tela de selecao e analisa as primeiras paginas descobertas (CA-006.4)."""
    pages_list: tuple[str, ...] | None = None
    """Paginas escolhidas para a analise (CA-006.3). `None` = ainda nao escolhidas."""
    total_pages: int = 0
    processed_pages: int = 0
    attempts: int = 0
    locked_until: datetime | None = None
    """Ate quando vale o lease do worker que assumiu o job (CA-011.3).

    `None` = ninguem o esta processando. Vencido = o worker que o assumiu parou
    de dar sinal de vida, e o job pode ser devolvido para a fila.
    """
    lock_token: str | None = None
    """Identifica *qual* assuncao detem o lease (CA-011.3).

    O worker renova o lease informando o token; token divergente significa que
    o job ja foi reassumido por outro worker e que este deve abortar. Sem ele,
    um worker que voltou de uma pausa longa continuaria escrevendo sobre um job
    que nao e mais dele.
    """
    created_at: datetime | None = None
    updated_at: datetime | None = None
    finished_at: datetime | None = None
    cancelled_at: datetime | None = None
    warning_message: str | None = None
    error_message: str | None = None
    regression_note: RegressionNote | None = None
    """Queda de score em relacao a execucao anterior do site (CA-007.3)."""

    @property
    def awaiting_selection(self) -> bool:
        """Esta parado esperando o usuario escolher as paginas (CA-006.5)?

        Nao basta olhar o status: um job `auto_select` tambem passa por
        `selecting`, e redirecionar a tela de progresso dele para a selecao
        mandaria o usuario escolher paginas de um job que ja esta analisando.
        """
        return self.status is JobStatus.SELECTING and self.pages_list is None

    @property
    def domain(self) -> str:
        """Host do site, chave do limite de crawls simultaneos (CA-012.1)."""
        return crawl_domain(self.url)

    @property
    def domain_wait_message(self) -> str | None:
        """Texto da CA-012.2 enquanto o job espera slot; None fora dessa espera.

        Mora na entidade, e nao no template, porque quem precisa dele primeiro e
        o SSE: a CA-012.2 pede a frase *no stream*, e a tela de progresso so a
        repete.
        """
        if self.status is not JobStatus.QUEUED_DOMAIN_LIMIT:
            return None
        return DOMAIN_WAIT_MESSAGE.format(domain=self.domain or self.url)

    @property
    def ready_for_analysis(self) -> bool:
        """A selecao esta gravada e o job espera um worker para analisar."""
        return self.status is JobStatus.SELECTING and self.pages_list is not None

    @property
    def progress_percent(self) -> int:
        if self.total_pages <= 0:
            return 0
        return min(100, int(self.processed_pages * 100 / self.total_pages))

    def transition_to(
        self,
        status: JobStatus,
        *,
        now: datetime | None = None,
        error_message: str | None = None,
        warning_message: str | None = None,
    ) -> Job:
        """Move o job para `status`, ou levanta `InvalidStatusTransition`."""
        if not self.status.can_transition_to(status):
            raise InvalidStatusTransition(
                f"transicao invalida: {self.status.value} -> {status.value}"
            )

        changes: dict[str, object] = {"status": status, "updated_at": now}
        if status.is_terminal:
            changes["finished_at"] = now
            # Job terminado nao esta nas maos de worker nenhum: o lease morre
            # com ele. Sem isso, um `completed` ficaria exibindo um lock_token
            # de uma assuncao que ja acabou.
            changes["locked_until"] = None
            changes["lock_token"] = None
        if status is JobStatus.CANCELLED:
            changes["cancelled_at"] = now
        if error_message is not None:
            changes["error_message"] = error_message
        if warning_message is not None:
            changes["warning_message"] = warning_message

        return replace(self, **changes)  # type: ignore[arg-type]

    def claimed(self, *, now: datetime | None = None) -> Job:
        """Job assumido por um worker: sai da fila (`pending -> discovering`) e
        conta mais uma tentativa."""
        return replace(
            self.transition_to(JobStatus.DISCOVERING, now=now), attempts=self.attempts + 1
        )

    def claimed_for_analysis(self, *, now: datetime | None = None) -> Job:
        """Job com a selecao gravada, assumido por um worker (`selecting -> crawling`).

        O status muda no mesmo commit do claim: sem isso o job continuaria
        visivel na fila de prontos e um segundo worker o assumiria tambem.
        """
        if self.pages_list is None:
            raise InvalidStatusTransition("job sem selecao de paginas nao pode ser analisado")
        return replace(self.transition_to(JobStatus.CRAWLING, now=now), attempts=self.attempts + 1)

    def waiting_for_domain_slot(self, *, until: datetime, now: datetime | None = None) -> Job:
        """Para o job em `queued_domain_limit` ate `until` (CA-012.1).

        `locked_until` passa a significar "nao tente de novo antes disto": o job
        continua sem dono (`lock_token` vazio) e a fila so volta a olhar para
        ele quando o prazo vence. Reusar a mesma coluna evita uma segunda
        agenda de espera no schema, e a consulta da fila ja a compara com o
        relogio do banco.

        A tentativa **nao** conta: `claim_next_ready` ja incrementou `attempts`
        ao assumir o job, e sem desfazer isso um dominio ocupado gastaria as
        `MAX_JOB_ATTEMPTS` em esperas de 30s e reprovaria um job que nunca
        chegou a ser processado (CA-011.5).
        """
        return replace(
            self.transition_to(JobStatus.QUEUED_DOMAIN_LIMIT, now=now),
            attempts=max(0, self.attempts - 1),
            locked_until=until,
            lock_token=None,
        )

    def leased(self, *, token: str, until: datetime) -> Job:
        """Grava o lease da assuncao: `token` e ate quando ele vale (CA-011.3).

        Separado de `claimed`/`claimed_for_analysis` porque quem decide o
        instante de vencimento e o relogio do banco, nao o do processo: dois
        workers com relogios diferentes gravariam leases incomparaveis, e um
        deles roubaria o job do outro sem que ninguem tivesse morrido.
        """
        return replace(self, lock_token=token, locked_until=until)

    def lease_released(self) -> Job:
        """Solta o lease sem mexer no status: o job deixa de ter dono."""
        return replace(self, lock_token=None, locked_until=None)

    def lease_expired(self, *, now: datetime) -> bool:
        """O lease venceu? Job sem lease nao esta nas maos de ninguem (False)."""
        return self.locked_until is not None and self.locked_until <= now

    def attempts_exhausted(self, max_attempts: int) -> bool:
        """Ja gastou todas as tentativas de processamento (CA-011.5)?

        Comparado **antes** de contar a tentativa seguinte: `claimed` incrementa
        `attempts`, entao um job com 3 tentativas e `MAX_JOB_ATTEMPTS=3` ja teve
        as tres chances e nao pode ganhar uma quarta.

        `max_attempts` nao positivo desliga o limite: nunca esgota.
        """
        return max_attempts > 0 and self.attempts >= max_attempts

    def exhausted(self, *, max_attempts: int, now: datetime | None = None) -> Job:
        """Reprova o job que esgotou as tentativas, com a razao escrita (CA-011.5).

        O job tem de sair da fila dizendo por que: sem a mensagem, o usuario ve
        um `failed` sem causa, que e indistinguivel de um erro da pagina.
        """
        return self.transition_to(
            JobStatus.FAILED,
            now=now,
            error_message=ATTEMPTS_EXHAUSTED.format(max_attempts=max_attempts),
        )

    def with_selection(
        self, urls: Sequence[str], *, limit: int, now: datetime | None = None
    ) -> Job:
        """Grava a selecao de paginas, deduplicada e truncada em `limit` (CA-006.3).

        O truncamento aqui e a defesa em profundidade da CA-006.3: o front-end
        desabilita as caixas alem do limite, mas um POST montado a mao nao passa
        por ele. `total_pages` acompanha a selecao, porque e sobre ela que o
        progresso e medido.
        """
        chosen = tuple(dict.fromkeys(urls))[: max(0, limit)]
        if not chosen:
            raise EmptySelection("selecione ao menos uma pagina para analisar")
        return replace(self, pages_list=chosen, total_pages=len(chosen), updated_at=now)

    def recounted(self, pages: int, *, now: datetime | None = None) -> Job:
        """Ajusta os contadores a quantidade de paginas que o job ainda tem.

        Usado quando o usuario remove uma pagina do resultado (CA-001.11):
        `total_pages` e o tamanho da selecao, e deixa-lo como estava faria o job
        dizer "50 paginas" com 49 no banco — e a API e o historico repetiriam o
        numero errado.

        So vale com o job terminado, que e o unico momento em que remover e
        permitido: em job vivo os dois contadores sao do worker, e sobrescreve-los
        aqui apagaria o progresso do crawl em andamento.

        `processed_pages` acompanha: no job terminado toda pagina que sobrou ja
        foi processada, com score ou com `fetch_error`.
        """
        if not self.status.is_terminal:
            raise InvalidStatusTransition("job em andamento nao tem contador para recontar")
        restantes = max(0, pages)
        return replace(
            self,
            total_pages=restantes,
            processed_pages=min(self.processed_pages, restantes),
            updated_at=now,
        )

    def with_regression(self, note: RegressionNote | None) -> Job:
        """Anexa (ou limpa) o alerta de regressao da CA-007.3.

        Separado de `transition_to` de proposito: a deteccao e uma consulta ao
        historico do site, nao uma regra do ciclo de vida, e um job pode
        concluir sem que ela tenha sido possivel.
        """
        return replace(self, regression_note=note)

    def returned_to_queue(self, *, now: datetime | None = None) -> Job:
        """Devolve o job em andamento para `pending`.

        Usado quando o worker e encerrado no meio do processamento: o job volta
        para a fila e o proximo worker o retoma, sem baixar de novo as paginas
        ja gravadas (CA-014.3). Nao e uma transicao do ciclo de vida normal, por
        isso nao esta em `ALLOWED_TRANSITIONS`. Job terminado nao volta.

        Job que ja tem selecao volta para `selecting`, a fila dos prontos, e nao
        para o inicio: redescobrir nao acrescentaria nada e a escolha do usuario
        continua valendo.

        Solta o lease junto: um job de volta na fila sem dono, mas com
        `locked_until` no futuro, so seria assumido de novo depois de cinco
        minutos de espera que nao servem a ninguem.
        """
        if self.status.is_terminal:
            raise InvalidStatusTransition(f"job {self.status.value} nao pode voltar para a fila")
        target = JobStatus.SELECTING if self.pages_list is not None else JobStatus.PENDING
        return replace(self, status=target, updated_at=now, lock_token=None, locked_until=None)
