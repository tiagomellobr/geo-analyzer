"""`make run`: servidor web em `APP_HOST:APP_PORT`, sem reload (CA-005.3).

Valida a configuracao antes de subir o uvicorn: variavel ausente ou invalida
aborta com a mensagem da CA-005.5, nao com um traceback no import do app.
"""

from __future__ import annotations

import uvicorn

from geo_analyzer.settings import load_settings


def main() -> None:
    settings = load_settings()
    uvicorn.run(
        "geo_analyzer.main:app",
        host=settings.APP_HOST,
        port=settings.APP_PORT,
        log_level=settings.LOG_LEVEL,
        proxy_headers=True,
    )


if __name__ == "__main__":
    main()
