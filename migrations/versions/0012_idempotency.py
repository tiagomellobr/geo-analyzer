"""idempotency_keys + unicidade de pages(job_id, url) (SPEC-014)

Revision ID: 0012_idempotency
Revises: 0010_domain_locks
Create Date: 2026-12-14

Nota de ordem: `0012` e o numero reservado nas specs para a CA-014.2. A `0011`
nao existe: ela estava reservada para `jobs.cancelled_at` (SPEC-013), coluna que
nasceu na `0001_initial` junto com o status `cancelled`. Uma revisao vazia so
para ocupar o numero nao mudaria nenhum banco e esconderia isso; o numero fica
registrado aqui e nas specs, como ja foi feito com `jobs.attempts` na `0009`.

Nota de duplicatas existentes: a unicidade de `(job_id, url)` e criada depois de
apagar duplicatas que tenham entrado antes dela — sem isso, um banco com uma
analise duplicada por uma reassuncao antiga faria a migracao abortar no meio da
atualizacao. Fica a linha mais antiga de cada par, que e a que o resto do
sistema ja referencia (anotacoes, status de recomendacao e sugestoes de
reescrita apontam para `pages.id`).
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0012_idempotency"
down_revision: str | None = "0010_domain_locks"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "idempotency_keys",
        sa.Column("key", sa.String(length=255), nullable=False),
        sa.Column("job_id", sa.String(length=36), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.PrimaryKeyConstraint("key"),
    )
    op.create_index("ix_idempotency_keys_created_at", "idempotency_keys", ["created_at"])

    op.execute(
        """
        DELETE FROM pages p
        USING pages mais_antiga
        WHERE p.job_id = mais_antiga.job_id
          AND p.url = mais_antiga.url
          AND (mais_antiga.created_at, mais_antiga.id) < (p.created_at, p.id)
        """
    )
    op.create_unique_constraint("uq_pages_job_url", "pages", ["job_id", "url"])


def downgrade() -> None:
    op.drop_constraint("uq_pages_job_url", "pages", type_="unique")
    op.drop_index("ix_idempotency_keys_created_at", table_name="idempotency_keys")
    op.drop_table("idempotency_keys")
