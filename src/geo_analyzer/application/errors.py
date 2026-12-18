"""Erros da camada de aplicacao.

Separados dos erros de dominio: estes nascem da orquestracao (o job nao existe,
o job ja terminou), nao de uma regra de negocio.
"""

from __future__ import annotations


class ApplicationError(Exception):
    """Base dos erros de orquestracao."""


class JobNotFound(ApplicationError):
    """Nenhum job com o id informado."""


class JobAlreadyFinished(ApplicationError):
    """Job em estado terminal: nao ha o que executar."""


class JobNotFinished(ApplicationError):
    """Job ainda em processamento: nao da para mexer no resultado dele (CA-001.11)."""


class PageNotFound(ApplicationError):
    """Nenhuma pagina com o id informado dentro daquele job."""


class JobNotAwaitingSelection(ApplicationError):
    """Job que nao espera selecao de paginas: ja seguiu, foi cancelado ou terminou."""


class BenchmarkNotFound(ApplicationError):
    """Nenhum benchmark com o id informado (CA-009.1)."""
