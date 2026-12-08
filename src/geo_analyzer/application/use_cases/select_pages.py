"""Envio da selecao de paginas de um job (T-006.5, CA-006.3).

Tres regras que a borda HTTP nao pode decidir sozinha:

- **so o que foi descoberto entra.** O formulario vem do navegador e pode ser
  montado a mao; aceitar uma URL arbitraria faria o crawler baixar o que o
  atacante quisesse, contornando a validacao de host e de robots.txt da
  descoberta (CA-001.2, CA-003.3). A selecao e intersectada com
  `job_discovered_urls`, preservando a ordem de descoberta;
- **a selecao e truncada** em `MAX_PAGES_PER_JOB` pelo dominio
  (`Job.with_selection`), mesmo que o front-end ja desabilite as caixas
  excedentes — defesa em profundidade da CA-006.3;
- **selecao vazia nao inicia analise:** levanta `EmptySelection`, que a rota
  mostra inline.

Quem analisa continua sendo o worker: gravada a selecao, o job fica em
`selecting` com `pages_list` e entra na fila dos prontos (`claim_next_ready`).
"""

from __future__ import annotations

import logging
from collections.abc import Sequence
from datetime import UTC, datetime

from geo_analyzer.application.errors import JobNotAwaitingSelection, JobNotFound
from geo_analyzer.domain.entities.job import Job
from geo_analyzer.domain.ports.repositories import JobRepository
from geo_analyzer.settings import Settings

logger = logging.getLogger(__name__)


class SelectPagesUseCase:
    """Grava a selecao de paginas e devolve o job pronto para a analise."""

    def __init__(self, *, jobs: JobRepository, settings: Settings) -> None:
        self._jobs = jobs
        self._settings = settings

    async def execute(self, job_id: str, urls: Sequence[str]) -> Job:
        """Levanta `JobNotFound`, `JobNotAwaitingSelection` ou `EmptySelection`."""
        job = await self._jobs.get(job_id)
        if job is None:
            raise JobNotFound(f"job '{job_id}' nao encontrado")
        if not job.awaiting_selection:
            raise JobNotAwaitingSelection(
                f"job em '{job.status.value}' nao espera selecao de paginas"
            )

        discovered = await self._jobs.list_discovered(job_id)
        saved = await self._jobs.save(
            job.with_selection(
                _in_discovery_order(urls, discovered),
                limit=self._settings.MAX_PAGES_PER_JOB,
                now=datetime.now(UTC),
            )
        )
        logger.info(
            "job %s: %s pagina(s) selecionada(s) de %s descoberta(s)",
            job.id,
            saved.total_pages,
            len(discovered),
        )
        return saved


def _in_discovery_order(urls: Sequence[str], discovered: Sequence[str]) -> list[str]:
    """As URLs enviadas que de fato foram descobertas, na ordem da descoberta.

    A ordem vem da descoberta, nao do formulario: e a mesma que a CA-006.4 usa
    no modo automatico, e assim o truncamento corta sempre pelo mesmo critario.
    """
    requested = set(urls)
    return [url for url in discovered if url in requested]
