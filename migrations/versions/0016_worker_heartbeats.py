"""worker_heartbeats: sinal de vida dos workers (CA-005.3, CA-005.7)

Revision ID: 0016_worker_heartbeats
Revises: 0003_llm_summary
Create Date: 2026-12-07

Nota de numero: a tabela estava listada na `0009_job_queue` (Fase 11), mas o
aviso de worker ausente e o campo `worker` do /healthz sao criterios da Fase 5.
Ela leva o proximo numero livre e encadeia depois do head da vez; a `0009`
fica so com as colunas de lock em `jobs`.
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0016_worker_heartbeats"
down_revision: str | None = "0003_llm_summary"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "worker_heartbeats",
        sa.Column("worker_id", sa.String(length=128), nullable=False),
        sa.Column(
            "last_seen_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("worker_id"),
    )
    op.create_index("ix_worker_heartbeats_last_seen_at", "worker_heartbeats", ["last_seen_at"])


def downgrade() -> None:
    op.drop_index("ix_worker_heartbeats_last_seen_at", table_name="worker_heartbeats")
    op.drop_table("worker_heartbeats")
