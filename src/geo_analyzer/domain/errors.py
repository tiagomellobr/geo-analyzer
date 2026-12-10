"""Erros de dominio.

Hierarquia unica para que as camadas externas possam capturar `DomainError` sem
conhecer o detalhe de cada regra.
"""

from __future__ import annotations


class DomainError(Exception):
    """Base de todo erro de regra de negocio."""


class InvalidStatusTransition(DomainError):
    """Transicao de status de job que o fluxo nao permite."""


class UrlPolicyError(DomainError):
    """URL rejeitada pela politica de entrada."""


class MalformedUrl(UrlPolicyError):
    """URL sintaticamente invalida ou sem host."""


class UnsupportedScheme(UrlPolicyError):
    """Esquema diferente de http/https."""


class BlockedHost(UrlPolicyError):
    """Host que resolve para endereco privado, loopback ou reservado."""


class UnknownWeightProfile(DomainError, ValueError):
    """Perfil de pesos inexistente."""


class EmptySelection(DomainError):
    """Selecao de paginas sem nenhuma URL (CA-006.3).

    Um job sem pagina alguma nao e uma analise: ou a selecao chegou vazia, ou
    nenhuma das URLs enviadas estava entre as descobertas.
    """


class ScheduleAlreadyExists(DomainError):
    """Ja existe um agendamento para este site (CA-007.4).

    A chave unica e o `site_url`: dois agendamentos para o mesmo site
    disparariam duas analises identicas e dobrariam a carga sobre ele, sem
    acrescentar informacao nenhuma.
    """


class UnknownFrequency(DomainError, ValueError):
    """Periodicidade de agendamento inexistente."""
