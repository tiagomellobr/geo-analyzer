"""Politica de URL de entrada: esquema, normalizacao e protecao SSRF (CA-001.2).

Funcoes puras. A resolucao DNS e I/O e fica na infraestrutura: aqui os enderecos
chegam ja resolvidos, pela porta `HostResolver`. Isso mantem a regra testavel
sem rede e evita que a checagem seja esquecida em algum caminho de codigo.
"""

from __future__ import annotations

import ipaddress
from dataclasses import dataclass
from urllib.parse import urlsplit, urlunsplit

from geo_analyzer.domain.errors import BlockedHost, MalformedUrl, UnsupportedScheme

ALLOWED_SCHEMES = frozenset({"http", "https"})
DEFAULT_PORTS = {"http": 80, "https": 443}


@dataclass(frozen=True, slots=True)
class ValidatedUrl:
    """URL aprovada pela politica, ja normalizada."""

    normalized: str
    scheme: str
    host: str
    port: int | None


def is_blocked_ip(raw_ip: str) -> bool:
    """Endereco que o crawler nao pode alcancar.

    Bloqueia privado, loopback, link-local, reservado, multicast, nao
    especificado e CGNAT. Endereco invalido tambem e bloqueado: na duvida,
    nao sai requisicao.
    """
    try:
        ip = ipaddress.ip_address(raw_ip)
    except ValueError:
        return True

    if (
        ip.is_private
        or ip.is_loopback
        or ip.is_link_local
        or ip.is_reserved
        or ip.is_multicast
        or ip.is_unspecified
    ):
        return True

    # CGNAT 100.64.0.0/10 nao e marcado como privado pelo ipaddress.
    return ip.version == 4 and ip in ipaddress.ip_network("100.64.0.0/10")


def normalize_url(raw: str) -> str:
    """Forma canonica da URL: host minusculo, sem fragmento, sem porta default."""
    parts = _split(raw)
    netloc = parts.hostname or ""
    port = parts.port
    if port is not None and port != DEFAULT_PORTS.get(parts.scheme):
        netloc = f"{netloc}:{port}"
    path = parts.path or "/"
    return urlunsplit((parts.scheme, netloc, path, parts.query, ""))


def validate_url(
    raw: str,
    *,
    resolved_ips: tuple[str, ...] | list[str],
    allow_private_hosts: bool = False,
) -> ValidatedUrl:
    """Valida a URL de entrada.

    Levanta `MalformedUrl`, `UnsupportedScheme` ou `BlockedHost` — todas
    subclasses de `UrlPolicyError`, que a borda HTTP traduz em 400.
    """
    parts = _split(raw)
    host = parts.hostname or ""

    if not allow_private_hosts:
        if not resolved_ips:
            raise BlockedHost(f"host '{host}' nao resolveu para nenhum endereco utilizavel")
        for ip in resolved_ips:
            if is_blocked_ip(ip):
                raise BlockedHost(
                    f"host '{host}' resolve para endereco nao permitido: {ip}. "
                    "Use ALLOW_PRIVATE_HOSTS=true para analisar rede interna."
                )

    return ValidatedUrl(
        normalized=normalize_url(raw),
        scheme=parts.scheme,
        host=host,
        port=parts.port,
    )


def _split(raw: str) -> _Parts:
    """Divide a URL aplicando esquema default e validando esquema e host."""
    candidate = (raw or "").strip()
    if not candidate:
        raise MalformedUrl("URL vazia")

    parts = urlsplit(candidate)

    # Sem esquema: 'exemplo.com/a' vira 'https://exemplo.com/a'.
    if not parts.scheme and not candidate.startswith("//"):
        parts = urlsplit(f"https://{candidate}")

    if parts.scheme not in ALLOWED_SCHEMES:
        raise UnsupportedScheme(f"esquema '{parts.scheme}' nao suportado; use http ou https")

    try:
        hostname = parts.hostname
        port = parts.port
    except ValueError as exc:  # porta nao numerica
        raise MalformedUrl(f"URL invalida: {exc}") from exc

    if not hostname:
        raise MalformedUrl(f"URL sem host: '{raw}'")

    return _Parts(
        scheme=parts.scheme,
        hostname=hostname.lower(),
        port=port,
        path=parts.path,
        query=parts.query,
    )


@dataclass(frozen=True, slots=True)
class _Parts:
    scheme: str
    hostname: str
    port: int | None
    path: str
    query: str


def crawl_domain(url: str) -> str:
    """Chave do limite de crawls simultaneos da SPEC-012: o host da URL.

    O host, e nao o dominio registravel: sem a lista publica de sufixos nao da
    para saber que `a.exemplo.com.br` e `b.exemplo.com.br` tem o mesmo dono, e
    chutar dois rotulos erraria em `.com.br`. Quem sofre com crawl simultaneo e
    de qualquer forma o host que serve as paginas.

    Sem porta: o limite protege o servidor, e `exemplo.com:8080` e
    `exemplo.com` sao o mesmo. URL sem host devolve string vazia — quem chama
    decide o que fazer, porque um job sem host nao chega a ser baixado.
    """
    return (urlsplit(url).hostname or "").lower()


def same_site(host: str, site_host: str) -> bool:
    """`host` pertence ao site de `site_host`?

    `www.` nao define um site: `www.exemplo.com` e `exemplo.com` sao o mesmo
    dono, e e comum o usuario digitar um enquanto o sitemap lista o outro. Por
    isso a raiz e o host sem `www.`, e vale ela ou qualquer subdominio dela. O
    corte e no ponto: `evilexemplo.com` e `exemplo.com.evil.net` continuam fora.

    Puro de proposito: a descoberta por sitemap e a inclusao manual de paginas
    (CA-006.6) precisam do **mesmo** criterio. Duas copias seriam a forma mais
    provavel de a borda manual aceitar um host que a descoberta recusa.
    """
    root = without_www(site_host.lower())
    host = host.lower()
    return bool(host) and bool(root) and (host == root or host.endswith("." + root))


def without_www(host: str) -> str:
    """O host sem o rotulo `www.`, quando sobra dominio depois dele."""
    return host[4:] if host.startswith("www.") and host.count(".") >= 2 else host
