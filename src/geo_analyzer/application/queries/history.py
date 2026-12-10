"""View model do historico de um dominio (T-007.2, CA-007.1).

Funcao pura: recebe os jobs do site e a media de score de cada um, devolve a
tabela e a serie da sparkline. Por ser pura, a regra que mais se quebra fica
testavel sem HTTP: **o delta e entre execucoes consecutivas concluidas**.

Um job em andamento, falho ou cancelado aparece na tabela — e uma execucao, e o
usuario precisa ve-la — mas sem score e sem delta, e nao interrompe a cadeia: a
execucao seguinte compara com a ultima **concluida**, nao com o buraco.

So job `completed` pontua, e a razao e consistencia entre telas, nao pureza. Um
job interrompido no meio deixa gravadas as paginas que ja tinha analisado, e
uma media sobre esse pedaco e um numero real sobre meio site. Se o historico a
usasse como base, o delta desta tela e o da comparacao (CA-007.2, que so olha
job `completed`) responderiam diferente sobre o mesmo job — uma dizendo que
melhorou, a outra que piorou.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass

from geo_analyzer.domain.entities.job import Job, JobStatus
from geo_analyzer.domain.entities.page import Badge


@dataclass(frozen=True, slots=True)
class HistoryEntry:
    """Uma execucao na tabela do historico, da mais recente para a mais antiga."""

    job: Job
    average_score: float | None
    delta: float | None
    """Variacao em relacao a execucao anterior com score. None na primeira."""
    previous_job_id: str | None
    """Com quem o delta foi calculado: e o alvo do botao de comparacao."""

    @property
    def badge(self) -> Badge | None:
        return None if self.average_score is None else Badge.from_score(self.average_score)

    @property
    def improved(self) -> bool:
        return self.delta is not None and self.delta > 0

    @property
    def regressed(self) -> bool:
        return self.delta is not None and self.delta < 0


@dataclass(frozen=True, slots=True)
class HistoryView:
    """Tudo que a tela de historico mostra, ja resolvido."""

    site_url: str
    entries: tuple[HistoryEntry, ...]
    """Da mais recente para a mais antiga, como a tabela exibe."""
    scores: tuple[float, ...]
    """Serie para a sparkline, da mais antiga para a mais recente."""
    limit: int | None = None
    """Teto de execucoes que a consulta pediu, quando houve um."""

    @property
    def runs(self) -> int:
        return len(self.entries)

    @property
    def scored_runs(self) -> int:
        return len(self.scores)

    @property
    def latest_score(self) -> float | None:
        return self.scores[-1] if self.scores else None

    @property
    def latest_profile(self) -> str | None:
        """Perfil de peso da execucao mais recente **concluida**.

        E com ele que uma reanalise disparada desta tela tem de rodar: score de
        perfis diferentes nao se compara (ver `same_profile`), e um botao que
        reanalisasse no perfil default quebraria a propria serie que a tela
        desenha.
        """
        for entry in self.entries:
            if entry.average_score is not None:
                return entry.job.weight_profile
        return None

    @property
    def profiles(self) -> tuple[str, ...]:
        """Perfis distintos entre as execucoes pontuadas, da mais recente para a
        mais antiga. Mais de um significa serie nao comparavel ponta a ponta."""
        vistos: list[str] = []
        for entry in self.entries:
            if entry.average_score is not None and entry.job.weight_profile not in vistos:
                vistos.append(entry.job.weight_profile)
        return tuple(vistos)

    @property
    def mixed_profiles(self) -> bool:
        return len(self.profiles) > 1

    @property
    def truncated(self) -> bool:
        """A consulta bateu no limite, entao ha execucoes mais antigas de fora."""
        return self.limit is not None and self.runs >= self.limit

    @property
    def best_score(self) -> float | None:
        return max(self.scores) if self.scores else None

    @property
    def worst_score(self) -> float | None:
        return min(self.scores) if self.scores else None


def build_history(
    site_url: str,
    jobs: Sequence[Job],
    averages: Mapping[str, float],
    *,
    limit: int | None = None,
) -> HistoryView:
    """Monta a view. `jobs` em qualquer ordem; a saida e ordenada aqui.

    A ordenacao canonica e por `created_at` crescente, porque o delta tem
    direcao: comparar na ordem em que a tabela veio do banco (mais recente
    primeiro) inverteria o sinal de toda a coluna.
    """
    ordered = sorted(jobs, key=_creation_key)

    entries: list[HistoryEntry] = []
    scores: list[float] = []
    previous: tuple[str, float] | None = None

    for job in ordered:
        average = averages.get(job.id) if job.status is JobStatus.COMPLETED else None
        delta = None if average is None or previous is None else average - previous[1]
        entries.append(
            HistoryEntry(
                job=job,
                average_score=average,
                delta=delta,
                previous_job_id=previous[0] if (average is not None and previous) else None,
            )
        )
        if average is not None:
            scores.append(average)
            previous = (job.id, average)

    return HistoryView(
        site_url=site_url,
        entries=tuple(reversed(entries)),
        scores=tuple(scores),
        limit=limit,
    )


def _creation_key(job: Job) -> tuple[float, str]:
    """`created_at` crescente, com o id desempatando.

    Job sem `created_at` (nunca persistido) vai para o fim em vez de derrubar a
    ordenacao comparando `None` com `datetime`.
    """
    moment = job.created_at.timestamp() if job.created_at else float("inf")
    return (moment, job.id)
