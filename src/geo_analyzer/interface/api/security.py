"""Autenticacao opcional da API por chave unica (CA-015.1).

Nao ha contas de usuario (premissa global 2): a protecao e uma chave estatica
so, pensada para quem expoe o app em um servidor. Sem `API_KEY` definida a API
responde sem autenticacao, que e o uso em `localhost`.
"""

from __future__ import annotations

import secrets
from typing import Annotated

from fastapi import Depends, Header

from geo_analyzer.interface.api.errors import UNAUTHORIZED, ApiError
from geo_analyzer.interface.deps import SettingsDep

API_KEY_HEADER = "X-API-Key"

MISSING_KEY = f"chave de API ausente: envie o header {API_KEY_HEADER}"
WRONG_KEY = "chave de API invalida"


async def require_api_key(
    settings: SettingsDep,
    x_api_key: Annotated[str | None, Header(alias=API_KEY_HEADER)] = None,
) -> None:
    """Exige `X-API-Key` quando `API_KEY` esta definida.

    A comparacao e `secrets.compare_digest`, e nao `==`: a igualdade de strings
    do Python sai no primeiro byte diferente, e o tempo da resposta vazaria o
    prefixo correto da chave para quem medisse muitas tentativas.

    Chave ausente e chave errada dao a mesma `401` com mensagens diferentes — a
    distincao ajuda quem esta configurando o script e nao conta nada a quem nao
    tem a chave, ja que "faltou o header" e visivel na propria requisicao.
    """
    if not settings.api_key_required:
        return
    if x_api_key is None or not x_api_key.strip():
        raise ApiError(status_code=401, code=UNAUTHORIZED, message=MISSING_KEY)
    expected = settings.API_KEY.get_secret_value()
    if not secrets.compare_digest(x_api_key.strip(), expected):
        raise ApiError(status_code=401, code=UNAUTHORIZED, message=WRONG_KEY)


ApiKeyDep = Annotated[None, Depends(require_api_key)]
