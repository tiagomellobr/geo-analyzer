"""Validacao da URL de entrada, compartilhada pelas duas bordas.

O formulario (`POST /analyze`) e a API (`POST /api/v1/jobs`) aplicam exatamente
a mesma politica de SSRF da CA-001.2 — normalizar, resolver o host e checar os
IPs. Uma copia por borda seria a forma mais provavel de a API nascer com uma
checagem mais fraca que a da tela.
"""

from __future__ import annotations

from urllib.parse import urlsplit

from geo_analyzer.domain import url_policy
from geo_analyzer.domain.ports.fetcher import HostResolver


async def validate_crawl_url(raw: str, *, resolver: HostResolver, allow_private_hosts: bool) -> str:
    """Normaliza, resolve o host e aplica a politica. Levanta `UrlPolicyError`.

    Devolve a URL normalizada, que e a que vai gravada no job: e ela que a
    deduplicacao compara e a que a descoberta usa como base.
    """
    normalized = url_policy.normalize_url(raw)
    host = urlsplit(normalized).hostname or ""
    resolved = await resolver.resolve(host) if host else ()
    url_policy.validate_url(
        normalized,
        resolved_ips=resolved,
        allow_private_hosts=allow_private_hosts,
    )
    return normalized
