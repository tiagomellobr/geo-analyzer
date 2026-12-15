"""T-023.2 — autenticacao e endurecimento do `/mcp` (CA-023.2)."""

from __future__ import annotations

import pytest

from geo_analyzer.interface.api.errors import RATE_LIMITED, UNAUTHORIZED
from geo_analyzer.interface.mcp import security
from geo_analyzer.settings import Settings


def _settings(**overrides: object) -> Settings:
    base: dict[str, object] = {
        "DATABASE_URL": "postgresql+asyncpg://geo:geo@127.0.0.1:5433/geo",
        "_env_file": None,
    }
    return Settings(**{**base, **overrides})  # type: ignore[arg-type]


def test_bearer_correto_passa() -> None:
    settings = _settings(MCP_API_KEY="segredo")
    assert security.authorize({"authorization": "Bearer segredo"}, settings=settings).allowed


def test_x_api_key_tambem_vale() -> None:
    """Mesmo header da API REST, para quem ja tem script configurado."""
    settings = _settings(MCP_API_KEY="segredo")
    assert security.authorize({"x-api-key": "segredo"}, settings=settings).allowed


def test_sem_header_e_401_que_diz_o_que_mandar() -> None:
    decisao = security.authorize({}, settings=_settings(MCP_API_KEY="segredo"))
    assert decisao.status_code == 401
    assert decisao.code == UNAUTHORIZED
    assert "Bearer" in decisao.message


def test_chave_errada_e_401_com_mensagem_propria() -> None:
    decisao = security.authorize(
        {"authorization": "Bearer outra"}, settings=_settings(MCP_API_KEY="segredo")
    )
    assert decisao.status_code == 401
    assert decisao.message == security.WRONG_KEY


def test_sem_chave_em_loopback_segue_aberto() -> None:
    """Como a API REST sem `API_KEY`: o bind local e a protecao."""
    assert security.authorize({}, settings=_settings(APP_HOST="127.0.0.1")).allowed


def test_sem_chave_fora_do_loopback_recusa() -> None:
    """Rede de seguranca: a montagem ja nao deveria ter acontecido."""
    decisao = security.authorize({}, settings=_settings(APP_HOST="0.0.0.0"))  # noqa: S104
    assert decisao.status_code == 401


@pytest.mark.parametrize(
    "origin",
    ["http://localhost:8000", "http://127.0.0.1:3000", "http://[::1]:8000", "", "null"],
)
def test_origens_locais_sao_aceitas(origin: str) -> None:
    assert security.origin_allowed(origin)


def test_origem_de_outro_site_e_403() -> None:
    """DNS rebinding: uma pagina qualquer nao fala com o localhost do usuario."""
    decisao = security.authorize(
        {"origin": "https://exemplo.invalido", "authorization": "Bearer segredo"},
        settings=_settings(MCP_API_KEY="segredo"),
    )
    assert decisao.status_code == 403
    assert decisao.message == security.FOREIGN_ORIGIN


def test_rate_limited_traz_retry_after() -> None:
    decisao = security.rate_limited(limit=60, retry_after_secs=7)
    assert decisao.status_code == 429
    assert decisao.code == RATE_LIMITED
    assert decisao.headers == {"Retry-After": "7"}
    assert "60" in decisao.message


def test_authorization_tem_precedencia_sobre_x_api_key() -> None:
    headers = {"authorization": "Bearer do-protocolo", "x-api-key": "da-api"}
    assert security.presented_key(headers) == "do-protocolo"
