# GEO Analyzer — interface unica de operacao.
# Referencia: SPEC-005 em docs/specs.md

SHELL := /bin/bash
.DEFAULT_GOAL := help

VENV        := .venv
PY          := $(VENV)/bin/python
UV          := $(shell command -v uv 2>/dev/null)
MIN_PY      := 3.12
COMPOSE     := docker compose

.PHONY: help install check-python check-venv db-check db-up db-down db-logs migrate migration dev run worker mcp test test-unit lint format typecheck check reset-db cleanup

help: ## Lista os alvos disponiveis
	@echo "GEO Analyzer — alvos disponiveis:"
	@echo
	@grep -hE '^[a-zA-Z_-]+:.*?## .*$$' $(MAKEFILE_LIST) \
		| awk 'BEGIN {FS = ":.*?## "}; {printf "  \033[36m%-14s\033[0m %s\n", $$1, $$2}'
	@echo
	@echo "Primeira vez:  cp .env.example .env && make install && make db-up && make migrate && make dev"
	@echo "Com Docker:    cp .env.example .env && docker compose up -d"

check-python: ## Verifica se existe Python >= 3.12 (dispensado com uv, que baixa o 3.12)
	@if [ -z "$(UV)" ]; then \
		if ! command -v python3 >/dev/null 2>&1; then \
			echo "ERRO: python3 nao encontrado. O GEO Analyzer exige Python $(MIN_PY)+."; \
			echo "      Instale o Python $(MIN_PY)+ ou o uv (https://docs.astral.sh/uv/), que baixa a versao sozinho."; \
			exit 1; \
		fi; \
		v=$$(python3 -c 'import sys; print("%d.%d" % sys.version_info[:2])' 2>/dev/null || echo "desconhecida"); \
		ok=$$(python3 -c "import sys; print(1 if sys.version_info[:2] >= (3,12) else 0)" 2>/dev/null || echo 0); \
		if [ "$$ok" != "1" ]; then \
			echo "ERRO: Python $(MIN_PY)+ e obrigatorio. Encontrado: python3 $$v"; \
			echo "      Instale o Python $(MIN_PY)+ ou o uv (https://docs.astral.sh/uv/), que baixa a versao sozinho."; \
			exit 1; \
		fi; \
	fi

install: check-python ## Cria o venv e instala as dependencias
	@if [ -n "$(UV)" ]; then \
		echo ">> uv detectado: instalando Python $(MIN_PY) e dependencias"; \
		uv venv --clear --python $(MIN_PY) $(VENV) && uv pip install --python $(VENV)/bin/python -e ".[dev,mcp]"; \
	else \
		echo ">> uv ausente: usando venv + pip"; \
		python3 -m venv $(VENV) && $(PY) -m pip install -U pip && $(PY) -m pip install -e ".[dev,mcp]"; \
	fi
	@echo ">> pronto. Proximo passo: make db-up (ou seu PostgreSQL) e make migrate"

check-venv:
	@test -x $(PY) || { echo "ERRO: ambiente nao instalado. Rode: make install"; exit 1; }

db-check: check-venv ## Confere DATABASE_URL e se o banco responde
	@$(PY) -m geo_analyzer.dbcheck

db-up: ## Sobe o PostgreSQL de desenvolvimento (Docker) e espera ficar saudavel
	@$(COMPOSE) up -d postgres
	@echo -n ">> aguardando o banco"
	@for i in $$(seq 1 30); do \
		if $(COMPOSE) exec -T postgres pg_isready -U geo -d geo_analyzer >/dev/null 2>&1; then \
			echo " ok"; exit 0; \
		fi; \
		echo -n "."; sleep 1; \
	done; \
	echo " FALHOU"; $(COMPOSE) logs --tail=30 postgres; exit 1

db-down: ## Para o PostgreSQL (mantem os dados no volume)
	@$(COMPOSE) stop postgres

db-logs: ## Mostra os logs do PostgreSQL
	@$(COMPOSE) logs -f postgres

migrate: db-check ## Aplica as migracoes (alembic upgrade head)
	@$(VENV)/bin/alembic upgrade head
	@echo ">> schema atualizado"

migration: check-venv ## Cria uma migracao nova: make migration m="descricao"
	@test -n "$(m)" || { echo 'ERRO: use make migration m="descricao"'; exit 1; }
	@$(VENV)/bin/alembic revision --autogenerate -m "$(m)"

dev: check-venv ## Sobe o app em modo desenvolvimento (127.0.0.1:8000, reload, worker embutido)
	@RUN_EMBEDDED_WORKER=true $(VENV)/bin/uvicorn geo_analyzer.main:app --reload --reload-dir src --host 127.0.0.1 --port 8000

run: check-venv ## Sobe o app em modo servidor (APP_HOST/APP_PORT do .env)
	@$(PY) -m geo_analyzer.server

worker: check-venv ## Roda o worker em processo separado (use com RUN_EMBEDDED_WORKER=false)
	@$(PY) -m geo_analyzer.worker

mcp: check-venv ## Roda o servidor MCP por stdio (para Claude Desktop, Claude Code, Cursor)
	@$(PY) -m geo_analyzer.mcp_server

test: check-venv ## Roda todos os testes
	@$(VENV)/bin/pytest

test-unit: check-venv ## Roda so os testes unitarios (sem banco, sem rede)
	@$(VENV)/bin/pytest tests/unit

lint: check-venv ## Verifica estilo (ruff)
	@$(VENV)/bin/ruff check . && $(VENV)/bin/ruff format --check .

format: check-venv ## Formata o codigo (ruff)
	@$(VENV)/bin/ruff check --fix . && $(VENV)/bin/ruff format .

typecheck: check-venv ## Verifica tipos (mypy strict)
	@$(VENV)/bin/mypy

check: lint typecheck test ## lint + typecheck + testes

reset-db: db-check ## APAGA e recria o schema do banco (pede confirmacao)
	@echo "ATENCAO: isso apaga TODOS os dados do banco em DATABASE_URL (jobs, paginas, cache de IA)."
	@echo "         Para guardar uma copia antes, veja 'Backup e restauracao' no README."
	@read -r -p "Digite 'apagar' para confirmar: " ans || ans=""; \
	if [ "$$ans" = "apagar" ]; then \
		$(VENV)/bin/alembic downgrade base && $(VENV)/bin/alembic upgrade head && echo ">> schema recriado"; \
	else \
		echo ">> cancelado: nada foi apagado"; \
	fi

cleanup: check-venv ## Roda agora todas as rotinas de limpeza (cache, entregas, chaves, locks, PDFs)
	@$(PY) -m geo_analyzer.infrastructure.maintenance.cleanup
