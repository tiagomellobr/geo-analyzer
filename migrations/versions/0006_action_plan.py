"""rewrite_suggestions + pages.current_rank: plano de acao (SPEC-008)

Revision ID: 0006_action_plan
Revises: 0005_history_schedules
Create Date: 2026-12-14

Nota de ordem: `0006` e o numero reservado nas specs para a Fase 8 e coincide
com a posicao na cadeia — o head da vez e a `0005_history_schedules`.

Nota de schema: `pages.current_rank` e NULL por default, e NULL significa
"desconhecido" (CA-008.4). Nao existe valor neutro aqui: o aviso por faixa de
rank muda de sinal entre o topo e o fim da primeira pagina, entao chutar uma
posicao seria pior que admitir que ela nao foi informada.

`rewrite_suggestions` cai por CASCADE com a pagina, como `criterion_results`:
sugestao de reescrita sem a pagina que a originou nao tem leitura possivel.
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0006_action_plan"
down_revision: str | None = "0005_history_schedules"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "rewrite_suggestions",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("page_id", sa.String(length=36), nullable=False),
        sa.Column("target", sa.String(length=64), nullable=False),
        sa.Column("before", sa.Text(), nullable=False),
        sa.Column("after", sa.Text(), nullable=False),
        sa.Column("has_placeholder", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(["page_id"], ["pages.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_rewrite_suggestions_page_id", "rewrite_suggestions", ["page_id"])

    op.add_column("pages", sa.Column("current_rank", sa.Integer(), nullable=True))


def downgrade() -> None:
    op.drop_column("pages", "current_rank")
    op.drop_index("ix_rewrite_suggestions_page_id", table_name="rewrite_suggestions")
    op.drop_table("rewrite_suggestions")
