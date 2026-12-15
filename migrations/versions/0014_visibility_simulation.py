"""simulations + sources + runs + scores: metrica do paper (SPEC-022)

Revision ID: 0014_visibility_simulation
Revises: 0013_webhooks
Create Date: 2026-12-14

Nota de ordem: `0014` e o numero reservado nas specs para a T-022.1 e coincide
com a posicao na cadeia — o head da vez e a `0013_webhooks`.

Nota de colunas a mais: a SPEC-022 descreve `simulations(id, query, model,
temperature, num_answers, weight_profile, created_at)`. A T-022.6 pede que a
simulacao rode **como job na fila**, e fila exige estado: `status`, `attempts`,
`locked_until` e `lock_token` sao a mecanica de lease dos jobs (CA-011.3).
`judge_model`, `subjective_metrics`, `pending_variant`, `cache_key`,
`processed_answers`, `total_answers`, `started_at` e `finished_at` atendem
CA-022.5 a CA-022.9: quem julgou, com que rubricas, que rodada esta na fila, a
chave de cache e o progresso da tela. Divergencia declarada em `docs/specs.md`.

Nota de conteudo guardado: `simulation_sources.content` nao e cache de crawl, e
desenho experimental. A CA-022.6 exige que a rodada da variante use as outras
quatro fontes identicas; sem o texto guardado, so restaria baixa-las de novo, e
um concorrente que publicou algo no intervalo contaminaria o ganho medido.

Nota de CASCADE em cadeia: apagar uma simulacao apaga fontes, respostas e notas.
Diferente das FKs de benchmark (SET NULL), aqui nao ha o que sobreviver — uma
nota sem a resposta que a gerou nao tem leitura possivel.
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0014_visibility_simulation"
down_revision: str | None = "0013_webhooks"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "simulations",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("query", sa.Text(), nullable=False),
        sa.Column("model", sa.String(length=128), nullable=False),
        sa.Column("judge_model", sa.String(length=128), nullable=False),
        sa.Column("temperature", sa.Float(), nullable=False),
        sa.Column("num_answers", sa.Integer(), nullable=False),
        sa.Column("weight_profile", sa.String(length=32), nullable=False),
        sa.Column("subjective_metrics", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column(
            "pending_variant",
            sa.String(length=16),
            server_default=sa.text("'original'"),
            nullable=False,
        ),
        sa.Column("processed_answers", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("total_answers", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("attempts", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("locked_until", sa.DateTime(timezone=True), nullable=True),
        sa.Column("lock_token", postgresql.UUID(as_uuid=False), nullable=True),
        sa.Column("cache_key", sa.String(length=64), nullable=False),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_simulations_cache_key", "simulations", ["cache_key"])
    op.create_index("ix_simulations_locked_until", "simulations", ["locked_until"])
    op.create_index("ix_simulations_status", "simulations", ["status"])
    op.create_index("ix_simulations_created_at", "simulations", ["created_at"])

    op.create_table(
        "simulation_sources",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("simulation_id", sa.String(length=36), nullable=False),
        sa.Column("idx", sa.Integer(), nullable=False),
        sa.Column("url", sa.Text(), nullable=False),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column("content_hash", sa.String(length=64), nullable=False),
        sa.Column("is_target", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column(
            "variant_label",
            sa.String(length=16),
            server_default=sa.text("'original'"),
            nullable=False,
        ),
        sa.Column("fetch_error", sa.Text(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(["simulation_id"], ["simulations.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "simulation_id", "variant_label", "idx", name="uq_simulation_sources_slot"
        ),
    )
    op.create_index("ix_simulation_sources_simulation_id", "simulation_sources", ["simulation_id"])

    op.create_table(
        "simulation_runs",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("simulation_id", sa.String(length=36), nullable=False),
        sa.Column("variant_label", sa.String(length=16), nullable=False),
        sa.Column("answer_index", sa.Integer(), nullable=False),
        sa.Column("raw_answer", sa.Text(), nullable=False),
        sa.Column("hallucinated", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(["simulation_id"], ["simulations.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "simulation_id", "variant_label", "answer_index", name="uq_simulation_runs_answer"
        ),
    )
    op.create_index("ix_simulation_runs_simulation_id", "simulation_runs", ["simulation_id"])

    op.create_table(
        "simulation_scores",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("simulation_run_id", sa.String(length=36), nullable=False),
        sa.Column("source_idx", sa.Integer(), nullable=False),
        sa.Column("metric", sa.String(length=32), nullable=False),
        sa.Column("value", sa.Float(), nullable=False),
        sa.ForeignKeyConstraint(["simulation_run_id"], ["simulation_runs.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "simulation_run_id", "source_idx", "metric", name="uq_simulation_scores_metric"
        ),
    )
    op.create_index(
        "ix_simulation_scores_simulation_run_id", "simulation_scores", ["simulation_run_id"]
    )


def downgrade() -> None:
    op.drop_index("ix_simulation_scores_simulation_run_id", table_name="simulation_scores")
    op.drop_table("simulation_scores")
    op.drop_index("ix_simulation_runs_simulation_id", table_name="simulation_runs")
    op.drop_table("simulation_runs")
    op.drop_index("ix_simulation_sources_simulation_id", table_name="simulation_sources")
    op.drop_table("simulation_sources")
    op.drop_index("ix_simulations_created_at", table_name="simulations")
    op.drop_index("ix_simulations_status", table_name="simulations")
    op.drop_index("ix_simulations_locked_until", table_name="simulations")
    op.drop_index("ix_simulations_cache_key", table_name="simulations")
    op.drop_table("simulations")
