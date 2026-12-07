# GEO Analyzer — interface unica de operacao.
# Referencia: SPEC-005 em docs/specs.md

SHELL := /bin/bash
.DEFAULT_GOAL := help

VENV        := .venv
PY          := $(VENV)/bin/python
UV          := $(shell command -v uv 2>/dev/null)
MIN_PY      := 3.12
COMPOSE     := docker compose

.PHONY: help install check-python db-up db-down db-logs migrate migration dev run worker test test-unit lint format typecheck check reset-db cleanup

help: ## Lista os alvos disponiveis
	@echo "GEO Analyzer — alvos disponiveis:"
	@echo
	@grep -hE '^[a-zA-Z_-]+:.*?## .*$$' $(MAKEFILE_LIST) \
		| awk 'BEGIN {FS = ":.*?## "}; {printf "  \033[36m%-14s\033[0m %s\n", $$1, $$2}'
	@echo
	@echo "Primeira vez:  cp .env.example .env && make install && make db-up && make migrate && make dev"

check-python: ## Verifica se existe Python >= 3.12
	@if [ -z "$(UV)" ]; then \
		v=$$(python3 -c 'import sys; print("%d.%d" % sys.version_info[:2])' 2>/dev/null || echo "0.0"); \
		ok=$$(python3 -c "import sys; print(1 if sys.version_info[:2] >= (3,12) else 0)" 2>/dev/null || echo 0); \
		if [ "$$ok" != "1" ]; then \
			echo "ERRO: Python $(MIN_PY)+ e obrigatorio. Encontrado: $$v"; \
			echo "      Instale o Python $(MIN_PY)+ ou instale o uv (https://docs.astral.sh/uv/), que baixa a versao sozinho."; \
			exit 1; \
		fi; \
	fi

install: check-python ## Cria o venv e instala as dependencias
	@if [ -n "$(UV)" ]; then \
		echo ">> uv detectado: instalando Python $(MIN_PY) e dependencias"; \
		uv venv --clear --python $(MIN_PY) $(VENV) && uv pip install --python $(VENV)/bin/python -e ".[dev]"; \
	else \
		echo ">> uv ausente: usando venv + pip"; \
		python3 -m venv $(VENV) && $(PY) -m pip install -U pip && $(PY) -m pip install -e ".[dev]"; \
	fi
	@echo ">> pronto. Proximo passo: make db-up && make migrate"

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

migrate: ## Aplica as migracoes (alembic upgrade head)
	@test -f .env || { echo "ERRO: .env ausente. Rode: cp .env.example .env"; exit 1; }
	@grep -qE '^DATABASE_URL=.+' .env || { echo "ERRO: DATABASE_URL nao definida no .env"; exit 1; }
	@$(VENV)/bin/alembic upgrade head || { \
		echo; \
		echo "ERRO: migracao falhou. Verifique se o banco esta acessivel:"; \
		echo "      make db-up     # sobe o PostgreSQL local via Docker"; \
		echo "      e confira DATABASE_URL no .env"; \
		exit 1; }

migration: ## Cria uma migracao nova: make migration m="descricao"
	@test -n "$(m)" || { echo 'ERRO: use make migration m="descricao"'; exit 1; }
	@$(VENV)/bin/alembic revision --autogenerate -m "$(m)"

dev: ## Sobe o app em modo desenvolvimento (reload, worker embutido)
	@$(VENV)/bin/uvicorn geo_analyzer.main:app --reload --host 127.0.0.1 --port 8000

run: ## Sobe o app em modo servidor (APP_HOST/APP_PORT do .env)
	@$(PY) -c "from geo_analyzer.settings import get_settings as g; s=g(); import uvicorn; uvicorn.run('geo_analyzer.main:app', host=s.APP_HOST, port=s.APP_PORT)"

worker: ## Roda o worker em processo separado
	@$(PY) -m geo_analyzer.worker

test: ## Roda todos os testes
	@$(VENV)/bin/pytest

test-unit: ## Roda so os testes unitarios (sem banco, sem rede)
	@$(VENV)/bin/pytest tests/unit

lint: ## Verifica estilo (ruff)
	@$(VENV)/bin/ruff check . && $(VENV)/bin/ruff format --check .

format: ## Formata o codigo (ruff)
	@$(VENV)/bin/ruff check --fix . && $(VENV)/bin/ruff format .

typecheck: ## Verifica tipos (mypy strict)
	@$(VENV)/bin/mypy

check: lint typecheck test ## lint + typecheck + testes

reset-db: ## APAGA e recria o schema do banco (pede confirmacao)
	@echo "ATENCAO: isso apaga TODOS os dados do banco em DATABASE_URL."
	@read -p "Digite 'apagar' para confirmar: " ans; \
	if [ "$$ans" = "apagar" ]; then \
		$(VENV)/bin/alembic downgrade base && $(VENV)/bin/alembic upgrade head && echo ">> schema recriado"; \
	else \
		echo ">> cancelado"; \
	fi

cleanup: ## Roda as rotinas de limpeza agora (implementacao: Fase 14, T-021.5)
	@echo "cleanup: sera implementado na Fase 14 (SPEC-021 / T-021.5)."
