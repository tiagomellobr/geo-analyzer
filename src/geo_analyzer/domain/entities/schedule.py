"""Reanalise agendada de um site (CA-007.4).

O agendamento e um registro declarativo: diz *qual* site reanalisar e *quando*
a proxima execucao deve acontecer. Quem executa e o worker, que enfileira um
job normal — nao existe caminho de analise paralelo.

A regra mais importante vive em `after_run`: o proximo horario e contado a
partir do instante em que a execucao aconteceu, nunca do horario perdido. E
isso que impede o acumulo da CA-007.4 — app desligado por tres dias volta,
roda uma vez e reagenda para a frente.
"""

from __future__ import annotations

from calendar import monthrange
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from enum import StrEnum

from geo_analyzer.domain.errors import UnknownFrequency


class Frequency(StrEnum):
    """Periodicidade de um agendamento (CA-007.4)."""

    DAILY = "daily"
    WEEKLY = "weekly"
    MONTHLY = "monthly"

    @property
    def label(self) -> str:
        return _LABELS[self]

    def advance(self, moment: datetime) -> datetime:
        """O horario seguinte a `moment` nesta periodicidade.

        `monthly` soma um mes de calendario, nao 30 dias: um agendamento criado
        no dia 31 cai no ultimo dia do mes seguinte (31/01 -> 28/02) e nao
        escorrega um pouco a cada mes.
        """
        if self is Frequency.MONTHLY:
            return add_months(moment, 1)
        return moment + _DELTAS[self]


_DELTAS = {
    Frequency.DAILY: timedelta(days=1),
    Frequency.WEEKLY: timedelta(days=7),
}

_LABELS = {
    Frequency.DAILY: "diaria",
    Frequency.WEEKLY: "semanal",
    Frequency.MONTHLY: "mensal",
}


def parse_frequency(raw: str) -> Frequency:
    """Converte o valor do formulario, ou levanta `UnknownFrequency`.

    O `<select>` do HTML nao garante nada: o POST pode vir de um script.
    """
    try:
        return Frequency(raw.strip().lower())
    except ValueError as exc:
        aceitos = ", ".join(item.value for item in Frequency)
        raise UnknownFrequency(f"periodicidade invalida: use {aceitos}") from exc


def add_months(moment: datetime, months: int) -> datetime:
    """Soma meses de calendario, limitando o dia ao ultimo dia do mes destino."""
    index = moment.month - 1 + months
    year = moment.year + index // 12
    month = index % 12 + 1
    day = min(moment.day, monthrange(year, month)[1])
    return moment.replace(year=year, month=month, day=day)


@dataclass(frozen=True, slots=True)
class ScheduledAnalysis:
    """Um agendamento de reanalise. Imutavel: as transicoes devolvem copias."""

    id: str
    site_url: str
    frequency: Frequency
    next_run_at: datetime
    active: bool = True
    auto_select: bool = True
    """Sempre verdadeiro na CA-007.4: ninguem escolhe paginas de madrugada."""
    created_at: datetime | None = None
    last_run_at: datetime | None = None

    def is_due(self, now: datetime) -> bool:
        """Chegou a hora? Agendamento pausado nunca chega."""
        return self.active and self.next_run_at <= now

    def after_run(self, now: datetime) -> ScheduledAnalysis:
        """Registra a execucao e reagenda a partir de `now` (CA-007.4).

        Contar do `next_run_at` vencido faria o app desligado por tres dias
        disparar tres analises na volta, uma por horario perdido. Contar de
        agora entrega exatamente uma.
        """
        return replace(self, last_run_at=now, next_run_at=self.frequency.advance(now))

    def toggled(self, *, now: datetime) -> ScheduledAnalysis:
        """Pausa, ou retoma reagendando para a frente.

        Retomar um agendamento cujo horario venceu durante a pausa nao dispara
        uma analise imediata: a pausa foi um pedido explicito de nao rodar, e a
        regra de recuperacao da CA-007.4 existe para o app ter ficado fora do
        ar, nao para quem desligou o agendamento de proposito. Quem quer
        resultado agora tem o botao "Analisar".
        """
        if self.active:
            return replace(self, active=False)
        ahead = self.next_run_at if self.next_run_at > now else self.frequency.advance(now)
        return replace(self, active=True, next_run_at=ahead)
