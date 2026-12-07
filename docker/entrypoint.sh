#!/bin/sh
# Entrypoint do container (CA-005.4).
#
#   web     (default) aplica as migracoes e sobe o servidor em APP_HOST:APP_PORT
#   worker  sobe o worker separado (use com RUN_EMBEDDED_WORKER=false no web)
#   outro   executa o comando informado (ex.: alembic current, sh)
#
# As migracoes rodam so no `web`: um worker escalado em N copias nao dispara
# N `alembic upgrade` concorrentes.
set -eu

wait_for_db() {
    tries=0
    until python -m geo_analyzer.dbcheck >/dev/null 2>&1; do
        tries=$((tries + 1))
        if [ "$tries" -ge 30 ]; then
            echo "entrypoint: banco inacessivel apos 30 tentativas" >&2
            python -m geo_analyzer.dbcheck
            exit 1
        fi
        echo "entrypoint: aguardando o banco ($tries/30)..."
        sleep 2
    done
}

case "${1:-web}" in
    web)
        wait_for_db
        echo "entrypoint: alembic upgrade head"
        alembic upgrade head
        exec python -m geo_analyzer.server
        ;;
    worker)
        wait_for_db
        exec python -m geo_analyzer.worker
        ;;
    *)
        exec "$@"
        ;;
esac
