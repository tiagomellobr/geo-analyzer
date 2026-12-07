"""Portas do dominio: contratos que a infraestrutura implementa."""

from __future__ import annotations

from geo_analyzer.domain.ports.criterion import Criterion
from geo_analyzer.domain.ports.fetcher import (
    DiscoveredUrls,
    FetchedPage,
    HostResolver,
    HtmlFetcher,
    SitemapSource,
)
from geo_analyzer.domain.ports.llm import LlmEvaluation, LlmGateway, LlmUnavailable
from geo_analyzer.domain.ports.repositories import JobRepository, PageRepository, WorkerHeartbeats

__all__ = [
    "Criterion",
    "DiscoveredUrls",
    "FetchedPage",
    "HostResolver",
    "HtmlFetcher",
    "JobRepository",
    "LlmEvaluation",
    "LlmGateway",
    "LlmUnavailable",
    "PageRepository",
    "SitemapSource",
    "WorkerHeartbeats",
]
