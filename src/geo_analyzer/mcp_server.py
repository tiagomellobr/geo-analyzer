"""Entrypoint do servidor MCP por stdio (CA-023.1).

`make mcp`, ou `python -m geo_analyzer.mcp_server`. E o modo que um cliente de
desktop usa: ele lanca o processo, fala por stdin/stdout e o encerra junto com a
conversa.

Sem chave aqui, de proposito: quem lanca o processo ja tem o `.env` e o banco:
pedir `MCP_API_KEY` no stdio seria uma tranca na porta de dentro. A protecao do
stdio e o sistema de arquivos.

Sem worker embutido, tambem de proposito: o processo vive enquanto o cliente
estiver aberto, e um worker que morresse no meio de um crawl deixaria o job
preso em `running` ate o `MAX_JOB_ATTEMPTS` recupera-lo. As tools que
enfileiram avisam quando nao ha worker (`NO_WORKER_WARNING`), que e honesto e
nao cria o problema.

**Nada do protocolo sai no stdout.** O stdout e o canal JSON-RPC: um `print`
solto corrompe a sessao. O log vai todo para o stderr, e e por isso que
`configure_logging` e chamado aqui com o redirecionamento explicito.
"""

from __future__ import annotations

import asyncio
import logging
import sys

from geo_analyzer.bootstrap import configure_logging, log_config, open_runtime
from geo_analyzer.interface.mcp.catalog import select_tools
from geo_analyzer.interface.mcp.context import STDIO
from geo_analyzer.interface.mcp.runtime import open_context
from geo_analyzer.settings import MCP_SDK_MISSING, ConfigError, Settings, load_settings

logger = logging.getLogger(__name__)


async def serve(settings: Settings) -> None:
    """Abre o runtime e atende o cliente no stdin/stdout ate ele fechar."""
    # Import tardio pelo mesmo motivo do `main.py`: o SDK e um extra, e o erro
    # util nomeia o extra, nao um modulo interno dele (CA-023.1).
    try:
        from geo_analyzer.interface.mcp.server import build_server
    except ModuleNotFoundError as exc:  # pragma: no cover - depende do ambiente
        raise ConfigError(MCP_SDK_MISSING) from exc

    async with open_runtime(settings) as runtime, open_context(runtime, transport=STDIO) as ctx:
        specs = select_tools(
            settings.mcp_tool_names,
            allow_simulation=settings.MCP_ALLOW_SIMULATION,
        )
        logger.info(
            "MCP stdio no ar com %d tools: %s",
            len(specs),
            ", ".join(spec.name for spec in specs),
        )
        await build_server(ctx, specs).run_stdio_async()


def main() -> None:
    settings = load_settings()
    configure_logging(settings)
    _logs_to_stderr()
    log_config(settings, process="mcp")
    asyncio.run(serve(settings))


def _logs_to_stderr() -> None:
    """Manda todo handler de stream para o stderr (ver o docstring do modulo)."""
    for handler in logging.getLogger().handlers:
        stream = getattr(handler, "stream", None)
        if stream is not None and stream is not sys.stderr:
            handler.setStream(sys.stderr)  # type: ignore[attr-defined]


if __name__ == "__main__":
    main()
