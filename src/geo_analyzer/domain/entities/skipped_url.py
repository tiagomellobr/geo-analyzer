"""URL descoberta que o job decidiu nao baixar (CA-003.3, CA-003.4)."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum


class SkipReason(StrEnum):
    """Por que uma URL ficou de fora da analise."""

    ROBOTS_DISALLOW = "robots_disallow"
    """Barrada pelo `robots.txt` (CA-003.3/CA-003.4)."""

    OFF_SITE = "off_site"
    """De outro host, trazida pelo sitemap: nao e baixada (CA-001.2)."""

    @property
    def label(self) -> str:
        """Texto curto para a tela."""
        return _LABELS[self]


_LABELS = {
    SkipReason.ROBOTS_DISALLOW: "bloqueada pelo robots.txt",
    SkipReason.OFF_SITE: "fora do domínio analisado",
}


@dataclass(frozen=True, slots=True)
class SkippedUrl:
    """Uma URL ignorada na descoberta, com o motivo."""

    url: str
    reason: SkipReason
