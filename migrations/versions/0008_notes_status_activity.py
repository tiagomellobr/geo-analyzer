"""page_notes + recommendation_status + activity_log: anotacoes e acompanhamento (SPEC-010)

Revision ID: 0008_notes_status_activity
Revises: 0007_benchmarks
Create Date: 2026-12-14

Nota de ordem: `0008` e o numero reservado nas specs para a Fase 10 e coincide
com a posicao na cadeia — o head da vez e a `0007_benchmarks`.

Nota de schema: `page_notes` e `recommendation_status` sao CASCADE a partir de
`pages`. E a decisao explicita da CA-010.1 — a nota e um comentario sobre
*aquela* analise, e sem a pagina que a motivou nao tem a que se referir. O
status segue a mesma regra porque descreve um criterio de uma pagina.

Ja `activity_log` **nao** tem chave estrangeira nenhuma, de proposito: a linha
tem de sobreviver a exclusao da entidade. Um "análise excluída" que caisse
junto com o job seria justamente o registro que o log existe para guardar.
Sem coluna de autor, tambem de proposito: ha um unico operador (premissa
global 2 das specs), e uma coluna de identidade sempre igual so mentiria sobre
o que o sistema sabe.

A chave primaria de `recommendation_status` e composta `(page_id, criterion)`,
e nao um `id` com unique por cima: o status e do par, e marcar "concluida" duas
vezes tem de atualizar a mesma linha, nao criar uma segunda.
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0008_notes_status_activity"
down_revision: str | None = "0007_benchmarks"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "page_notes",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("page_id", sa.String(length=36), nullable=False),
        sa.Column("body", sa.Text(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(["page_id"], ["pages.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_page_notes_page_id", "page_notes", ["page_id"])
    op.create_index("ix_page_notes_created_at", "page_notes", ["created_at"])

    op.create_table(
        "recommendation_status",
        sa.Column("page_id", sa.String(length=36), nullable=False),
        sa.Column("criterion", sa.String(length=64), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(["page_id"], ["pages.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("page_id", "criterion"),
    )

    op.create_table(
        "activity_log",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("action", sa.String(length=32), nullable=False),
        sa.Column("entity", sa.String(length=32), nullable=False),
        sa.Column("entity_id", sa.String(length=36), nullable=False),
        sa.Column("details", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_activity_log_action", "activity_log", ["action"])
    op.create_index("ix_activity_log_entity_id", "activity_log", ["entity_id"])
    op.create_index("ix_activity_log_created_at", "activity_log", ["created_at"])


def downgrade() -> None:
    op.drop_index("ix_activity_log_created_at", table_name="activity_log")
    op.drop_index("ix_activity_log_entity_id", table_name="activity_log")
    op.drop_index("ix_activity_log_action", table_name="activity_log")
    op.drop_table("activity_log")
    op.drop_table("recommendation_status")
    op.drop_index("ix_page_notes_created_at", table_name="page_notes")
    op.drop_index("ix_page_notes_page_id", table_name="page_notes")
    op.drop_table("page_notes")
