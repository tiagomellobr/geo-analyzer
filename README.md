# GEO Analyzer

Analisador de conteúdo para **Generative Engine Optimization (GEO)**, baseado no paper
[_GEO: Generative Engine Optimization_](https://arxiv.org/abs/2311.09735) (Aggarwal et al., KDD '24).

Aplicação **self-hosted e single-user**: roda na sua máquina ou no seu servidor.
Sem login, sem contas, sem planos — você instala e roda tudo.

> **Estado:** em desenvolvimento, Fase 0 (fundação) concluída.
> Plano: [`docs/plan.md`](docs/plan.md) · Especificações: [`docs/specs.md`](docs/specs.md) · Tarefas: [`docs/tasks.md`](docs/tasks.md)
>
> Este README é a versão mínima para instalar e rodar. A documentação completa de
> instalação é a tarefa T-005.2 (Fase 5).

## Pré-requisitos

- **Python 3.12+** — ou [uv](https://docs.astral.sh/uv/), que baixa a versão certa sozinho
- **PostgreSQL 16** — ou Docker, para subir o banco com um comando

## Instalação

```bash
cp .env.example .env     # edite DATABASE_URL se não usar o banco do compose
make install             # cria .venv e instala as dependências
make db-up               # sobe o PostgreSQL via Docker (porta 5433)
make migrate             # aplica as migrações
make dev                 # http://127.0.0.1:8000
```

`make help` lista todos os alvos.

Sem `OPENROUTER_API_KEY` no `.env` o app funciona: os critérios subjetivos usam
fallback heurístico e os recursos de IA ficam desabilitados.

## Desenvolvimento

```bash
make test        # pytest
make lint        # ruff check + format --check
make typecheck   # mypy strict
make check       # os três
```

Testes de domínio e de caso de uso não tocam rede nem banco. Os que precisam de
PostgreSQL levam a marca `@pytest.mark.db` e são pulados quando o banco não está no ar.

## Expondo em um servidor

O app **não tem autenticação**. Se for publicá-lo fora da sua máquina, coloque-o atrás
de um reverse proxy com Basic Auth, VPN ou firewall, e defina `API_KEY` no `.env`
para proteger a API. Detalhes: CA-005.8 em [`docs/specs.md`](docs/specs.md).

## Licença

MIT
