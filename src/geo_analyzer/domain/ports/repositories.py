"""Portas de persistencia.

O dominio declara o que precisa; a infraestrutura implementa com SQLAlchemy.
Nenhuma assinatura aqui menciona sessao, conexao ou SQL — e isso que permite
testar os casos de uso com dublês em memoria.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Protocol

from geo_analyzer.domain.entities.criterion import CriterionName, CriterionResult
from geo_analyzer.domain.entities.job import Job, JobStatus
from geo_analyzer.domain.entities.page import Page
from geo_analyzer.domain.entities.skipped_url import SkippedUrl


class JobRepository(Protocol):
    """Ciclo de vida dos jobs."""

    async def add(self, job: Job) -> Job: ...

    async def get(self, job_id: str) -> Job | None: ...

    async def save(self, job: Job) -> Job:
        """Persiste o estado atual do job (status, contadores, mensagens)."""
        ...

    async def list_recent(self, *, limit: int = 20) -> Sequence[Job]: ...

    async def list_by_site(
        self,
        site_url: str,
        *,
        status: JobStatus | None = None,
        limit: int = 100,
        offset: int = 0,
    ) -> Sequence[Job]: ...

    async def delete(self, job_id: str) -> bool:
        """Remove o job e, em cascata, paginas e resultados. True se existia."""
        ...

    async def add_skipped(self, job_id: str, skipped: Sequence[SkippedUrl]) -> None:
        """Registra as URLs ignoradas na descoberta (CA-003.3).

        Idempotente por `(job_id, url)`: um job reassumido descobre de novo e
        nao pode duplicar a lista (CA-014.3).
        """
        ...

    async def list_skipped(self, job_id: str) -> Sequence[SkippedUrl]:
        """URLs ignoradas do job, na ordem em que foram descobertas."""
        ...


class PageRepository(Protocol):
    """Paginas analisadas e os resultados por criterio."""

    async def add(
        self,
        page: Page,
        results: Sequence[CriterionResult] = (),
    ) -> Page: ...

    async def get(self, page_id: str) -> Page | None: ...

    async def list_for_job(self, job_id: str) -> Sequence[Page]: ...

    async def results_for_page(self, page_id: str) -> dict[CriterionName, CriterionResult]: ...

    async def exists(self, job_id: str, url: str) -> bool:
        """Evita reanalisar pagina ja processada quando um job e reassumido (CA-014.3)."""
        ...
