"""Log de atividades local (CA-010.4).

Registra o que *o operador* fez no app — criar e excluir analise, exportar,
mudar o status de uma recomendacao, criar e excluir agendamento. Nao e log de
aplicacao (isso e o `logging` da SPEC-017) nem auditoria multiusuario: o
sistema e single-user (premissa global 2) e por isso **nao ha coluna de
identidade**. A pergunta que esta tabela responde e "o que aconteceu com este
job?", nao "quem fez isso".
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum
from typing import Any


class ActivityAction(StrEnum):
    """As acoes que a CA-010.4 manda registrar."""

    JOB_CREATED = "job_created"
    JOB_DELETED = "job_deleted"
    PAGE_DELETED = "page_deleted"
    EXPORTED = "exported"
    REC_STATUS_CHANGED = "rec_status_changed"
    SCHEDULE_CREATED = "schedule_created"
    SCHEDULE_DELETED = "schedule_deleted"
    SIMULATION_CREATED = "simulation_created"
    SIMULATION_DELETED = "simulation_deleted"

    @property
    def label(self) -> str:
        return ACTION_LABELS[self]


ACTION_LABELS: dict[ActivityAction, str] = {
    ActivityAction.JOB_CREATED: "análise criada",
    ActivityAction.JOB_DELETED: "análise excluída",
    ActivityAction.PAGE_DELETED: "página removida da análise",
    ActivityAction.EXPORTED: "exportação",
    ActivityAction.REC_STATUS_CHANGED: "status de recomendação alterado",
    ActivityAction.SCHEDULE_CREATED: "agendamento criado",
    ActivityAction.SCHEDULE_DELETED: "agendamento excluído",
    ActivityAction.SIMULATION_CREATED: "simulação criada",
    ActivityAction.SIMULATION_DELETED: "simulação excluída",
}
"""Rotulo legivel de cada acao. O valor do enum continua sendo o dado gravado."""


class ActivityEntity(StrEnum):
    """Sobre o que a acao foi. `entity_id` e o id daquela coisa."""

    JOB = "job"
    PAGE = "page"
    SCHEDULE = "schedule"
    BENCHMARK = "benchmark"
    SIMULATION = "simulation"


@dataclass(frozen=True, slots=True)
class ActivityEntry:
    """Uma linha do log (CA-010.4).

    `details` guarda o contexto que a lista mostra sem precisar de join — a URL
    do site, o formato exportado, o status novo. O registro sobrevive a exclusao
    da entidade: um "análise excluída" cujo `entity_id` nao existe mais ainda e
    a informacao mais util da lista.
    """

    id: str
    action: ActivityAction
    entity: ActivityEntity
    entity_id: str
    details: dict[str, Any] = field(default_factory=dict)
    created_at: datetime | None = None
