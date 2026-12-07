"""T-000.4 — a configuracao e validada na subida."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from geo_analyzer.settings import Settings

VALID_URL = "postgresql+asyncpg://geo:geo@127.0.0.1:5433/geo_analyzer"


def _settings(**overrides: object) -> Settings:
    return Settings(_env_file=None, **overrides)  # type: ignore[call-arg, arg-type]


class TestObrigatoriedade:
    def test_sem_database_url_falha_nomeando_a_variavel(self) -> None:
        with pytest.raises(ValidationError) as exc:
            _settings()
        assert "DATABASE_URL" in str(exc.value)

    def test_database_url_vazia_falha(self) -> None:
        with pytest.raises(ValidationError) as exc:
            _settings(DATABASE_URL="   ")
        assert "DATABASE_URL" in str(exc.value)

    def test_driver_sincrono_e_rejeitado(self) -> None:
        with pytest.raises(ValidationError) as exc:
            _settings(DATABASE_URL="postgresql://geo:geo@localhost/db")
        assert "asyncpg" in str(exc.value)

    def test_url_valida_passa(self) -> None:
        assert _settings(DATABASE_URL=VALID_URL).DATABASE_URL == VALID_URL


class TestDefaults:
    def test_defaults_da_ca_005_6(self) -> None:
        s = _settings(DATABASE_URL=VALID_URL)
        assert (s.APP_HOST, s.APP_PORT) == ("127.0.0.1", 8000)
        assert s.OPENROUTER_MODEL == "google/gemini-2.0-flash-001"
        assert s.MAX_PAGES_PER_JOB == 100
        assert s.WEIGHT_PROFILE == "geral"
        assert s.CRAWL_CONCURRENCY == 5
        assert s.WORKER_CONCURRENCY == 2
        assert s.RESPECT_ROBOTS_TXT is True
        assert s.ALLOW_PRIVATE_HOSTS is False
        assert s.METRICS_ENABLED is False
        assert s.SIM_NUM_ANSWERS == 5
        assert s.SIM_TEMPERATURE == pytest.approx(0.7)

    def test_perfil_de_peso_invalido_falha(self) -> None:
        with pytest.raises(ValidationError):
            _settings(DATABASE_URL=VALID_URL, WEIGHT_PROFILE="inexistente")

    def test_log_format_invalido_falha(self) -> None:
        with pytest.raises(ValidationError):
            _settings(DATABASE_URL=VALID_URL, LOG_FORMAT="xml")


class TestDerivados:
    def test_llm_desabilitado_sem_chave(self) -> None:
        assert _settings(DATABASE_URL=VALID_URL).llm_enabled is False

    def test_llm_habilitado_com_chave(self) -> None:
        s = _settings(DATABASE_URL=VALID_URL, OPENROUTER_API_KEY="sk-or-123")
        assert s.llm_enabled is True

    def test_api_sem_chave_nao_exige_autenticacao(self) -> None:
        assert _settings(DATABASE_URL=VALID_URL).api_key_required is False

    def test_api_com_chave_exige_autenticacao(self) -> None:
        assert _settings(DATABASE_URL=VALID_URL, API_KEY="segredo").api_key_required is True

    def test_judge_model_default_e_o_modelo_principal(self) -> None:
        s = _settings(DATABASE_URL=VALID_URL, OPENROUTER_MODEL="meta/llama-3.3-70b")
        assert s.judge_model == "meta/llama-3.3-70b"

    def test_judge_model_explicito_vence(self) -> None:
        s = _settings(DATABASE_URL=VALID_URL, SIM_JUDGE_MODEL="openai/gpt-4o-mini")
        assert s.judge_model == "openai/gpt-4o-mini"

    def test_rubricas_subjetivas_sao_sete(self) -> None:
        assert len(_settings(DATABASE_URL=VALID_URL).subjective_metrics) == 7

    def test_aviso_de_exposicao_sem_api_key(self) -> None:
        """CA-005.8 — bind em todas as interfaces sem API_KEY deve ser detectado."""
        s = _settings(DATABASE_URL=VALID_URL, APP_HOST="0.0.0.0")  # noqa: S104
        assert s.exposed_without_api_key is True

    def test_sem_aviso_quando_ha_api_key(self) -> None:
        s = _settings(DATABASE_URL=VALID_URL, APP_HOST="0.0.0.0", API_KEY="segredo")  # noqa: S104
        assert s.exposed_without_api_key is False

    def test_sem_aviso_em_localhost(self) -> None:
        assert _settings(DATABASE_URL=VALID_URL).exposed_without_api_key is False


class TestSegredos:
    def test_chave_nao_aparece_no_repr(self) -> None:
        """CA-017.4 — segredo nunca em texto claro."""
        s = _settings(DATABASE_URL=VALID_URL, OPENROUTER_API_KEY="sk-or-supersecreto")
        assert "supersecreto" not in repr(s)
        assert "supersecreto" not in str(s.OPENROUTER_API_KEY)
