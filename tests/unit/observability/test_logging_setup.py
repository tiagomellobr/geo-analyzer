"""T-017.1 a T-017.3 — formato, contexto e mascaramento dos logs (SPEC-017)."""

from __future__ import annotations

import json
import logging
from collections.abc import Iterator
from io import StringIO

import pytest

from geo_analyzer.observability import logging_setup
from geo_analyzer.observability.logging_setup import (
    JsonFormatter,
    PrettyFormatter,
    configure_logging,
    log_context,
    scrub_secrets,
)
from geo_analyzer.settings import Settings
from tests.builders import settings_with

SEGREDO_LLM = "sk-or-v1-chave-super-secreta-1234"
SEGREDO_API = "chave-da-api-local-9876"
SENHA_BANCO = "senha-do-banco-secreta"


@pytest.fixture
def raiz() -> Iterator[logging.Logger]:
    """Devolve o logger raiz ao estado original depois de cada teste."""
    root = logging.getLogger()
    handlers, level = list(root.handlers), root.level
    yield root
    logging_setup.reset_for_tests()
    root.handlers[:] = handlers
    root.setLevel(level)


@pytest.fixture
def settings_com_segredos(settings: Settings) -> Settings:
    return settings_with(
        settings,
        DATABASE_URL=f"postgresql+asyncpg://geo:{SENHA_BANCO}@127.0.0.1:5433/geo",
        OPENROUTER_API_KEY=SEGREDO_LLM,
        API_KEY=SEGREDO_API,
    )


def _capturar(settings: Settings, raiz: logging.Logger) -> StringIO:
    """Instala a configuracao real e redireciona o handler dela para memoria."""
    handler = configure_logging(settings)
    buffer = StringIO()
    handler.setStream(buffer)  # type: ignore[attr-defined]
    return buffer


class TestFormato:
    """CA-017.1 — `LOG_FORMAT` escolhe entre JSON e texto legivel."""

    def test_json_emite_uma_linha_json_valida_por_evento(
        self, settings: Settings, raiz: logging.Logger
    ) -> None:
        buffer = _capturar(settings_with(settings, LOG_FORMAT="json"), raiz)

        logging.getLogger("geo_analyzer.teste").info("analisando %s", "a pagina")

        linhas = [linha for linha in buffer.getvalue().splitlines() if linha.strip()]
        assert len(linhas) == 1
        evento = json.loads(linhas[0])
        assert evento["level"] == "INFO"
        assert evento["logger"] == "geo_analyzer.teste"
        assert evento["message"] == "analisando a pagina"
        assert evento["timestamp"]

    def test_pretty_e_o_default_e_nao_e_json(
        self, settings: Settings, raiz: logging.Logger
    ) -> None:
        assert settings.LOG_FORMAT == "pretty"
        buffer = _capturar(settings, raiz)

        logging.getLogger("geo_analyzer.teste").warning("algo estranho")

        saida = buffer.getvalue()
        assert "algo estranho" in saida
        with pytest.raises(json.JSONDecodeError):
            json.loads(saida)

    def test_excecao_cabe_em_uma_linha_no_json(
        self, settings: Settings, raiz: logging.Logger
    ) -> None:
        """Traceback multilinha vira string: o arquivo continua um evento por linha."""
        buffer = _capturar(settings_with(settings, LOG_FORMAT="json"), raiz)

        try:
            raise ValueError("falhou feio")
        except ValueError:
            logging.getLogger("geo_analyzer.teste").exception("deu ruim")

        linhas = [linha for linha in buffer.getvalue().splitlines() if linha.strip()]
        assert len(linhas) == 1
        evento = json.loads(linhas[0])
        assert "ValueError: falhou feio" in evento["exception"]


