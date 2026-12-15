"""Versao instalada do pacote, em um lugar que qualquer camada pode importar.

Morava em `main.py`, onde o `/healthz` a usa; o painel de saude (CA-020.5)
tambem precisa dela, e importar `main` de uma rota criaria um ciclo — `main`
monta as rotas.
"""

from __future__ import annotations

from importlib.metadata import PackageNotFoundError, version

FALLBACK = "0.0.0-dev"
"""Rodando do fonte, sem instalar: nao ha metadado de versao para ler."""


def app_version() -> str:
    try:
        return version("geo-analyzer")
    except PackageNotFoundError:
        return FALLBACK
