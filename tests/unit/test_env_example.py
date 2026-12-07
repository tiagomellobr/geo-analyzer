"""T-005.1 — `.env.example` documenta toda variavel, com default e comentario."""

from __future__ import annotations

from pathlib import Path

from pydantic import SecretStr

from geo_analyzer.settings import Settings

ENV_EXAMPLE = Path(__file__).resolve().parents[2] / ".env.example"


def _entries() -> list[tuple[str, str, str]]:
    """(nome, valor, comentario imediatamente acima) de cada variavel."""
    entries: list[tuple[str, str, str]] = []
    comment: list[str] = []
    for line in ENV_EXAMPLE.read_text(encoding="utf-8").splitlines():
        stripped = line.strip()
        if stripped.startswith("#"):
            if not stripped.startswith("# ===") and not stripped.startswith("# ---"):
                comment.append(stripped.lstrip("# ").strip())
            continue
        if "=" in stripped:
            name, value = stripped.split("=", 1)
            entries.append((name, value, " ".join(c for c in comment if c)))
        comment = []
    return entries


def test_toda_variavel_de_settings_esta_no_exemplo_e_vice_versa() -> None:
    nomes = [name for name, _, _ in _entries()]
    assert len(nomes) == len(set(nomes)), "variavel repetida"
    assert set(nomes) == set(Settings.model_fields)


def test_toda_variavel_tem_comentario_explicativo() -> None:
    sem_comentario = [name for name, _, comment in _entries() if not comment]
    assert sem_comentario == []


def test_valores_do_exemplo_sao_os_defaults_do_codigo() -> None:
    """Copiar o exemplo nao muda comportamento: so o banco precisa de valor."""
    padrao = Settings(DATABASE_URL="postgresql+asyncpg://x@y/z", _env_file=None)  # type: ignore[call-arg]
    exemplo = Settings(_env_file=ENV_EXAMPLE)  # type: ignore[call-arg]

    for name in Settings.model_fields:
        if name == "DATABASE_URL":
            continue
        esperado, obtido = getattr(padrao, name), getattr(exemplo, name)
        if isinstance(esperado, SecretStr):
            esperado, obtido = esperado.get_secret_value(), obtido.get_secret_value()
        assert obtido == esperado, name


def test_exemplo_funciona_editando_so_o_banco() -> None:
    """T-005.1: `cp .env.example .env` produz configuracao valida."""
    settings = Settings(_env_file=ENV_EXAMPLE)  # type: ignore[call-arg]
    assert settings.DATABASE_URL.startswith("postgresql+asyncpg://")
    assert settings.RUN_EMBEDDED_WORKER is True
    assert settings.exposed_without_api_key is False
