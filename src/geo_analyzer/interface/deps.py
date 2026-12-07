"""Dependencias da borda HTTP.

As rotas nunca constroem repositorio nem caso de uso: pedem por `Depends`. Isso
mantem as rotas finas e permite que o teste de integracao troque o repositorio
por um duble em memoria, sem banco.
"""

from __future__ import annotations

from typing import Annotated

from fastapi import Depends, Request

from geo_analyzer.domain.ports.fetcher import HostResolver
from geo_analyzer.domain.ports.repositories import JobRepository, PageRepository
from geo_analyzer.infrastructure.pdf.cache import PdfCache
from geo_analyzer.interface.runner import AnalysisRunner
from geo_analyzer.settings import Settings


def get_settings(request: Request) -> Settings:
    settings: Settings = request.app.state.settings
    return settings


def get_job_repository(request: Request) -> JobRepository:
    repository: JobRepository = request.app.state.job_repository
    return repository


def get_page_repository(request: Request) -> PageRepository:
    repository: PageRepository = request.app.state.page_repository
    return repository


def get_host_resolver(request: Request) -> HostResolver:
    """Resolucao DNS usada pela checagem de SSRF da rota (CA-001.2)."""
    resolver: HostResolver = request.app.state.host_resolver
    return resolver


def get_runner(request: Request) -> AnalysisRunner:
    runner: AnalysisRunner = request.app.state.analysis_runner
    return runner


def get_pdf_cache(request: Request) -> PdfCache:
    """Cache em disco dos PDFs exportados (CA-004.2)."""
    cache: PdfCache = request.app.state.pdf_cache
    return cache


SettingsDep = Annotated[Settings, Depends(get_settings)]
JobRepositoryDep = Annotated[JobRepository, Depends(get_job_repository)]
PageRepositoryDep = Annotated[PageRepository, Depends(get_page_repository)]
RunnerDep = Annotated[AnalysisRunner, Depends(get_runner)]
HostResolverDep = Annotated[HostResolver, Depends(get_host_resolver)]
PdfCacheDep = Annotated[PdfCache, Depends(get_pdf_cache)]
