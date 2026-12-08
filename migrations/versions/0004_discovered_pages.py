"""job_discovered_urls + jobs.pages_list/auto_select: selecao de paginas (SPEC-006)

Revision ID: 0004_discovered_pages
Revises: 0016_worker_heartbeats
Create Date: 2026-12-08

Nota de ordem: `0004` e o numero reservado nas specs para a Fase 6, mas a cadeia
e linear e esta revisao encadeia depois do head da vez (`0016_worker_heartbeats`,
criada na Fase 5). Numero e ordem de aplicacao nao precisam coincidir: quem
manda e `down_revision`.

Duas colunas vao alem da lista da CA-006.2, pelos mesmos motivos ja aceitos na
`0015_skipped_urls`:

- `job_discovered_urls.position` guarda a ordem de descoberta. `discovered_at`
  nao serve para ordenar: as URLs de um mesmo sitemap entram em um unico INSERT
  e empatam no milissegundo, e a CA-006.4 fala em "as primeiras
  MAX_PAGES_PER_JOB URLs em ordem de descoberta";
- `jobs.auto_select` guarda a escolha da CA-006.4. A rota so enfileira o job e
  quem descobre e o worker, em outro processo: sem a coluna o pedido
  `auto_select=true` nao chegaria a ele.
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0004_discovered_pages"
down_revision: str | None = "0016_worker_heartbeats"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "job_discovered_urls",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("job_id", sa.String(length=36), nullable=False),
        sa.Column("url", sa.Text(), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column(
            "discovered_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(["job_id"], ["jobs.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("job_id", "url", name="uq_job_discovered_urls_job_url"),
    )
    op.create_index("ix_job_discovered_urls_job_id", "job_discovered_urls", ["job_id"])

    op.add_column(
        "jobs",
        sa.Column("pages_list", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    )
    op.add_column(
        "jobs",
        sa.Column(
            "auto_select",
            sa.Boolean(),
            nullable=False,
            server_default=sa.text("false"),
        ),
    )


def downgrade() -> None:
    op.drop_column("jobs", "auto_select")
    op.drop_column("jobs", "pages_list")
    op.drop_index("ix_job_discovered_urls_job_id", table_name="job_discovered_urls")
    op.drop_table("job_discovered_urls")
