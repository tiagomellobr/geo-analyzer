"""domain_locks: slots de crawl simultaneo por dominio (SPEC-012)

Revision ID: 0010_domain_locks
Revises: 0009_job_queue
Create Date: 2026-12-14

Nota de ordem: `0010` e o numero reservado nas specs para a SPEC-012 e coincide
com a posicao na cadeia — o head da vez e a `0009_job_queue`.

Nota de chave: a restricao tecnica da SPEC-012 descreve `domain TEXT PK`, e aqui
a chave e composta `(domain, slot)`. Com `domain` sozinho, a tabela so sabe
representar um job por dominio, e `MAX_CONCURRENT_CRAWLS_PER_DOMAIN=2` nao teria
onde registrar o segundo job permitido — a variavel documentada na CA-005.6
viraria enfeite, e a CA-012.1, que fala em "no maximo N", nao seria verificavel
acima de 1. Com o default 1 o resultado e exatamente o desenho da spec: uma
linha por dominio, `slot = 0`.

Nota de ausencia de FK: `job_id` nao referencia `jobs`. O registro e um lock
operacional, nao um dado da analise — com CASCADE, excluir uma analise mexeria
em lock de crawl de um worker em andamento; com RESTRICT, a exclusao de
(CA-001.10) falharia enquanto o lock nao vencesse.

O indice em `expires_at` serve a limpeza de locks vencidos (SPEC-021); a tomada
do slot e sempre por chave primaria.
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0010_domain_locks"
down_revision: str | None = "0009_job_queue"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "domain_locks",
        sa.Column("domain", sa.String(length=255), nullable=False),
        sa.Column("slot", sa.Integer(), nullable=False),
        sa.Column("job_id", sa.String(length=36), nullable=False),
        sa.Column(
            "acquired_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("domain", "slot"),
    )
    op.create_index("ix_domain_locks_expires_at", "domain_locks", ["expires_at"])


def downgrade() -> None:
    op.drop_index("ix_domain_locks_expires_at", table_name="domain_locks")
    op.drop_table("domain_locks")
