"""pages.llm_summary: resumo da pagina gerado pelo LLM (CA-004.1)

Revision ID: 0003_llm_summary
Revises: 0015_skipped_urls
Create Date: 2026-12-07

Nota de ordem: o numero 0003 e o reservado nas specs para a Fase 4, mas a
cadeia e linear e esta revisao encadeia depois do head da vez
(`0015_skipped_urls`, criada na Fase 3). Numero e ordem de aplicacao nao
precisam coincidir: quem manda e `down_revision`.
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0003_llm_summary"
down_revision: str | None = "0015_skipped_urls"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("pages", sa.Column("llm_summary", sa.Text(), nullable=True))


def downgrade() -> None:
    op.drop_column("pages", "llm_summary")
