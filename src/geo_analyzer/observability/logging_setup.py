"""Logs estruturados (SPEC-017): formato, contexto e mascaramento de segredos.

Tres coisas moram aqui, e as tres valem para *todo* log do processo — inclusive
os do Uvicorn e os do SQLAlchemy, reconfigurados para o mesmo handler:

- **formato** (CA-017.1): `LOG_FORMAT=json` emite uma linha JSON por evento;
  `pretty` (default) emite texto legivel. O nivel vem de `LOG_LEVEL`
  (CA-017.3);
- **contexto** (CA-017.2): `job_id`, `page_url` e `criterion` viajam em
  `contextvars` e entram sozinhos em todo registro emitido dentro do contexto.
  Quem loga nao passa nada; quem abre o contexto e o `AnalysisRunner`;
- **segredos** (CA-017.4): um filtro reescreve a mensagem final antes de ela
  chegar ao handler. Nenhum caminho de log escapa dele, porque ele e instalado
  no handler, e nao em um logger especifico.

Mascaramento em duas camadas, porque um segredo chega ao log de dois jeitos:

1. **valores conhecidos** — `OPENROUTER_API_KEY`, `API_KEY` e a senha da
   `DATABASE_URL` sao registrados na subida e substituidos onde aparecerem, em
   qualquer mensagem;
2. **forma** — `secret=<algo>`, `"secret": "<algo>"`, `Authorization: Bearer
   <algo>` e URLs com `usuario:senha@` sao mascarados pela forma, sem que o
   valor precise ser conhecido. E esta camada que cobre o `secret` de um
   webhook, que nasce em tempo de execucao e nunca passou pela configuracao.

A segunda camada e deliberadamente mais ampla que a CA: mascarar demais custa
um diagnostico; mascarar de menos publica uma credencial.
"""

from __future__ import annotations

import json
import logging
import re
import sys
from collections.abc import Mapping
from contextvars import ContextVar
from types import MappingProxyType
from typing import Any
from urllib.parse import urlsplit

from geo_analyzer.observability import tracing
from geo_analyzer.settings import MASK, Settings

CONTEXT_FIELDS = ("job_id", "page_url", "criterion")
"""Campos da CA-017.2, na ordem em que aparecem no log `pretty`."""

TRACE_FIELDS = ("trace_id", "span_id")
"""Correlacao com o tracing (CA-019.3); so aparecem com tracing ativo."""

PRETTY_FORMAT = "%(asctime)s %(levelname)-7s %(name)s: %(message)s"

RESERVED = frozenset(logging.LogRecord("", 0, "", 0, "", None, None).__dict__) | {
    "message",
    "asctime",
    "taskName",
}
"""Atributos que o `logging` ja usa: o resto de `record.__dict__` e campo extra."""

_EMPTY: Mapping[str, str] = MappingProxyType({})
"""Default imutavel do contexto: o `ContextVar` nunca entrega um dicionario que
alguem possa alterar por engano, e cada escopo publica um mapa novo."""

_context: ContextVar[Mapping[str, str]] = ContextVar("geo_log_context", default=_EMPTY)

_CHAVES = r"secret|api[_-]?key|apikey|token|password|passwd|senha"
"""Nomes de campo cujo valor nunca pode sair em claro, qualquer que seja ele."""

_SECRET_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    # `"secret": "abc"` — valor entre aspas. Espaco e permitido depois do `:`
    # porque a aspa de abertura delimita onde o valor comeca.
    (re.compile(rf'(?i)(\b(?:{_CHAVES})"?\s*[:=]\s*")[^"]*"'), rf"\g<1>{MASK}\""),
    # `secret=abc`, `api_key:abc` — sem aspas, e **sem espaco** depois do
    # separador: `API_KEY= API_RATE_LIMIT=120` tem valor vazio, e aceitar o
    # espaco faria a mascara engolir a variavel seguinte.
    (re.compile(rf"(?i)(\b(?:{_CHAVES})\s*[:=])[^\s\"',;&}}]+"), rf"\g<1>{MASK}"),
    # `Authorization: Bearer abc`
    (re.compile(r"(?i)(\bbearer\s+)[^\s\"',;]+"), rf"\g<1>{MASK}"),
    # `postgresql+asyncpg://geo:senha@host` — qualquer esquema com credencial
    (re.compile(r"(?i)([a-z][a-z0-9+.-]*://[^\s:/@]+:)[^\s/@]+(?=@)"), rf"\g<1>{MASK}"),
)
"""Mascaramento por forma: cada par e (padrao, substituicao que preserva o
nome do campo e troca so o valor)."""


def log_context(**fields: str | None) -> _ContextScope:
    """Contexto de log da CA-017.2.

    `with log_context(job_id=...)` acrescenta os campos aos que ja estiverem
    valendo; `None` e ignorado, para que quem nao tem `page_url` nao precise de
    um `if`. A restauracao e por token do `ContextVar`, o que torna o contexto
    correto tambem com varios jobs em tasks asyncio paralelas: cada task tem a
    propria copia.
    """
    return _ContextScope({name: value for name, value in fields.items() if value is not None})


