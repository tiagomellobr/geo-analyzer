"""Base declarativa do SQLAlchemy.

Fica na infraestrutura de proposito: o dominio nao conhece o ORM. As entidades
de dominio sao dataclasses puras; os modelos daqui sao DBOs convertidos por
mappers (T-001.11).
"""

from __future__ import annotations

from sqlalchemy.orm import DeclarativeBase


class Base(DeclarativeBase):
    """Base de todos os modelos de persistencia."""
