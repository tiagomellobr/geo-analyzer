"""Modelos de persistencia (DBOs).

Nao sao entidades de dominio: existem para o SQLAlchemy e para o autogenerate do
Alembic. A conversao DBO <-> entidade fica nos mappers (T-001.11).
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import DateTime, String, UniqueConstraint, func
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from geo_analyzer.infrastructure.db.base import Base


def _uuid_str() -> str:
    return str(uuid.uuid4())


class LlmCacheEntry(Base):
    """Uma inferencia de LLM ja paga (CA-002.5).

    `url_hash` guarda o hash da URL, nao a URL: a chave nao precisa do valor em
    claro e o indice fica de tamanho fixo.
    """

    __tablename__ = "llm_cache"
    __table_args__ = (
        UniqueConstraint(
            "url_hash",
            "criterion",
            "model",
            "prompt_hash",
            name="uq_llm_cache_key",
        ),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid_str)
    url_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    criterion: Mapped[str] = mapped_column(String(64), nullable=False)
    model: Mapped[str] = mapped_column(String(128), nullable=False)
    prompt_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    response: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
        index=True,  # usado pela limpeza por idade (LLM_CACHE_TTL_DAYS / SPEC-021)
    )
