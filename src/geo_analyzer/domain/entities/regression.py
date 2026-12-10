"""Queda de score entre duas execucoes do mesmo site (CA-007.3).

O alerta e gravado no proprio job (`jobs.regression_note`) no momento em que a
analise termina, e nao calculado na hora de desenhar o dashboard: o job
anterior pode ser excluido depois, e o aviso tem de continuar contando o que
foi observado quando a comparacao era possivel.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime


@dataclass(frozen=True, slots=True)
class RegressionNote:
    """Registro de uma regressao detectada ao fim de um job."""

    previous_job_id: str
    previous_score: float
    current_score: float
    detected_at: datetime | None = None

    @property
    def drop(self) -> float:
        """Quantos pontos o score medio caiu (sempre positivo)."""
        return self.previous_score - self.current_score


def detect_regression(
    *,
    previous_job_id: str,
    previous_score: float | None,
    current_score: float | None,
    threshold: float,
    now: datetime | None = None,
) -> RegressionNote | None:
    """Devolve a nota quando a queda alcanca `threshold`, ou None.

    Funcao pura, sem banco: e o que torna a regra da CA-007.3 testavel sem
    rodar um job. Sem um dos dois scores nao ha comparacao — um job em que
    nenhuma pagina pudo ser analisada nao e uma regressao de conteudo.
    `threshold <= 0` desliga a deteccao, em vez de alertar a cada ruido.
    """
    if previous_score is None or current_score is None or threshold <= 0:
        return None
    if previous_score - current_score < threshold:
        return None
    return RegressionNote(
        previous_job_id=previous_job_id,
        previous_score=previous_score,
        current_score=current_score,
        detected_at=now,
    )