class _ContextScope:
    """Suporta `with log_context(...)` e `async with`, com a mesma semantica."""

    __slots__ = ("_fields", "_token")

    def __init__(self, fields: Mapping[str, str]) -> None:
        self._fields = fields
        self._token: Any = None

    def __enter__(self) -> Mapping[str, str]:
        merged = {**_context.get(), **self._fields}
        self._token = _context.set(merged)
        return merged

    def __exit__(self, *exc: object) -> None:
        if self._token is not None:
            _context.reset(self._token)
            self._token = None

    async def __aenter__(self) -> Mapping[str, str]:
        return self.__enter__()

    async def __aexit__(self, *exc: object) -> None:
        self.__exit__(*exc)


def current_context() -> Mapping[str, str]:
    """Campos de contexto valendo agora. Vazio fora de qualquer `log_context`."""
    return _context.get()


class ContextFilter(logging.Filter):
    """Injeta contexto e ids de trace em todo registro (CA-017.2, CA-019.3)."""

    def filter(self, record: logging.LogRecord) -> bool:
        for name, value in current_context().items():
            if not hasattr(record, name):
                setattr(record, name, value)
        ids = tracing.current_ids()
        if ids is not None:
            record.trace_id, record.span_id = ids
        return True


class SecretFilter(logging.Filter):
    """Reescreve a mensagem final sem os segredos (CA-017.4).

    Age sobre `record.getMessage()`, isto e, depois da interpolacao dos `args`:
    um segredo passado como argumento (`logger.info("chave %s", chave)`) some
    do mesmo jeito que um embutido no texto. A mensagem mascarada vira a nova
    `record.msg` e os `args` sao zerados, porque interpolar de novo
    reintroduziria o valor.

    O traceback de uma excecao nao passa por aqui — ele so vira texto dentro do
    formatter, depois dos filtros —, e e o formatter quem o mascara, com a mesma
    funcao. Uma `OperationalError` do asyncpg costuma trazer a URL inteira do
    banco, senha incluida, e ela nao pode escapar por essa porta.
    """

    def __init__(self) -> None:
        super().__init__()
        self._values: list[str] = []

    def remember(self, *values: str) -> None:
        """Registra valores literais a mascarar onde quer que apareçam."""
        for value in values:
            limpo = value.strip()
            # Valor curtissimo nao se registra: mascarar a letra "a" em todo log
            # tornaria o log ilegivel sem proteger nada que se pareca com chave.
            if len(limpo) >= 4 and limpo not in self._values:
                self._values.append(limpo)

    def scrub(self, text: str) -> str:
        for value in self._values:
            text = text.replace(value, MASK)
        for pattern, replacement in _SECRET_PATTERNS:
            text = pattern.sub(replacement, text)
        return text

    def filter(self, record: logging.LogRecord) -> bool:
        message = record.getMessage()
        masked = self.scrub(message)
        if masked != message:
            record.msg = masked
            record.args = ()
        for name in (*CONTEXT_FIELDS, *TRACE_FIELDS):
            value = getattr(record, name, None)
            if isinstance(value, str):
                setattr(record, name, self.scrub(value))
        return True


class JsonFormatter(logging.Formatter):
    """Uma linha JSON por evento (CA-017.1).

    Campos fixos primeiro (`timestamp`, `level`, `logger`, `message`), depois os
    de contexto que existirem e os extras que quem logou tiver passado. A
    excecao vai em `exception`, como texto: um traceback multilinha dentro de
    uma string mantem a promessa de **uma** linha por evento, que e o que torna
    o arquivo processavel por `jq` ou por um coletor.
    """

    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            "timestamp": self.formatTime(record, "%Y-%m-%dT%H:%M:%S%z"),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
        }
        for name in (*CONTEXT_FIELDS, *TRACE_FIELDS):
            value = getattr(record, name, None)
            if value is not None:
                payload[name] = value
        for name, value in record.__dict__.items():
            if name not in RESERVED and name not in payload and not name.startswith("_"):
                payload[name] = _jsonable(value)
        if record.exc_info:
            payload["exception"] = self.formatException(record.exc_info)
        if record.stack_info:
            payload["stack"] = self.formatStack(record.stack_info)
        # Mascarar o JSON ja serializado, e nao campo a campo: assim nenhum
        # campo novo (um extra de quem logou, um traceback) escapa por
        # esquecimento. A substituicao por `***` nao quebra o JSON.
        return _secret_filter.scrub(json.dumps(payload, ensure_ascii=False, default=str))


class PrettyFormatter(logging.Formatter):
    """Texto legivel, com o contexto em sufixo (`[job_id=... page_url=...]`).

    O sufixo so aparece quando ha contexto: o log de subida de um processo nao
    ganha colchetes vazios.
    """

    def __init__(self) -> None:
        super().__init__(PRETTY_FORMAT)

    def format(self, record: logging.LogRecord) -> str:
        base = super().format(record)
        pairs = [
            f"{name}={getattr(record, name)}"
            for name in (*CONTEXT_FIELDS, *TRACE_FIELDS)
            if getattr(record, name, None) is not None
        ]
        linha = f"{base} [{' '.join(pairs)}]" if pairs else base
        return _secret_filter.scrub(linha)