class TestContexto:
    """CA-017.2 — `job_id` e companhia entram sozinhos, por `contextvars`."""

    def test_log_dentro_do_contexto_carrega_job_id_sem_passa_lo(
        self, settings: Settings, raiz: logging.Logger
    ) -> None:
        buffer = _capturar(settings_with(settings, LOG_FORMAT="json"), raiz)

        with log_context(job_id="job-123"):
            logging.getLogger("geo_analyzer.teste").info("comecou")

        evento = json.loads(buffer.getvalue().strip())
        assert evento["job_id"] == "job-123"

    def test_contexto_aninhado_soma_campos_e_e_desfeito_na_saida(
        self, settings: Settings, raiz: logging.Logger
    ) -> None:
        buffer = _capturar(settings_with(settings, LOG_FORMAT="json"), raiz)
        log = logging.getLogger("geo_analyzer.teste")

        with log_context(job_id="job-1"):
            with log_context(page_url="https://e.com/a", criterion="fluency_optimization"):
                log.info("dentro")
            log.info("fora")

        dentro, fora = (json.loads(linha) for linha in buffer.getvalue().splitlines())
        assert dentro["job_id"] == "job-1"
        assert dentro["page_url"] == "https://e.com/a"
        assert dentro["criterion"] == "fluency_optimization"
        assert fora["job_id"] == "job-1"
        assert "page_url" not in fora

    def test_campo_none_nao_entra_no_contexto(
        self, settings: Settings, raiz: logging.Logger
    ) -> None:
        """Quem nao tem `page_url` nao precisa de um `if` para omiti-lo."""
        buffer = _capturar(settings_with(settings, LOG_FORMAT="json"), raiz)

        with log_context(job_id="job-1", page_url=None):
            logging.getLogger("geo_analyzer.teste").info("oi")

        assert "page_url" not in json.loads(buffer.getvalue().strip())

    def test_pretty_mostra_o_contexto_em_sufixo(
        self, settings: Settings, raiz: logging.Logger
    ) -> None:
        buffer = _capturar(settings, raiz)

        with log_context(job_id="job-9"):
            logging.getLogger("geo_analyzer.teste").info("andando")

        assert "[job_id=job-9]" in buffer.getvalue()

    def test_sem_contexto_o_pretty_nao_ganha_colchetes_vazios(
        self, settings: Settings, raiz: logging.Logger
    ) -> None:
        buffer = _capturar(settings, raiz)

        logging.getLogger("geo_analyzer.teste").info("subindo")

        assert "[]" not in buffer.getvalue()


class TestNivel:
    """CA-017.3 — `LOG_LEVEL` liga o detalhe sem alterar codigo."""

    def test_debug_deixa_passar_o_que_info_barra(
        self, settings: Settings, raiz: logging.Logger
    ) -> None:
        buffer = _capturar(settings_with(settings, LOG_LEVEL="debug"), raiz)
        logging.getLogger("geo_analyzer.teste").debug("detalhe fino")
        assert "detalhe fino" in buffer.getvalue()

    def test_info_e_o_default_e_barra_o_debug(
        self, settings: Settings, raiz: logging.Logger
    ) -> None:
        assert settings.LOG_LEVEL == "info"
        buffer = _capturar(settings, raiz)
        logging.getLogger("geo_analyzer.teste").debug("detalhe fino")
        assert "detalhe fino" not in buffer.getvalue()

    @pytest.mark.parametrize("nivel", ["debug", "info"])
    def test_nenhum_nivel_liga_o_eco_de_sql(
        self, settings: Settings, raiz: logging.Logger, nivel: str
    ) -> None:
        """O SQLAlchemy ecoa SQL so por estar habilitado em INFO, sem `echo=True`.

        Uma linha por comando no log default do produto afogaria justamente o
        que o usuario ligou o log para ler.
        """
        buffer = _capturar(settings_with(settings, LOG_LEVEL=nivel), raiz)

        logging.getLogger("sqlalchemy.engine.Engine").info("SELECT 1")
        logging.getLogger("sqlalchemy.pool.impl").info("Pool disposed")
        logging.getLogger("sqlalchemy.orm.mapper.Mapper").info("_post_configure_properties")

        saida = buffer.getvalue()
        assert "SELECT 1" not in saida
        assert "Pool disposed" not in saida
        assert "_post_configure_properties" not in saida

    def test_o_eco_de_sql_desligado_nao_cala_o_resto_do_sqlalchemy(
        self, settings: Settings, raiz: logging.Logger
    ) -> None:
        buffer = _capturar(settings_with(settings, LOG_FORMAT="json"), raiz)

        logging.getLogger("sqlalchemy.engine.Engine").warning("conexao reciclada")

        assert "conexao reciclada" in buffer.getvalue()


