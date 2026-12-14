"""jobs.locked_until + jobs.lock_token: lease da fila de jobs (SPEC-011)

Revision ID: 0009_job_queue
Revises: 0008_notes_status_activity
Create Date: 2026-12-14

Nota de ordem: `0009` e o numero reservado nas specs para a Fase 11 e coincide
com a posicao na cadeia — o head da vez e a `0008_notes_status_activity`.

Nota de escopo: a `0009` estava listada nas specs com a tabela
`worker_heartbeats` e com `jobs.attempts`. Os dois ja existem — `attempts`
desde a `0001_initial` e `worker_heartbeats` desde a `0016_worker_heartbeats`,
criada na Fase 5 junto com o `/healthz` que a le. Sobram aqui as duas colunas
de lease, que sao o que a Fase 11 acrescenta de schema.

Nota de dados existentes: as duas colunas nascem anulaveis e sem default.
`NULL` significa "nenhum worker detem este job", que e exatamente o estado
correto para todo job gravado antes desta migracao: um job em andamento de
antes da atualizacao fica sem lease, o laco de reassuncao nao o toca (ele filtra
`locked_until IS NOT NULL`) e ele continua sendo retomado como sempre foi,
pela devolucao a fila no encerramento do worker.

O indice em `locked_until` serve ao laco de reassuncao (CA-011.3), que varre
jobs com lease vencido; a condicao da fila (CA-011.2) continua apoiada no
indice de `status`.
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0009_job_queue"
down_revision: str | None = "0008_notes_status_activity"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("jobs", sa.Column("locked_until", sa.DateTime(timezone=True), nullable=True))
    op.add_column("jobs", sa.Column("lock_token", postgresql.UUID(as_uuid=False), nullable=True))
    op.create_index("ix_jobs_locked_until", "jobs", ["locked_until"])


def downgrade() -> None:
    op.drop_index("ix_jobs_locked_until", table_name="jobs")
    op.drop_column("jobs", "lock_token")
    op.drop_column("jobs", "locked_until")
