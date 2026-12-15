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


class CompetitorAlreadyExists(DomainError):
    """Este concorrente ja esta no benchmark (CA-009.1).

    A chave unica e `(benchmark_id, url)`: o mesmo site duas vezes repetiria uma
    coluna identica na tabela comparativa e dobraria o crawl sobre ele, sem
    acrescentar informacao nenhuma. Mesma regra do `site_url` unico dos
    agendamentos.
    """


class CompetitorIsReference(DomainError):
    """O concorrente cadastrado e o proprio site de referencia (CA-009.1).

    A tabela ganharia uma coluna identica a da referencia, com gap zero em todos
    os criterios: nenhuma oportunidade, nenhuma vantagem e nenhuma informacao. A
    lista de sites ja analisados nao oferece a referencia, mas o campo aceita
    qualquer endereco digitado.
    """


class UnknownWebhookEvent(DomainError, ValueError):
    """Evento de webhook inexistente ou nao assinavel (CA-016.1)."""


class NoWebhookEvents(DomainError):
    """Cadastro de webhook sem nenhum evento marcado (CA-016.1).

    Um endpoint que nao assina evento nenhum nunca seria chamado: guarda-lo
    seria gravar uma linha que so pode confundir quem ler a tela depois.
    """


class SimulationNotFound(DomainError):
    """Simulacao de visibilidade inexistente (SPEC-022)."""


class SimulationUnavailable(DomainError):
    """Simulacao pedida sem `OPENROUTER_API_KEY` (CA-022.7).

    Unica funcionalidade do produto sem fallback heuristico: nao existe como
    medir a resposta de um motor generativo sem chamar um. Recusar com a
    explicacao e mais honesto que oferecer um numero inventado.
    """


class InvalidSimulationSources(DomainError):
    """Fontes insuficientes, repetidas ou acima do limite do paper (CA-022.1)."""


class SimulationNotConfirmed(DomainError):
    """Execucao pedida sem a confirmacao explicita do custo (CA-022.7)."""
