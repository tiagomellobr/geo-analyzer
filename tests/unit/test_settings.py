"""T-000.4 — a configuracao e validada na subida."""

from __future__ import annotations

from pathlib import Path

import pytest
from pydantic import ValidationError

from geo_analyzer.settings import ConfigError, Settings, load_settings, mask_url_password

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


class TestCargaNaSubida:
    """CA-005.5 — configuracao invalida aborta nomeando a variavel."""

    def test_sem_database_url_aborta_com_mensagem_legivel(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        monkeypatch.chdir(tmp_path)  # sem .env no diretorio
        monkeypatch.delenv("DATABASE_URL", raising=False)

        with pytest.raises(ConfigError) as exc:
            load_settings()

        mensagem = str(exc.value)
        assert "DATABASE_URL: variavel obrigatoria ausente" in mensagem
        assert ".env.example" in mensagem
        assert "Traceback" not in mensagem

    def test_valor_invalido_nomeia_a_variavel_sem_repetir_o_valor(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        monkeypatch.chdir(tmp_path)
        monkeypatch.setenv("DATABASE_URL", "postgresql://geo:senha-secreta@db/geo")
        monkeypatch.setenv("APP_PORT", "oitenta")

        with pytest.raises(ConfigError) as exc:
            load_settings()

        mensagem = str(exc.value)
        assert "DATABASE_URL: valor invalido" in mensagem
        assert "APP_PORT: valor invalido" in mensagem
        assert "senha-secreta" not in mensagem
        assert "oitenta" not in mensagem

    def test_config_error_encerra_o_processo_com_codigo_1(self) -> None:
        """`SystemExit` com mensagem: o interpretador imprime e sai com 1."""
        erro = ConfigError("x")
        assert isinstance(erro, SystemExit)
        assert not isinstance(erro, Exception)


class TestMascaramento:
    """T-005.7 — segredos nunca aparecem no log de configuracao."""

    def test_segredos_definidos_viram_asteriscos(self) -> None:
        s = _settings(
            DATABASE_URL="postgresql+asyncpg://geo:senha-do-banco@db:5432/geo",
            OPENROUTER_API_KEY="sk-or-chave-real",
            API_KEY="chave-da-api",
        )

        exibido = s.masked()
        texto = " ".join(exibido.values())

        assert exibido["OPENROUTER_API_KEY"] == "***"
        assert exibido["API_KEY"] == "***"
        assert exibido["DATABASE_URL"] == "postgresql+asyncpg://geo:***@db:5432/geo"
        for segredo in ("senha-do-banco", "sk-or-chave-real", "chave-da-api"):
            assert segredo not in texto

    def test_segredo_vazio_continua_vazio(self) -> None:
        exibido = _settings(DATABASE_URL=VALID_URL).masked()
        assert exibido["OPENROUTER_API_KEY"] == ""
        assert exibido["API_KEY"] == ""

    def test_toda_variavel_aparece(self) -> None:
        assert set(_settings(DATABASE_URL=VALID_URL).masked()) == set(Settings.model_fields)

    def test_url_sem_senha_fica_igual(self) -> None:
        url = "postgresql+asyncpg://geo@db/geo"
        assert mask_url_password(url) == url


class TestExposicao:
    @pytest.mark.parametrize(
        ("host", "api_key", "exposto"),
        [
            ("0.0.0.0", "", True),
            ("0.0.0.0", "chave", False),
            ("127.0.0.1", "", False),
        ],
    )
    def test_exposto_sem_api_key(self, host: str, api_key: str, exposto: bool) -> None:
        s = _settings(DATABASE_URL=VALID_URL, APP_HOST=host, API_KEY=api_key)
        assert s.exposed_without_api_key is exposto
