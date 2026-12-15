"""Modelos de persistencia (DBOs).

Nao sao entidades de dominio: existem para o SQLAlchemy e para o autogenerate do
Alembic. A conversao DBO <-> entidade fica nos mappers (T-001.11).
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import (
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.dialects.postgresql import UUID as PgUUID
from sqlalchemy.orm import Mapped, mapped_column

from geo_analyzer.infrastructure.db.base import Base


def _uuid_str() -> str:
    return str(uuid.uuid4())


class JobRow(Base):
    """Uma execucao de analise sobre um site.

    Sem coluna `user_id`: o sistema e single-user (premissa global 2 das specs).
    """

    __tablename__ = "jobs"
    __table_args__ = (
        Index("ix_jobs_url_created_at", "url", "created_at"),
        Index("ix_jobs_locked_until", "locked_until"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid_str)
    url: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    weight_profile: Mapped[str] = mapped_column(String(32), nullable=False, default="geral")
    auto_select: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=text("false")
    )
    """CA-006.4: a rota so enfileira; e o worker, em outro processo, que descobre."""
    pages_list: Mapped[list[str] | None] = mapped_column(JSONB(none_as_null=True), nullable=True)
    """Paginas escolhidas para a analise (CA-006.3). NULL = ainda nao escolhidas.

    `none_as_null=True` e essencial, nao estetico: sem ele o SQLAlchemy grava o
    JSON `'null'` em vez de SQL NULL, e o `pages_list IS NOT NULL` da fila dos
    prontos (`claim_next_ready`) passaria a valer para todo job em `selecting`.
    """
    total_pages: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    processed_pages: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    locked_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    """Ate quando vale o lease do worker que assumiu o job (CA-011.3).

    Escrita **somente** pelas instrucoes da fila (`claim_next_ready`,
    `renew_lease`, `requeue_expired`), nunca por `save`: o caso de uso guarda
    uma entidade lida antes do ultimo heartbeat, e copiar o lease dela de volta
    empurraria `locked_until` para o passado no meio do processamento.
    """
    lock_token: Mapped[str | None] = mapped_column(PgUUID(as_uuid=False), nullable=True)
    """Qual assuncao detem o lease (CA-011.3); mesma regra de escrita."""
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now(), index=True
    )
    updated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    cancelled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    warning_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    regression_note: Mapped[dict[str, Any] | None] = mapped_column(
        JSONB(none_as_null=True), nullable=True
    )
    """Alerta de regressao da CA-007.3: queda do score medio em relacao a
    execucao anterior do mesmo site. NULL = nenhuma regressao observada."""


class PageRow(Base):
    """Uma pagina analisada dentro de um job."""

    __tablename__ = "pages"
    __table_args__ = (
        Index("ix_pages_job_id_geo_score", "job_id", "geo_score"),
        UniqueConstraint("job_id", "url", name="uq_pages_job_url"),
    )
    """A unicidade de `(job_id, url)` e a garantia de schema da CA-014.3: o
    worker ja pula pagina existente, mas duas passadas sobrepostas do mesmo job
    nao podem depender so disso para nao duplicar a mesma URL."""

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid_str)
    job_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("jobs.id", ondelete="CASCADE"), nullable=False, index=True
    )
    url: Mapped[str] = mapped_column(Text, nullable=False)
    title: Mapped[str | None] = mapped_column(Text, nullable=True)
    word_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    geo_score: Mapped[float | None] = mapped_column(Float, nullable=True)
    badge: Mapped[str | None] = mapped_column(String(16), nullable=True)
    fetch_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    llm_summary: Mapped[str | None] = mapped_column(Text, nullable=True)
    """Resumo de 3-5 frases gerado pelo LLM (CA-004.1). NULL sem IA."""
    current_rank: Mapped[int | None] = mapped_column(Integer, nullable=True)
    """Posicao informada da pagina no ranking de busca, 1-5 (CA-008.4).

    NULL = desconhecido, que e o default: o aviso por faixa de rank so existe
    porque o usuario informou a posicao, e inventa-la seria pior que nao ter.
    """
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class JobSkippedUrlRow(Base):
    """URL descoberta e nao baixada, com o motivo (CA-003.3)."""

    __tablename__ = "job_skipped_urls"
    __table_args__ = (UniqueConstraint("job_id", "url", name="uq_job_skipped_urls_job_url"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid_str)
    job_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("jobs.id", ondelete="CASCADE"), nullable=False, index=True
    )
    url: Mapped[str] = mapped_column(Text, nullable=False)
    reason: Mapped[str] = mapped_column(String(32), nullable=False)
    position: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    """Ordem de descoberta: `created_at` empata dentro de um mesmo INSERT."""
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class JobDiscoveredUrlRow(Base):
    """URL encontrada na descoberta, sem truncamento (CA-006.2).

    Guarda o que foi *descoberto*; o que foi *escolhido* fica em
    `jobs.pages_list`. Os dois juntos permitem rever a selecao sem redescobrir.
    """

    __tablename__ = "job_discovered_urls"
    __table_args__ = (UniqueConstraint("job_id", "url", name="uq_job_discovered_urls_job_url"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid_str)
    job_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("jobs.id", ondelete="CASCADE"), nullable=False, index=True
    )
    url: Mapped[str] = mapped_column(Text, nullable=False)
    position: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    """Ordem de descoberta: `discovered_at` empata dentro de um mesmo INSERT."""
    discovered_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class RewriteSuggestionRow(Base):
    """Sugestao de reescrita de um trecho da pagina (CA-008.2)."""

    __tablename__ = "rewrite_suggestions"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid_str)
    page_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("pages.id", ondelete="CASCADE"), nullable=False, index=True
    )
    target: Mapped[str] = mapped_column(String(64), nullable=False)
    """Criterio que a reescrita pretende elevar."""
    before: Mapped[str] = mapped_column(Text, nullable=False)
    after: Mapped[str] = mapped_column(Text, nullable=False)
    has_placeholder: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=text("false")
    )
    """A sugestao contem lacuna marcada a preencher com fonte real (CA-008.5)."""
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class CriterionResultRow(Base):
    """Resultado de um criterio em uma pagina."""

    __tablename__ = "criterion_results"
    __table_args__ = (
        UniqueConstraint("page_id", "criterion", name="uq_criterion_results_page_criterion"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid_str)
    page_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("pages.id", ondelete="CASCADE"), nullable=False, index=True
    )
    criterion: Mapped[str] = mapped_column(String(64), nullable=False)
    score: Mapped[float] = mapped_column(Float, nullable=False)
    passed: Mapped[bool] = mapped_column(Boolean, nullable=False)
    details: Mapped[str] = mapped_column(Text, nullable=False, default="")
    evidence: Mapped[list[str]] = mapped_column(JSONB, nullable=False, default=list)


class LlmCacheEntry(Base):
    """Uma inferencia de LLM ja paga (CA-002.5).

    `url_hash` guarda o hash da URL, nao a URL: a chave nao precisa do valor em
    claro e o indice fica de tamanho fixo.
    """

    __tablename__ = "llm_cache"
    __table_args__ = (
        UniqueConstraint(
            "url_hash",
            "criterion",
            "model",
            "prompt_hash",
            name="uq_llm_cache_key",
        ),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid_str)
    url_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    criterion: Mapped[str] = mapped_column(String(64), nullable=False)
    model: Mapped[str] = mapped_column(String(128), nullable=False)
    prompt_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    response: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
        index=True,  # usado pela limpeza por idade (LLM_CACHE_TTL_DAYS / SPEC-021)
    )


class DomainLockRow(Base):
    """Um slot de crawl simultaneo de um dominio (CA-012.1).

    Chave composta `(domain, slot)`, e nao so `domain`: com
    `MAX_CONCURRENT_CRAWLS_PER_DOMAIN` acima de 1 um unico registro por dominio
    nao teria como representar o segundo job permitido, e a configuracao viraria
    enfeite. Com o default 1 a tabela tem exatamente um registro por dominio,
    que e o desenho descrito na SPEC-012.

    `expires_at` e o que impede o deadlock da CA-012.3: worker que morre sem
    liberar o slot para de renova-lo, e o proximo job o toma vencido o prazo.
    """

    __tablename__ = "domain_locks"
    __table_args__ = (Index("ix_domain_locks_expires_at", "expires_at"),)

    domain: Mapped[str] = mapped_column(String(255), primary_key=True)
    slot: Mapped[int] = mapped_column(Integer, primary_key=True)
    job_id: Mapped[str] = mapped_column(String(36), nullable=False)
    """Sem FK para `jobs`: o slot e um lock operacional, nao um dado do job. Uma
    FK com CASCADE faria a exclusao de uma analise mexer em lock de crawl, e com
    RESTRICT impediria a exclusao enquanto o lock nao vencesse."""
    acquired_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class IdempotencyKeyRow(Base):
    """Uma chave `Idempotency-Key` ja usada e o job que ela criou (CA-014.2).

    Sem FK para `jobs` pelo mesmo motivo do `activity_log`: a chave tem de
    continuar reconhecivel como repetida mesmo que a analise que ela criou tenha
    sido excluida. A limpeza por idade (24h) e da SPEC-021.
    """

    __tablename__ = "idempotency_keys"

    key: Mapped[str] = mapped_column(String(255), primary_key=True)
    job_id: Mapped[str] = mapped_column(String(36), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now(), index=True
    )


class WorkerHeartbeatRow(Base):
    """Ultimo sinal de vida de cada processo worker (CA-005.3, CA-005.7).

    Um registro por processo (`worker_id` = host:pid:sufixo). O encerramento
    limpo apaga o proprio registro; registro velho significa worker morto.
    """

    __tablename__ = "worker_heartbeats"

    worker_id: Mapped[str] = mapped_column(String(128), primary_key=True)
    last_seen_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now(), index=True
    )


class ScheduledAnalysisRow(Base):
    """Reanalise agendada de um site (CA-007.4).

    `site_url` e unico: um agendamento por site. O `next_run_at` indexado e o
    que o laco do worker consulta a cada 5 minutos.
    """

    __tablename__ = "scheduled_analyses"
    __table_args__ = (UniqueConstraint("site_url", name="uq_scheduled_analyses_site_url"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid_str)
    site_url: Mapped[str] = mapped_column(Text, nullable=False)
    frequency: Mapped[str] = mapped_column(String(16), nullable=False)
    next_run_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, index=True
    )
    active: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default=text("true")
    )
    auto_select: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default=text("true")
    )
    """CA-007.4: o agendamento roda sem intervencao humana."""
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    last_run_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    """Quando o agendamento enfileirou um job pela ultima vez.

    Vai alem da lista da CA-007.4 porque a tela de agendamentos precisa dizer
    "ultima execucao", e isso nao se deduz de `jobs`: as execucoes manuais do
    mesmo site estao lado a lado com as agendadas e nada as distingue la.
    """


class BenchmarkRow(Base):
    """Um benchmark competitivo (CA-009.1).

    Sem escopo de usuario ou organizacao: o sistema e single-user (premissa
    global 2), entao `GET /benchmarks` lista todos.
    """

    __tablename__ = "benchmarks"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid_str)
    name: Mapped[str] = mapped_column(Text, nullable=False)
    reference_url: Mapped[str] = mapped_column(Text, nullable=False)
    reference_job_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("jobs.id", ondelete="SET NULL"), nullable=True, index=True
    )
    """`SET NULL`, nao CASCADE: excluir um job e uma acao sobre a analise
    (CA-001.10), e nao um pedido para apagar a comparacao inteira. O benchmark
    sobrevive sem numeros e volta a ter quando o site for reanalisado."""
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now(), index=True
    )


class BenchmarkCompetitorRow(Base):
    """Um concorrente de um benchmark (CA-009.1).

    Unico por `(benchmark_id, url)`: o mesmo concorrente duas vezes duplicaria
    uma coluna identica na tabela comparativa e dobraria o crawl do site dele.
    """

    __tablename__ = "benchmark_competitors"
    __table_args__ = (UniqueConstraint("benchmark_id", "url", name="uq_benchmark_competitors_url"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid_str)
    benchmark_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("benchmarks.id", ondelete="CASCADE"), nullable=False, index=True
    )
    url: Mapped[str] = mapped_column(Text, nullable=False)
    job_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("jobs.id", ondelete="SET NULL"), nullable=True, index=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class PageNoteRow(Base):
    """Uma anotacao livre do operador sobre uma pagina (CA-010.1).

    `page_id` e CASCADE: a CA-010.1 decide explicitamente que a nota morre com
    a pagina, e portanto com o job. Ela e um comentario *sobre aquela analise* —
    sem a pagina que a motivou, "o cliente nao quer mudar isto" nao tem a que
    se referir.
    """

    __tablename__ = "page_notes"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid_str)
    page_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("pages.id", ondelete="CASCADE"), nullable=False, index=True
    )
    body: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now(), index=True
    )


class RecommendationStatusRow(Base):
    """Andamento de um criterio em uma pagina (CA-010.2).

    Chave primaria composta `(page_id, criterion)`: o status e do par, e nao um
    registro por clique. Marcar "concluida" duas vezes atualiza a mesma linha.
    """

    __tablename__ = "recommendation_status"

    page_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("pages.id", ondelete="CASCADE"), primary_key=True
    )
    criterion: Mapped[str] = mapped_column(String(64), primary_key=True)
    status: Mapped[str] = mapped_column(String(32), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class ActivityLogRow(Base):
    """Uma acao do operador (CA-010.4).

    Sem FK para `jobs` ou `scheduled_analyses`, de proposito: a linha tem de
    sobreviver a exclusao da entidade. Um "análise excluída" que desaparecesse
    junto com o job seria o unico registro que o log existe para guardar.
    """

    __tablename__ = "activity_log"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid_str)
    action: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    entity: Mapped[str] = mapped_column(String(32), nullable=False)
    entity_id: Mapped[str] = mapped_column(String(36), nullable=False, index=True)
    details: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now(), index=True
    )


class WebhookRow(Base):
    """Um endpoint de notificacao cadastrado (CA-016.1).

    `events` e JSONB porque a lista e pequena, fechada e sempre lida inteira: uma
    tabela de ligacao exigiria um JOIN no fim de cada job para responder "quem
    quer saber disto?", que e a unica pergunta feita a esta tabela.

    `secret` fica em claro de proposito: o HMAC da CA-016.3 e calculado com ele
    a cada entrega, entao ele tem de ser recuperavel — um hash nao serviria. A
    protecao e a mesma do resto do app (instalacao local, acesso ao banco) e ele
    nunca aparece em log nem na UI depois da criacao.
    """

    __tablename__ = "webhooks"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid_str)
    url: Mapped[str] = mapped_column(Text, nullable=False)
    events: Mapped[list[str]] = mapped_column(JSONB, nullable=False, default=list)
    secret: Mapped[str] = mapped_column(String(128), nullable=False)
    active: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default=text("true")
    )
    status: Mapped[str] = mapped_column(
        String(16), nullable=False, default="active", server_default=text("'active'")
    )
    """`active` ou `failing` (CA-016.4). Separado de `active` porque suspenso por
    falha e desativado pelo usuario sao estados diferentes."""
    failure_count: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default=text("0")
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now(), index=True
    )


class WebhookDeliveryRow(Base):
    """Uma tentativa de entrega de um evento (CA-016.4, CA-016.6).

    `next_retry_at` indexado e a fila de reenvio: e essa coluna que o laco do
    dispatcher consulta e que faz os reenvios sobreviverem a um restart do
    worker. Preenchida = ha envio marcado; NULL = a entrega acabou, por sucesso
    ou por esgotamento.
    """

    __tablename__ = "webhook_deliveries"
    __table_args__ = (
        Index("ix_webhook_deliveries_webhook_id_created_at", "webhook_id", "created_at"),
        Index("ix_webhook_deliveries_next_retry_at", "next_retry_at"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid_str)
    webhook_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("webhooks.id", ondelete="CASCADE"), nullable=False
    )
    event: Mapped[str] = mapped_column(String(32), nullable=False)
    payload: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)
    status_code: Mapped[int | None] = mapped_column(Integer, nullable=True)
    response_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    attempt: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default=text("0")
    )
    next_retry_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class SimulationRow(Base):
    """Uma simulacao de visibilidade (SPEC-022).

    Nota de schema: a SPEC-022 lista `id, query, model, temperature,
    num_answers, weight_profile, created_at`. As colunas a mais sao as que a
    T-022.6 passou a exigir ao pedir que a simulacao **rode como job na fila**:
    `status`, `attempts`, `locked_until` e `lock_token` sao a mesma mecanica de
    lease dos jobs (CA-011.3), e sem elas duas instancias do worker assumiriam a
    mesma simulacao e cobrariam a conta duas vezes. `pending_variant` diz qual
    rodada esta na fila; `cache_key` e a chave da CA-022.9; `processed_answers`
    e `total_answers` alimentam o progresso da tela.
    """

    __tablename__ = "simulations"
    __table_args__ = (
        Index("ix_simulations_cache_key", "cache_key"),
        Index("ix_simulations_locked_until", "locked_until"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid_str)
    query: Mapped[str] = mapped_column(Text, nullable=False)
    model: Mapped[str] = mapped_column(String(128), nullable=False)
    judge_model: Mapped[str] = mapped_column(String(128), nullable=False)
    """`SIM_JUDGE_MODEL` efetivo. Guardado junto, e nao deduzido da configuracao
    atual: o relatorio precisa dizer quem julgou **naquela** execucao."""
    temperature: Mapped[float] = mapped_column(Float, nullable=False)
    num_answers: Mapped[int] = mapped_column(Integer, nullable=False)
    weight_profile: Mapped[str] = mapped_column(String(32), nullable=False, default="geral")
    subjective_metrics: Mapped[list[str]] = mapped_column(JSONB, nullable=False, default=list)
    """Rubricas ativas na execucao (`SIM_SUBJECTIVE_METRICS`, CA-022.5)."""
    status: Mapped[str] = mapped_column(String(16), nullable=False, index=True)
    pending_variant: Mapped[str] = mapped_column(
        String(16), nullable=False, default="original", server_default=text("'original'")
    )
    processed_answers: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default=text("0")
    )
    total_answers: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default=text("0")
    )
    attempts: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default=text("0")
    )
    locked_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    lock_token: Mapped[str | None] = mapped_column(PgUUID(as_uuid=False), nullable=True)
    cache_key: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now(), index=True
    )
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class SimulationSourceRow(Base):
    """Uma fonte apresentada ao motor, com o conteudo que ele leu (CA-022.1).

    `content` e guardado porque a rodada da variante tem de usar as outras
    quatro fontes **identicas** (CA-022.6): rebaixa-las arriscaria comparar com
    um site que mudou no meio do experimento, e o ganho medido deixaria de ser
    atribuivel a reescrita.

    Unico por `(simulation_id, variant_label, idx)`: cada rodada tem uma fonte
    por posicao, e a variante substitui **apenas** a fonte alvo.
    """

    __tablename__ = "simulation_sources"
    __table_args__ = (
        UniqueConstraint(
            "simulation_id", "variant_label", "idx", name="uq_simulation_sources_slot"
        ),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid_str)
    simulation_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("simulations.id", ondelete="CASCADE"), nullable=False, index=True
    )
    idx: Mapped[int] = mapped_column(Integer, nullable=False)
    """Posicao na lista numerada do prompt; `[idx + 1]` no texto da resposta."""
    url: Mapped[str] = mapped_column(Text, nullable=False)
    content: Mapped[str] = mapped_column(Text, nullable=False, default="")
    content_hash: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    is_target: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=text("false")
    )
    variant_label: Mapped[str] = mapped_column(
        String(16), nullable=False, default="original", server_default=text("'original'")
    )
    fetch_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class SimulationRunRow(Base):
    """Uma resposta gerada pelo motor simulado (CA-022.2).

    A resposta crua fica inteira: e ela que o usuario le para conferir de onde
    saiu cada citacao, e e sobre ela que as metricas foram calculadas. Recalcular
    a partir do texto guardado e o que torna o resultado auditavel.
    """

    __tablename__ = "simulation_runs"
    __table_args__ = (
        UniqueConstraint(
            "simulation_id", "variant_label", "answer_index", name="uq_simulation_runs_answer"
        ),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid_str)
    simulation_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("simulations.id", ondelete="CASCADE"), nullable=False, index=True
    )
    variant_label: Mapped[str] = mapped_column(String(16), nullable=False)
    answer_index: Mapped[int] = mapped_column(Integer, nullable=False)
    raw_answer: Mapped[str] = mapped_column(Text, nullable=False)
    hallucinated: Mapped[list[int]] = mapped_column(JSONB, nullable=False, default=list)
    """Numeros citados fora da faixa `1..n`, descartados (CA-022.3). A lista fica
    no relatorio: citacao alucinada e sinal sobre a engine, nao detalhe de log."""
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class SimulationScoreRow(Base):
    """Valor de uma metrica para uma fonte em uma resposta (CA-022.4, CA-022.5).

    Uma linha por `(resposta, fonte, metrica)`: `pawc`, `word_count` e cada
    rubrica ativa. Formato longo, e nao uma coluna por metrica, porque o
    conjunto de rubricas e configuravel (`SIM_SUBJECTIVE_METRICS`) e uma coluna
    por rubrica exigiria migracao a cada mudanca de configuracao.
    """

    __tablename__ = "simulation_scores"
    __table_args__ = (
        UniqueConstraint(
            "simulation_run_id", "source_idx", "metric", name="uq_simulation_scores_metric"
        ),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid_str)
    simulation_run_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("simulation_runs.id", ondelete="CASCADE"), nullable=False, index=True
    )
    source_idx: Mapped[int] = mapped_column(Integer, nullable=False)
    metric: Mapped[str] = mapped_column(String(32), nullable=False)
    value: Mapped[float] = mapped_column(Float, nullable=False)
