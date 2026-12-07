# GEO Analyzer — imagem do app (CA-005.4).
#
# Estagio 1 (build): python:3.12-slim + toolchain, instala o pacote e as
# dependencias num venv. Estagio 2 (final): python:3.12-slim limpo, so com o
# venv copiado — sem compilador, sem cabecalhos, sem cache de pip.

FROM python:3.12-slim AS build

ENV PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

RUN apt-get update \
    && apt-get install -y --no-install-recommends build-essential libpq-dev \
    && rm -rf /var/lib/apt/lists/*

RUN python -m venv /opt/venv
ENV PATH="/opt/venv/bin:$PATH"

WORKDIR /build
COPY pyproject.toml README.md ./
COPY src ./src
RUN pip install --upgrade pip && pip install .


FROM python:3.12-slim AS runtime

ENV PATH="/opt/venv/bin:$PATH" \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    APP_HOST=0.0.0.0 \
    APP_PORT=8000 \
    PDF_CACHE_DIR=/tmp/geo-analyzer-pdf

RUN groupadd --system --gid 10001 geo \
    && useradd --system --uid 10001 --gid geo --home-dir /app --shell /usr/sbin/nologin geo

COPY --from=build /opt/venv /opt/venv

WORKDIR /app
COPY --chown=geo:geo alembic.ini ./
COPY --chown=geo:geo migrations ./migrations
COPY --chown=geo:geo docker/entrypoint.sh /usr/local/bin/entrypoint.sh

USER geo
EXPOSE 8000

HEALTHCHECK --interval=15s --timeout=5s --start-period=30s --retries=3 \
    CMD ["python", "-c", "import os, sys, urllib.request; sys.exit(0 if urllib.request.urlopen(f\"http://127.0.0.1:{os.environ.get('APP_PORT', '8000')}/healthz\", timeout=4).status == 200 else 1)"]

ENTRYPOINT ["entrypoint.sh"]
CMD ["web"]