class TestTerceiros:
    """Restricao da SPEC-017: Uvicorn e SQLAlchemy saem pelo mesmo formatter."""

    def test_uvicorn_perde_os_proprios_handlers_e_propaga(
        self, settings: Settings, raiz: logging.Logger
    ) -> None:
        uvicorn = logging.getLogger("uvicorn.access")
        uvicorn.addHandler(logging.StreamHandler())

        buffer = _capturar(settings_with(settings, LOG_FORMAT="json"), raiz)
        uvicorn.info("GET / 200")

        assert uvicorn.handlers == []
        assert uvicorn.propagate is True
        assert json.loads(buffer.getvalue().strip())["logger"] == "uvicorn.access"


class TestSegredos:
    """CA-017.4 — nenhum segredo em claro, em nenhum nivel."""

    def test_grep_nos_logs_nao_encontra_nenhum_segredo(
        self, settings_com_segredos: Settings, raiz: logging.Logger
    ) -> None:
        buffer = _capturar(settings_com_segredos, raiz)
        log = logging.getLogger("geo_analyzer.teste")

        log.debug("chamando com a chave %s", SEGREDO_LLM)
        log.info(f"banco: postgresql+asyncpg://geo:{SENHA_BANCO}@127.0.0.1:5433/geo")
        log.warning("header Authorization: Bearer %s", SEGREDO_LLM)
        log.error("X-API-Key=%s recusada", SEGREDO_API)

        saida = buffer.getvalue()
        for segredo in (SEGREDO_LLM, SEGREDO_API, SENHA_BANCO):
            assert segredo not in saida
        assert "recusada" in saida, "a mensagem continua legivel, so o valor sai"

    def test_segredo_de_webhook_sai_pela_forma_mesmo_sem_ser_conhecido(
        self, settings: Settings, raiz: logging.Logger
    ) -> None:
        """O `secret` de um webhook nasce em execucao e nunca passou pela config."""
        buffer = _capturar(settings, raiz)

        logging.getLogger("geo_analyzer.teste").info(
            'entregando com {"secret": "whsec-nascido-agora-5555"}'
        )

        assert "whsec-nascido-agora-5555" not in buffer.getvalue()

    def test_traceback_com_a_url_do_banco_tambem_e_mascarado(
        self, settings_com_segredos: Settings, raiz: logging.Logger
    ) -> None:
        buffer = _capturar(settings_com_segredos, raiz)

        try:
            raise RuntimeError(
                f"could not connect to postgresql+asyncpg://geo:{SENHA_BANCO}@127.0.0.1:5433/geo"
            )
        except RuntimeError:
            logging.getLogger("geo_analyzer.teste").exception("banco fora")

        assert SENHA_BANCO not in buffer.getvalue()

    def test_url_analisada_e_logada_normalmente(
        self, settings_com_segredos: Settings, raiz: logging.Logger
    ) -> None:
        """CA-017.4: URL do usuario e dado dele, nao segredo."""
        buffer = _capturar(settings_com_segredos, raiz)

        logging.getLogger("geo_analyzer.teste").info(
            "baixando https://site-do-usuario.exemplo/artigo"
        )

        assert "https://site-do-usuario.exemplo/artigo" in buffer.getvalue()

    def test_scrub_secrets_e_a_mesma_regra_fora_do_log(
        self, settings_com_segredos: Settings, raiz: logging.Logger
    ) -> None:
        """A mensagem de erro do painel de saude usa a mesma funcao (CA-020.5)."""
        _capturar(settings_com_segredos, raiz)
        assert SENHA_BANCO not in scrub_secrets(
            f"OperationalError: postgresql+asyncpg://geo:{SENHA_BANCO}@h/db"
        )

    def test_variavel_vazia_nao_engole_a_seguinte(
        self, settings: Settings, raiz: logging.Logger
    ) -> None:
        """Regressao: `API_KEY=` vazia mascarava `API_RATE_LIMIT=120` inteira."""
        buffer = _capturar(settings, raiz)

        logging.getLogger("geo_analyzer.teste").info(
            "configuracao API_KEY= API_RATE_LIMIT=120 METRICS_ENABLED=True"
        )

        linha = buffer.getvalue()
        assert "API_RATE_LIMIT=120" in linha
        assert "METRICS_ENABLED=True" in linha

    def test_valor_preenchido_na_mesma_linha_continua_mascarado(
        self, settings: Settings, raiz: logging.Logger
    ) -> None:
        buffer = _capturar(settings, raiz)

        logging.getLogger("geo_analyzer.teste").info(
            "configuracao API_KEY=minha-chave-secreta API_RATE_LIMIT=120"
        )

        linha = buffer.getvalue()
        assert "minha-chave-secreta" not in linha
        assert "API_RATE_LIMIT=120" in linha

    def test_valor_curto_demais_nao_e_registrado(
        self, settings: Settings, raiz: logging.Logger
    ) -> None:
        """Mascarar "abc" em todo log tornaria o log ilegivel sem proteger nada."""
        _capturar(settings_with(settings, API_KEY="abc"), raiz)
        assert scrub_secrets("o abecedario comeca com abc") == "o abecedario comeca com abc"


