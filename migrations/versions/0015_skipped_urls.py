"""job_skipped_urls: URLs ignoradas na descoberta (CA-003.3)

Revision ID: 0015_skipped_urls
Revises: 0001_initial
Create Date: 2026-12-07

Nota de numeracao: 0003 a 0014 ja estao reservados nas specs para as Fases 4 a
15. Esta tabela nasceu na Fase 3, que nao tinha migracao prevista, e leva o
proximo numero livre. A cadeia segue linear: as revisoes reservadas, quando
criadas, devem declarar `down_revision` apontando para o head da vez.
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0015_skipped_urls"
down_revision: str | None = "0001_initial"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "job_skipped_urls",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("job_id", sa.String(length=36), nullable=False),
        sa.Column("url", sa.Text(), nullable=False),
        sa.Column("reason", sa.String(length=32), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(["job_id"], ["jobs.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("job_id", "url", name="uq_job_skipped_urls_job_url"),
    )
    op.create_index("ix_job_skipped_urls_job_id", "job_skipped_urls", ["job_id"])


def downgrade() -> None:
    op.drop_index("ix_job_skipped_urls_job_id", table_name="job_skipped_urls")
    op.drop_table("job_skipped_urls")
