"""Configuracao da aplicacao, lida do ambiente / .env e validada na subida.

Fonte de verdade: CA-005.6 em docs/specs.md. Toda variavel documentada la
aparece aqui com o mesmo nome e o mesmo default.
"""

from __future__ import annotations

from functools import lru_cache
from typing import Literal
from urllib.parse import urlsplit, urlunsplit

from pydantic import Field, SecretStr, ValidationError, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

WeightProfile = Literal[
    "geral",
    "factual",
    "opiniao_debate",
    "juridico_governo",
    "sociedade_historia",
]
LogFormat = Literal["pretty", "json"]
LogLevel = Literal["debug", "info", "warning", "error"]


class Settings(BaseSettings):
    """Configuracao completa da aplicacao.

    `DATABASE_URL` e a unica variavel obrigatoria. Todas as outras tem default
    utilizavel, de modo que `cp .env.example .env` + editar o banco basta para rodar.
    """

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=True,
    )

    # ------------------------------------------------------------- banco
    DATABASE_URL: str = Field(
        description="postgresql+asyncpg://user:pass@host:5432/geo_analyzer",
    )

    # ------------------------------------------------------------- servidor
    APP_HOST: str = "127.0.0.1"
    APP_PORT: int = 8000

    # ------------------------------------------------------------- LLM (OpenRouter)
    OPENROUTER_API_KEY: SecretStr = SecretStr("")
    OPENROUTER_MODEL: str = "google/gemini-2.0-flash-001"
    OPENROUTER_BASE_URL: str = "https://openrouter.ai/api/v1"
    OPENROUTER_APP_URL: str = "http://localhost:8000"
    LLM_TIMEOUT_SECS: int = 30
    LLM_CONCURRENCY: int = 2
    LLM_MAX_CONTENT_CHARS: int = 6000
    LLM_CACHE_ENABLED: bool = True
    LLM_CACHE_TTL_DAYS: int = 90

    # ------------------------------------------------------------- crawling
    MAX_PAGES_PER_JOB: int = 100
    WEIGHT_PROFILE: WeightProfile = "geral"
    CRAWL_CONCURRENCY: int = 5
    CRAWL_TIMEOUT_SECS: int = 10
    CRAWL_DELAY_MS: int = 0
    CRAWLER_USER_AGENT: str = "GEOAnalyzer/1.0 (+self-hosted)"
    RESPECT_ROBOTS_TXT: bool = True
    ALLOW_PRIVATE_HOSTS: bool = False

    # ------------------------------------------------------------- workers / fila
    WORKER_CONCURRENCY: int = 2
    MAX_JOB_ATTEMPTS: int = 3
    RUN_EMBEDDED_WORKER: bool = True
    MAX_CONCURRENT_CRAWLS_PER_DOMAIN: int = 1
    REGRESSION_THRESHOLD: int = 5
    DISCOVERED_URLS_TTL_DAYS: int = 30

    # ------------------------------------------------------------- API local
    API_KEY: SecretStr = SecretStr("")
    API_RATE_LIMIT: int = 120

    # ------------------------------------------------------------- observabilidade
    METRICS_ENABLED: bool = False
    LOG_FORMAT: LogFormat = "pretty"
    LOG_LEVEL: LogLevel = "info"
    OTLP_ENDPOINT: str = ""

    # ------------------------------------------------------------- simulacao (SPEC-022)
    SIM_NUM_ANSWERS: int = 5
    SIM_TEMPERATURE: float = 0.7
    SIM_MAX_SOURCE_CHARS: int = 4000
    SIM_SUBJECTIVE_METRICS: str = (
        "relevance,influence,uniqueness,diversity,follow_up,subj_position,subj_count"
    )
    SIM_JUDGE_MODEL: str = ""

    # ------------------------------------------------------------- arquivos
    PDF_CACHE_DIR: str = ""

    # ------------------------------------------------------------- validacoes
    @field_validator("DATABASE_URL")
    @classmethod
    def _require_async_driver(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("DATABASE_URL nao pode ser vazia")
        if not value.startswith("postgresql+asyncpg://"):
            raise ValueError(
                "DATABASE_URL deve usar o driver async: postgresql+asyncpg://user:pass@host:5432/db"
            )
        return value

    # ------------------------------------------------------------- derivados
    @property
    def llm_enabled(self) -> bool:
        """LLM disponivel? Sem chave, o app roda em modo heuristico (CA-002.2)."""
        return bool(self.OPENROUTER_API_KEY.get_secret_value().strip())

    @property
    def api_key_required(self) -> bool:
        """API protegida por chave unica? (CA-015.1)"""
        return bool(self.API_KEY.get_secret_value().strip())

    @property
    def judge_model(self) -> str:
        """Modelo juiz das rubricas subjetivas; default = modelo principal (CA-022.5)."""
        return self.SIM_JUDGE_MODEL or self.OPENROUTER_MODEL

    @property
    def subjective_metrics(self) -> tuple[str, ...]:
        raw = self.SIM_SUBJECTIVE_METRICS.split(",")
        return tuple(m.strip() for m in raw if m.strip())

    @property
    def exposed_without_api_key(self) -> bool:
        """Bind em todas as interfaces sem chave de API: aviso da CA-005.8."""
        return self.APP_HOST in {"0.0.0.0", "::"} and not self.api_key_required  # noqa: S104

    def masked(self) -> dict[str, str]:
        """Configuracao pronta para log, com segredos mascarados (T-005.7).

        `SecretStr` definido vira `***`; a senha embutida em `DATABASE_URL`
        tambem. Vazio continua vazio: saber que a chave *nao* foi definida e
        diagnostico util e nao vaza nada.
        """
        shown: dict[str, str] = {}
        for name, field in type(self).model_fields.items():
            value = getattr(self, name)
            if field.annotation is SecretStr or isinstance(value, SecretStr):
                raw = value.get_secret_value() if isinstance(value, SecretStr) else str(value)
                shown[name] = MASK if raw else ""
            elif name == "DATABASE_URL":
                shown[name] = mask_url_password(str(value))
            else:
                shown[name] = str(value)
        return shown


MASK = "***"


class ConfigError(SystemExit):
    """Configuracao invalida na subida (CA-005.5).

    E `SystemExit` de proposito: o processo aborta com a mensagem legivel e
    codigo 1, sem traceback, e nenhum `except Exception` no caminho a engole.
    """


def mask_url_password(url: str) -> str:
    """`postgresql+asyncpg://geo:segredo@host/db` -> `postgresql+asyncpg://geo:***@host/db`."""
    parts = urlsplit(url)
    if parts.password is None:
        return url
    user = parts.username or ""
    host = parts.hostname or ""
    if parts.port is not None:
        host = f"{host}:{parts.port}"
    return urlunsplit(parts._replace(netloc=f"{user}:{MASK}@{host}"))


def describe_validation_error(exc: ValidationError) -> str:
    """Mensagem de configuracao invalida, uma linha por variavel.

    Nunca repete o valor recebido: ele pode ser uma senha ou uma chave.
    """
    lines = ["Configuracao invalida. Corrija o .env (modelo: .env.example) ou o ambiente:"]
    for error in exc.errors():
        name = ".".join(str(part) for part in error["loc"]) or "?"
        if error["type"] == "missing":
            reason = "variavel obrigatoria ausente"
        else:
            reason = f"valor invalido ({error['msg']})"
        lines.append(f"  - {name}: {reason}")
    return "\n".join(lines)


def load_settings() -> Settings:
    """Le e valida a configuracao; aborta com mensagem legivel se invalida (CA-005.5)."""
    try:
        return Settings()
    except ValidationError as exc:
        raise ConfigError(describe_validation_error(exc)) from None


@lru_cache
def get_settings() -> Settings:
    """Settings em cache. A validacao roda uma vez, na primeira chamada."""
    return load_settings()