def build_formatter(settings: Settings) -> logging.Formatter:
    return JsonFormatter() if settings.LOG_FORMAT == "json" else PrettyFormatter()


def secrets_of(settings: Settings) -> tuple[str, ...]:
    """Valores literais da configuracao que nunca podem aparecer em log."""
    valores = [
        settings.OPENROUTER_API_KEY.get_secret_value(),
        settings.API_KEY.get_secret_value(),
    ]
    senha = urlsplit(settings.DATABASE_URL).password
    if senha:
        valores.append(senha)
    return tuple(valor for valor in valores if valor.strip())


def scrub_secrets(text: str) -> str:
    """Mascara segredos em um texto qualquer, com as mesmas regras do log.

    Publico porque o log nao e a unica saida com risco: a mensagem de erro do
    banco mostrada no painel de saude (CA-020.5) passa por aqui antes de virar
    HTML. Uma segunda implementacao de mascaramento so para a tela divergiria
    da do log no primeiro ajuste.
    """
    return _secret_filter.scrub(text)


def configure_logging(settings: Settings) -> logging.Handler:
    """Instala o handler unico do processo e devolve-o (CA-017.1, CA-017.3).

    Idempotente: chamar duas vezes (web + worker embutido no mesmo processo)
    reconfigura o mesmo handler em vez de empilhar outro, que duplicaria cada
    linha.
    """
    handler = _install_handler(settings)
    root = logging.getLogger()
    root.setLevel(settings.LOG_LEVEL.upper())
    _adopt_third_party_loggers(settings)
    return handler


_handler: logging.Handler | None = None
_secret_filter = SecretFilter()


def _install_handler(settings: Settings) -> logging.Handler:
    global _handler
    root = logging.getLogger()
    if _handler is None:
        _handler = logging.StreamHandler(sys.stderr)
        _handler.addFilter(ContextFilter())
        _handler.addFilter(_secret_filter)
    _handler.setFormatter(build_formatter(settings))
    _secret_filter.remember(*secrets_of(settings))
    # Os outros handlers da raiz ficam. Um deles pode ser o do pytest, o do
    # `logging.basicConfig` de um script que nos importou ou o de quem
    # embarcou o app — tirar handler alheio da raiz e quebrar a captura de log
    # de quem nos chama. Os que de fato duplicavam linha (os do Uvicorn) sao
    # tratados em `_adopt_third_party_loggers`, onde moram.
    if _handler not in root.handlers:
        root.addHandler(_handler)
    return _handler


SQL_ECHO_LOGGER = "sqlalchemy"
"""Raiz dos loggers do SQLAlchemy (`engine`, `pool`, `orm`, `dialects`)."""


def _adopt_third_party_loggers(settings: Settings) -> None:
    """Uvicorn e SQLAlchemy passam a sair pelo nosso handler (restricao da SPEC-017).

        Eles instalam handlers proprios (o do Uvicorn com cores e formato proprio).
        Zerar `handlers` e ligar `propagate` faz os registros subirem ate a raiz,
        onde esta o unico handler do processo — sem isso, `LOG_FORMAT=json` deixaria
        de fora justamente o log de acesso HTTP.

    O `sqlalchemy` fica fixo em `WARNING`, em qualquer `LOG_LEVEL`. Ele nao
        precisa de `echo=True` para ecoar SQL: basta que o logger dele esteja
        habilitado em `INFO`, o que acontece sozinho quando a raiz esta em `INFO`.
        O resultado seria uma linha por comando SQL (e, em `DEBUG`, uma por linha
        de resultado), mais o mapeamento de cada tabela na subida, afogando
        justamente o que o usuario ligou o log para ler. Quem quiser o SQL liga o
        logger explicitamente — e uma decisao de depuracao, nao o default de uma
        instalacao local. `WARNING` dele continua passando: conexao reciclada e
        pool esgotado sao avisos que o operador precisa ver.
    """
    for name in ("uvicorn", "uvicorn.error", "uvicorn.access", "uvicorn.asgi", "sqlalchemy"):
        logger = logging.getLogger(name)
        logger.handlers.clear()
        logger.propagate = True
        logger.setLevel(logging.NOTSET)
    logging.getLogger(SQL_ECHO_LOGGER).setLevel(logging.WARNING)


def _jsonable(value: Any) -> Any:
    if isinstance(value, str | int | float | bool | type(None)):
        return value
    return str(value)


def reset_for_tests() -> None:
    """Esquece o handler e os segredos registrados. So os testes chamam."""
    global _handler
    if _handler is not None:
        logging.getLogger().removeHandler(_handler)
    _handler = None
    _secret_filter._values.clear()
