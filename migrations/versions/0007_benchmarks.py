"""benchmarks + benchmark_competitors: benchmark competitivo (SPEC-009)

Revision ID: 0007_benchmarks
Revises: 0006_action_plan
Create Date: 2026-12-14

Nota de ordem: `0007` e o numero reservado nas specs para a Fase 9 e coincide
com a posicao na cadeia — o head da vez e a `0006_action_plan`.

Nota de schema: as duas FKs para `jobs` sao `ON DELETE SET NULL`, e nao
CASCADE. Excluir um job e uma acao sobre aquela analise (CA-001.10); apagar com
ela a comparacao inteira, ou o concorrente que o usuario cadastrou, seria uma
consequencia que ninguem pediu. Com `SET NULL` o benchmark fica sem numeros
daquele lado e volta a te-los na proxima analise do site.

`benchmark_competitors.benchmark_id` e CASCADE porque ali a dependencia e real:
concorrente sem o benchmark que o define nao tem leitura possivel. A unicidade
de `(benchmark_id, url)` impede o mesmo concorrente duas vezes — seria uma
coluna repetida na tabela comparativa e o dobro de crawl sobre o site dele.
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0007_benchmarks"
down_revision: str | None = "0006_action_plan"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "benchmarks",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("reference_url", sa.Text(), nullable=False),
        sa.Column("reference_job_id", sa.String(length=36), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(["reference_job_id"], ["jobs.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_benchmarks_created_at", "benchmarks", ["created_at"])
    op.create_index("ix_benchmarks_reference_job_id", "benchmarks", ["reference_job_id"])

    op.create_table(
        "benchmark_competitors",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("benchmark_id", sa.String(length=36), nullable=False),
        sa.Column("url", sa.Text(), nullable=False),
        sa.Column("job_id", sa.String(length=36), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(["benchmark_id"], ["benchmarks.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["job_id"], ["jobs.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("benchmark_id", "url", name="uq_benchmark_competitors_url"),
    )
    op.create_index(
        "ix_benchmark_competitors_benchmark_id", "benchmark_competitors", ["benchmark_id"]
    )
    op.create_index("ix_benchmark_competitors_job_id", "benchmark_competitors", ["job_id"])


def downgrade() -> None:
    op.drop_index("ix_benchmark_competitors_job_id", table_name="benchmark_competitors")
    op.drop_index("ix_benchmark_competitors_benchmark_id", table_name="benchmark_competitors")
    op.drop_table("benchmark_competitors")
    op.drop_index("ix_benchmarks_reference_job_id", table_name="benchmarks")
    op.drop_index("ix_benchmarks_created_at", table_name="benchmarks")
    op.drop_table("benchmarks")