class TestIdempotencia:
    def test_configurar_duas_vezes_nao_duplica_a_linha(
        self, settings: Settings, raiz: logging.Logger
    ) -> None:
        """Web + worker embutido sobem no mesmo processo e chamam os dois."""
        buffer = _capturar(settings, raiz)
        configure_logging(settings)

        logging.getLogger("geo_analyzer.teste").info("uma vez so")

        assert buffer.getvalue().count("uma vez so") == 1

    def test_handler_de_terceiros_na_raiz_e_preservado(
        self, settings: Settings, raiz: logging.Logger
    ) -> None:
        """Tirar handler alheio da raiz quebraria a captura de quem nos chama."""
        alheio = logging.StreamHandler(StringIO())
        raiz.addHandler(alheio)

        configure_logging(settings)

        assert alheio in raiz.handlers


class TestFormatters:
    """Os formatters sozinhos, sem tocar na configuracao global."""

    def _record(self, **extra: object) -> logging.LogRecord:
        record = logging.LogRecord(
            "geo_analyzer.teste", logging.INFO, "f.py", 1, "mensagem", None, None
        )
        for name, value in extra.items():
            setattr(record, name, value)
        return record

    def test_json_inclui_extras_de_quem_logou(self) -> None:
        saida = json.loads(JsonFormatter().format(self._record(paginas=3)))
        assert saida["paginas"] == 3

    def test_json_inclui_trace_id_quando_presente(self) -> None:
        """CA-019.3 — a correlacao com o tracing e so mais um campo."""
        saida = json.loads(JsonFormatter().format(self._record(trace_id="abc", span_id="def")))
        assert (saida["trace_id"], saida["span_id"]) == ("abc", "def")

    def test_pretty_nao_quebra_sem_contexto(self) -> None:
        assert "mensagem" in PrettyFormatter().format(self._record())
