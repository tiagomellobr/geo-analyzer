"""`make migrate` e `make reset-db`: falha legivel antes do Alembic (CA-005.2).

Sem `DATABASE_URL`, ou com o banco fora do ar, o Alembic despeja um traceback
de dezenas de linhas. Este passo checa as duas coisas antes e diz o que fazer.
Codigo de saida 1 em qualquer falha.
"""

from __future__ import annotations

import asyncio
import sys

from sqlalchemy import text

from geo_analyzer.infrastructure.db.engine import create_engine
from geo_analyzer.settings import Settings, load_settings, mask_url_password

CONNECT_TIMEOUT_SECS = 5.0


async def _ping(settings: Settings) -> None:
    engine = create_engine(settings)
    try:
        async with engine.connect() as conn:
            await conn.execute(text("SELECT 1"))
    finally:
        await engine.dispose()


def check(settings: Settings) -> str | None:
    """None se o banco responde; senao, a mensagem de erro para o usuario."""
    try:
        asyncio.run(asyncio.wait_for(_ping(settings), timeout=CONNECT_TIMEOUT_SECS))
    except Exception as exc:  # noqa: BLE001 - qualquer falha vira mensagem
        reason = str(exc).strip() or exc.__class__.__name__
        if isinstance(exc, TimeoutError):
            reason = f"sem resposta em {CONNECT_TIMEOUT_SECS:.0f}s"
        return "\n".join(
            [
                f"ERRO: banco inacessivel em {mask_url_password(settings.DATABASE_URL)}",
                f"      motivo: {reason}",
                "      O PostgreSQL esta no ar? Para subir o do compose: make db-up",
                "      Confira host, porta, usuario, senha e nome do banco em DATABASE_URL (.env).",
            ]
        )
    return None


def main() -> None:
    settings = load_settings()
    error = check(settings)
    if error:
        print(error, file=sys.stderr)
        raise SystemExit(1)
    print(f">> banco acessivel: {mask_url_password(settings.DATABASE_URL)}")


if __name__ == "__main__":
    main()
