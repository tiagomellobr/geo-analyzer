"""scheduled_analyses + jobs.regression_note: historico e agendamentos (SPEC-007)

Revision ID: 0005_history_schedules
Revises: 0004_discovered_pages
Create Date: 2026-12-10

Nota de ordem: `0005` e o numero reservado nas specs para a Fase 7 e, desta vez,
coincide com a posicao na cadeia — o head da vez e a `0004_discovered_pages`.

Nota de schema: `scheduled_analyses.last_run_at` vai alem da lista da CA-007.4.
A tela de agendamentos precisa mostrar a ultima execucao de cada agendamento, e
isso nao se deduz da tabela `jobs`: as analises manuais do mesmo site ficam lado
a lado com as agendadas e nada as distingue la.

`jobs.regression_note` usa `JSONB(none_as_null=True)` pelo mesmo motivo de
`jobs.pages_list` na `0004`: sem o flag o SQLAlchemy grava o JSON `'null'`, e um
`regression_note IS NOT NULL` passaria a valer para todo job sem regressao.
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0005_history_schedules"
down_revision: str | None = "0004_discovered_pages"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "scheduled_analyses",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("site_url", sa.Text(), nullable=False),
        sa.Column("frequency", sa.String(length=16), nullable=False),
        sa.Column("next_run_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("active", sa.Boolean(), server_default=sa.text("true"), nullable=False),
        sa.Column("auto_select", sa.Boolean(), server_default=sa.text("true"), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("last_run_at", sa.DateTime(timezone=True), nullable=True),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("site_url", name="uq_scheduled_analyses_site_url"),
    )
    op.create_index("ix_scheduled_analyses_next_run_at", "scheduled_analyses", ["next_run_at"])

    op.add_column(
        "jobs",
        sa.Column("regression_note", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("jobs", "regression_note")
    op.drop_index("ix_scheduled_analyses_next_run_at", table_name="scheduled_analyses")
    op.drop_table("scheduled_analyses")
