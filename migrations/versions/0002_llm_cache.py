"""llm_cache: cache de inferencias de LLM (CA-002.5)

Revision ID: 0002_llm_cache
Revises: None
Create Date: 2026-12-07

Nota de ordenacao: esta e a primeira revisao aplicavel do projeto, porque a
Fase 2 foi implementada antes da migracao `0001_initial` (T-001.10, ainda
aberta). A tabela `llm_cache` nao tem FK para `jobs` nem para `pages` — a chave
e `(url_hash, criterion, model, prompt_hash)` —, logo nao existe dependencia
real de schema. Quando a `0001_initial` for criada, ela deve declarar
`down_revision = "0002_llm_cache"` para manter a cadeia linear (head unico).
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0002_llm_cache"
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "llm_cache",
        sa.Column("id", sa.String(length=36), primary_key=True, nullable=False),
        sa.Column("url_hash", sa.String(length=64), nullable=False),
        sa.Column("criterion", sa.String(length=64), nullable=False),
        sa.Column("model", sa.String(length=128), nullable=False),
        sa.Column("prompt_hash", sa.String(length=64), nullable=False),
        sa.Column("response", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.UniqueConstraint(
            "url_hash",
            "criterion",
            "model",
            "prompt_hash",
            name="uq_llm_cache_key",
        ),
    )
    # Usado pela rotina de limpeza por idade (LLM_CACHE_TTL_DAYS / SPEC-021).
    op.create_index("ix_llm_cache_created_at", "llm_cache", ["created_at"])


def downgrade() -> None:
    op.drop_index("ix_llm_cache_created_at", table_name="llm_cache")
    op.drop_table("llm_cache")
