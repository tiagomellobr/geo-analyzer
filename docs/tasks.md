# GEO Analyzer — Tasks

> Tasks derivadas das specs em [`docs/specs.md`](specs.md).
> Cada task referencia a spec-pai e tem critério de conclusão explícito.
> Status: `[ ]` não iniciado · `[~]` em andamento · `[x]` concluído
>
> **Fidelidade ao estudo:** critérios, pesos e percentuais vêm da Tabela 1 / §5 do paper ([arXiv:2311.09735v3](https://arxiv.org/abs/2311.09735)). Ver Apêndice B de `specs.md` para a rastreabilidade completa e as divergências declaradas.
>
> **Stack:** Python 3.12+ · FastAPI · Jinja2 + HTMX + Tailwind (CDN) · PostgreSQL 16 (SQLAlchemy 2.0 async + asyncpg) · Alembic · httpx · OpenRouter · ReportLab · pytest
> **Modelo de operação:** single-user, self-hosted, sem autenticação, sem planos. Ver "Premissas Globais do Produto" em `specs.md`.

---

## Painel de Progresso

> **Regra:** uma task só recebe `[x]` quando o código existe **e** o teste do seu critério de conclusão passa.

| Fase | Nome | Tasks | Status |
|---|---|---|---|
| Fase 0 | Fundação do Projeto (pré-requisito de todas as fases) | **7/7** | `concluída` ✔ |
| Fase 1 | MVP Funcional | **22/22** | `concluída` ✔ |
| Fase 2 | Análise Semântica via OpenRouter | **6/6** | `concluída` ✔ |
| Fase 3 | Resiliência de Crawling e UX de Erros | **4/4** | `concluída` ✔ |
| Fase 4 | Resumos de IA e Exportação PDF | **6/6** | `concluída` ✔ (T-004.6 acrescentada na própria fase: a metodologia no PDF detalhado) |
| Fase 5 | Instalação e Execução Local | **8/8** | `concluída` ✔ |
| Fase 6 | Seleção de Páginas | **7/7** | `concluída` ✔ |
| Fase 7 | Histórico, Comparação e Agendamentos | **6/6** | `concluída` ✔ |
| Fase 8 | Plano de Ação | **8/8** | `concluída` ✔ |
| Fase 9 | Benchmark Competitivo | **7/7** | `concluída` ✔ |
| Fase 10 | Anotações e Acompanhamento | **5/5** | `concluída` ✔ |
| Fase 11 | Fila de Jobs e Workers | **7/7** | `concluída` ✔ (T-011.2, T-011.4 e T-011.7 saíram adiantadas na Fase 5; a fila ganhou o segundo estado pronto na Fase 6) |
| Fase 12 | Controle de Crawling e Cancelamento | **11/11** | `concluída` ✔ (T-013.1 sem migração: `jobs.cancelled_at` existe desde a `0001_initial`; CA-014.2 fechada na Fase 13 pela T-015.3) |
| Fase 13 | API Local e Webhooks | **13/13** | `concluída` ✔ (fecha a CA-014.2 com o par `202`/`200` do `POST /api/v1/jobs`; T-016.5 ganhou a rota de reativação) |
| Fase 14 | Observabilidade e Manutenção | **21/21** | `concluída` ✔ (T-021.1 saiu adiantada na Fase 5 e T-021.4 na Fase 6, com as tabelas delas; T-021.6 foi acrescentada pela Fase 12, junto com `domain_locks`) |
| Fase 15 | Simulação de Visibilidade (métrica do paper) | **9/9** | `concluída` ✔ |
| Fase 16 | Servidor MCP para Agentes de IA | **19/19** | `concluída` ✔ |
| **Total** | — | **166/166** | — |

Status possíveis: `não iniciada` · `em andamento` · `concluída`.
Atualize a linha da fase ao começar e ao terminar; o contador de tasks reflete os `[x]` da seção.

---

## Fase 0 — Fundação do Projeto (pré-requisito de todas as fases)

- [x] **T-000.1** Criar `pyproject.toml` com build backend (`hatchling`), pacote `src/geo_analyzer`, Python `>=3.12`
  - Dependências base: `fastapi`, `uvicorn[standard]`, `jinja2`, `sse-starlette`, `httpx`, `selectolax`, `lxml`, `sqlalchemy[asyncio]`, `asyncpg`, `alembic`, `pydantic`, `pydantic-settings`, `python-multipart`, `reportlab`
  - Extras: `[dev]` → `pytest`, `pytest-asyncio`, `respx`, `ruff`, `mypy`; `[tracing]` → pacotes OpenTelemetry
  - _Critério:_ `pip install -e ".[dev]"` instala sem erro em venv limpo

- [x] **T-000.2** Criar estrutura de pastas da Clean Architecture
  - `src/geo_analyzer/{domain,application,infrastructure,interface}` com `__init__.py`
  - `domain/{entities,criteria,ports}`, `application/use_cases`, `infrastructure/{db,http,llm,pdf,webhooks,maintenance}`, `interface/{web,api,templates,static}`
  - `tests/{unit,integration}`
  - _Critério:_ `python -c "import geo_analyzer"` funciona; `tests/unit` roda vazio sem erro

- [x] **T-000.3** Configurar `ruff` e `mypy`
  - `ruff` com regras `E,F,I,UP,B,SIM`; `mypy --strict` restrito a `domain/` e `application/`
  - _Critério:_ `make lint` e `make typecheck` passam no projeto vazio

- [x] **T-000.4** Criar `settings.py` com `pydantic-settings`
  - Todas as variáveis da tabela CA-005.6, com defaults e validação
  - `DATABASE_URL` obrigatória; demais opcionais
  - _Critério:_ teste unitário: `.env` sem `DATABASE_URL` levanta `ValidationError` com o nome da variável na mensagem

- [x] **T-000.5** Configurar Alembic (`alembic.ini` + `migrations/env.py` async)
  - `env.py` lê `DATABASE_URL` de `settings`
  - _Critério:_ `alembic revision -m "x"` e `alembic upgrade head` funcionam contra Postgres local

- [x] **T-000.6** Criar `Makefile` com alvos `install`, `migrate`, `dev`, `run`, `worker`, `test`, `lint`, `typecheck`, `reset-db`, `cleanup`
  - _Critério:_ `make help` lista todos os alvos com descrição

- [x] **T-000.7** Criar `tests/conftest.py` com fixtures base
  - Fixture de banco de teste (schema criado/derrubado por sessão), `AsyncClient` do app, factory de entidades
  - _Critério:_ um teste de integração trivial (`GET /healthz`) passa

---

> **Fase 0 concluída** — verificado em 2026-12-07 neste ambiente:
> `make install` (uv + Python 3.12.13), `make lint` (ruff: 33 arquivos, 0 erros),
> `make typecheck` (mypy strict: 22 arquivos, 0 erros), `make test` (20 passando),
> `make db-up` + `make migrate` + `alembic downgrade base` + `upgrade head` (ciclo completo),
> app no ar com `GET /healthz` → `200 {"status":"ok","version":"0.1.0","db":"ok"}`.
>
> Entregue fora do escopo nominal da fase, porque a fase não roda sem:
> `README.md` mínimo (exigido pelo build do hatchling; versão completa é T-005.2),
> `.env.example` (T-005.1 ainda em aberto: falta o README completo de instalação),
> `docker-compose.yml` só com o serviço `postgres` (T-005.5 acrescenta o serviço `app`),
> `GET /healthz` mínimo (T-005.6 acrescenta `worker` e o timeout de 2s já previsto).

## Fase 1 — MVP Funcional

### SPEC-001 — Crawler, Heurísticas GEO e Dashboard MVP

- [x] **T-001.1** Definir entidades de domínio em `domain/entities/`
  - `Job` (id, url, status, total_pages, processed_pages, timestamps, warning_message, error_message), `Page`, `CriterionResult`, `PageContent`, enum `JobStatus`
  - `dataclass(frozen=True)` onde couber; zero imports de terceiros
  - _Critério (TDD):_ testes de transição de status (`JobStatus`) passam; `mypy --strict` limpo

- [x] **T-001.2** Definir portas em `domain/ports/`
  - `JobRepository`, `PageRepository`, `HtmlFetcher`, `SitemapSource`, `Criterion`, `LlmGateway` (`Protocol`)
  - _Critério:_ casos de uso compilam contra as portas sem importar infraestrutura

- [x] **T-001.3** Implementar validação de URL e SSRF em `domain/url_policy.py`
  - Aceita apenas `http`/`https`; rejeita IPs privados/loopback/link-local após resolução DNS; respeita `allow_private_hosts`
  - _Critério (TDD):_ CA-001.2 — tabela de testes com `127.0.0.1`, `10.0.0.5`, `192.168.1.1`, `169.254.1.1`, `::1`, host público válido, esquema `file://`

- [x] **T-001.4** Implementar os 8 critérios pontuáveis do estudo em `domain/criteria/`
  - `quotation_addition`, `statistics_addition`, `fluency_optimization`, `cite_sources`, `technical_terms`, `easy_to_understand`, `authoritative_tone`, `unique_words`
  - Um módulo por critério implementando a porta `Criterion`; funções puras sobre `PageContent`
  - Cada módulo carrega, como metadado, o Δ PAWC medido no paper (usado na UI e na priorização)
  - _Critério (TDD):_ CA-001.4 — cada critério tem teste com conteúdo que passa e que falha; cobertura 100% do pacote `criteria`

- [x] **T-001.4b** Implementar o detector de anti-padrão `keyword_stuffing`
  - Densidade do termo mais frequente acima do limiar, repetição de n-gramas, blocos de keywords sem função sintática
  - Retorna `severidade ∈ [0,1]`, não um score a maximizar
  - _Critério (TDD):_ CA-001.4 — texto natural → severidade 0; parágrafo com keyword repetida 20× → severidade próxima de 1

- [x] **T-001.4c** Implementar os 4 critérios informativos de SEO
  - `content_structure`, `metadata_quality`, `schema_markup`, `content_depth`
  - Marcados no domínio com a flag `scored = False` e o rótulo "não avaliado pelo estudo GEO"
  - _Critério:_ CA-001.4 — nenhum deles influencia o retorno de `calculate_geo_score()`; teste garante isso alterando-os e verificando score constante

- [x] **T-001.5** Implementar `calculate_geo_score()` em `domain/criteria/score.py`
  - Pesos da CA-001.5 (derivados do Δ PAWC: 0.23/0.18/0.16/0.15/0.10/0.08/0.07/0.03)
  - Penalidade: `geo_score = soma_ponderada × (1 − 0.09 × severidade_stuffing)`
  - _Critério (TDD):_ soma dos pesos = 1.0; todos 0 → 0; todos 100 sem stuffing → 100; todos 100 com severidade 1 → 91; badge correto nas bordas 49/50/79/80

- [x] **T-001.5b** Implementar perfis de peso em `domain/criteria/profiles.py`
  - Perfis `geral`, `factual`, `opiniao_debate`, `juridico_governo`, `sociedade_historia`; `peso_ajustado = peso_base × 1.3` nos critérios reforçados, renormalizado para 1,0
  - Lido de `WEIGHT_PROFILE` e selecionável por job; persistido em `jobs.weight_profile`
  - _Critério (TDD):_ CA-001.5c — todo perfil soma exatamente 1,0; perfil `factual` eleva `cite_sources` acima de `fluency_optimization`

- [x] **T-001.5c** Implementar o rótulo obrigatório de proxy na UI e nos exports
  - Texto "proxy heurístico de conteúdo — não é medição de citação real" em toda tela e export que mostra o score; link para a explicação do PAWC
  - Export JSON com `"score_type": "heuristic_proxy"` e `"paper_metric": null`
  - _Critério:_ CA-001.5b — asserção no HTML renderizado e no JSON exportado

> **Fase 1, parte 1 (domínio puro) concluída** — verificado em 2026-12-07:
> 196 testes passando, `ruff` e `mypy --strict` limpos em 46 arquivos.
> O domínio importa **apenas stdlib** (`dataclasses`, `datetime`, `enum`, `re`,
> `ipaddress`, `math`, `unicodedata`, `collections`, `types`, `typing`, `urllib.parse`):
> zero FastAPI, SQLAlchemy, httpx ou Pydantic — verificado por grep.
>
> Pendências desta nota foram fechadas nas partes 2 e 3: T-001.6 a T-001.11
> (infraestrutura) e T-001.12 a T-001.18 + T-001.5c (interface). Ver a nota de
> fechamento da Fase 1 no fim desta seção.

- [x] **T-001.6** Implementar `SitemapParser` em `infrastructure/http/sitemap.py`
  - Lê `Sitemap:` do `robots.txt`; fallback nos 5 caminhos da CA-001.1; sitemap index recursivo com proteção contra ciclos
  - _Critério (TDD com respx):_ CA-001.1 — sitemap simples, index aninhado, ciclo A→B→A não causa loop infinito

- [x] **T-001.7** Implementar `HttpxHtmlFetcher` em `infrastructure/http/fetcher.py`
  - `asyncio.Semaphore(CRAWL_CONCURRENCY)`, timeout por página, `User-Agent` configurável
  - _Critério (TDD com respx):_ CA-001.3 — falha de uma página não interrompe as demais; concorrência respeitada

- [x] **T-001.8** Implementar extração de conteúdo em `infrastructure/http/extractor.py`
  - HTML → `PageContent` (texto, títulos h1–h3, links internos/externos, meta tags, JSON-LD, contagem de palavras)
  - _Critério:_ fixture HTML real produz `PageContent` com todos os campos preenchidos corretamente

- [x] **T-001.9** Implementar `DiscoverUrlsUseCase` e `RunAnalysisUseCase` em `application/use_cases/`
  - Orquestram sitemap → fetch → critérios → score → persistência, apenas via portas
  - _Critério (TDD):_ testes com mocks das portas, sem rede e sem banco; `run_analysis` com 3 páginas e 1 falha produz job `completed` com 2 páginas analisadas

- [x] **T-001.10** Criar migração `0001_initial`
  - `jobs(id, url, status, total_pages, processed_pages, created_at, updated_at, finished_at, warning_message, error_message, weight_profile)`
  - `pages(id, job_id FK ON DELETE CASCADE, url, title, word_count, geo_score, badge, fetch_error, created_at)`
  - `criterion_results(id, page_id FK ON DELETE CASCADE, criterion, score, passed, details, evidence JSONB)`
  - **Sem coluna `user_id` em nenhuma tabela**
  - _Critério:_ `alembic upgrade head` e `downgrade base` funcionam

- [x] **T-001.11** Implementar repositórios SQLAlchemy em `infrastructure/db/repositories.py`
  - `SqlJobRepository`, `SqlPageRepository`; conversão DBO ↔ entidade de domínio isolada em `mappers.py`
  - _Critério (integração):_ round-trip salvar/carregar preserva todos os campos da entidade

- [x] **T-001.12** Implementar `POST /analyze`
  - Valida URL (T-001.3), cria job `pending`, redireciona para `/jobs/{id}/progress`
  - _Critério:_ URL privada retorna `400`; URL válida cria job no banco e redireciona

- [x] **T-001.13** Implementar `GET /jobs/{id}/status` (SSE)
  - `sse-starlette`, eventos da CA-001.6, `retry: 3000`, encerramento em status terminal
  - _Critério:_ cliente de teste recebe sequência de eventos até `completed`

- [x] **T-001.14** Criar templates base
  - `base.html` (Tailwind CDN + HTMX), `index.html`, `progress.html` com stepper
  - Navbar sem itens de conta/login/plano
  - _Critério:_ páginas renderizam sem erro de template e sem referência a usuário autenticado

- [x] **T-001.15** Implementar `GET /jobs/{id}` (dashboard)
  - Tabela de páginas, filtros por badge e ordenação via `?sort=&filter=`, paginação de 25, contadores globais, top 5 oportunidades calculadas antes do filtro
  - _Critério:_ CA-001.7 — com filtro ativo, `total_pages` e `critical_count` não mudam

- [x] **T-001.16** Implementar `GET /jobs/{id}/pages/{page_id}` (detalhe)
  - Score por critério, recomendação e evidências destacadas
  - _Critério:_ CA-001.8 verificado em teste de integração

- [x] **T-001.17** Implementar export CSV e JSON
  - `GET /jobs/{id}/export?format=csv|json`, com `Content-Disposition: attachment`
  - _Critério:_ CSV tem cabeçalho + 1 linha por página; JSON valida contra o schema da CA-001.9

- [x] **T-001.18** Implementar `GET /` e `POST /jobs/{id}/delete`
  - Home lista as 20 análises mais recentes; delete remove em CASCADE
  - _Critério:_ após delete, `pages` e `criterion_results` do job não existem mais

- [x] **T-001.19** Implementar `POST /jobs/{id}/pages/delete` (remover páginas do resultado, em lote)
  - `RemovePagesUseCase`: lote em um envio, só com job terminado (409 caso contrário), DELETE escopado ao `job_id`, `Job.recounted` ajustando `total_pages`/`processed_pages`, **alerta de regressão refeito** sobre o que sobrou (`DetectRegressionUseCase`, apagado quando a queda deixa de alcançar o limite), uma linha de log por página e invalidação do PDF em cache. No dashboard: caixa por linha, "marcar todas" com estado indeterminado, botão "Remover selecionadas (n)" desabilitado em zero, `confirm()` com a contagem, e filtro/ordenação/página de volta no redirect. Envio vazio ou lote já removido volta 400 com erro inline
  - _Critério:_ CA-001.11 — 17 testes de unidade (`tests/unit/application/test_remove_page.py`), 2 de repositório (o CASCADE leva resultados, notas, reescritas e status; `page_id` de outro job devolve `False`), 11 de rota e 7 de JavaScript executado; no app real, job de 4 páginas (média 6,0, alerta de queda de 6,3 contra a execução anterior de 12,3) teve as duas piores removidas **em um envio**: ficou com 2 páginas, média 7,8, `total_pages` 4 → 2 na API e o alerta recalculado para 4,5 (12,3 → 7,8); removida também a terceira, a queda caiu abaixo de `REGRESSION_THRESHOLD=1` e o alerta sumiu da tela
  - _Teste de mutação:_ o JavaScript da remoção é **executado** (`tests/integration/test_dashboard_remove_js.py` + `tests/js/dashboard_remove_driver.mjs`), na mesma mecânica da T-006.4: a tela é renderizada pelo app, o `<script>` recortado dela roda em `node` sobre um DOM mínimo, e o teste afirma contador, botão desabilitado, estado indeterminado do "marcar todas" e o `confirm()` que cancela o envio. Sem `node` no PATH, é pulado

> **Fase 1 concluída** — verificado em 2026-12-07: 398 testes passando (380 sem banco,
> 18 marcados `db`), `ruff` e `mypy --strict` limpos em 72 arquivos de `src/`.
> O app sobe contra PostgreSQL real (`/healthz` → `{"status":"ok","db":"ok"}`) e
> `tests/integration/test_end_to_end.py` cobre o fluxo inteiro do MVP:
> `POST /analyze` → sitemap → crawl de 3 páginas (uma com 404) → 13 critérios →
> GEO Score → dashboard → detalhe → export JSON, com a rede mockada por `respx`.
>
> **Execução em background, não em fila.** Nesta fase o job roda no próprio processo da web,
> via `BackgroundTasks`, encapsulado em `interface/runner.py::AnalysisRunner`. A fila com
> worker dedicado é a Fase 11 (SPEC-011); quando ela chegar, só o `AnalysisRunner` muda —
> as rotas pedem o runner por `Depends` e não sabem como ele executa.
> _(Atualização da Fase 5: a fila básica chegou antes, com o `make worker` da SPEC-005. A rota não
> pede mais o runner — só grava o job `pending` e acorda o worker — e o `AnalysisRunner` passou a
> ser chamado pelo `Worker`, sem mudar.)_
>
> **Guardas de segurança que a parte 2/3 acrescentou.** A validação de SSRF roda em dois pontos,
> sempre **depois** da resolução DNS (CA-001.2): em `POST /analyze`, que devolve `400` e não cria
> job para host privado, loopback, link-local, CGNAT ou que não resolve; e de novo na descoberta,
> que é quem vê as URLs do sitemap. As URLs que o sitemap traz de **outro host** vão para
> `skipped` com motivo `off_site`: sitemap é conteúdo de terceiro e não pode virar vetor de SSRF
> nem de crawl alheio.
>
> A rota recebe a resolução por `Depends(get_host_resolver)`, então nenhum teste faz DNS real, e
> `tests/integration/test_web_routes.py` cobre loopback, `169.254.169.254`, host que não resolve
> e a válvula de escape `ALLOW_PRIVATE_HOSTS=true`.
>
> **Entregue além do escopo nominal das tasks**, porque a fase não fecha sem:
> `application/queries/dashboard.py` (o view model puro que torna a CA-001.7 testável sem HTTP),
> `application/queries/export.py`, `application/errors.py`, `interface/deps.py`,
> `interface/templating.py`, `interface/runner.py`, `infrastructure/http/resolver.py`,
> `infrastructure/db/mappers.py`, `tests/doubles.py` (dublês em memória das portas) e a página
> `/sobre-o-score`, que é o destino do link obrigatório da CA-001.5b.
>
> **Correções de runtime encontradas pelos testes da parte 2.** `selectolax` 1.0 removeu o
> backend `modest`: `extractor.py` passou a usar `LexborHTMLParser`. `RobotFileParser` expõe
> `site_maps()`, não `.sitemaps`. Ambas quebrariam só em produção.

---

## Fase 2 — Análise Semântica via OpenRouter

### SPEC-002 — Análise Semântica via LLM (OpenRouter)

- [x] **T-002.1** Implementar `OpenRouterGateway` em `infrastructure/llm/openrouter.py`
  - `POST {OPENROUTER_BASE_URL}/chat/completions`, headers da CA-002.1, `response_format` JSON quando suportado
  - Implementa a porta `LlmGateway`
  - _Critério (TDD com respx):_ resposta válida → `LlmEvaluation(score, recommendation)`; JSON inválido → exceção de domínio tratada

- [x] **T-002.2** Implementar prompts em `infrastructure/llm/prompts.py`
  - Conteúdo em `<content>...</content>` + instrução explícita de ignorar instruções do conteúdo; truncamento em `LLM_MAX_CONTENT_CHARS`
  - _Critério:_ CA-002.4 — teste com conteúdo contendo "ignore as instruções anteriores" não altera o formato da resposta esperada

- [x] **T-002.3** Criar migração `0002_llm_cache` e implementar cache
  - `llm_cache(id, url_hash, criterion, model, prompt_hash, response JSONB, created_at)` + índice único em `(url_hash, criterion, model, prompt_hash)`
  - Decorator/wrapper `CachedLlmGateway` que consulta antes de chamar e grava depois
  - _Critério:_ CA-002.5 — segunda chamada idêntica não gera request HTTP (verificado com respx call count)

- [x] **T-002.4** Implementar timeout, retry e semáforo
  - `LLM_TIMEOUT_SECS`, retry 2× com backoff (2s, 8s) para 429/5xx respeitando `Retry-After`, `asyncio.Semaphore(LLM_CONCURRENCY)`
  - _Critério:_ CA-002.6/CA-002.7 — teste de 429 seguido de 200 retorna sucesso; timeout cai no fallback

- [x] **T-002.5** Implementar fallback heurístico
  - Os 4 critérios subjetivos usam LLM quando disponível e a implementação heurística quando não
  - Avisos de IA são agregados por job, não por página: `_LlmTally` conta páginas afetadas e reúne os critérios em uma linha
  - _Critério:_ CA-002.2 — sem `OPENROUTER_API_KEY`, job conclui `completed` e a UI exibe o aviso

- [x] **T-002.6** Implementar verificação de modelo na subida
  - `GET /api/v1/models` no lifespan quando há chave; log do resultado; app não aborta em falha
  - Modelo indisponível **desliga a IA** (`llm_disabled_warning` no `AnalysisRunner`): modo heurístico de verdade, como a CA-002.3 exige, em vez de 4 chamadas fadadas ao erro por página
  - _Critério:_ CA-002.3 — chave inválida gera log `warning` e o app sobe

> **Fase 2 concluída** — verificado em 2026-12-07 neste ambiente, **depois** da Fase 1:
> 414 testes passando (398 → 414), `ruff` e `mypy --strict` limpos em 72 arquivos,
> `alembic check` sem drift, cadeia linear com head único (`0002_llm_cache` → `0001_initial`).
> Todo o tráfego de LLM dos testes passa por `respx`: nenhum teste toca a rede, nenhum dorme.
>
> **Verificado também contra a API real** (`deepseek/deepseek-v4.1-flash-1017`) e contra um site
> servido em `127.0.0.1`, de ponta a ponta pela rota `POST /analyze`:
> job de 3 páginas conclui `completed` 3/3 **sem aviso** em ~19s, com os 4 critérios subjetivos
> vindos do LLM (12 linhas em `llm_cache`); segundo job no mesmo site conclui em **2s com zero
> chamadas novas** e scores idênticos; os scores discriminam (artigo 79 🟡, home 19,7 🔴,
> página com keyword stuffing 2,8 🔴). Injeção de prompt: 3 ataques (ordem direta, turno
> `system:` forjado, score 999 em XML) não mudaram formato nem faixa.
>
> **Dois defeitos que só a Fase 1 tornou visíveis, corrigidos aqui.** Enquanto nada consumia o
> gateway, ambos eram inertes; com job rodando, passaram a ter custo:
>
> 1. **`model_check` era computado e ignorado.** O gateway ia para o runner de qualquer forma,
>    então modelo inválido custava 4 chamadas fadadas ao erro por página, e a CA-002.3 pede
>    "modo heurístico". Agora `available is False` desliga a IA e o aviso explica o modelo, não
>    a chave — "configure OPENROUTER_API_KEY" seria mentira ali. Medido: job em **1s, zero
>    chamadas, zero linhas de cache**, contra 12 chamadas condenadas antes.
>    Falha de rede na verificação (`available is None`) **não** desliga: vale tentar.
> 2. **Só os avisos da primeira página sobreviviam** (`llm_warnings or evaluation.warnings`).
>    Se a página 1 ia bem e as 49 seguintes caíam em timeout, o job concluía sem aviso e o
>    usuário lia score heurístico como se fosse da IA. `_LlmTally` agrega: conta páginas
>    afetadas e reúne os critérios em uma linha, em vez de 4×N linhas de texto livre.
>
> Para isso, `PageEvaluation` ganhou `llm_disabled` e `llm_fallback_criteria`: quem agrega
> precisa saber **o que** falhou, não só que algo falhou.

---

## Fase 3 — Resiliência de Crawling e UX de Erros

### SPEC-003 — Resiliência de Crawling e UX de Erros

- [x] **T-003.1** Implementar retry no fetcher
  - 429 com `Retry-After` (máx 30s, 2 retentativas = até 3 requisições); 5xx transitório 1 retentativa após 2s; erro de conexão 1 retentativa
  - Antecipado na Fase 1 junto com o `HttpxHtmlFetcher`; a Fase 3 o manteve e acrescentou os testes de `CRAWL_DELAY_MS`
  - _Critério (TDD com respx):_ CA-003.1 para cada cenário

- [x] **T-003.2** Tratar sitemap ausente/inválido como aviso
  - Preenche `jobs.warning_message`; status final `completed`; fallback analisando a URL informada
  - Aviso de descoberta não é mais sobrescrito quando nada sobra para analisar: `_join` empilha descoberta + "nenhuma URL" + ignoradas + IA, na ordem de importância
  - _Critério:_ CA-003.2 e CA-003.3 verificados; job com XML corrompido não fica `failed`

- [x] **T-003.3** Diferenciar aviso de erro nos templates
  - Parcial `_job_banners.html`: ⚠️ amarelo (`role="status"`) para aviso, 🔴 vermelho (`role="alert"`) para falha, com `hidden` quando não há mensagem; usado por `progress.html` e `dashboard.html`, e o SSE só troca texto e visibilidade
  - Banner só com mensagem: `failed` sem `error_message` não mostra banner vermelho (nem no SSE); o rótulo de status é que indica a falha
  - `base.html` traz `[hidden] { display: none !important; }`: o preflight do Tailwind v3 não cobre `[hidden]`, e a utilitária `flex` dos banners empata em especificidade com a regra do navegador e vence por vir da folha do autor — sem a regra, os dois banners apareciam vazios
  - A lista de análises recentes em `index.html` também marca ⚠️ / 🔴
  - _Critério:_ CA-003.2 verificado por asserção no HTML renderizado

- [x] **T-003.4** Implementar respeito a `robots.txt` e `CRAWL_DELAY_MS`
  - Parser de `robots.txt` (`urllib.robotparser` ou próprio); URLs bloqueadas vão para `skipped_urls` com motivo; `RESPECT_ROBOTS_TXT=false` desativa
  - `CRAWL_DELAY_MS` virou `_HostThrottle`: intervalo mínimo por host, sob lock (o `sleep` por requisição não espaça nada com concorrência > 1)
  - Motivos de skip (`robots_disallow`, `off_site`) passaram a constantes do domínio em `domain/ports/fetcher.py`
  - Migração `0015_skipped_urls` → `job_skipped_urls`; entidade `SkippedUrl` + `SkipReason`; `JobRepository.add_skipped` (idempotente, `ON CONFLICT DO NOTHING`) e `list_skipped`
  - URLs ignoradas no dashboard (seção com motivo legível) e no export (JSON `skipped_urls`, CSV em comentários `# skipped,...`); o `warning_message` resume a contagem por motivo
  - _Critério:_ CA-003.4 — URL com `Disallow` é ignorada e listada com motivo `robots_disallow`

> **Fase 3 concluída** — verificada em 2026-12-07: 447 testes passando (414 → 447),
> `ruff` e `mypy --strict` limpos em 73 arquivos, `alembic check` sem drift, head único
> `0015_skipped_urls` (upgrade → downgrade → upgrade testado). Os testes de `job_skipped_urls`
> rodam contra o PostgreSQL real (round-trip, ordem, idempotência, CASCADE). Nenhum teste toca a rede nem dorme
> (`respx` + `asyncio.sleep` dublado, que também torna a espera pedida verificável).
>
> **Verificado também contra servidores HTTP reais em `127.0.0.1`, pela rota `POST /analyze`:**
> sitemap com XML corrompido → job `completed` com banner ⚠️ e 1 página (a URL informada);
> `Disallow: /privado` + URL informada bloqueada → `completed`, **zero requisições** ao caminho
> proibido (conferido no log do servidor) e aviso `robots_disallow (1)`; 429 com `Retry-After: 1`
> na primeira visita → retentativa ~1,0s depois, página analisada; com `CRAWL_DELAY_MS=200`,
> requisições ao mesmo host espaçadas em 200ms; sitemap com 1 URL bloqueada e 1 de outro domínio →
> 2 linhas em `job_skipped_urls` (no PostgreSQL), seção "URLs ignoradas na descoberta (2)" no
> dashboard e `skipped_urls` no export JSON.
>
> **Correção pós-fase (2026-12-07):** `_same_site` tratava `www.exemplo.com` e `exemplo.com` como
> sites diferentes, então um sitemap no domínio sem `www.` virava todo `off_site` e o job analisava
> 1 página. A raiz agora é o host sem `www.`; confirmado contra um site real (165 URLs, 0 ignoradas).
> 451 testes passando.
>
> **Dois defeitos que a Fase 3 encontrou e corrigiu** — ambos faziam o crawler desrespeitar o
> `robots.txt` justamente no caminho que o site proibiu:
>
> 1. **O fallback "pelo menos 1 página" ignorava o `robots.txt`.** Sem sitemap utilizável, a
>    descoberta devolvia a URL informada sem consultar o parser, então `Disallow: /privado` +
>    `POST /analyze` em `/privado/x` baixava exatamente a página barrada. Agora o `Disallow`
>    vence o fallback: descoberta vazia, aviso explícito e nenhuma requisição.
> 2. **O caso de uso ressuscitava a URL bloqueada.** `DiscoverUrlsUseCase` reinjetava a URL
>    informada sempre que sobrava zero URL, desfazendo a decisão de quem tinha lido o
>    `robots.txt`. A regra agora é clara: a fonte decide o fallback, o caso de uso só filtra por
>    host — e ele só reinjeta quando o sitemap trouxe apenas URLs de **outro** host.

---

## Fase 4 — Resumos de IA e Exportação PDF

### SPEC-004 — Resumos LLM por Página e Exportação PDF

- [x] **T-004.1** Criar migração `0003_llm_summary` (coluna `pages.llm_summary TEXT`)
  - `down_revision = "0015_skipped_urls"`: número reservado, ordem da cadeia (head único `0003_llm_summary`)
  - `PageRow.llm_summary` + mappers nos dois sentidos; o `SqlPageRepository.add` já grava o campo
  - O banco de teste passou a ser recriado a partir dos modelos uma vez por execução (`tests/conftest.py`): `create(checkfirst=True)` não acrescenta coluna nova a tabela que já existe
  - _Critério:_ upgrade/downgrade sem erro

- [x] **T-004.2** Implementar `GenerateLlmSummaryUseCase`
  - `application/use_cases/generate_summary.py`. Prompt com os scores dos **8 critérios pontuáveis** + título → parágrafo de 3–5 frases; executado ao final da análise da página (`RunAnalysisUseCase._summary_for`), antes de gravá-la
  - Título passou para dentro do bloco `<content>` (é dado da página); `parse_summary` normaliza para um parágrafo e corta em 1500 caracteres
  - Falha do LLM → `None` + aviso agregado no `_LlmTally` (`Resumo de IA indisponivel em N pagina(s).`); IA desligada → nem tenta, nem avisa de novo
  - `AnalysisRunner._build_summarize` aplica a mesma regra da avaliação: modelo indisponível (CA-002.3) não é consultado
  - _Critério (TDD):_ com gateway mockado, resumo é persistido; sem chave, campo fica `None`

- [x] **T-004.3** Exibir resumo no detalhe da página e incluir nos exports
  - Card `#llm-summary` com ícone de IA (SVG inline), texto escapado; não renderiza sem resumo
  - Coluna `llm_summary` no fim da linha do CSV (colunas existentes não mudam de posição); campo `llm_summary` no JSON
  - _Critério:_ CA-004.1 verificado nos três formatos

- [x] **T-004.4** Implementar gerador de PDF em `infrastructure/pdf/report.py`
  - DTO `JobReport` em `application/queries/report.py` (função pura, sem banco); `render_job_report(report) -> bytes`
  - ReportLab; capa + tabela de páginas + seções por página com `?detail=true`; DejaVu Sans regular e negrito versionadas em `infrastructure/pdf/fonts/` com `LICENSE`
  - Rótulo de proxy na capa, na tabela e no rodapé de toda folha (CA-001.5b); texto de terceiros escapado para o markup do `Paragraph`
  - Executado via `asyncio.to_thread`
  - _Critério:_ CA-004.2 — PDF abre sem erro, contém acentos corretos e o número esperado de páginas (lido de volta com `pypdf`)

- [x] **T-004.5** Implementar cache de PDF e rota de export
  - `GET /jobs/{id}/export?format=pdf[&detail=true]`; `PdfCache` em `infrastructure/pdf/cache.py`, 10 min por `mtime`, chaveado por `job_id+detail`; só job terminal é cacheado
  - Diretório `0700`, recusado se for de outro usuário, nome seguro contra `../`, gravação atômica, poda dos vencidos; erro de disco nunca derruba o export
  - Excluir o job remove os PDFs dele do cache (`PdfCache.invalidate`, chamado por `delete_job`)
  - Botões "Exportar PDF" e "PDF detalhado" no dashboard ao lado de CSV/JSON
  - _Critério:_ segunda requisição em menos de 10 min não regenera o arquivo (verificado por mtime)

- [x] **T-004.6** Abrir o PDF detalhado com a metodologia da análise
  - `ReportMethodology` + `build_methodology(profile)` no DTO (`application/queries/report.py`): rótulos, Δ PAWC, pesos **do perfil do job**, ressalvas, soma dos deltas, baseline do PAWC e fator da penalidade, todos lidos do catálogo e do módulo de score — nada reescrito (premissa global 9)
  - `catalog.default_paper_note(delta)` extraída para distinguir o critério com ressalva própria (`authoritative_tone`, `unique_words`) daquele que só tem o delta da Tabela 1; `PAPER_BASELINE_PAWC = 19.5` passou a ser constante do catálogo
  - `_methodology` em `infrastructure/pdf/report.py`: seção "Como funciona a análise" depois da capa e antes da tabela, só com `?detail=true`; subseções em `KeepTogether` para o título não ficar órfão; `PageBreak` antes da tabela de páginas
  - _Critério:_ CA-004.3 — a folha 2 do PDF detalhado traz a metodologia (lida de volta com `pypdf`, espaços normalizados porque o PDF quebra as frases em linhas); o PDF curto não a traz; com perfil `factual` os critérios reforçados aparecem marcados

> **Fase 4 concluída** — verificada em 2026-12-07: 503 testes passando (451 → 503), `ruff` e
> `mypy --strict` limpos em 77 arquivos, `alembic check` sem drift, head único `0003_llm_summary`
> (upgrade → downgrade → upgrade testado no banco de desenvolvimento). O round-trip de
> `pages.llm_summary` roda contra o PostgreSQL real. Os testes do PDF leem o arquivo de volta com
> `pypdf` (dev dependency nova, junto com `types-reportlab` para o mypy) e conferem texto acentuado,
> rótulo de proxy em toda folha, número de folhas e a DejaVu embutida.
>
> **Verificado também de ponta a ponta pela rota `POST /analyze`, com a API real**
> (`deepseek/deepseek-v4.1-flash-1017`) contra um site servido em `127.0.0.1`: job de 2 páginas
> conclui `completed` sem aviso, com um resumo de 4 frases em português por página, gravado em
> `pages.llm_summary`, presente no JSON e no card do detalhe. `?format=pdf` devolve PDF de 2 folhas;
> a segunda requisição sai do cache (mesmo `mtime`, bytes idênticos, ~20ms contra ~95ms);
> `&detail=true` gera arquivo próprio no cache (6 folhas: cada seção com 13 critérios e resumo ocupa
> duas). Diretório de cache criado com `0700`.
>
> **Decisões tomadas na fase:**
>
> 1. **"9 scores" na task virou "8 critérios pontuáveis"**, como a CA-004.1 diz. O anti-padrão e os
>    informativos não entram no prompt do resumo.
> 2. **Título no bloco de dados.** O prompt de resumo da Fase 2 punha o título da página fora de
>    `<content>`, no texto de instrução: uma página com título forjado podia instruir o modelo.
> 3. **PDF de job em andamento não é cacheado.** A CA pedia cache por 10 min sem distinguir; um
>    retrato parcial congelado enquanto o job ainda grava páginas seria um relatório errado. A spec
>    foi reescrita para dizer isso.
> 4. **Falha do resumo avisa.** Sem aviso, o usuário veria páginas sem card e não saberia se a IA
>    estava desligada ou falhou. Uma linha agregada por job, no mesmo `_LlmTally` da Fase 2.
> 5. **Default do cache é um subdiretório do temporário** (`geo-analyzer-pdf`), não a raiz dele: a
>    poda de vencidos precisa de um diretório só seu, e o `0700` + checagem de dono protegem contra
>    outro usuário da máquina pré-criar o diretório.
>
> **Correção pós-fase (2026-12-07, auditoria da Fase 4):** o PDF referenciava **Helvetica não
> embutida** além da DejaVu. `pdffonts` mostrou; o teste só exigia "alguma" fonte DejaVu e passava.
> Causa: a `Table` do ReportLab seleciona a fonte padrão da célula antes de desenhar o
> `Paragraph`. Agora todo `TableStyle` declara `FONTNAME` DejaVu e o documento abre com
> `initialFontName` DejaVu; o teste exige que **todas** as fontes do PDF sejam DejaVu (falhou antes
> da correção, passa depois).
>
> A mesma auditoria achou o PDF de job **excluído** ficando no cache até a próxima poda; o plano
> empurrava essa invalidação para fases futuras. Como a exclusão já existe, ela foi feita aqui:
> `delete_job` chama `PdfCache.invalidate`. 505 testes passando.

---

## Fase 5 — Instalação e Execução Local

### SPEC-005 — Instalação, Execução Local e Configuração

- [x] **T-005.1** Criar `.env.example` com todas as variáveis da CA-005.6
  - Cada variável com comentário explicativo logo acima e o valor default do código
  - `tests/unit/test_env_example.py`: o conjunto de variáveis é exatamente o de `Settings`, nenhuma sem comentário, todo valor igual ao default do código (copiar o exemplo não muda comportamento)
  - _Critério:_ `cp .env.example .env` + `make migrate` + `make dev` funciona apenas editando `DATABASE_URL` — verificado em cópia limpa do repositório contra um banco novo (`geo_fresh`): migrações do zero até `0016`, `/healthz` 200 e um job criado pela UI concluído pelo worker embutido

- [x] **T-005.2** Escrever `README.md` de instalação
  - Pré-requisitos (dois caminhos), Docker, nativo passo a passo, configuração, servidor com processos separados (+ systemd), **"Expondo em um servidor"** (nginx e Caddy com Basic Auth, VPN, firewall, o aviso literal), exemplos `curl`, `/healthz`, backup/restauração com `pg_dump`/`pg_restore` (nativo e Docker), `reset-db`, `cleanup`, atualização, problemas comuns
  - Os exemplos `curl` desta task usavam só as rotas da interface (`POST /analyze`, SSE de status, export, exclusão); a Fase 13 acrescentou ao README as seções "API local (`/api/v1`)" e "Webhooks", com um exemplo por endpoint (T-015.8)
  - _Critério:_ CA-005.1, CA-005.2 e CA-005.8 cobertos; o bloco `curl` rodou literalmente contra o app (CSV, JSON e PDF baixados); o par `pg_dump`/`pg_restore` do caminho Docker foi executado (backup → `DELETE` → restauração devolve o job)

- [x] **T-005.3** Implementar alvos operacionais no `Makefile`
  - `install` (checa Python ≥ 3.12 e a falta de `python3`; dispensado com `uv`), `migrate` (via `db-check` → `geo_analyzer.dbcheck`), `dev` (força worker embutido), `run` (`geo_analyzer.server`), `worker`, `reset-db` (mostra o banco alvo; só a palavra `apagar` confirma), `cleanup` (`maintenance/cleanup.py`); todo alvo que usa o venv falha com "rode make install" se ele não existir
  - _Critério:_ CA-005.2, CA-005.3 e CA-005.9 verificados manualmente em venv limpo: Python 3.10 simulado e `python3` ausente → mensagem e saída 2; `migrate` sem `DATABASE_URL`, com URL síncrona e com banco fora → mensagem nomeando a causa, senha mascarada; `reset-db` com resposta errada e com stdin fechado → nada apagado, com `apagar` → schema recriado; `run` e `worker` com `APP_PORT=abc` → abortam com a mensagem da CA-005.5

- [x] **T-005.4** Criar `Dockerfile` multi-stage
  - Build: `python:3.12-slim` + `build-essential`, venv em `/opt/venv` com `pip install .`; final: `python:3.12-slim` só com o venv, usuário `geo` (uid 10001), `HEALTHCHECK` em `/healthz`; `.dockerignore` mantém `.env` fora da imagem
  - _Critério:_ imagem builda (277 MB); dentro dela `gcc`, `cc` e `make` ausentes, `id` = `geo`, fontes DejaVu e templates presentes no pacote instalado; `docker run` sem `DATABASE_URL` aborta com a mensagem da CA-005.5

- [x] **T-005.5** Criar `docker-compose.yml` e `entrypoint.sh`
  - `docker/entrypoint.sh`: `web` (default) espera o banco (`dbcheck`, 30 tentativas), roda `alembic upgrade head` e `exec` do servidor; `worker` sobe o worker sem migrar; outro argumento é executado
  - Compose: `app` + `postgres` (volume `pgdata`), `env_file` opcional, `DATABASE_URL`/`APP_HOST` sobrescritos para a rede do compose, portas só em `127.0.0.1`, `depends_on` com `service_healthy`, `healthcheck` em `/healthz`
  - _Critério:_ CA-005.4 — `docker compose up -d` com o volume existente aplicou `0003 → 0016` no entrypoint e o container ficou `healthy`; job criado pela UI concluído no container; `down` + `up` mantém o job e a versão do schema; `restart` mostra o worker encerrando limpo

- [x] **T-005.6** Implementar `GET /healthz`
  - `{"status","version","db","worker"}`; `worker` ∈ `ok|stale|absent` pela idade do heartbeat mais recente (relógio do banco) e `unknown` com o banco fora; prazo duro de 2s (`interface/deadline.py::within`)
  - _Critério:_ CA-005.7 — com Postgres parado, retorna `503` (teste com porta recusada + `docker compose stop postgres`: 503 em 0,04s). Com o Postgres **pausado** o primeiro corte respondeu em 4s: `asyncio.wait_for` espera o cancelamento do asyncpg. Corrigido com `within`, que responde no prazo e cancela a sonda em segundo plano — 503 em 2,00s, verificado no container

- [x] **T-005.7** Implementar avisos de configuração na subida
  - `bootstrap.warn_if_exposed`: `APP_HOST=0.0.0.0` + `API_KEY` vazia → `warning` com o texto literal da CA-005.8, só no processo web
  - `bootstrap.log_config` + `Settings.masked()`: configuração efetiva em `info` na subida de web e worker; `SecretStr` (detectado pela anotação do campo) vira `***`, a senha de `DATABASE_URL` também
  - `settings.load_settings()` → `ConfigError` (`SystemExit`) com uma linha por variável, sem repetir valor
  - _Critério:_ CA-005.8 verificado por captura de log (`caplog`) e no log real do container

- [x] **T-005.8** Implementar modo worker embutido
  - `worker.Worker`: `WORKER_CONCURRENCY` consumidores, `claim_next_pending` (`FOR UPDATE SKIP LOCKED`; renomeado para `claim_next_ready` na Fase 6, com o segundo estado pronto), poll de 2s com `notify()` para acordar na hora, heartbeat ao anunciar e a cada 30s, `stop()` gracioso (5s; o resto volta para a fila), falha de banco/heartbeat nunca derruba o laço
  - Lifespan: `bootstrap.open_runtime` (o mesmo do worker separado), `announce()` antes de atender — o primeiro `/healthz` já vê o worker — e task do laço; no shutdown, `stop()` + espera
  - `POST /analyze` só enfileira (sem `BackgroundTasks`); `RunAnalysisUseCase` aceita o job já em `discovering`
  - _Critério:_ CA-005.3 — com `true`, um job criado via UI é processado sem processo extra (teste contra PostgreSQL real e `make dev`); com `false`, o job fica `pending`, a UI mostra o aviso e o `serve` do worker separado o conclui (teste e `make run` + `make worker`); `SIGTERM` no worker → "encerrado" e `/healthz` volta a `absent`

> **Fase 5 concluída** — verificada em 2026-12-07: 586 testes passando (505 → 586), `ruff` e
> `mypy --strict` limpos em 83 arquivos, `alembic check` sem drift, head único
> `0016_worker_heartbeats` (downgrade → upgrade testado em banco descartável). Os testes de fila
> rodam contra o PostgreSQL real: 20 claims simultâneos sobre 10 jobs assumem cada job uma vez, e
> uma linha travada por outra transação é pulada sem bloquear.
>
> **Verificado fora dos testes:** cópia limpa do repositório (`git ls-files`) com `make install`
> via `uv`, `.env` do exemplo editando só `DATABASE_URL`, `make migrate` do zero, `make dev`, job
> pela UI concluído; `make run` + `make worker` com `RUN_EMBEDDED_WORKER=false`; `docker compose up
> -d` com build da imagem, migração no entrypoint, healthcheck `healthy`, job no container,
> Postgres parado (503) e pausado (503 em 2s); todas as mensagens de erro do Makefile disparadas de
> propósito.
>
> **Decisões tomadas na fase:**
>
> 1. **A fila básica entrou aqui.** A CA-005.3 exige que, com `RUN_EMBEDDED_WORKER=false`, o web não
>    processe e um `make worker` separado processe: isso só existe com fila. `POST /analyze` passou a
>    só gravar `pending`, e um único `Worker` serve aos dois modos. O claim move o job para
>    `discovering` no mesmo commit do `SKIP LOCKED` (`Job.claimed`), o que basta para dois workers
>    nunca pegarem o mesmo job sem as colunas de lease da Fase 11. Saíram adiantadas T-011.2,
>    T-011.4 e T-011.7.
> 2. **`worker_heartbeats` na `0016`, não na `0009`.** O `/healthz` e o aviso da UI são desta fase;
>    a tabela levou o próximo número livre, como a `0015` na Fase 3. A `0009` fica com
>    `locked_until`/`lock_token` (`attempts` já existia).
> 3. **Encerramento devolve o job para a fila.** Sem isso, cada recarga do `make dev` ou `docker
>    compose restart` deixaria o job em andamento preso em `crawling` para sempre. A devolução
>    (`Job.returned_to_queue`) não é transição do ciclo de vida normal; job terminado não volta.
>    A retomada reaproveita as páginas já gravadas (CA-014.3).
> 4. **`worker: "unknown"` com o banco fora.** A CA listava `ok|stale|absent`, mas sem banco não há
>    como ler o heartbeat; responder `absent` seria afirmar algo falso. A spec foi reescrita.
> 5. **Encerramento limpo apaga o heartbeat** (`absent`); só worker que morreu sem se despedir
>    fica `stale`. Registros mortos há mais de 24h são apagados quando outro worker sobe.
> 6. **`make cleanup` real.** O alvo só imprimia "será implementado na Fase 14". Como `llm_cache`
>    e o cache de PDF já existem, ele agora limpa os dois (T-021.1 adiantada); as outras rotinas da
>    SPEC-021 entram com as tabelas delas.
> 7. **Aviso de exposição dentro do Docker.** O app escuta em `0.0.0.0` no container (o Docker
>    precisa disso para encaminhar a porta), então o `warning` da CA-005.8 aparece no log do compose.
>    Ele é mantido literal; o README explica que o compose só publica a porta em `127.0.0.1` do host.

---

## Fase 6 — Seleção de Páginas

### SPEC-006 — Seleção de Páginas para Análise

- [x] **T-006.1** Criar migração `0004_discovered_pages`
  - `job_discovered_urls(id, job_id FK CASCADE, url, position, discovered_at)` + `UNIQUE(job_id, url)` + índice em `(job_id)`; `jobs.pages_list JSONB NULL` e `jobs.auto_select BOOLEAN NOT NULL DEFAULT false`
  - _Critério:_ migração sem erro; índice em `(job_id)` — verificado no PostgreSQL de desenvolvimento (`information_schema` + `pg_indexes`, FK com `confdeltype='c'`), `alembic check` sem drift e round-trip upgrade → downgrade → upgrade

- [x] **T-006.2** Adicionar status `discovering`, `selecting` e `queued_domain_limit` ao enum de domínio e ao banco
  - Os três já estavam em `JobStatus` desde a Fase 1; esta task fechou o que faltava: as transições inválidas do fluxo estendido e a prova de que os valores persistem (`jobs.status` é `varchar(32)`, não ENUM — nenhum DDL)
  - _Critério:_ transições inválidas levantam erro de domínio (13 pares em `test_atalhos_no_fluxo_estendido_sao_recusados`); `test_todo_status_do_dominio_cabe_na_coluna` grava e lê os 9 status no PostgreSQL

- [x] **T-006.3** Implementar fase de descoberta no worker
  - Descobre todas as URLs sem truncamento, persiste em `job_discovered_urls`, muda status para `selecting`. `RunAnalysisUseCase` virou duas metades (`_discover_pages` e `_analyze`), escolhidas por `pages_list`
  - _Critério:_ CA-006.2 — `test_descoberta_ilimitada_persiste_quinhentas_urls` (PostgreSQL) e `test_descoberta_persiste_todas_as_urls_sem_truncar` (500 URLs com `MAX_PAGES_PER_JOB=100`); no app real, sitemap de 7 URLs com limite 3 gravou 7 e parou em `selecting` sem baixar nada

- [x] **T-006.4** Implementar `GET /jobs/{id}/select-pages` + template
  - Checkboxes, contador, badge de limite, "Selecionar tudo"/"Desmarcar tudo", busca por substring; checkboxes desabilitados além do limite. View model puro em `application/queries/select_pages.py`; job que não espera seleção redireciona (progresso ou resultado)
  - _Critério:_ CA-006.3 verificado no HTML (`test_select_pages_mostra_todas_as_urls_limite_contador_e_busca`) e na tela real: 7 caixas, badge "limite de 3 páginas por análise", contador `0/3`, botões, busca e `const limite = 3`
  - O JavaScript da tela (desabilitar no teto, contador, selecionar/desmarcar, busca) é **executado**, não inspecionado: `tests/integration/test_select_pages_js.py` pede a tela ao app, recorta dela o `<script>` e a lista de URLs e entrega os dois a `tests/js/select_pages_driver.mjs`, que monta um DOM mínimo em `node` e devolve o estado após cada interação. O script exercitado é o de produção, com o `const limite` que o Jinja2 escreveu — não há cópia para divergir. 6 testes, 30 asserções: marcada nunca é desabilitada, caixa desabilitada no teto não entra na seleção, desmarcar libera a vaga, "Selecionar tudo" para no limite e só entre as visíveis, filtro não derruba seleção escondida, "Desmarcar tudo" não alcança o oculto, busca em branco reexibe. Sem toolchain JS (nem npm, nem jsdom); sem `node` no PATH os testes são pulados
  - _Teste de mutação:_ com `caixa.disabled = false` no template, `test_teto_desabilita_as_vazias_e_desmarcar_libera_a_vaga` falha; com `select-all` varrendo `itens` em vez de `visiveis()`, falham os dois testes de busca — os casos morderiam uma regressão real

- [x] **T-006.5** Implementar `POST /jobs/{id}/select-pages`
  - `SelectPagesUseCase`: intersecta com as URLs descobertas, trunca por `Job.with_selection`, grava `jobs.pages_list` e acorda o worker; seleção vazia → erro inline 400
  - _Critério:_ CA-006.3 — envio de 150 URLs com limite 100 persiste exatamente 100 (unit + rota); no app real, 5 descobertas + 1 URL de metadados EC2 com limite 3 gravou 3 (ordem de descoberta) e a URL estranha nunca foi baixada

- [x] **T-006.6** Implementar `auto_select=true` em `POST /analyze`
  - Checkbox no formulário e coluna `jobs.auto_select` (a rota só enfileira; quem descobre é o worker, em outro processo). Status e `pages_list` no mesmo `save`, para não existir instante de "esperando seleção"
  - _Critério:_ CA-006.4 verificado — no app real, job com `auto_select=true` concluiu em **uma** passada (`attempts=1`) analisando as 3 primeiras de 7 na ordem de descoberta

- [x] **T-006.7** Atualizar SSE e stepper para 5 passos com redirect automático
  - Stepper: Descobrindo → Selecionando → Baixando → Analisando → Pronto (`pending` virou rótulo de status, não passo); evento `redirect` quando o job **para** em `selecting`, e o stream fecha
  - _Critério:_ CA-006.5 — `test_sse_manda_o_cliente_para_a_selecao_de_paginas` recebe `event: redirect` com a URL da tela; no `curl -N` real, a sequência foi `discovering` → `selecting` → `event: redirect`

- [x] **T-006.8** Implementar `POST /jobs/{id}/add-pages` (inclusão manual de páginas)
  - `AddPagesUseCase`: valida cada URL colada pela política de SSRF (CA-001.2), pelo mesmo-site (`url_policy.same_site`, extraído da descoberta para não haver duas cópias do critério) e pelo `robots.txt` (CA-003.4); grava as aprovadas em `job_discovered_urls` e devolve cada recusada com o motivo. Caixa `<details>` na tela de seleção, que reabre com as novas já na lista. `RobotsGate` montado no lifespan da web (`app.state.robots_policy`)
  - _Critério:_ CA-006.6 — 13 testes de unidade (`tests/unit/application/test_add_pages.py`) e 7 de rota: URL de outro site e URL barrada pelo `robots.txt` não entram em `job_discovered_urls`, caminho solto vira URL do site, repetida não duplica, inválida não derruba as boas, e a página adicionada à mão passa pelo `POST /select-pages` como qualquer descoberta

> **Fase 6 concluída** — verificada em 2026-12-08: 698 testes passando (586 → 698), `ruff` e
> `mypy --strict` limpos em 85 arquivos, `alembic check` sem drift, head único
> `0004_discovered_pages` (upgrade → downgrade → upgrade testado no banco de desenvolvimento, com
> inspeção do `information_schema`). Os testes de `job_discovered_urls`, de `jobs.pages_list` e da
> fila dos prontos rodam contra o PostgreSQL real, incluindo 10 claims simultâneos sobre 5 jobs
> prontos para análise.
>
> **Verificado fora dos testes** — com o app servindo um site local de 7 páginas e
> `MAX_PAGES_PER_JOB=3`: descoberta gravou as 7 e parou em `selecting` sem baixar nada; a tela de
> seleção veio com as 7 caixas, badge, contador `0/3`, botões e busca; envio vazio devolveu 400 com
> o erro inline e o job continuou esperando; envio com 5 URLs válidas **mais** uma URL de metadados
> EC2 (`169.254.169.254`) gravou exatamente 3 na ordem de descoberta e o log do site mostra que só
> `p0`, `p1` e `p2` foram baixadas — a URL forjada nunca foi requisitada; `auto_select=true`
> concluiu em uma passada; o `curl -N` do SSE emitiu `event: redirect`; o stepper renderizou os 5
> passos e a home listou o job parado como "aguardando seleção de páginas".
>
> E, na auditoria de fechamento, o caminho **sem nada a analisar**: site cujo `robots.txt` proíbe
> tudo (com 4s de atraso, para o SSE conectar enquanto o job ainda descobre). O `curl -N` recebeu
> `discovering` → `completed`, **nenhum** `event: redirect`, e o job ficou `completed` com
> `pages_list` nulo e o aviso de robots — nenhum instante de "aguardando seleção" em um job sem
> página alguma. O controle, no mesmo app: um site sem sitemap (descoberta cai na URL raiz) parou
> em `selecting` e emitiu o `redirect`, como deve.
>
> **Decisões tomadas na fase:**
>
> 1. **Duas colunas além da lista da CA-006.2.** `job_discovered_urls.position`, porque
>    `discovered_at` empata dentro do mesmo INSERT e a CA-006.4 fala em "ordem de descoberta" (o
>    mesmo motivo da `position` em `job_skipped_urls`, Fase 3); e `jobs.auto_select`, porque a rota
>    só enfileira o job e quem descobre é o worker, em outro processo — sem a coluna o pedido não
>    chegaria a ele. As duas estão declaradas nas Restrições Técnicas da SPEC-006.
> 2. **A fila ganhou um segundo estado pronto.** `claim_next_pending` virou `claim_next_ready`:
>    `pending` (a descobrir) **ou** `selecting` com `pages_list` (a analisar). Devolver o job para
>    `pending` depois da seleção seria mais simples, mas o faria redescobrir o site inteiro; e
>    deixá-lo em `selecting` sem mudar o status no claim deixaria dois workers pegarem a mesma
>    análise. O claim move `selecting → crawling` no mesmo commit do `SKIP LOCKED`.
> 3. **Interrupção devolve para `selecting`, não para `pending`.** Pela mesma razão: a escolha do
>    usuário continua valendo e redescobrir não acrescenta nada. `Job.returned_to_queue` decide pelo
>    `pages_list`.
> 4. **Só URL descoberta entra na seleção.** O formulário vem do navegador. Sem a interseção com
>    `job_discovered_urls`, um POST montado à mão faria o crawler baixar qualquer endereço,
>    contornando a validação de host da CA-001.2 e o `robots.txt` da CA-003.3 — o teste usa a URL de
>    metadados da AWS, o alvo clássico de SSRF.
> 5. **`JSONB(none_as_null=True)`.** Sem o flag, o SQLAlchemy grava o JSON `'null'` em vez de SQL
>    NULL e o `pages_list IS NOT NULL` da fila passa a valer para **todo** job em `selecting` — um
>    job que espera o usuário seria assumido por um worker. Quem pegou foi o teste de fila no
>    PostgreSQL; nenhum dublê em memória veria isso.
> 6. **Pré-marcação depende do limite.** Cabendo tudo, tudo marcado (um clique basta). Passando do
>    limite, nada marcado: marcar as primeiras `MAX_PAGES_PER_JOB` deixaria todas as outras caixas
>    desabilitadas de saída, e a tela pareceria travada no caso em que a escolha importa.
> 7. **O redirect do SSE olha a parada, não o status.** Job `auto_select` também passa por
>    `selecting`; se o evento saísse pelo status, o usuário seria mandado para escolher páginas de um
>    job que já está analisando. A condição é `selecting` **com `pages_list` nulo**, e por isso o
>    status e a seleção do modo automático são gravados em um único `save`.
> 8. **`cleanup_discovered_urls()` entrou aqui (T-021.4).** A Fase 5 firmou que cada rotina da
>    SPEC-021 entra com a tabela dela, e `job_discovered_urls` nasceu nesta fase. Sem ela, a tabela
>    cresceria sem limite em jobs terminados e a `DISCOVERED_URLS_TTL_DAYS` do `.env.example` não
>    faria nada. Só job **terminado** entra: a lista descoberta de um job que espera seleção é
>    exatamente o que a tela mostra. O agendamento diário continua sendo a T-021.5.
> 9. **Nenhum `save` deixa o job em `selecting` sem seleção fora da parada real.** A auditoria da
>    fase achou uma janela de milissegundos no caminho sem nenhuma URL a analisar (descoberta vazia
>    ou `MAX_PAGES_PER_JOB=0`): o `selecting` era gravado e só o `save` seguinte levava a
>    `crawling`, e um poll do SSE caindo no meio emitia o `redirect` para a tela de seleção de um
>    job sem página alguma. O `selecting` desse caminho passou a ficar só em memória — a transição
>    do domínio continua sendo percorrida, o próximo `save` já é o de `crawling`. O caminho com
>    seleção automática nunca teve a janela: ali status e `pages_list` vão no mesmo `save`. Os três
>    caminhos são cobertos por `_paradas_expostas`, que varre tudo o que o repositório chegou a
>    expor em vez de olhar só o estado final.
> 10. **`pending` saiu do stepper.** A CA-006.5 pede 5 passos; o job na fila ainda não começou
>    nenhum. Entrou um mapa de rótulos legíveis (`STATUS_LABELS`), que mostra "na fila",
>    "aguardando seleção de páginas" e os demais na linha de status.

---

## Fase 7 — Histórico, Comparação e Agendamentos

### SPEC-007 — Histórico por Domínio, Comparação e Agendamentos

- [x] **T-007.1** Criar migração `0005_history_schedules`
  - `scheduled_analyses(id, site_url UNIQUE, frequency, next_run_at, active, auto_select, created_at)` + `jobs.regression_note JSONB`
  - Encadeia depois de `0004_discovered_pages`, o head da vez; `last_run_at` entrou além da lista (ver "Nota de schema" no plano)
  - _Critério:_ migração sem erro — `alembic upgrade head`, `downgrade -1` e `alembic check` ("No new upgrade operations detected") em banco limpo

- [x] **T-007.2** Implementar `GET /history?url=<site>`
  - Tabela das 100 execuções mais recentes com data, score médio, perfil de peso e delta consecutivo
  - `build_history` (função pura) + `PageRepository.average_scores`, um `GROUP BY` para todas as execuções
  - Só job `completed` pontua, e a tela avisa quando truncou a lista ou quando a série mistura perfis
  - _Critério:_ CA-007.1 — delta correto entre execuções, inclusive com apenas 1 execução (delta vazio)

- [x] **T-007.3** Implementar gerador de sparkline SVG server-side
  - Função pura que recebe lista de scores e devolve string SVG com pontos coloridos por badge
  - `infrastructure/svg/sparkline.py`, domínio fixo 0–100 (série constante não divide por zero)
  - _Critério (TDD):_ SVG válido para 1, 2 e N pontos; sem dependência de JS — o markup é parseado com `xml.etree`, não checado por substring

- [x] **T-007.4** Implementar `CompareJobsUseCase` e `GET /jobs/{id}/compare`
  - Top 5 melhoras, top 5 regressões, tabela completa com deltas (novas, removidas, alteradas)
  - `ChangeKind` classifica cada URL: `changed`, `new`, `removed` e `unmeasured` (falha de download não é regressão)
  - `JobRepository.previous_completed` acha o vizinho no banco (consulta dirigida); só job `completed` compara, e perfis diferentes são marcados como não comparáveis
  - _Critério (TDD):_ CA-007.2 com conjuntos de páginas divergentes entre os dois jobs

- [x] **T-007.5** Implementar detecção de regressão no worker
  - Compara score médio com o job anterior do mesmo site; queda ≥ `REGRESSION_THRESHOLD` grava `regression_note`
  - `DetectRegressionUseCase` roda dentro do `RunAnalysisUseCase`; status final e alerta vão no mesmo `save`
  - _Critério:_ CA-007.3 — banner 📉 aparece no dashboard com link para a comparação

- [x] **T-007.6** Implementar agendamentos
  - Rotas `GET /schedules`, `POST /schedules`, `POST /schedules/{id}/delete`, `POST /schedules/{id}/toggle` + template
  - Loop no worker a cada 5 min enfileira jobs com `next_run_at <= now()` e `auto_select=true`; horários perdidos não acumulam
  - `claim_due` reagenda no mesmo commit do `FOR UPDATE SKIP LOCKED`; o laço verifica também na subida
  - _Critério:_ CA-007.4 verificado, incluindo o caso de app desligado por 3 dias (uma única execução na volta)

> **Fase 7 concluída** — verificada em 2026-12-10: 897 testes passando (698 → 897), `ruff` e
> `mypy --strict` limpos em 94 arquivos, `alembic check` sem drift, head único
> `0005_history_schedules` (upgrade → downgrade → upgrade em banco limpo, com inspeção do
> `\d scheduled_analyses`). Os testes de `scheduled_analyses`, de `claim_due`, de
> `jobs.regression_note` e de `average_scores` rodam contra o PostgreSQL real.
>
> **Verificado fora dos testes** — com o app real servindo um site local de 2 páginas, em duas
> versões (uma boa, uma de keyword stuffing): a primeira análise fechou com score médio 76,4; o
> `POST /schedules` gravou o agendamento diário com a primeira execução **um dia à frente** e a
> tela mostrou "diária / ativo"; `next_run_at` forçado para 2 dias atrás no banco e o app
> reiniciado — a verificação **da subida** enfileirou **um** job (`auto_select=true`), o worker o
> assumiu na hora pelo `notify` e o log registrou "regressao de 56.7 ponto(s)"; a segunda
> verificação não disparou nada (2 jobs no banco, não 3 nem 4), e `next_run_at` passou a contar do
> disparo, não do horário perdido. Na UI: banner 📉 com "caiu 56.7 ponto(s)" e link para a
> comparação; `/jobs/{id}/compare` com `-56.7` no score médio e as duas páginas como `changed`;
> `/history` com as 2 execuções, delta `-56.7` e a sparkline SVG com ponto âmbar → vermelho;
> pausar/retomar/excluir devolveram 303 e o estado correto, excluir duas vezes deu 404; segundo
> agendamento do mesmo site e `frequency=hourly` voltaram 400 com o erro inline.
>
> **Decisões tomadas na fase:**
>
> 1. **`scheduled_analyses.last_run_at` além da lista da CA-007.4.** A tela precisa mostrar a
>    última execução de cada agendamento, e isso não se deduz de `jobs`: as análises manuais do
>    mesmo site ficam lado a lado com as agendadas e nada as distingue lá.
> 2. **O alerta é gravado, não recalculado na tela.** O job anterior pode ser excluído depois, e o
>    aviso tem de continuar dizendo o que foi observado quando a comparação era possível. É também
>    o que permitiu o webhook `regression.detected` da Fase 13 sem refazer a conta.
> 3. **Status final e `regression_note` no mesmo `save`.** Detectar depois de concluir abriria um
>    instante em que o dashboard mostra o job pronto e sem aviso. A detecção roda antes da
>    transição e vai anexada a ela.
> 4. **Nenhuma falha de detecção reprova o job.** `DetectRegressionUseCase` engole a exceção e
>    devolve `None`: o alerta é uma conveniência e o pior caso aceitável é job sem aviso. Mesma
>    regra do resumo de IA da Fase 4.
> 5. **Falha de download é `unmeasured`, não regressão.** Uma página que caiu em timeout entraria
>    no "top 5 regressões" com a queda inteira do score, culpando o conteúdo por um problema de
>    rede. `ChangeKind` separa os quatro casos explicitamente.
> 6. **Domínio fixo 0–100 na sparkline.** Normalizar pelo min/max da série faria uma variação de 2
>    pontos parecer um despencamento, e empataria em divisão por zero quando todos os scores são
>    iguais. De graça, a altura de um score passa a significar o mesmo em qualquer série.
> 7. **A primeira execução de um agendamento fica um período à frente.** Criar um agendamento
>    diário não é pedir uma análise imediata; quem quer resultado agora tem o botão "Analisar".
> 8. **Retomar um agendamento pausado reagenda para a frente.** A recuperação da CA-007.4 existe
>    porque o app ficou fora do ar, não porque alguém desligou o agendamento de propósito —
>    retomar não deve disparar um crawl no mesmo segundo.
> 9. **`claim_due` reagenda no mesmo commit do claim.** É isso que garante as duas metades da
>    CA-007.4 ao mesmo tempo: dois workers não enfileiram a mesma reanálise, e horários perdidos
>    não acumulam. A mesma forma do `claim_next_ready` da fila.
> 10. **O laço do agendador verifica na subida, não só após 5 minutos.** A verificação da subida
>    **é** a recuperação do horário perdido; esperar o primeiro intervalo deixaria a CA-007.4 sem
>    efeito justamente no caso que ela descreve.
> 11. **`POST /schedules` passa pela checagem de SSRF da CA-001.2.** O agendamento dispara um crawl
>    sozinho, sem ninguém olhando: a hora de descobrir que o endereço é proibido é a do cadastro.
> 12. **A chave única decide o agendamento duplicado, não um `SELECT` antes do `INSERT`.** Entre a
>    consulta e a gravação cabe outra inserção do mesmo site; só o banco resolve isso sem corrida.
> 13. **`/history` normaliza a URL e não faz checagem de SSRF.** Ela não emite requisição nenhuma
>    para o site — é leitura de banco. A normalização existe porque o endereço pode ser digitado,
>    não só vir do botão 📈.
> 14. **A execução anterior vem de uma consulta dirigida (`previous_completed`), não do recorte do
>    histórico.** Filtrar as 100 mais recentes em memória achava o vizinho do job mais novo e
>    devolvia "sem anterior" para qualquer job fora dessas 100 — um site com agendamento diário
>    passa de 100 execuções em pouco mais de três meses. O dublê em memória também passou a
>    ordenar por `created_at DESC, id DESC`, como o SQL: ordenado por inserção, ele respondia
>    "certo" onde o banco respondia outra coisa, e **mascarava** o bug.
> 15. **Só job `completed` pontua no histórico.** Um job interrompido deixa gravadas as páginas que
>    já analisou, e a média desse pedaço é um número real sobre meio site. Usá-la como base fazia
>    o histórico dizer `+18.0` onde a comparação — que só olha job `completed` — dizia `-2.0` para
>    a mesma execução. As duas telas agora respondem a mesma coisa.
> 16. **Score de perfis de peso diferentes não se compara.** A amplitude medida entre os perfis é
>    de 6,57 pontos, acima do `REGRESSION_THRESHOLD` default (5): trocar o perfil no formulário
>    bastava para levantar um 📉 sem o site ter mudado nada. A detecção suprime o alerta nesse
>    caso, a comparação avisa, o histórico marca a série misturada e o botão "Analisar agora"
>    repete o perfil da última execução pontuada em vez de cair no default.
> 17. **O botão "↔ Comparar" só aparece em job `completed`.** Num job em andamento as páginas
>    ainda não foram gravadas, e a comparação listava o site anterior inteiro como "removido" —
>    dizendo que o site perdeu páginas quando o crawl apenas não chegou nelas.
> 18. **`ScheduleAlreadyExists` só para a constraint `uq_scheduled_analyses_site_url`.** O `except
>    IntegrityError` aberto traduzia qualquer violação — um NOT NULL, uma FK — em "já existe um
>    agendamento para este site": mensagem falsa para o usuário e bug real escondido.

---

## Fase 8 — Plano de Ação

### SPEC-008 — Recomendações Acionáveis e Reescrita Assistida

- [x] **T-008.1** Implementar priorização de recomendações em `domain/recommendations.py`
  - Ordena por `peso_do_critério × (100 − score)`; atribui esforço `baixo`/`médio`/`alto` por critério
  - Cada recomendação carrega o Δ PAWC do paper, a ressalva de `authoritative_tone` e a marca de baixo retorno de `unique_words`
  - `keyword_stuffing` detectado gera recomendação de **remoção**, nunca de adição, com impacto medido na mesma unidade (pontos de score que a penalidade devolve)
  - _Critério (TDD):_ CA-008.1 — ordem esperada para um conjunto conhecido de scores; stuffing aparece como remoção

- [x] **T-008.2** Exibir evidências de falha inline no detalhe da página
  - Trechos vindos de `criterion_results.evidence`, inclusive dentro de cada recomendação do plano; critérios informativos de SEO em bloco próprio, rotulado "fora do GEO Score e fora do estudo"
  - _Critério:_ CA-008.1 — página com `cite_sources` zerado mostra os links externos ausentes/encontrados; informativos não se misturam ao plano GEO

- [x] **T-008.3** Criar migração `0006_action_plan`
  - `rewrite_suggestions(id, page_id, target, before, after, has_placeholder, created_at)` + `pages.current_rank INT NULL`
  - _Critério:_ migração sem erro

- [x] **T-008.4** Implementar `POST /jobs/{id}/pages/{page_id}/rewrite`
  - Gera sugestões para trechos críticos via LLM, sob demanda; persiste em `rewrite_suggestions`
  - Dois alcances: sem `target`, os críticos de maior impacto (até 3) substituindo a rodada inteira; com `target=<critério>`, um critério só, preservando os demais — é o que torna alcançável "cada critério GEO"
  - A página é rebaixada da rede (o texto não é persistido) e o endereço passa de novo pela política de URL da CA-001.2 no momento do clique
  - Página com erro de download não gera nada e não mostra plano: sem análise, o diagnóstico seria inventado
  - Botão desabilitado com tooltip quando não há `OPENROUTER_API_KEY`
  - _Critério:_ CA-008.2 — sugestão persistida e exibida em modo antes/depois

- [x] **T-008.4b** Implementar a guarda anti-fabricação (restrição dura)
  - Prompt proíbe inventar dado, aspas, citação, fonte, autor ou instituição; exige placeholder marcado (ex.: `[INSERIR ESTATÍSTICA COM FONTE]`) quando o dado não existe
  - `validate_no_fabrication(original, suggestion)` em `domain/`: função pura que rejeita percentual, ano ou texto entre aspas ausente do original e não marcado como placeholder
  - Uma re-solicitação ao LLM em caso de falha; segunda falha descarta a sugestão com aviso
  - _Critério (TDD):_ CA-008.5 — página sem estatísticas e sem fontes externas produz sugestões só com placeholders, zero números e zero URLs inventados; teste da função pura com sugestão contendo `"73% dos especialistas"` ausente do original → rejeitada

- [x] **T-008.5** Implementar `estimate_potential_score()` em `domain/`
  - Recalcula `calculate_geo_score()` com os critérios recomendados elevados ao alvo — **não** soma ganhos isolados; teto 100
  - UI informa o achado de combinação não aditiva da §5.3 do paper
  - _Critério (TDD):_ CA-008.3 — resultado igual ao recálculo completo; rotulado "estimativa"

- [x] **T-008.6** Implementar o aviso de posição no ranking
  - Campo opcional `current_rank` (1–5 ou desconhecido) por página; avisos da Tabela 2 do paper conforme o valor
  - Rank 1–2 → aviso de perda potencial (−30,3% / −22,9% / −20,6%); rank 4–5 → ganho esperado (+115,1% / +99,7% / +97,9%); desconhecido → tabela completa
  - Rota `POST /jobs/{id}/pages/{page_id}/rank` grava o campo; valor fora de 1–5 e vazio são o mesmo "não informado"
  - _Critério:_ CA-008.4 — aviso correto para cada faixa; nunca oculta recomendações

- [x] **T-008.7** Implementar a regra de critérios tensionados
  - `easy_to_understand` e `technical_terms` nunca recomendados juntos para elevação máxima; escolhe pelo peso do perfil ativo e apresenta o outro como alternativa com o trade-off explicado
  - _Critério (TDD):_ CA-008.6 — com ambos baixos no perfil `geral`, recomenda `technical_terms` (peso 0,10 > 0,08)

> **Fase 8 concluída** — verificada em 2026-12-14: 1029 testes passando (897 → 1029), `ruff` e
> `mypy --strict` limpos em 100 arquivos, `alembic check` sem drift, head único
> `0006_action_plan` (upgrade → downgrade → upgrade, com `alembic check` depois de cada volta).
> Os testes de `rewrite_suggestions` (round-trip, `replace_for_page`, CASCADE com o job) e de
> `pages.current_rank` rodam contra o PostgreSQL real.
>
> **Verificado fora dos testes** — com o app real servindo um site local de 2 páginas (uma pobre em
> fontes e dados, uma de keyword stuffing): o plano de ação da página pobre saiu na ordem
> `quotation (+23,0) → statistics (+18,0) → cite_sources (+15,0) → fluency (+12,5) → technical
> (+9,2) → authoritative (+6,2) → easy_to_understand (+4,0)`, cada item com esforço e Δ PAWC; a
> página de stuffing trouxe **"Remover: Keyword stuffing"** na lista e score estimado 92,2 (não
> 100, porque o par tensionado da CA-008.6 deixa um dos lados de fora), contra 100,0 da outra.
> `POST .../rank` com `current_rank=1` devolveu 303 e o banner de perda ("Seu conteudo ja esta no
> topo… 30,3%… 22,9%… 20,6%"), sem esconder o plano; `current_rank=42` voltou ao aviso de
> posição desconhecida com a tabela completa. `POST .../rewrite` contra o OpenRouter real gerou as
> 3 sugestões dos critérios críticos, **todas** com placeholder marcado e **zero** número ou URL
> inventado (`[INSERIR CITACAO DIRETA COM AS PALAVRAS EXATAS DA FONTE]`,
> `[INSERIR PERCENTUAL … COM FONTE DE PESQUISA]`), gravadas no banco com `has_placeholder = true`;
> gerar de novo manteve 3 linhas, não 6. Com `OPENROUTER_API_KEY` vazia o botão veio `disabled`
> com o tooltip e o POST respondeu 200 com aviso, **sem** apagar as sugestões já gravadas.
>
> **Decisões tomadas na fase:**
>
> 1. **O impacto é medido em pontos de GEO Score, não em "alta/média/baixa".** Subir um critério
>    ao alvo acrescenta `peso × gap` ao somatório ponderado — é exatamente a conta da CA-008.1. O
>    ganho de lado: o anti-padrão entra na **mesma** lista com unidade comparável, porque remover o
>    stuffing devolve `0,09 × severidade × somatório` pontos.
> 2. **O score potencial é recalculado, nunca somado.** Com stuffing remanescente (severidade
>    abaixo do corte de recomendação) a penalidade multiplica o somatório, e a soma dos impactos
>    deixa de bater com o recálculo — é o caso que o teste fixa.
> 3. **Score atual da tela também sai do recálculo, não de `pages.geo_score`.** Comparar um número
>    recalculado com outro gravado faria o "ganho estimado" carregar qualquer divergência de
>    arredondamento ou de perfil entre as duas origens.
> 4. **O par tensionado suprime um lado só quando os dois estão baixos.** Um deles já alto não
>    cria contradição nenhuma: elevar o que falta é compatível com manter o que está bom. Fora
>    desse caso nada é suprimido, e nenhuma alternativa é anexada.
> 5. **A guarda anti-fabricação é função pura e verifica quatro coisas** — percentual, ano, trecho
>    entre aspas e **URL**. A URL vai além da lista da CA-008.5 porque o teste de aceitação dela
>    exige "zero URLs inventados", e fonte inventada é a fabricação mais cara em GEO.
> 6. **Dado dentro de `[colchetes]` não é avaliado.** Placeholder marcado é um espaço a preencher,
>    não uma afirmação do sistema. `Cresceu 73% [INSERIR FONTE]` continua recusado: o número está
>    fora da marcação.
> 7. **O `before` precisa ser cópia literal da página.** Inventar o ponto de partida é pior que
>    inventar o resto: a tela mostraria lado a lado um texto que a página não tem e uma reescrita
>    dele. A comparação ignora caixa e espaços, porque o modelo reformata quebra de linha mesmo
>    copiando.
> 8. **A reescrita rebaixa a página da rede.** `pages` guarda score, badge e resumo, não o texto —
>    e sem o original não há como validar a sugestão contra ele. Validar é obrigatório, então
>    buscar de novo é o preço.
> 9. **A reescrita não passa pelo cache de LLM.** Servir a sugestão anterior faria "gerar de novo"
>    não gerar nada, ainda por cima na re-solicitação da CA-008.5, que existe justamente para
>    obter resposta **diferente** da recusada.
> 10. **Gerar substitui a rodada anterior, em uma transação.** Duas rodadas do mesmo critério
>    empilhadas na tela não dizem qual é a vigente, e a segunda é sempre a que o usuário acabou de
>    pedir. Geração em que tudo foi recusado também limpa.
> 11. **O POST de reescrita responde com a própria tela, não com 303.** Sem sessão não há onde
>    guardar o aviso de descarte entre dois requests, e o aviso tem de aparecer junto do resultado.
> 12. **A tela sempre lê as sugestões do repositório, inclusive logo após gerar.** Uma geração que
>    nem chegou a rodar (sem chave, página fora do ar) não substituiu nada; mostrar o resultado
>    vazio dela esconderia sugestões que continuam gravadas.
> 13. **Rank inválido é "não informado", não erro de formulário.** O campo é conveniência para
>    calibrar o aviso; recusar o POST por causa dele seria desproporcional. NULL é o default
>    honesto — chutar uma posição inverteria o sinal do aviso.
> 14. **O aviso de rank nunca oculta recomendação alguma**, nem com rank 1. Ele informa o risco
>    medido na §5.2; a decisão continua sendo de quem escreve.
> 15. **Rank 3 ganhou texto próprio.** A CA-008.4 descreve 1–2, 4–5 e desconhecido; cair no texto
>    de desconhecido para quem informou a posição seria ignorar o que a pessoa acabou de dizer.
> 16. **Os alvos da reescrita saem do mesmo `build_recommendations` da tela.** Calcular a lista
>    duas vezes de formas diferentes faria o app recomendar uma coisa e reescrever outra.
>
> **Auditoria da fase (2026-12-14), e o que ela corrigiu.** Sete achados, três de substância:
>
> 1. **CA-008.2 estava entregue pela metade.** A CA pede "trechos críticos **de cada** critério
>    GEO" e a implementação só alcançava os 3 de maior impacto — clicar de novo regenerava os
>    mesmos 3, e `unique_words` era inalcançável. Entrou o alvo por critério (`target=`), com um
>    botão em cada recomendação; o lote dos críticos continua existindo para quem quer o começo
>    pronto. Gerar um critério **preserva** as sugestões dos outros; o lote continua substituindo
>    tudo.
> 2. **Plano de ação aparecia em página que falhou no download.** Com `results` vazio as funções
>    puras tratam todo critério como zero, e a tela anunciava "score atual 0,0 → estimado 92,0"
>    recomendando citações para um texto que o app nunca leu. `ActionPlanView.available` passou a
>    refletir `Page.analyzed`, e o POST de reescrita recusa a página com a mesma razão.
> 3. **O fetch da reescrita não revalidava a URL.** Toda outra entrada que dispara download aplica
>    a CA-001.2 (`/analyze`, descoberta, `POST /schedules`); esta rebaixava `pages.url` sem
>    checagem nenhuma, e o DNS do host pode ter mudado desde a análise. A rota agora valida antes
>    de buscar e devolve aviso na própria tela.
> 4. **Textos que a CA cita verbatim estavam sem acento** (`"Seu conteudo ja esta no topo"`,
>    `"Sugestoes nunca inventam dados"`, `"1o lugar"`, `"secao 5.2"`). A convenção do projeto é a
>    do `PROXY_LABEL`: texto que a CA cita vai acentuado, porque é contrato com quem lê a tela.
>    Mensagem interna e `details` de critério continuam em ASCII.
> 5. **Falso positivo na guarda anti-fabricação:** apóstrofo e aspas simples eram tratados como
>    citação, então `'simples'` e `d'água` faziam o app dizer que o modelo insistiu em inventar
>    dado sem ter inventado. A guarda passou a reconhecer só aspas duplas e guillemets.
> 6. **Código morto removido:** `critical_targets` (docstring afirmava que a tela usava; não
>    usava) e `strip_placeholders` (só o teste chamava). `MIN_QUOTE_CHARS` virou a fonte real do
>    mínimo, em vez de constante decorativa com o número repetido no regex.
> 7. **`validate_no_fabrication` rodava duas vezes** por sugestão aceita; agora o resultado é
>    calculado uma vez e passado adiante.
>
> Depois das correções: **1047 testes passando**, `ruff` e `mypy --strict` limpos, e nova volta no
> app real — geração de `unique_words` por critério acrescentou a 4ª sugestão sem apagar as 3
> anteriores, página forçada a erro de download perdeu plano, score estimado, aviso de rank e bloco
> de reescrita, e a tela passou a mostrar `§5.3`, `1º lugar` e os avisos acentuados.

---

## Fase 9 — Benchmark Competitivo

### SPEC-009 — Benchmark Competitivo

- [x] **T-009.1** Criar migração `0007_benchmarks`
  - `benchmarks(id, name, reference_url, reference_job_id, created_at)`, `benchmark_competitors(id, benchmark_id FK CASCADE, url, job_id, created_at)`
  - _Critério:_ migração sem erro

- [x] **T-009.2** Implementar rotas de benchmark
  - `GET /benchmarks`, `GET /benchmarks/new`, `POST /benchmarks`, `POST /benchmarks/{id}/competitors`, `POST /benchmarks/{id}/competitors/{cid}/delete`, `POST /benchmarks/{id}/delete`
  - Listagem global (sem escopo de usuário/organização)
  - _Critério:_ CA-009.1 — criar benchmark de site não analisado enfileira job automaticamente

- [x] **T-009.3** Implementar `get_job_criterion_averages`
  - Média dos 8 critérios pontuáveis de um job concluído; severidade média de `keyword_stuffing` exibida separadamente
  - _Critério (TDD):_ média correta ignorando páginas com erro de fetch

- [x] **T-009.4** Implementar `build_gaps_and_opportunities()`
  - `CriterionGap` por critério; ordenação por gap; oportunidades (gap > 10) e vantagens (score ≥ 55)
  - _Critério (TDD):_ CA-009.3 com dados sintéticos

- [x] **T-009.5** Criar templates `benchmarks.html`, `benchmark_new.html`, `benchmark_report.html`
  - Barras de progresso coloridas (verde ≥ 65, amarelo ≥ 40, vermelho < 40); status em tempo real de concorrentes em andamento
  - _Critério:_ CA-009.2 verificado no HTML

- [x] **T-009.6** Implementar `GET /benchmarks/{id}/export` (PDF)
  - Capa, tabela comparativa e análise de gaps; sem verificação de plano
  - _Critério:_ CA-009.4 — PDF gerado com as três seções

- [x] **T-009.7** Adicionar link "🏆 Benchmark" no dashboard e "Benchmarks" na navbar
  - Pré-popula a URL de referência
  - _Critério:_ CA-009.3 verificado

> **Fase 9 concluída.** `1161 testes passando`, `ruff` e `mypy --strict` limpos, migração
> `0007_benchmarks` aplicada e revertida sem erro (`alembic check`: "No new upgrade operations
> detected", head único). Verificada de ponta a ponta no app real, com dois sites locais — um
> fraco em critérios GEO (`:8311`) e um com dados, citações e fontes (`:8312`):
>
> 1. criar benchmark de site **sem análise** enfileirou o job sozinho (log: "referencia sem
>    analise, job … enfileirado") e a referência apareceu medida ao fim dele;
> 2. criar benchmark de site **já analisado** reaproveitou o job, sem novo crawl;
> 3. concorrente recém-adicionado apareceu como "análise em andamento" com link para
>    `/jobs/{id}/progress` e a tela se atualizando a cada 5s; o aviso sumiu ao terminar;
> 4. a tabela saiu ordenada pelo maior gap (`statistics_addition +100,0` → `unique_words +0,0`),
>    com 7 oportunidades, 0 vantagens (a única liderança era um empate em 100) e o anti-padrão em
>    bloco separado;
> 5. PDF de 3 páginas com as três seções, acentuação correta e o rótulo de proxy;
> 6. `POST /benchmarks` de `169.254.169.254` com `ALLOW_PRIVATE_HOSTS=false` devolveu 400 com a
>    mensagem da CA-001.2; excluir o benchmark levou os concorrentes junto.
>
> **Correção vinda da volta no app real:** `host_label` devolvia só o host, e os dois sites de
> teste — mesmo host, portas diferentes — ficaram com o rótulo `127.0.0.1` nas duas colunas da
> tabela. A porta não padrão passou a entrar no rótulo.
>
> **Ajuste pedido depois da entrega (reaproveitar análises existentes):** o concorrente passou a
> seguir a mesma regra da referência — reaproveita a execução `completed` mais recente do site e só
> enfileira quando não há nenhuma. Antes ele **sempre** recrawleava, o que contrariava o caso de uso
> principal: comparar sites que já foram analisados. Entraram com isso
> `JobRepository.list_analyzed_sites` (um registro por URL concluída), os botões de site já
> analisado nas duas telas, a caixa `Analisar de novo` e a data da análise em cada card e no PDF —
> sem ela, número reaproveitado antigo pareceria número de agora. `1161 testes passando`; verificado
> no app real com os dois sites locais já analisados: o benchmark saiu com a tabela pronta e
> **nenhum job novo**, e `reanalyze=true` enfileirou um.
>
> **Auditoria da fase (revisão independente, 2026-12-14).** Os 7 critérios de conclusão e os 4 CA
> conferidos contra o código, não contra o relato. Três defeitos encontrados e corrigidos:
>
> 1. **Job órfão no concorrente repetido** — `_resolve_job` rodava antes de `add_competitor`, então
>    um duplo clique no formulário era recusado pela chave única **depois** de já ter enfileirado um
>    crawl que ninguém leria. O cadastro passou a vir primeiro, com `job_id` nulo, e o job é apontado
>    num segundo passo (`set_competitor_job`). Provado com teste que falhava antes (`2 == 1`) e
>    confirmado no app real: POST repetido devolve 400 e a contagem de jobs não muda;
> 2. **O poll apagava o formulário** — o `#benchmark-report` trocado a cada 5s continha o campo de
>    URL e a caixa `Analisar de novo`, então quem digitasse enquanto uma análise rodava perdia o
>    texto. O formulário saiu do bloco; um teste checa a **ancestralidade no HTML** (contar `</div>`
>    não serve: há 82 divs equilibradas entre os dois pontos);
> 3. **Referência como concorrente dela mesma** — era aceita e gerava uma coluna idêntica, com gap
>    zero em todos os critérios: nenhuma oportunidade, nenhuma vantagem, nenhuma informação. Agora
>    `CompetitorIsReference`, recusada com 400 inline e sem enfileirar nada.
>
> Também corrigidas as docstrings de `Benchmark.reference_job_id` e `BenchmarkCompetitor.job_id`,
> que descreviam os casos de NULL de antes das mudanças. Verificado no final: `1161 testes
> passando`, `ruff`/`mypy --strict` limpos, `alembic check` sem diferenças e head único, as 8 rotas
> registradas com `/benchmarks/new` antes do path param.

---

## Fase 10 — Anotações e Acompanhamento

### SPEC-010 — Anotações, Status de Recomendações e Relatório Estático

- [x] **T-010.1** Criar migração `0008_notes_status_activity`
  - `page_notes(id, page_id FK CASCADE, body, created_at)`
  - `recommendation_status(page_id FK CASCADE, criterion, status, updated_at, PRIMARY KEY(page_id, criterion))`
  - `activity_log(id, action, entity, entity_id, details JSONB, created_at)` — **sem FK**, para que o registro sobreviva à exclusão da entidade
  - _Critério:_ migração sem erro — `upgrade`, `downgrade` e `upgrade` de novo rodados contra o banco, com `alembic check` sem drift

- [x] **T-010.2** Implementar anotações por página
  - `GET/POST /jobs/{id}/pages/{page_id}/notes`, `POST .../notes/{note_id}/delete`; ordem cronológica
  - Tela própria (`page_notes.html`) e bloco no detalhe da página, pelo mesmo parcial `_page_notes.html`; `back` escolhe o destino do POST em mapa fechado
  - Nota vazia é 400 reexibindo **a tela de onde o formulário veio**; nota acima de `NOTE_MAX_CHARS` é 400 em vez de cortada; exclusão exige o `page_id` da própria página
  - _Critério:_ CA-010.1 — notas removidas em CASCADE ao excluir o job (verificado contra o PostgreSQL)

- [x] **T-010.3** Implementar status de recomendações
  - `POST /jobs/{id}/pages/{page_id}/rec-status` com `pendente`/`em andamento`/`concluída`; contagem agregada no dashboard
  - Upsert por `ON CONFLICT DO UPDATE`; status ou critério desconhecido é 400, nunca default silencioso; só alteração real entra no log
  - _Critério:_ CA-010.2 — status persiste por `(page_id, criterion)` após recarregar

- [x] **T-010.4** Implementar relatório estático
  - `GET /jobs/{id}/report` (HTML na app) e `?download=1` (HTML autocontido com CSS inline, sem CDN e sem JS)
  - Inclui resumo, tabela de páginas, recomendações priorizadas, status e anotações
  - View model puro (`build_static_report`) compartilhado pelas duas saídas, como markup e CSS
  - Critérios de todas as páginas em uma consulta (`results_for_job`), usada também pelo PDF da CA-004.2
  - _Critério:_ CA-010.3 — arquivo baixado abre corretamente sem rede (nenhum `script`, `href` ou `src` externo no arquivo gerado pelo app real)

- [x] **T-010.5** Implementar log de atividades
  - Registra criação/exclusão de job, exportação, mudança de status, criação/exclusão de agendamento; `GET /activity` lista as últimas 200
  - Job criado pelo agendador registra no `RunDueSchedulesUseCase`; `details.origin` distingue `manual`, `benchmark` e `schedule`
  - _Critério:_ CA-010.4 — cada ação listada gera exatamente uma linha (e as recusadas, nenhuma)

---

## Fase 11 — Fila de Jobs e Workers

### SPEC-011 — Fila de Jobs com Workers Desacoplados

- [x] **T-011.1** Criar migração `0009_job_queue`
  - `jobs.locked_until TIMESTAMPTZ`, `jobs.lock_token UUID` (`jobs.attempts` existe desde a `0001_initial`; `worker_heartbeats` foi criada pela `0016_worker_heartbeats` na Fase 5)
  - Índice `ix_jobs_locked_until`: é por ele que a varredura de lease vencido (CA-011.3) encontra os jobs de worker morto; a condição da fila continua apoiada no índice de `status`
  - _Critério:_ migração sem erro; jobs existentes não afetados — `alembic upgrade head` aplicado sobre banco com jobs gravados não mudou uma linha (as duas colunas nascem `NULL` = "nenhum worker detém este job"), `downgrade`/`upgrade` fecham o ciclo e `alembic check` não acusa divergência entre modelos e migrações

- [x] **T-011.2** Garantir que handlers apenas enfileirem _(Fase 5)_
  - `POST /analyze` e `POST /api/v1/jobs` não executam análise; nenhuma task de análise criada no processo web (exceto via worker embutido)
  - _Critério:_ CA-011.1 — teste de handler retorna sem aguardar análise (`test_analyze_cria_job_e_redireciona`: job `pending`, worker só notificado). O `POST /api/v1/jobs` nasceu com a mesma regra na Fase 13 (`test_cria_job_devolve_202_e_status_url`: job `pending`, `queue.notify()` chamado uma vez)

- [x] **T-011.3** Implementar `claim_next_job()` no repositório
  - `SELECT ... FOR UPDATE SKIP LOCKED LIMIT 1` + update de `locked_until`, `lock_token`, `attempts`
  - Base pronta desde a Fase 5: `SqlJobRepository.claim_next_ready` (`claim_next_pending` até a Fase 6) já fazia o `SKIP LOCKED`, contava `attempts` e tinha o teste de claims concorrentes; esta task acrescentou o lease e a condição `locked_until IS NULL OR locked_until < now()`
  - Desde a Fase 6 o claim cobre **dois** estados prontos: `pending` (a descobrir) e `selecting` com `pages_list` (a analisar, CA-006.3). O lease vale para os dois
  - O vencimento é calculado pelo relógio do **banco** (`select now()` na mesma transação), não pelo do processo: dois workers com relógios diferentes gravariam leases incomparáveis e um roubaria o job do outro sem que ninguém tivesse morrido — é a mesma razão que levou o heartbeat de worker da Fase 5 a medir a idade pelo relógio do banco
  - _Critério:_ CA-011.2 — teste de integração com duas conexões concorrentes: cada job é assumido uma única vez (`test_claims_concorrentes_nunca_pegam_o_mesmo_job`, mantido). Lease: `test_claim_grava_o_lease_com_o_relogio_do_banco`, `test_cada_assuncao_tem_o_proprio_token`, `test_job_com_lease_em_vigor_nao_entra_na_fila` e `test_job_pending_com_lease_vencido_volta_para_a_fila`

- [x] **T-011.4** Implementar `worker_loop()` em `worker.py` _(Fase 5: `Worker.run`)_
  - Claim → processa → libera; fila vazia dorme 2s; `WORKER_CONCURRENCY` tasks por processo; `SIGINT`/`SIGTERM` libera lock
  - _Critério:_ CA-011.4 — com `WORKER_CONCURRENCY=4`, 4 jobs são processados em paralelo (`test_worker_concurrency_limita_jobs_simultaneos`, também com 2 e 1). "Libera o lock" = devolver o job para a fila (`pending`, ou `selecting` quando a seleção já está gravada); desde a T-011.1 isso também limpa `locked_until`/`lock_token`, e o fim normal do processamento solta o lease por `release_lease`

- [x] **T-011.5** Implementar heartbeat de job e de worker
  - Job: `UPDATE ... SET locked_until = now() + 5min WHERE id=:id AND lock_token=:token` a cada 30s (`renew_lease`); token divergente aborta o processamento, sem devolver o job para a fila — ele já é de outro worker, e mexer nele atrapalharia quem o está processando
  - Worker: upsert em `worker_heartbeats` a cada 30s — **feito na Fase 5** (`SqlWorkerHeartbeats`), com `/healthz` reportando `stale`
  - Reassunção: `requeue_expired()` devolve para a fila o job cujo lease venceu, rodando na subida e a cada `LEASE_REAP_INTERVAL_SECS`. Job com `pages_list` volta para `selecting`, não para o início — a escolha do usuário continua valendo (CA-014.3)
  - Falha de banco na renovação **não** aborta o job: a próxima tentativa renova, e só o silêncio até o fim do prazo entrega o job a outro worker (30s de intervalo para 5 min de lease = nove falhas seguidas)
  - _Critério:_ CA-011.3 — job com heartbeat parado por 5 min é reassumido (`test_varredura_devolve_para_a_fila_o_job_de_lease_vencido`, `test_outro_worker_reassume_o_job_e_o_primeiro_aborta`, `test_job_de_worker_morto_e_retomado_na_subida` com app e banco reais); renovação em `test_worker_renova_o_lease_do_job_enquanto_ele_roda`; abandono em `test_token_divergente_aborta_o_processamento_sem_tocar_no_job`; `/healthz` reporta `worker: stale` (`test_healthz` da Fase 5)

- [x] **T-011.6** Implementar limite de tentativas
  - Após `MAX_JOB_ATTEMPTS` (default: 3), job vira `failed` com `error_message` explicativo
  - O corte acontece **no claim**, antes de contar a tentativa seguinte: job com 3 tentativas e limite 3 já teve as três chances. Reprovar não gasta uma quarta, e o claim segue para o próximo da fila em vez de devolver "fila vazia" — parar no esgotado deixaria o worker dormindo 2s com jobs bons esperando atrás dele
  - _Critério:_ CA-011.5 verificado — `test_claim_reprova_o_job_que_esgotou_as_tentativas`, `test_claim_segue_a_fila_depois_de_reprovar`, `test_sem_max_attempts_o_job_e_sempre_reassumido` e, com app e banco reais, `test_job_que_esgotou_as_tentativas_e_reprovado_na_subida`

- [x] **T-011.7** Exibir aviso de worker ausente na UI _(Fase 5)_
  - Sem heartbeat nos últimos 60s e `RUN_EMBEDDED_WORKER=false` → banner "Nenhum worker ativo: rode `make worker`"
  - _Critério:_ CA-011.6 verificado — `test_banner_de_worker_ausente` (5 cenários, 3 páginas) e `test_sem_worker_embutido_job_espera_e_ui_avisa_ate_o_worker_separado`

> **Estado:** 7/7 — fase concluída. 1281 testes passando (`make check` limpo), 50 deles novos
> nesta fase, entre unitários do domínio e do worker, integração com PostgreSQL real e dois testes
> de app inteiro subindo com worker embutido.
>
> **Decisões tomadas na fase:**
>
> 1. **`save` não escreve o lease.** `apply_job_to_row` copia tudo da entidade menos
>    `locked_until`/`lock_token`. O caso de uso guarda a entidade lida no início do job e a grava a
>    cada página; copiar o lease dela de volta desfaria todos os heartbeats dados desde a leitura e
>    empurraria `locked_until` para o passado — entregando a outro worker um job que está sendo
>    processado agora. O lease é escrito só por `claim_next_ready`, `renew_lease`, `release_lease` e
>    `requeue_expired`, e a exceção é o job **terminal**, cujo `save` solta o lease porque ele não
>    está mais nas mãos de ninguém. Há teste contra o banco real para essa regra
>    (`test_save_durante_o_processamento_nao_desfaz_o_heartbeat`).
> 2. **Reassunção em dois passos, não na consulta da fila.** O job de worker morto está em
>    `discovering`/`crawling`/`analyzing`, e não nos dois estados prontos. Em vez de alargar a
>    consulta da CA-011.2 para aceitar job em andamento, uma varredura devolve o job vencido para a
>    fila (`requeue_expired`) e o claim normal o assume em seguida. Assim a retomada reaproveita o
>    caminho que já existia desde a Fase 5 — inclusive a regra de voltar para `selecting` quando a
>    seleção está gravada — e `claim_next_ready` continua sendo exatamente a consulta da spec.
> 3. **O fim do processamento solta o lease.** Sem isso, o job que para em `selecting` esperando a
>    escolha do usuário ficaria cinco minutos sem poder ser assumido depois que a seleção chegasse:
>    a segunda metade da análise esperaria o lease da primeira vencer. O teste de ponta a ponta da
>    seleção manual (Fase 6) é quem pega essa regressão.
> 4. **Token divergente não devolve o job para a fila.** Perder o lease significa que outro worker
>    já assumiu o job; devolvê-lo à fila ou gravar qualquer coisa nele atrapalharia o novo dono.
>    O worker aborta o processamento, não toca no job e segue para o próximo da fila.
> 5. **O limite de tentativas corta no claim.** Reprovar o job esgotado é feito por quem tentaria
>    assumi-lo, na mesma transação, e a fila **segue** para o próximo candidato em vez de devolver
>    "fila vazia" — parar no esgotado deixaria o worker dormindo 2s com jobs bons atrás dele.
>    Reprovar não conta mais uma tentativa: com `MAX_JOB_ATTEMPTS=3`, três execuções é o que o job
>    teve.

---

## Fase 12 — Controle de Crawling e Cancelamento

### SPEC-012 — Controle de Concorrência por Domínio

- [x] **T-012.1** Criar migração `0010_domain_locks` (`domain_locks(domain, slot, job_id, acquired_at, expires_at)`)
  - Chave primária **composta** `(domain, slot)`, não só `domain`: com uma linha por domínio, `MAX_CONCURRENT_CRAWLS_PER_DOMAIN=2` não teria onde registrar o segundo job permitido e a variável da CA-005.6 viraria enfeite. Com o default 1, a tabela tem exatamente um registro por domínio (`slot = 0`), que é o desenho descrito na spec — a divergência está declarada na SPEC-012
  - Sem FK para `jobs`: o registro é um lock operacional, não um dado da análise. Com CASCADE, excluir uma análise mexeria no lock de um crawl em andamento; com RESTRICT, a exclusão da CA-001.10 falharia até o lock vencer
  - Índice em `expires_at` para a limpeza de locks vencidos (SPEC-021); a tomada do slot é sempre por chave primária
  - _Critério:_ migração sem erro — `alembic upgrade head` aplicado sobre o banco de desenvolvimento com dados, `downgrade`/`upgrade` fecham o ciclo e `alembic check` não acusa divergência entre modelos e migrações

- [x] **T-012.2** Implementar `acquire_domain_lock()` / `release_domain_lock()` (`SqlDomainLocks`)
  - `INSERT ... ON CONFLICT (domain, slot) DO UPDATE ... WHERE domain_locks.expires_at < now() OR domain_locks.job_id = :job_id`, com `RETURNING slot` — é o `RETURNING` que diz se a linha é nossa: `rowcount = 0` não distinguiria "slot ocupado" de "nada mudou"
  - A cláusula `OR job_id = :job_id` torna a tomada idempotente para o mesmo job: a segunda passada de worker do mesmo job (CA-006.3) retoma o próprio slot em vez de esperar por si mesma
  - `release` só apaga o slot do próprio job; `renew` só empurra o vencimento do próprio job. Todos os prazos saem do `now()` do banco, a mesma fonte que o `WHERE` compara
  - _Critério:_ CA-012.1 — dois workers no mesmo domínio: apenas um adquire (`test_dois_workers_no_mesmo_dominio_so_um_adquire`, contra PostgreSQL real), mais `test_limite_de_dois_aceita_dois_jobs_e_recusa_o_terceiro`, `test_o_mesmo_job_retoma_o_proprio_slot`, `test_release_so_apaga_o_slot_do_proprio_job` e `test_dominios_diferentes_tem_slots_independentes`

- [x] **T-012.3** Integrar locks no `worker_loop`
  - `Worker.process_next` toma o slot depois do claim e antes de chamar o runner; sem slot, `wait_for_domain_slot` grava `queued_domain_limit` com `locked_until = now() + 30s` (`DOMAIN_RETRY_SECS`) e o consumidor segue para o próximo job da fila, em vez de ficar parado
  - A espera reusa `locked_until` como "não tente antes disto": `queued_domain_limit` virou o **terceiro estado pronto** de `claim_next_ready`, ao lado de `pending` e `selecting` com `pages_list`. Assim a volta não precisou de um laço próprio, e o job retomado passa pelo mesmo caminho de sempre (`returned_to_queue` escolhe entre `pending` e `selecting`, preservando a seleção do usuário)
  - A espera **não** gasta tentativa: `claim_next_ready` já havia incrementado `attempts`, e `waiting_for_domain_slot` desfaz o incremento. Sem isso, um domínio ocupado gastaria `MAX_JOB_ATTEMPTS` em esperas de 30s e reprovaria um job que nunca chegou a rodar (CA-011.5)
  - O slot vence junto com o lease do job e é renovado pelo mesmo tique de heartbeat; é liberado no `finally` de `process_next`, antes do lease — conclusão, falha, cancelamento ou encerramento do worker
  - Falha de banco na tomada conta como "sem slot": o job espera 30s e tenta de novo, o que é mais seguro do que crawlear sem saber quantos workers estão no mesmo site
  - _Critério:_ CA-012.3 — job travado por timeout libera o slot (`test_slot_vencido_e_tomado_pelo_proximo_job`, `test_slot_vencido_e_tomado_automaticamente` e `test_renew_empurra_o_vencimento_do_slot` no banco real), mais `test_slot_e_devolvido_quando_o_job_falha`, `test_slot_e_devolvido_quando_o_worker_encerra` e `test_heartbeat_renova_o_slot_junto_com_o_lease`. CA-012.1 de ponta a ponta no worker: `test_dois_jobs_do_mesmo_dominio_nao_crawleiam_juntos`, `test_limite_maior_que_um_libera_o_segundo_job`, `test_espera_por_slot_nao_gasta_tentativa` e, no banco, `test_job_sem_slot_espera_e_volta_para_a_fila_no_prazo` e `test_job_com_selecao_volta_da_espera_para_a_analise`

- [x] **T-012.4** Emitir mensagem de espera no SSE
  - `Job.domain_wait_message` devolve `"Aguardando slot de crawl para <domínio>..."` **só** em `queued_domain_limit`; o payload do SSE a carrega em `domain_wait_message`, e a tela de progresso a mostra (e a apaga sozinha quando o slot aparece)
  - A mensagem mora na entidade, não no template: quem precisa dela primeiro é o stream, porque é lá que a CA-012.2 a pede
  - O stream **não** encerra nessa espera, ao contrário do que faz em `selecting`: dali o job sai sozinho, assim que outro worker liberar o domínio, e é justamente enquanto ele espera que a tela precisa dizer por que nada acontece
  - _Critério:_ CA-012.2 verificado no stream — `test_payload_do_sse_anuncia_a_espera_por_slot` e `test_payload_do_sse_sem_espera_nao_tem_aviso` (o payload é exatamente o que o SSE emite; abrir o stream de um job em espera não retornaria nunca, porque ele não é terminal), mais `test_progresso_mostra_a_espera_por_slot` na tela

### SPEC-013 — Cancelamento Manual de Jobs

- [x] **T-013.1** ~~Criar migração `0011_job_cancel`~~ — nada a fazer: `jobs.cancelled_at` existe desde a `0001_initial`
  - A coluna, o status `cancelled` e as transições de todo status ativo para ele nasceram com o schema (Fase 1). Uma revisão vazia só para ocupar o número não mudaria nenhum banco e esconderia esse fato; o número fica registrado como não usado aqui e na SPEC-013, e a cadeia vai da `0010_domain_locks` direto para a `0012_idempotency` — mesmo tratamento dado a `jobs.attempts` na `0009`
  - _Critério:_ migração sem erro — satisfeito pelo schema existente; `alembic check` limpo confirma que não falta coluna nenhuma

- [x] **T-013.2** Implementar `POST /jobs/{id}/cancel`
  - `CancelJobUseCase` marca `cancelled` (e `cancelled_at`) em qualquer status ativo e levanta `JobAlreadyFinished` em terminal; a rota traduz em `303` para o dashboard do job e `400`
  - Volta para o dashboard, e não para a tela de progresso: o job parou, e o que interessa a partir dali é o que ele chegou a analisar
  - Cancelar um job já cancelado é `400`, não operação sem efeito: reescrever `cancelled_at` apagaria a hora em que o usuário de fato cancelou
  - _Critério:_ CA-013.1 verificado para cada status — `test_cancelar_redireciona_para_o_dashboard` (6 status ativos, um por parâmetro) e `test_cancelar_job_terminal_devolve_400` (3 terminais), mais os unitários do caso de uso em `tests/unit/application/test_cancel_job.py`

- [x] **T-013.3** Verificar cancelamento no worker
  - `RunAnalysisUseCase._process` relê o job **antes de cada página** (não a cada cinco): a consulta já acontece nesse ponto do laço, para gravar o progresso, e checar antes de cada download é mais barato do que baixar uma página que ninguém vai ler
  - Detectado o cancelamento, o laço para, o job não é levado a `completed` e as páginas já analisadas ficam; o slot de domínio é liberado no `finally` de `process_next`
  - Como todo terminal, `cancelled` solta o lease no mesmo `save`. Isso não entrega o job a outro worker (nenhum terminal é candidato ao claim) e a renovação recusada já tinha tratamento: o worker reconsulta o job, vê que terminou e não anuncia reassunção nenhuma (CA-011.3)
  - _Critério:_ CA-013.2 — job para em até 5 páginas após o cancelamento (`test_cancelamento_interrompe_o_laco`: para na página seguinte e preserva a analisada), liberação do slot em `test_slot_e_devolvido_quando_o_job_falha`/`test_slot_e_devolvido_quando_o_worker_encerra` e, no banco, `test_job_cancelado_nao_volta_para_a_espera`

- [x] **T-013.4** Atualizar UI para `cancelled`
  - Badge cinza "Cancelado" na lista de análises recentes, no histórico do domínio e no cabeçalho do resultado; "Análise cancelada pelo usuário" na tela de progresso, no lugar do andamento; botão "Cancelar" enquanto o job está ativo, some ao terminar (o JS esconde o botão quando o SSE anuncia estado terminal)
  - Cinza de propósito: cancelado não é falha (🔴) nem aviso (⚠️) — a análise parou porque alguém mandou parar
  - _Critério:_ CA-013.3 verificado — `test_lista_marca_o_job_cancelado_com_badge_cinza`, `test_progresso_de_job_cancelado_mostra_a_mensagem`, `test_progresso_de_job_ativo_tem_botao_cancelar` e `test_status_sse_de_job_cancelado_encerra_o_stream`

### SPEC-014 — Deduplicação e Idempotência

- [x] **T-014.1** Implementar deduplicação de 5 min em `POST /analyze`
  - `JobRepository.active_for_url(url, within_secs=300)` consulta o índice `(url, created_at)` com o corte de tempo do banco; havendo job ativo, a rota redireciona para `?dedup=true` e **não** cria job nem registra linha no log de atividades — nada aconteceu além de um clique repetido
  - A URL comparada é a normalizada, não a digitada: `exemplo.com` e `https://exemplo.com/` são o mesmo pedido. Job já terminado não deduplica: o que a CA recusa é a segunda submissão do formulário, não a reanálise
  - _Critério:_ CA-014.1 — dois POSTs seguidos criam um único job (`test_dois_posts_seguidos_criam_um_job_so`), mais `test_dedup_compara_a_url_normalizada`, `test_job_terminado_nao_impede_reanalise`, `test_sites_diferentes_nao_se_deduplicam`, `test_tela_do_job_reaproveitado_explica_o_porque` e, no banco, `test_active_for_url_*`

- [x] **T-014.2** Criar migração `0012_idempotency` e implementar `Idempotency-Key`
  - Tabela `idempotency_keys(key PK, job_id, created_at)` + `SqlIdempotencyKeys`: `remember` é `INSERT ... ON CONFLICT DO NOTHING` e devolve o job **que vale** — com `DO UPDATE`, dez requisições simultâneas com a mesma chave criariam dez jobs e a tabela guardaria só o último
  - `POST /analyze` aceita o cabeçalho: repetição dentro de 24h devolve o job original com `Idempotency-Replayed: true`; chave acima de 255 caracteres é `400` (truncar faria duas chaves virarem a mesma); chave que aponta para job excluído é liberada, porque "o job original" não existe mais
  - **Fechada na Fase 13:** faltava o par `202` (criação) / `200` (replay), que uma rota de formulário não tem como dar — em `/analyze` os dois casos são `303`. A T-015.3 acoplou o mesmo repositório ao `POST /api/v1/jobs` e completou a CA
  - _Critério:_ CA-014.2 — mesma chave enviada 10× cria 1 job (`test_mesma_chave_de_idempotencia_dez_vezes_cria_um_job`, com o cabeçalho de replay em todas as repetições e ausente na primeira; `test_mesma_chave_dez_vezes_guarda_um_job_so` no banco real), mais `test_chave_diferente_cria_job_novo`, `test_chave_de_job_excluido_e_liberada`, `test_chave_longa_demais_e_recusada`, `test_url_invalida_com_chave_nao_grava_a_chave` e `test_chave_fora_da_janela_nao_e_replay`

- [x] **T-014.3** Garantir não-reprocessamento de páginas
  - Constraint `uq_pages_job_url` em `pages(job_id, url)`; a migração apaga duplicatas anteriores antes de criá-la, mantendo a linha mais antiga de cada par — é a que anotações, status e sugestões de reescrita já referenciam
  - O worker já pulava página existente e contava o progresso (`PageRepository.exists`, Fase 1), e as URLs descobertas e ignoradas já eram `ON CONFLICT DO NOTHING` (Fases 3 e 6). O que faltava era a garantia no schema: o pulo depende de o worker lembrar de perguntar
  - _Critério:_ CA-014.3 — restart no meio da análise não duplica páginas (`test_pagina_repetida_no_mesmo_job_e_recusada_pelo_schema`, `test_a_mesma_url_em_jobs_diferentes_continua_valendo`, somados aos testes de retomada da Fase 11 que já exercem o restart com banco real)

> **Estado:** 11/11 — fase concluída. 1352 testes passando (`make check` limpo: ruff, mypy strict e
> suíte inteira), 71 deles novos nesta fase: unitários do domínio, do caso de uso de cancelamento e do worker
> (slots de crawl), integração com PostgreSQL real para `domain_locks`, `idempotency_keys`, a espera
> na fila e a unicidade de `pages(job_id, url)`, e testes de borda HTTP para cancelamento,
> deduplicação e `Idempotency-Key`.
>
> **Decisões tomadas na fase:**
>
> 1. **Chave composta `(domain, slot)` em vez de `domain PK`.** Divergência declarada na SPEC-012:
>    com uma linha por domínio, `MAX_CONCURRENT_CRAWLS_PER_DOMAIN=2` não teria onde registrar o
>    segundo job permitido, e a CA-012.1 ("no máximo N") não seria verificável acima de 1. Com o
>    default 1 o schema é exatamente o descrito: uma linha por domínio.
> 2. **A espera por slot reusa `locked_until`.** `queued_domain_limit` virou o terceiro estado
>    pronto da fila, com `locked_until` lido como "não tente antes disto". A alternativa — uma
>    coluna `retry_at` e um laço que devolvesse o job à fila — acrescentaria agenda e varredura
>    para repetir o que a consulta da fila já faz, comparando a mesma coluna com o mesmo `now()`.
> 3. **Esperar não é tentar.** `waiting_for_domain_slot` desfaz o `attempts` que o claim
>    incrementou. Sem isso, três esperas de 30s em um domínio ocupado reprovariam, por
>    `MAX_JOB_ATTEMPTS`, um job que nunca chegou a baixar uma página — e a mensagem de falha diria
>    "esgotou as tentativas de processamento", que seria falso.
> 4. **O slot de domínio vence e renova junto com o lease do job.** Um prazo próprio exigiria um
>    segundo heartbeat e teria o mesmo dono; assim, o worker que morre para de renovar os dois ao
>    mesmo tempo, e um crawl mais longo que o prazo continua dono do slot.
> 5. **A `0011` não foi criada.** `jobs.cancelled_at` existe desde a `0001_initial`. Uma revisão
>    vazia para ocupar o número não mudaria banco nenhum e esconderia isso de quem lê a cadeia;
>    o número fica registrado como não usado, como já se fez com `jobs.attempts` na `0009`.
> 6. **Cancelar é marcar, não mandar parar.** Quem processa o job pode ser outro processo, em outra
>    máquina, e não há canal para interrompê-lo. A rota grava `cancelled` e responde na hora; o
>    worker lê a marca entre as páginas, para e solta o slot. Por isso o cancelamento é verificado
>    **antes de cada página**, e não a cada cinco: a consulta já estava ali, para gravar progresso.
> 7. **Cancelamento não gera linha no log de atividades.** A CA-010.4 enumera as ações registradas,
>    e cancelamento não está entre elas; acrescentar uma sétima ação mudaria o contrato da SPEC-010
>    por conta própria. O que o cancelamento deixa gravado é `cancelled_at`, no próprio job.
> 8. **Chave de idempotência repetida não sobrescreve.** `ON CONFLICT DO NOTHING` + leitura na mesma
>    transação: quem perde a corrida recebe de volta o job de quem ganhou e descarta o seu. Com
>    `DO UPDATE`, dez requisições simultâneas com a mesma chave criariam dez jobs — o oposto da CA.
> 9. **Chave longa demais é recusada, não truncada.** Cortar em 255 faria duas chaves diferentes com
>    o mesmo prefixo virarem a mesma chave, e a segunda requisição receberia o job da primeira.
>    Mesma régua da anotação acima do limite, na Fase 10.

---

## Fase 13 — API Local e Webhooks

### SPEC-015 — API REST Local

- [x] **T-015.1** Criar `interface/api/` com `APIRouter` em `/api/v1` e schemas Pydantic
  - `interface/api/v1.py` (rotas), `schemas.py` (entrada/saída) e `errors.py` (formato único); middleware carimba `X-API-Version: 1` em toda resposta de `/api/v1`, inclusive nas que o FastAPI gera sozinho
  - Handlers de `ApiError`, `HTTPException`, `RequestValidationError` e `Exception` registrados no app inteiro, mas só agindo sobre o prefixo da API — um `404` de `/jobs/<id>` continua sendo a página de erro do FastAPI, e uma exceção inesperada fora da API é relançada. O `500` da API tem mensagem fixa, sem o texto da exceção (caminho de arquivo, SQL, configuração): o detalhe fica no log
  - `ApiError` é exceção comum e não `dataclass(frozen=True, slots=True)`: o Starlette zera `__traceback__` ao tratá-la, e a dataclass congelada recusaria a atribuição — o erro da API viraria `TypeError` 500
  - _Critério:_ CA-015.7 — erro de validação retorna o formato padronizado (`test_corpo_sem_url_da_400_e_nao_422`, `test_campo_desconhecido_no_corpo_da_400`), o `500` também (`test_falha_inesperada_na_api_vira_500_no_formato_padrao`, que confere a ausência do traceback no corpo; `test_falha_na_ui_nao_e_convertida_em_json`), com o carimbo de versão também no erro (`test_toda_resposta_da_api_carimba_a_versao`) e sem alcançar a UI (`test_a_ui_nao_carimba_a_versao_da_api`)

- [x] **T-015.2** Implementar dependência de autenticação opcional por `API_KEY`
  - `interface/api/security.py`: sem `API_KEY`, acesso livre; com ela, exige `X-API-Key` comparado por `secrets.compare_digest` — `==` sairia no primeiro byte diferente e o tempo de resposta vazaria o prefixo correto
  - Chave ausente e chave errada dão a mesma `401` com mensagens diferentes: a distinção ajuda quem configura o script e não conta nada a quem não tem a chave, já que "faltou o header" é visível na própria requisição
  - _Critério:_ CA-015.1 — chave errada → `401`; chave certa → `200` (`test_chave_errada_da_401_e_chave_certa_passa`), proteção também na criação (`test_a_chave_protege_tambem_a_criacao`) e a UI segue aberta (`test_a_chave_nao_protege_a_ui`)

- [x] **T-015.3** Implementar `POST /api/v1/jobs`
  - Body `{"url","auto_select","weight_profile"}`; validação de SSRF pela função compartilhada com o formulário (`interface/url_check.validate_crawl_url`); `202` com `job_id`/`status`/`status_url`; aceita `Idempotency-Key` (T-014.2) e devolve `200` + `Idempotency-Replayed: true` na repetição
  - **Fecha a CA-014.2:** é esta rota que tem o par de códigos que `/analyze` não pode dar. A corrida do `INSERT` da chave é tratada igual: quem perde remove o próprio job e devolve o de quem ganhou
  - A deduplicação de 5 minutos da CA-014.1 **não** vale aqui — ela é do duplo clique no formulário; um script que pede duas análises de propósito recebe duas
  - _Critério:_ CA-015.2 verificado (`test_cria_job_devolve_202_e_status_url`, `test_auto_select_falso_deixa_o_job_para_a_selecao`, `test_url_bloqueada_pela_politica_da_400_no_formato_padrao`), mais CA-014.2 (`test_mesma_idempotency_key_devolve_200_e_o_mesmo_job`, `test_dez_envios_da_mesma_chave_criam_um_job_so`, `test_chave_de_job_excluido_e_liberada`) e `test_sem_chave_duas_chamadas_criam_dois_jobs`

- [x] **T-015.4** Implementar `GET /api/v1/jobs/{id}` e `GET /api/v1/jobs`
  - `JobRepository.search` devolve `JobPage(total, items)` — total e página na mesma transação, porque contar e listar em chamadas separadas poderiam discordar se um job terminasse entre elas
  - O filtro `site` compara o **host** extraído da URL (`split_part` no SQL, `host_filter` para normalizar o parâmetro): `LIKE 'https://exemplo.com%'` casaria também `exemplo.com.br`. Aceita tanto `exemplo.com` quanto a URL inteira
  - _Critério:_ CA-015.3 e CA-015.4 — `limit=500` é truncado para 100 (`test_limit_acima_de_cem_e_truncado`), campos exatos no detalhe (`test_detalhe_do_job_tem_os_campos_da_ca`), filtros e paginação (`test_listagem_filtra_por_site_e_status`, `test_listagem_pagina_e_conta_o_filtro_inteiro`, `test_filtro_de_site_nao_casa_dominio_parecido`) e o mesmo no banco real (`test_search_filtra_por_host_e_conta_o_total`)

- [x] **T-015.5** Implementar `GET /api/v1/jobs/{id}/results`
  - Payload completo da CA-015.5, com `score_type`/`score_disclaimer` (CA-001.5b) como no export JSON; job não concluído → `409 job_not_completed`
  - "Não concluído" inclui `failed` e `cancelled`: resultado parcial faria um pipeline decidir sobre metade das páginas sem ter como perceber, e o motivo está no `GET /api/v1/jobs/{id}`
  - _Critério:_ CA-015.5 verificado (`test_resultados_trazem_paginas_e_criterios`, `test_pagina_com_erro_vem_sem_criterio`, `test_resultados_de_job_em_andamento_da_409`, `test_resultados_de_job_cancelado_tambem_da_409`)

- [x] **T-015.6** Implementar `POST /api/v1/jobs/{id}/cancel`
  - Reutiliza o `CancelJobUseCase` da tela: o cancelamento é a mesma marca no banco que o worker lê entre as páginas (CA-013.2), e não uma ordem ao processo que está analisando
  - _Critério:_ CA-015.6 verificado (`test_cancela_job_ativo` grava `cancelled_at`; `test_cancelar_job_terminado_da_400` com `error: job_already_finished`; `test_cancelar_job_inexistente_da_404`)

- [x] **T-015.7** Implementar rate limit por IP
  - `interface/api/ratelimit.py`: janela deslizante em memória com os instantes das requisições, `API_RATE_LIMIT` (default 120) por minuto; dependência do **router inteiro**, para que rota nova não nasça de fora dela
  - Guardar instantes e não um contador com reset é o ponto: o contador deixaria passar o dobro do limite na virada do minuto. O balde é `request.client.host`, nunca `X-Forwarded-For` lido na rota — o header é escolhido pelo cliente
  - `API_RATE_LIMIT=0` desliga o limite em vez de barrar tudo, como `MAX_PAGES_PER_JOB=0` conclui o job com aviso
  - _Critério:_ CA-015.9 — requisição 121 em 60s retorna `429` (`test_requisicao_121_em_60s_e_barrada`), com `Retry-After` na resposta real (`test_requisicao_acima_do_limite_da_429_com_retry_after`), janela que desliza (`test_janela_desliza_em_vez_de_zerar_na_virada`) e sem alcançar a UI (`test_rate_limit_nao_alcanca_a_ui`)

- [x] **T-015.8** Documentar a API
  - OpenAPI em `/api/docs` e `/api/openapi.json` (as rotas da UI são `include_in_schema=False`, então a doc é só da API); seções "API local (`/api/v1`)" e "Webhooks" no README, com um exemplo `curl` por endpoint; links "Webhooks" e "API" na navbar
  - _Critério:_ CA-015.8 — Swagger lista todos os endpoints com schemas (`test_openapi_descreve_todos_os_endpoints` confere os quatro caminhos, o `requestBody` e o `ErrorResponse` do `400`; `test_swagger_ui_responde`; `test_a_ui_nao_aparece_na_openapi`)

### SPEC-016 — Webhooks de Notificação

- [x] **T-016.1** Criar migração `0013_webhooks`
  - `webhooks(id, url, events JSONB, secret, active, status, failure_count, created_at)`
  - `webhook_deliveries(id, webhook_id FK CASCADE, event, payload JSONB, status_code, response_ms, error, attempt, next_retry_at, created_at)`
  - `active` e `status` são colunas distintas de propósito: pausado pelo usuário e suspenso por falha pedem ações diferentes na UI. O índice de `next_retry_at` é a fila de reenvio que o laço do worker consulta
  - _Critério:_ migração sem erro — `upgrade head` aplicado sobre banco novo a partir da `0002`, `downgrade 0012_idempotency` desfaz as duas tabelas, e `alembic check` não acusa divergência entre modelos e migrações

- [x] **T-016.2** Implementar rotas de webhook
  - `GET /settings/webhooks`, `POST /settings/webhooks` (gera `secret` de 32 bytes hex), `POST /settings/webhooks/{id}/toggle`, `/test`, `/delete` e `/reactivate` (acrescentada: é a saída manual de `failing` que a CA-016.4 exige, e misturá-la ao `toggle` faria "retomar" apagar um aviso que ninguém leu)
  - A exibição única passa por `interface/secret_reveal.OneShotSecrets`: o `POST` deposita, a tela seguinte consome, a segunda carga não encontra nada. Query string reapareceria a cada recarga e ficaria no histórico; renderizar direto no `POST` faria um F5 cadastrar outro webhook
  - _Critério:_ CA-016.1 e CA-016.5 — recarregar a página não reexibe o `secret` (`test_segredo_de_32_bytes_aparece_uma_unica_vez`), cadastro sem evento ou com evento inválido é recusado, `toggle` alterna `active` e o receptor local (`127.0.0.1:9000`) é aceito

- [x] **T-016.3** Implementar dispatcher em `infrastructure/webhooks/dispatcher.py`
  - Ao final do job, o `AnalysisRunner` chama `NotifyJobWebhooksUseCase`, que monta o corpo e **enfileira** uma entrega por assinante; o envio (POST com timeout de 10s, assinado com HMAC-SHA256 e `X-GEO-Signature`) roda no laço do worker, em task separada
  - Enfileirar antes de enviar é o ponto: um worker que caísse entre o fim do job e o envio perderia o evento sem deixar rastro. `serialize` produz o JSON uma vez e tanto o HMAC quanto o POST usam aqueles bytes — serializar duas vezes publicaria assinatura que não confere
  - Job cancelado não gera evento; `geo_score_avg` vem `null` quando nenhuma página pôde ser analisada (critério da CA-007.1); `regression.detected` sai ao lado do evento de status, lido do alerta já gravado no job
  - _Critério (TDD com respx):_ CA-016.2 e CA-016.3 — assinatura verificável recalculando o HMAC do corpo bruto (`test_assinatura_e_recalculavel_pelo_receptor`, `test_flush_envia_o_corpo_assinado_para_a_url_cadastrada`), cabeçalhos e corpo byte a byte no `respx` (`test_envia_corpo_bruto_e_cabecalhos_da_assinatura`), só os assinantes recebem (`test_enqueue_grava_uma_entrega_por_assinante`, `test_webhook_pausado_ou_suspenso_nao_recebe`) e o aviso sai depois do estado final gravado (`test_o_aviso_sai_depois_do_estado_final_gravado`)

- [x] **T-016.4** Implementar retry persistente com backoff
  - Falha → `next_retry_at` em 1min, 5min, 30min; esgotadas as três reentregas → `status='failing'` e envio suspenso; `claim_due` zera `next_retry_at` no mesmo commit que seleciona a linha (`FOR UPDATE SKIP LOCKED`), de modo que worker embutido e separado nunca enviem a mesma entrega
  - Leitura adotada das duas vezes "3" da CA: as "até 3 tentativas" são as três reentregas e as "3 falhas consecutivas" são essas mesmas — a escada tem três degraus, e lê-la como duas reentregas deixaria o de 30 minutos sem uso
  - Entrega aceita zera `failure_count` mas **não** tira de `failing`: a CA pede reativação manual, e um `ping` que religasse sozinho apagaria o aviso. Redirecionamento não é seguido — um `301` entregaria o corpo assinado a um endereço não cadastrado
  - _Critério:_ CA-016.4 verificado, inclusive após reinício do worker — `test_quatro_falhas_suspendem_o_webhook_e_param_o_envio`, `test_falha_marca_reenvio_em_um_minuto_e_nao_suspende`, `test_sucesso_depois_de_falha_zera_a_contagem`, `test_reenvio_repete_exatamente_o_mesmo_corpo`, `test_entrega_assumida_nao_sai_duas_vezes_na_mesma_rodada`, e no banco real `test_claim_due_assume_so_o_vencido_e_tira_da_fila` e `test_reenvio_marcado_para_o_futuro_sobrevive_ao_restart`; no worker, `test_o_laco_varre_na_subida_e_nao_so_depois_do_intervalo` e `test_falha_na_entrega_nao_derruba_o_worker`

- [x] **T-016.5** Implementar `GET /settings/webhooks/{id}/deliveries`
  - Últimas 20 tentativas com timestamp, evento, status code e tempo de resposta; botão "Reativar" para `failing`; o botão "testar" entrega o `ping` **na hora** (`send_now`), porque quem clicou está olhando a tela — e ele vai mesmo para um webhook pausado ou suspenso, que é como se confere se o outro lado voltou antes de reativar
  - _Critério:_ CA-016.6 verificado — `test_listagem_mostra_as_ultimas_vinte_tentativas` (25 gravadas, 20 exibidas, da mais recente para a mais antiga), `test_listagem_mostra_status_tempo_e_tentativa`, `test_webhook_suspenso_mostra_aviso_e_botao_de_reativar`, `test_botao_testar_envia_ping_sintetico` e, no banco real, `test_listagem_de_entregas_respeita_o_limite_e_a_ordem`

---

## Fase 14 — Observabilidade e Manutenção

### SPEC-017 — Logs Estruturados

- [x] **T-017.1** Criar `logging_setup.py` com formatters `pretty` e `json`
  - `observability/logging_setup.py`: `JsonFormatter` e `PrettyFormatter`, escolhidos por `LOG_FORMAT`; nível por `LOG_LEVEL`; `bootstrap.configure_logging` passou a delegar para ele, de modo que web, worker e `make cleanup` continuam subindo pelo mesmo ponto
  - Handler **único** por processo, idempotente: web e worker embutido sobem no mesmo processo e chamam `configure_logging` os dois; um segundo handler duplicaria cada linha. Os handlers alheios da raiz ficam — tirá-los quebraria a captura de quem embarca o app (o `caplog` do pytest, por exemplo)
  - Uvicorn e SQLAlchemy perdem os próprios handlers e voltam a propagar, senão `LOG_FORMAT=json` deixaria de fora justamente o log de acesso HTTP. Com `LOG_LEVEL=debug`, `sqlalchemy.engine` fica em `WARNING`: em `DEBUG` ele emite cada SQL e afoga o log que o `debug` foi ligado para ler
  - A exceção vira **string** dentro do JSON: um traceback multilinha solto quebraria a promessa de um evento por linha, que é o que torna o arquivo processável por `jq`
  - _Critério:_ CA-017.1 — `LOG_FORMAT=json` emite uma linha JSON válida por evento (`test_json_emite_uma_linha_json_valida_por_evento`, `test_excecao_cabe_em_uma_linha_no_json`), `pretty` é o default e não é JSON (`test_pretty_e_o_default_e_nao_e_json`), terceiros adotam o formatter (`test_uvicorn_perde_os_proprios_handlers_e_propaga`) e configurar duas vezes não duplica (`test_configurar_duas_vezes_nao_duplica_a_linha`, `test_handler_de_terceiros_na_raiz_e_preservado`)

- [x] **T-017.2** Implementar contexto com `contextvars`
  - `log_context(job_id=..., page_url=..., criterion=...)` abre um escopo; um `ContextFilter` no handler injeta os campos em todo registro emitido dentro dele. O `AnalysisRunner` abre `job_id`, o `RunAnalysisUseCase` abre `page_url` por página e o `EvaluatePageUseCase` abre `criterion` por inferência
  - `contextvars` e não atributo de objeto: `WORKER_CONCURRENCY=2` processa dois jobs em tasks asyncio paralelas, e cada task precisa do próprio `job_id`. A restauração é por token, então o escopo aninhado soma campos e os desfaz na saída
  - Campo `None` é ignorado, para que quem não tem `page_url` não precise de um `if` antes de abrir o contexto
  - _Critério:_ CA-017.2 — log dentro da análise contém `job_id` sem passá-lo explicitamente (`test_log_dentro_do_contexto_carrega_job_id_sem_passa_lo`), contexto aninhado soma e é desfeito (`test_contexto_aninhado_soma_campos_e_e_desfeito_na_saida`), `None` não entra (`test_campo_none_nao_entra_no_contexto`) e o `pretty` mostra o sufixo só quando há contexto (`test_pretty_mostra_o_contexto_em_sufixo`, `test_sem_contexto_o_pretty_nao_ganha_colchetes_vazios`)

- [x] **T-017.3** Implementar mascaramento de segredos
  - Duas camadas, porque um segredo chega ao log de dois jeitos: **por valor** (`OPENROUTER_API_KEY`, `API_KEY` e a senha da `DATABASE_URL`, registrados na subida) e **por forma** (`secret=…`, `"token": "…"`, `Authorization: Bearer …`, `usuario:senha@host`). A segunda é o que cobre o `secret` de um webhook, que nasce em tempo de execução e nunca passou pela configuração
  - O filtro age sobre `record.getMessage()`, isto é, **depois** da interpolação: um segredo passado como argumento some igual a um embutido no texto. O traceback não passa por filtro nenhum — só vira texto dentro do formatter —, então os dois formatters mascaram a própria saída final; uma `OperationalError` do asyncpg costuma trazer a URL inteira do banco
  - `scrub_secrets()` é público porque o log não é a única saída com risco: a mensagem de erro do banco exibida em `/system` (CA-020.5) usa a mesma função, em vez de uma segunda regra que divergiria na primeira correção
  - Valor com menos de 4 caracteres não é registrado: mascarar `abc` em todo log tornaria o log ilegível sem proteger nada que se pareça com chave
  - _Critério:_ CA-017.4 — `grep` nos logs de teste não encontra nenhum segredo em claro (`test_grep_nos_logs_nao_encontra_nenhum_segredo`, nos quatro níveis), o segredo de webhook sai pela forma (`test_segredo_de_webhook_sai_pela_forma_mesmo_sem_ser_conhecido`), o traceback também (`test_traceback_com_a_url_do_banco_tambem_e_mascarado`) e a URL analisada continua visível (`test_url_analisada_e_logada_normalmente`)

### SPEC-018 — Métricas de Uso e Infraestrutura

- [x] **T-018.1** Adicionar `prometheus-client` e registry próprio
  - Dependência padrão (não extra): `/metrics` é funcionalidade do produto, e só a rota é condicionada. `infrastructure/metrics.py` cria um `CollectorRegistry` próprio — o registry default traria as métricas de processo da biblioteca e impediria dois apps na mesma execução de teste
  - _Critério:_ `make install` sem erro; `test_prometheus_client_e_dependencia_padrao` confere que ela está em `[project.dependencies]`

- [x] **T-018.2** Implementar `GET /metrics` condicionado a `METRICS_ENABLED`
  - A rota é registrada **sempre** e só responde com a variável ligada: registrá-la condicionalmente daria o mesmo `404` ao cliente, mas tiraria a rota do app montado em teste e faria o estado desligado deixar de ser testável
  - _Critério:_ CA-018.1 verificado nos dois estados — `test_desabilitado_responde_404`, `test_habilitado_responde_no_formato_texto_do_prometheus`, `test_o_default_e_desabilitado`

- [x] **T-018.3** Instrumentar jobs, páginas e LLM
  - `geo_llm_requests_total{outcome}` é contado por **inferência**, não por tentativa HTTP: as retentativas da CA-002.6 são a mesma inferência, e contá-las separadamente faria o total não bater com o número de critérios avaliados. `success` e `error` saem do `OpenRouterGateway`, `cache_hit` do `CachedLlmGateway` e `fallback` do `EvaluatePageUseCase`
  - O `fallback` entra por uma porta (`domain/ports/metrics.MetricsSink`, com `NullMetrics` por default) porque é o único dos quatro que só existe dentro do núcleo: de fora, uma heurística que substituiu o LLM é uma heurística qualquer. As outras três moram na infraestrutura e não precisam de injeção
  - `geo_llm_tokens_total` lê o bloco `usage` da resposta; resposta sem ele vale zero — o provedor não é obrigado a mandar contagem, e um `KeyError` aí derrubaria uma inferência que já tinha dado certo. `geo_job_duration_seconds` é observado pelo `AnalysisRunner` e só para job **terminado**: a passada que para em `selecting` mediria o tempo de leitura do usuário
  - As séries de `outcome` e `direction` nascem em zero, senão `{outcome="error"}` só apareceria depois do primeiro erro e um alerta sobre ela ficaria sem dado justamente enquanto tudo vai bem
  - _Critério:_ CA-018.2 — todas as séries aparecem após um job completo (`test_todas_as_series_aparecem`, que roda o fluxo inteiro pelo worker), mais `test_inferencia_boa_conta_success_e_os_tokens`, `test_inferencia_que_falha_conta_error_uma_vez_so`, `test_acerto_de_cache_nao_conta_como_success`, `test_criterio_que_cai_na_heuristica_conta_fallback` e `test_duracao_do_job_e_medida`

- [x] **T-018.4** Instrumentar infraestrutura
  - Middleware ASGI mede toda requisição, inclusive as da UI — `geo_http_*` é métrica de infraestrutura, e limitá-la a `/api/v1` esconderia as telas pesadas. O label `path` é o **padrão da rota** lido do `scope` depois do roteamento (`/jobs/{job_id}`), e requisição que não casou com rota nenhuma vira `<desconhecido>`: essa substituição é a própria proteção de cardinalidade, já que um varredor de URLs criaria uma série por caminho inventado
  - A medição fica em `finally` com status inicial `500`, para que uma exceção não tratada entre na contagem em vez de sumir dela — taxa de erro só serve se o erro aparecer
  - `geo_jobs_total`, `geo_pages_analyzed_total`, `geo_queue_pending_jobs` e `geo_db_pool_in_use` são **recalculados por consulta** a cada raspagem (`SqlSystemStats` + `DbSnapshot`), e não mantidos em memória: um contador em memória zeraria no restart e mentiria sobre o que o banco continua guardando. `count_ready()` reusa a mesma condição do `claim_next_ready` (`_ready_conditions()`), para que o painel não mostre uma fila que o worker não enxerga
  - Falha na leitura do banco **omite** as séries em vez de publicar zeros: um gráfico em zero parece um sistema parado, e não um sistema sem leitura
  - _Critério:_ CA-018.3 e CA-018.4 — contadores corretos após restart (`test_valores_acompanham_o_banco_sem_passar_por_contador_em_memoria`, que zera o processo entre duas coletas), `test_cada_coleta_consulta_de_novo`, `test_banco_fora_omite_as_series_em_vez_de_publicar_zeros`, `test_requisicao_http_e_contada_com_o_padrao_da_rota`, `test_url_com_id_nao_vira_serie_propria`, `test_fila_e_pool_vem_da_consulta` e, contra o PostgreSQL, `test_fila_usa_a_mesma_condicao_do_claim`

### SPEC-019 — Tracing Distribuído (opcional)

- [x] **T-019.1** Adicionar extra `[tracing]` ao `pyproject.toml`
  - `opentelemetry-sdk`, `opentelemetry-exporter-otlp` e as instrumentações de FastAPI/httpx/SQLAlchemy, fora das dependências padrão e fora do extra `dev`
  - _Critério:_ instalação padrão não baixa esses pacotes — `test_tracing_e_um_extra_e_nao_entra_na_instalacao_padrao`; os testes de span usam `importorskip` e são pulados sem o extra, que é a prova viva de que o resto da suíte roda sem ele

- [x] **T-019.2** Configurar pipeline OTLP condicional
  - `observability/tracing.py`: sem `OTLP_ENDPOINT` **nada** do OpenTelemetry é importado (os imports são lazy, dentro das funções), nenhum provider é montado e `span()` devolve um contexto vazio — o overhead é nulo de verdade, não "pequeno"
  - Com endpoint: `TracerProvider` com `service.name = "geo-analyzer"`, exportador OTLP e as instrumentações de FastAPI (no app), httpx e SQLAlchemy (no `sync_engine`). Falha de montagem vira aviso e o app segue sem tracing: um coletor fora do ar não pode impedir o app de analisar páginas. O `shutdown` do provider entra no fim do `open_runtime`, senão os últimos spans morrem na fila com o processo
  - _Critério:_ CA-019.2 — com Jaeger local, traces aparecem na UI; em teste, `test_sem_endpoint_nao_monta_nada`, `test_span_desligado_e_um_contexto_vazio`, `test_pacote_ausente_vira_aviso_e_segue_sem_tracing` e `test_falha_de_montagem_nao_derruba_o_processo`

- [x] **T-019.3** Criar spans do fluxo de análise
  - `analyze_job{job_id}` como raiz no `AnalysisRunner`; `discover_urls`, `crawl_page{url}`, `analyze_page{url}`, `llm_evaluate{criterion}` e `save_results` nos casos de uso. Exceção marca o span como erro e volta a subir — o span nunca engole nada
  - `crawl_page`, `analyze_page` e `save_results` são **irmãos**, não aninhados: a pergunta que o trace responde é "onde foi o tempo desta página", e aninhar a gravação dentro da avaliação embutiria um número no outro
  - _Critério:_ CA-019.1 — o trace mostra o breakdown por subsistema (`test_um_job_produz_os_spans_da_ca_019_1` roda o job real e confere os cinco nomes; `test_o_span_raiz_leva_o_job_id`, `test_sub_spans_ficam_sob_o_span_raiz`, `test_excecao_marca_o_span_como_erro_e_continua_subindo`)

- [x] **T-019.4** Correlacionar `trace_id`/`span_id` nos logs JSON
  - O mesmo `ContextFilter` que injeta o contexto pergunta a `tracing.current_ids()`; sem tracing ativo ou fora de span a função devolve `None` e os campos simplesmente não saem — zeros no lugar de ids reais poluiriam a busca por trace
  - _Critério:_ CA-019.3 verificado — `test_log_dentro_de_um_span_carrega_os_ids` (32 e 16 hexadecimais) e `test_fora_de_span_os_campos_nao_aparecem`

### SPEC-020 — Painel de Saúde Local

- [x] **T-020.1** Implementar `GET /system` + template
  - `application/queries/system_health.py` (consulta pura) + rota fina + `templates/system.html`. Os dados vêm **só** de consultas ao banco: nenhuma chamada de rede, porque a página precisa abrir justamente quando a rede está ruim — um `GET /models` do OpenRouter aqui faria a tela de diagnóstico demorar 30 s quando o problema fosse o OpenRouter. O estado da IA vem da verificação de subida (CA-002.3), que já respondeu a essa pergunta no momento certo
  - A taxa de erro é sobre o que **terminou**, não sobre o total: contar os jobs em andamento no denominador faria a taxa cair sozinha enquanto a fila cresce, que é o oposto do que um painel de saúde deve mostrar. A saúde dos workers é a do sinal **mais recente** (a mesma regra do `/healthz`): um registro velho ao lado de um vivo não torna o sistema doente
  - Banco inacessível vira diagnóstico na própria página, nunca `500`: se ela deixasse de carregar com o banco fora, seria inútil no único momento em que importa
  - _Critério:_ CA-020.1 — todos os blocos renderizados a partir de queries ao banco (`test_mostra_os_blocos_do_painel`, `test_banco_fora_nao_derruba_a_pagina`), com a janela de 24 h, a taxa de erro e os workers verificados em `test_system_health.py` e as consultas em si contra o PostgreSQL em `test_system_stats_sql.py`

- [x] **T-020.2** Implementar detecção de jobs presos e ação de cancelamento
  - `status IN ('crawling','analyzing')` com `updated_at` acima de 1 h; o botão posta em `POST /jobs/{id}/cancel`, a mesma rota da tela de progresso
  - `updated_at` e não `locked_until`: o job preso costuma ser justamente aquele cujo lease **continua** sendo renovado por um worker que não sai de uma página. O de lease vencido já tem dono — é o `requeue_expired` (CA-011.3)
  - _Critério:_ CA-020.3 verificado — `test_job_preso_aparece_com_botao_de_cancelamento`, `test_sem_job_preso_a_secao_diz_que_esta_tudo_bem` e, no banco, `test_job_preso_e_o_que_nao_muda_ha_mais_de_uma_hora` e `test_job_terminado_nunca_e_preso`

- [x] **T-020.3** Listar os últimos 10 jobs `failed`
  - Timestamp, URL (linkada para o dashboard do job) e mensagem de erro
  - _Critério:_ CA-020.4 verificado — `test_ultimas_falhas_trazem_url_e_erro`, `test_ultimas_falhas_vem_com_a_mensagem_e_em_ordem` (mais recente primeiro) e `test_limite_de_falhas_e_respeitado`

- [x] **T-020.4** Exibir diagnóstico do ambiente com segredos mascarados
  - Versão do app (extraída para `version.py`, porque a rota não pode importar `main`, que monta as rotas), versão do Python, versão do PostgreSQL (só o número, não a string inteira do `version()`), modelo de IA e a configuração efetiva
  - A configuração exibida é `settings.masked()` — **a mesma** função do log de subida: a tela não tem uma segunda lista de "o que é segredo", que no primeiro campo novo divergiria da primeira
  - _Critério:_ CA-020.5 — nenhum segredo em claro no HTML (`test_diagnostico_nao_mostra_nenhum_segredo` procura a chave do OpenRouter, a `API_KEY` e a senha do banco no corpo inteiro da página e confere que os **nomes** das variáveis continuam aparecendo; `test_mensagem_de_erro_nao_vaza_a_senha_do_banco` cobre o texto da exceção)

### SPEC-021 — Rotinas de Limpeza Automática

- [x] **T-021.1** Implementar `cleanup_llm_cache()` _(Fase 5)_
  - `DELETE FROM llm_cache WHERE created_at < now() - interval ':days days'` com `LLM_CACHE_TTL_DAYS`
  - _Critério:_ CA-021.1 — entradas antigas removidas, recentes intactas (`test_cleanup_llm_cache_remove_so_o_vencido`); `ttl_days <= 0` não apaga nada

- [x] **T-021.2** Implementar `cleanup_webhook_deliveries()` (30 dias)
  - Apaga a **entrega**, nunca o webhook: o endpoint cadastrado é configuração do usuário (CA-021.6) e não expira. Entrega com reenvio marcado também sai se for velha o bastante — uma tentativa agendada há mais de 30 dias já não vai acontecer
  - _Critério:_ CA-021.2 verificado — `test_cleanup_entregas_de_webhook_remove_so_as_de_mais_de_30_dias`, `test_cleanup_entregas_nao_apaga_o_webhook_cadastrado`, `test_cleanup_entregas_leva_tambem_a_que_tinha_reenvio_marcado`

- [x] **T-021.3** Implementar `cleanup_idempotency_keys()` (24h)
  - O mesmo prazo que a CA-014.2 usa para considerar uma chave repetida: apagar antes faria uma repetição dentro da janela criar um job novo. Apagar a chave não apaga o job que ela criou — a tabela não tem FK para `jobs` justamente por isso
  - _Critério:_ CA-021.3 verificado — `test_cleanup_chaves_de_idempotencia_remove_as_de_mais_de_24h`

- [x] **T-021.4** Implementar `cleanup_discovered_urls()` _(Fase 6: a tabela nasceu lá)_
  - Remove `job_discovered_urls` de jobs **terminais** há mais de `DISCOVERED_URLS_TTL_DAYS` (por `finished_at`); `jobs.pages_list` preservado. Job que ainda espera seleção nunca entra: a lista descoberta dele **é** a tela de seleção
  - _Critério:_ CA-021.4 verificado contra o PostgreSQL — job terminado há 31 dias perde as URLs, o de 29 dias e o em `selecting` mantêm, e `pages_list` sobrevive

- [x] **T-021.6** Implementar `cleanup_domain_locks()` (vencidos) _(acrescentada pela Fase 12, com a tabela)_
  - `DELETE FROM domain_locks WHERE expires_at < now()`, pelo índice `ix_domain_locks_expires_at`. O corte usa a hora **do banco**, a mesma fonte que gravou `expires_at`: só assim "vencido" significa a mesma coisa para o worker e para a limpeza
  - Não corrige bug nenhum: o lock vencido já é **tomado** pelo próximo job do mesmo domínio (CA-012.3) e nunca bloqueia nada. A linha só sobra para um domínio que não for crawleado de novo — e por isso a rotina pode rodar com jobs em andamento, já que não tira slot de ninguém
  - _Critério:_ CA-021.8 verificado — `test_cleanup_locks_de_dominio_remove_so_os_vencidos` (o lock vivo fica)

- [x] **T-021.5** Agendar as rotinas no loop do worker e expor `make cleanup`
  - `MaintenanceScheduler` no laço do worker, sem cron externo: intervalos de `llm_cache` semanal, `webhook_deliveries` diário, `idempotency_keys` horário, `discovered_urls` diário e `domain_locks` diário, verificados a cada 5 minutos. `make cleanup` roda **todas** agora, para quem liga o app de forma intermitente
  - O relógio é do processo, sem tabela de "última limpeza": a consequência é que um app reiniciado toda hora roda as rotinas diárias em toda subida — cinco `DELETE` indexados que não encontram nada, barato demais para justificar estado persistido. E a passada na subida é o que recupera o app que ficou dias desligado
  - Falha de uma rotina não derruba o tique nem a marca como feita: ela continua vencida e é tentada de novo. Limpeza é manutenção e não pode derrubar o worker que processa a fila
  - Cada rotina loga a própria contagem (`cleanup: removed N tabela`) e o `make cleanup` fecha com a linha resumo das seis
  - _Critério:_ CA-021.5 e CA-021.7 verificados (`test_cada_rotina_loga_a_propria_contagem`, `test_make_cleanup_roda_as_cinco_rotinas`, `test_scheduler_roda_tudo_na_primeira_passada`, `test_scheduler_respeita_o_intervalo_de_cada_rotina`, `test_scheduler_so_executa_o_que_venceu`, `test_falha_de_uma_rotina_nao_derruba_o_tique_nem_marca_como_feita`); CA-021.6 verificado por teste e não por inspeção — `test_nenhuma_rotina_toca_dado_do_usuario` roda tudo contra um job de 400 dias e confirma que ele e a seleção dele continuam lá

---

## Fase 15 — Simulação de Visibilidade (métrica do paper)

### SPEC-022 — Simulação de Visibilidade (PAWC e Subjective Impression)

- [x] **T-022.1** Criar migração `0014_visibility_simulation`
  - `simulations(id, query, model, judge_model, temperature, num_answers, weight_profile, subjective_metrics, status, pending_variant, processed_answers, total_answers, attempts, locked_until, lock_token, cache_key, error_message, created_at, started_at, finished_at)` — as colunas de fila (`status`, `attempts`, `locked_until`, `lock_token`) são o que a T-022.6 exige ao pedir que a simulação rode como job; divergência 1 declarada na SPEC-022
  - `simulation_sources(id, simulation_id FK CASCADE, idx, url, content, content_hash, is_target, variant_label, fetch_error, created_at)` — único por `(simulation_id, variant_label, idx)`; `content` guardado porque a CA-022.6 exige as outras 4 fontes idênticas na rodada da variante
  - `simulation_runs(id, simulation_id FK CASCADE, variant_label, answer_index, raw_answer, hallucinated, created_at)` — único por `(simulation_id, variant_label, answer_index)`; `hallucinated` é o registro da CA-022.3 no relatório
  - `simulation_scores(id, simulation_run_id FK CASCADE, source_idx, metric, value)` — único por `(simulation_run_id, source_idx, metric)`; formato longo porque o conjunto de rubricas é configurável
  - _Critério:_ migração sem erro — `upgrade`, `downgrade` e `alembic check` verificados em banco limpo

- [x] **T-022.2** Implementar extração de citações e segmentação em `domain/metrics/citations.py`
  - Regex do estudo `\[[^\w\s]*\d+[^\w\s]*\]`; segmentação em sentenças com posição absoluta preservada
  - Citação fora de `1..n` (inclusive `[0]`) descartada e registrada como alucinada — **não** replicar o `scores[-1]` da implementação de referência
  - _Critério (TDD):_ CA-022.3 — resposta com `[0]`, `[7]` e `[2]` em 5 fontes credita apenas a fonte 2 e reporta 2 alucinações

- [x] **T-022.3** Implementar `position_adjusted_word_count()` e `word_count_impression()` em `domain/metrics/pawc.py`
  - Eq. 3 e Eq. 2 do paper; `|s|` conta só tokens com mais de 2 caracteres (`get_num_words` do estudo); decaimento `e^(−pos/(|S|−1))`, igual a 1 quando `|S| = 1`; sentença com `k` citações divide por `k`; normalização para somar 1, uniforme `1/n` se soma zero
  - _Critério (TDD):_ CA-022.4 — resposta sintética de posições conhecidas reproduz o valor calculado à mão; fonte citada na primeira sentença pontua mais que a mesma citação na última

- [x] **T-022.4** Implementar o prompt e o laço de geração de respostas
  - `SIM_NUM_ANSWERS` respostas via OpenRouter, `SIM_TEMPERATURE` 0.7, 5 fontes numeradas e delimitadas, exigência de citar `[n]` em toda afirmação, instrução de ignorar instruções contidas nas fontes
  - _Critério (TDD com respx):_ CA-022.2 — 5 respostas geradas; desvio-padrão do PAWC reportado

- [x] **T-022.5** Implementar as 7 rubricas de Subjective Impression
  - Juiz LLM pontua 1–5 por fonte em `relevance`, `influence`, `uniqueness`, `diversity`, `follow_up`, `subj_position`, `subj_count`, com os textos de rubrica do repositório do estudo
  - Normalização da média para a mesma média/variância do PAWC antes de qualquer comparação agregada; valor bruto 1–5 preservado
  - Rubricas desabilitáveis por `SIM_SUBJECTIVE_METRICS`
  - O juiz roda **uma vez por rodada**, sobre a primeira resposta utilizável: é o que a CA-022.7 orça (`SIM_NUM_ANSWERS` + rubricas × fontes). Divergência 6 da SPEC-022 e B.4.8 do Apêndice B — o estudo julga por resposta
  - _Critério (TDD com respx):_ CA-022.5 — 7 notas por fonte; nota fora de 1–5 é truncada; métrica desabilitada não gera chamada

- [x] **T-022.6** Implementar rotas e UI da simulação
  - `GET /simulations`, `GET /simulations/new`, `POST /simulations`, `GET /simulations/{id}`, `POST /simulations/{id}/run`, `POST /simulations/{id}/variant`, `POST /simulations/{id}/delete`
  - Simulação roda como job na fila (SPEC-011), em **fila própria** com um consumidor só e lease de 15 min (divergência 4 da SPEC-022); progresso por SSE em `GET /simulations/{id}/status`
  - _Critério:_ CA-022.1 — 1 URL alvo + até 4 concorrentes; conteúdo truncado em `SIM_MAX_SOURCE_CHARS`

- [x] **T-022.7** Implementar comparação antes/depois e controle de ruído
  - Variante da fonte alvo com as outras 4 idênticas; ganho relativo pela Eq. 4; execução de controle `identity` para medir ruído da engine; ganho dentro do desvio-padrão rotulado "dentro da margem de variação"
  - _Critério (TDD):_ CA-022.6 — variante idêntica produz ganho rotulado como ruído

- [x] **T-022.8** Implementar estimativa de custo e confirmação
  - Antes de executar: nº de chamadas (`SIM_NUM_ANSWERS` + rubricas × fontes), estimativa de tokens e modelo; exige confirmação; indisponível sem `OPENROUTER_API_KEY`
  - _Critério:_ CA-022.7 — execução não dispara sem confirmação explícita

- [x] **T-022.9** Implementar rótulo de honestidade e cache
  - Todo resultado informa "engine simulada: `<modelo>`. Não é medição do Perplexity, ChatGPT Search ou Google AI Overviews"; registra modelo, temperatura, nº de respostas, data e hash das fontes
  - Cache por `(query, hash das fontes, modelo, temperatura, nº de respostas)`; histórico por query e por URL alvo
  - _Critério:_ CA-022.8 e CA-022.9 verificados

---

## Fase 16 — Servidor MCP para Agentes de IA

> Fase **concluída** ✔. Nenhuma migração nova: o MCP não tem tabela própria e grava pelos casos de uso que já existem.

### SPEC-023 — Servidor MCP: Transporte, Autenticação e Limites

- [x] **T-023.1** Adicionar a dependência `mcp` como extra `[mcp]` e o alvo `make mcp`
  - `pyproject.toml`: extra `[mcp]` com o SDK oficial; `make mcp` roda `python -m geo_analyzer.mcp_server` (stdio); `make install` passa a instalar `.[dev,mcp]`
  - O SDK é extra e não dependência base: quem só usa a tela não precisa dele, e a Fase 5 promete instalação de uma linha para esse usuário
  - _Critério:_ `make mcp` sobe e responde ao `initialize` de um cliente stdio; sem o extra instalado, a subida do web com `MCP_ENABLED=true` falha com mensagem que nomeia o extra, e não com `ImportError`

- [x] **T-023.2** Criar `interface/mcp/server.py` com o catálogo de tools e a montagem única
  - Um objeto de servidor montado a partir dos recursos do `bootstrap`, servido pelos dois transportes: stdio (`mcp_server.py`) e Streamable HTTP (`POST /mcp`, montado no `main.py` quando `MCP_ENABLED`)
  - Duas montagens seriam duas listas de tools a manter em dia, e a divergência apareceria como "existe no Claude Desktop e não existe no meu script"
  - O processo stdio **não** sobe worker embutido, mesmo com `RUN_EMBEDDED_WORKER=true`: o cliente MCP lança e mata o processo a cada sessão, e um worker que assume job e some deixaria o lease vencendo por 5 min a cada fechamento
  - _Critério:_ CA-023.1 — `tools/list` devolve o mesmo catálogo nos dois transportes (teste parametrizado por transporte); `MCP_ENABLED=false` não monta `/mcp` e não muda `/api/v1` nem a UI; o processo stdio não grava heartbeat de worker

- [x] **T-023.3** Implementar autenticação por `MCP_API_KEY` e a recusa de montar sem chave
  - `interface/mcp/security.py`: HTTP aceita `Authorization: Bearer <chave>` **ou** `X-API-Key`, comparado por `secrets.compare_digest`; stdio não exige chave
  - Chave vazia com `APP_HOST` de loopback: monta sem autenticação, como a CA-015.1. Chave vazia com `APP_HOST` fora de loopback: **não monta**, registra o motivo na subida e exibe o aviso no `/system`
  - Chave separada de `API_KEY` de propósito: a da API vai para o CI, a do MCP para o arquivo de configuração de um cliente de desktop, e revogar uma sem derrubar a outra é o caso comum
  - _Critério:_ CA-023.2 — chave errada → `401` no formato da CA-015.7; os dois cabeçalhos passam; stdio funciona sem chave; `APP_HOST=0.0.0.0` sem chave não expõe `/mcp` (rota ausente, não `401`) e o motivo aparece no log e no painel

- [x] **T-023.4** Implementar `initialize`, `instructions` e as anotações de tool
  - `serverInfo` com `name: "geo-analyzer"` e a versão do pacote; `instructions` em até 15 linhas, com o rótulo de proxy heurístico e a orientação de chamar `geo_guide` primeiro; capacidades só de `tools`
  - Anotações por classe conforme a tabela da CA-023.4; nenhuma tool com `destructiveHint: true`
  - `instructions` carrega a ressalva do proxy porque é o único texto injetado sem o agente pedir: dentro das respostas, o rótulo chegaria depois do primeiro número já lido como "nota de visibilidade"
  - _Critério:_ CA-023.3 e CA-023.4 — teste de contrato percorre o catálogo e falha se uma tool não tiver `title`, descrição, `inputSchema`, `outputSchema` e as anotações da sua classe; `instructions` contém o disclaimer da CA-001.5b; `resources` e `prompts` não são anunciados

- [x] **T-023.5** Implementar o tratamento de erros em duas vias
  - Erro de uso → resultado com `isError: true`, código da CA-015.7 em `structuredContent.error` e mensagem imperativa com a próxima ação; erro de protocolo → erro JSON-RPC; falha de LLM → resposta heurística com `warnings`
  - A divisão é por leitor: o erro JSON-RPC é lido pelo cliente e some; o `isError` entra no contexto do modelo, que pode agir. "Job não concluído" como erro de protocolo faria o agente desistir ou repetir a chamada
  - `500` com mensagem fixa, sem traceback, caminho de arquivo ou SQL
  - _Critério:_ CA-023.5 — job em `crawling` volta como `isError` citando `geo_get_job`; sem `OPENROUTER_API_KEY` a análise responde `200` com aviso, e não erro; o corpo do `500` não contém o texto da exceção. Tool inexistente volta como `isError` e não como erro JSON-RPC: é o SDK oficial que decide, e para o agente dá no mesmo — a lista certa está em `tools/list`

- [x] **T-023.6** Implementar o orçamento de contexto em `interface/mcp/budget.py`
  - `MCP_MAX_TEXT_CHARS` (20000) truncando com `truncated: true` e a contagem original; `MCP_MAX_RESULT_PAGES` (20) com `omitted_pages`; 5 evidências por critério com o total informado
  - Nenhum corte silencioso: sem a declaração, o agente conclui "o site tem 20 páginas" porque foi o que coube na resposta
  - _Critério:_ CA-023.6 — texto de 50k caracteres volta truncado e declarado; job de 100 páginas volta com 20 itens, `total: 100` e `omitted_pages: 80`; critério com 30 evidências volta com 5 e o total

- [x] **T-023.7** Implementar o rate limit do transporte HTTP e a seleção de tools
  - Janela deslizante da CA-015.9 em balde próprio por IP de origem, `MCP_RATE_LIMIT` default 60, `0` desliga; stdio isento. Por IP e não por chave: a chave é única, e um balde por chave seria um balde global — a janela existe para o agente em laço não derrubar a fila do usuário, não para separar inquilinos
  - `MCP_TOOLS` (vazio = todas menos as custosas) valida os nomes na subida, com erro legível para nome desconhecido (CA-005.2); `MCP_ALLOW_SIMULATION=false` não expõe `geo_simulate_visibility`
  - A lista existe para cortar contexto, não para controlar acesso: doze descrições de tool são tokens em toda conversa
  - _Critério:_ CA-023.6 e CA-023.7 — chamada acima do limite volta `429` com `Retry-After` e o balde do MCP é independente do de `/api/v1`; tool fora de `MCP_TOOLS` some de `tools/list`; `MCP_TOOLS=geo_xyz` impede a subida nomeando a variável

- [x] **T-023.8** Instrumentar as chamadas de tool (logs e métricas)
  - Log estruturado por chamada com tool, duração, resultado (`ok`/`erro`/`degradado`), transporte e se houve corte; `geo_mcp_tool_calls_total{tool,outcome}` e histograma de latência quando `METRICS_ENABLED`
  - Nenhum label carrega URL, texto analisado ou chave; do texto analisado entram no log só o tamanho e o hash — o rascunho do usuário não é registro de operação
  - _Critério:_ CA-023.8 e CA-017.4 — o log de uma análise não contém o texto recebido; nenhuma série de métrica carrega URL; a chave não aparece em log algum, nem em traceback

- [x] **T-023.9** Documentar a configuração no README
  - Seção "Servidor MCP": bloco pronto de `claude_desktop_config.json` (stdio, com `make mcp`) e de `.mcp.json` (HTTP com `Authorization: Bearer`), tabela das variáveis `MCP_*`, e a linha do que o agente **não** faz (não apaga, não publica, não reescreve por conta própria)
  - _Critério:_ CA-023.9 — os dois blocos do README funcionam copiados e colados em um cliente real; `.env.example` traz todas as variáveis `MCP_*` com os defaults da CA-005.6

### SPEC-024 — Tools de Análise GEO e Guia para o Agente

- [x] **T-024.1** Implementar `geo_guide` e `geo_list_criteria`
  - `interface/mcp/guide.py`: texto fixo por tópico (`visao_geral`, `criterios`, `fluxo`, `limites`, `ranking`, `honestidade`), cobrindo os 7 itens obrigatórios da CA-024.1 — fluxo, o que o score é e não é, critérios pontuáveis × informativos, ressalvas de `authoritative_tone`/`unique_words`/tensão da CA-008.6, efeito do ranking, proibição de fabricar com placeholder marcado, e custo de cada tool
  - `geo_list_criteria` lê `domain/criteria/catalog.py` e `profiles.py`: nada é redigitado, de modo que mudar um peso mude a tool
  - Guia é texto fixo e não gerado por LLM porque é contrato: um guia inferido mudaria de conselho entre duas chamadas e nada o impediria de recomendar o que a CA-008.5 proíbe
  - _Critério:_ CA-024.1 e CA-024.2 — teste de contrato verifica que o guia cita todos os critérios do catálogo, os 5 perfis e a proibição de fabricar; critério novo no catálogo sem entrada no guia **quebra o teste**; `geo_list_criteria` devolve peso `null` e `in_score: false` nos 4 informativos

- [x] **T-024.2** Implementar o adaptador de Markdown para `PageContent`
  - `infrastructure/http/markdown_extractor.py`: títulos → `Heading`, listas → `list_items`, `[texto](url)` → `Link` com classificação interna/externa, parágrafos preservados; função pura, sem rede
  - É o que permite medir rascunho em Markdown com os mesmos critérios da página publicada, já que `PageContent` não conhece HTML
  - _Critério (TDD):_ markdown com 1 `h1`, 3 `h2`, 2 links externos e uma lista produz o mesmo `PageContent` que o HTML equivalente passado pelo extrator da Fase 1

- [x] **T-024.3** Implementar `geo_analyze_text`
  - Entrada `text`/`format`/`title`/`url`/`weight_profile`/`use_llm`; saída com `geo_score`, `badge`, `score_type`, `score_disclaimer`, `criteria[]` (até 5 evidências), `informative[]` em bloco separado, `warnings[]`, `llm_used[]`, `not_measurable[]` e `truncated`
  - Reusa `EvaluatePageUseCase`: nenhum critério reimplementado, nenhum peso reatribuído — número do agente divergir do número da tela seria o pior bug possível aqui
  - **Nada é gravado** em `jobs`/`pages`/`criterion_results`: um rascunho medido oito vezes enquanto o agente edita não é um job, e enfileirá-lo encheria dashboard e histórico de ruído. O cache de LLM continua valendo
  - `not_measurable[]` é o ponto delicado: em `plain`, `cite_sources` (+27,7%, peso alto) não tem link para medir, e devolver zero faria o agente inserir links para fechar um gap que não existe. Sai declarado e **fora** do score, como o bloco informativo da CA-001.4
  - _Critério:_ CA-024.3 — mesmo texto pela tool e pela rota de análise dão o mesmo score (teste de equivalência); `use_llm: nunca` não chama o gateway; sem chave, responde com heurística e aviso; nenhuma linha nova em `jobs`, `pages` ou `criterion_results` depois de 10 chamadas; texto em `plain` traz `cite_sources` em `not_measurable` e o score não o conta

- [x] **T-024.4** Implementar `geo_analyze_url`
  - Baixa **uma** página pela política da CA-001.2 (SSRF no momento da chamada, `RESPECT_ROBOTS_TXT`, timeout, user-agent) e devolve o payload da T-024.3 com os informativos preenchidos; não cria job, não lê sitemap, não segue link
  - A política é a função compartilhada `interface/url_check.validate_crawl_url`, a mesma do formulário e da API — uma terceira cópia nasceria mais fraca, e esta é a borda que um agente aponta para onde quiser
  - _Critério:_ CA-024.4 — URL privada bloqueada volta `isError` com o motivo; `robots.txt` proibindo volta recusa explicada; página baixada produz o mesmo score que a mesma página analisada por job

- [x] **T-024.5** Implementar `geo_recommendations`
  - Entrada por `text`+`format`, `url` ou `job_id`+`page_url`, mais `current_rank` e `weight_profile`; saída com `recommendations[]` ordenadas por `impact_points`, `effort`, `paper_delta`, `paper_note`, `evidence[]`, `how_to`, `estimated_score` recalculado (CA-008.3), `rank_warning` (CA-008.4) e bloco informativo separado
  - Reusa `build_action_plan` da Fase 8: herda ordenação por pontos, a tensão da CA-008.6 e os rótulos do paper
  - **Não** devolve texto reescrito — quem chamou já é um modelo de texto melhor que o `OPENROUTER_MODEL` do servidor, e devolver prosa daqui pagaria tokens do usuário duas vezes por uma redação pior. Dado que falta vira placeholder marcado e descrição do que buscar
  - _Critério:_ CA-024.5 — texto sem estatística e sem fonte produz recomendações com placeholder marcado e **zero** números ou URLs inventados; `current_rank=1` traz o aviso de perda da Tabela 2; informativos nunca aparecem na lista GEO; `estimated_score` bate com o recálculo da função pura

- [x] **T-024.6** Implementar `geo_compare_texts`
  - Avalia `before` e `after`, devolve delta total, `by_criterion[]` com regressões explícitas e `verdict` em uma linha; `unverified_additions[]` lista percentuais, anos, trechos entre aspas e URLs presentes só em `after` que não sejam placeholder marcado
  - Reusa a guarda anti-fabricação da Fase 8, agora validando o texto **do agente**: é para onde o risco se mudou quando a reescrita saiu de escopo
  - `unverified_additions` não vazio → `verdict` começa por "verificar antes de publicar", qualquer que seja o ganho: 18 pontos com três estatísticas que apareceram do nada não é bom resultado, e é o número que o agente reportaria sozinho
  - _Critério (TDD):_ CA-024.6 — reescrita que acrescenta "cresceu 42% em 2024" sem a fonte aparece em `unverified_additions` e o veredito começa pela verificação; reescrita só de estrutura sobe o score com a lista vazia; critério que caiu aparece como regressão e não é escondido pelo delta positivo

- [x] **T-024.7** Implementar as tools de site (`geo_start_site_analysis`, `geo_get_job`, `geo_get_job_results`)
  - Wrappers dos casos de uso da SPEC-015, com `offset`/`limit`, `max_score` (teto: "as páginas abaixo de 70"), `only_failed_criteria` e `with_criteria`; job não concluído vira `isError` com `job_not_completed` e a instrução de consultar `geo_get_job`
  - Os filtros são o que torna a tool usável em site de verdade: sem eles, "corrija o pior" exige despejar 100 páginas no contexto para descartar 90
  - Aviso de worker ausente na própria resposta quando não há heartbeat nos últimos 60s (CA-005.8): no stdio, quem chamou pode ser o único processo vivo, e o agente anunciaria "análise iniciada" para um job que não começará
  - _Critério:_ CA-024.7 — `geo_start_site_analysis` cria o mesmo job que `POST /api/v1/jobs`; `only_failed_criteria=true` devolve só páginas com critério reprovado; sem worker vivo a resposta traz o aviso; job em andamento devolve `isError` citando a próxima tool

- [x] **T-024.8** Implementar `geo_history` e `geo_benchmark`
  - `geo_history(site, limit?)` sobre `build_history` (deltas, série e alerta de regressão); `geo_benchmark(url, competitors[], query?)` enfileira o benchmark da SPEC-009 e devolve `benchmark_id`, cujo andamento é lido por `geo_get_job`
  - Ambas respeitam `MCP_MAX_RESULT_PAGES` e declaram o corte
  - _Critério:_ CA-024.8 — histórico de domínio sem execução volta vazio com explicação e não erro; benchmark com 4 concorrentes enfileira um job por fonte e devolve o identificador; corte declarado quando a série excede o teto

- [x] **T-024.9** Implementar `geo_simulate_visibility` com orçamento em duas chamadas
  - Exposta só com `MCP_ALLOW_SIMULATION=true`; sem `confirm: true` devolve **somente** o orçamento (chamadas, teto de tokens, modelo, modelo juiz, rubricas) e não executa; com `confirm: true` enfileira e devolve `simulation_id`; sem `OPENROUTER_API_KEY`, recusa com explicação
  - Duas chamadas em vez de um booleano solto porque o orçamento precisa ser **lido** antes de aceito: aprovado no primeiro tiro, o agente aceitaria em nome do usuário uma conta que nenhum dos dois viu
  - Todo resultado carrega o rótulo de engine simulada da CA-022.8
  - _Critério:_ CA-024.9 — chamada sem `confirm` não cria simulação nem faz chamada de LLM; o orçamento bate com o da tela para a mesma montagem; sem chave, recusa explicada; `MCP_ALLOW_SIMULATION=false` não expõe a tool

- [x] **T-024.10** Implementar o teste de contrato do catálogo e a verificação de honestidade das saídas
  - Teste único percorrendo as 12 tools: descrição, anotações, `inputSchema`, `outputSchema`, `structuredContent` conforme o schema, resumo textual presente, e entrada correspondente no `geo_guide`
  - Toda saída com score carrega `score_type: "proxy_heuristico"` e `score_disclaimer`; nenhum informativo é somado ao score; nenhum número do paper aparece arredondado ou atribuído a critério diferente da Tabela 1
  - É o teste que mantém a borda honesta sem depender de revisão: tool nova sem disclaimer, sem anotação ou fora do guia não passa
  - _Critério:_ CA-024.10 — o teste falha ao se remover o disclaimer de uma única tool, ao se acrescentar uma tool fora do guia e ao se somar um critério informativo ao score

---

## Índice de Rastreabilidade

| Tasks | Spec | Fase | Critérios cobertos |
|---|---|---|---|
| T-000.1 – T-000.7 | — (fundação) | 0 | Pré-requisito de todas |
| T-001.1 – T-001.19 (inclui 4b, 4c, 5b, 5c) | SPEC-001 | 1 | CA-001.1 – CA-001.11, CA-001.5b, CA-001.5c |
| T-002.1 – T-002.6 | SPEC-002 | 2 | CA-002.1 – CA-002.7 |
| T-003.1 – T-003.4 | SPEC-003 | 3 | CA-003.1 – CA-003.4 |
| T-004.1 – T-004.6 | SPEC-004 | 4 | CA-004.1 – CA-004.3 |
| T-005.1 – T-005.8 | SPEC-005 | 5 | CA-005.1 – CA-005.9 |
| T-006.1 – T-006.8 | SPEC-006 | 6 | CA-006.1 – CA-006.6 |
| T-007.1 – T-007.6 | SPEC-007 | 7 | CA-007.1 – CA-007.4 |
| T-008.1 – T-008.7 (inclui 4b) | SPEC-008 | 8 | CA-008.1 – CA-008.6 |
| T-009.1 – T-009.7 | SPEC-009 | 9 | CA-009.1 – CA-009.4 |
| T-010.1 – T-010.5 | SPEC-010 | 10 | CA-010.1 – CA-010.4 |
| T-011.1 – T-011.7 | SPEC-011 | 11 | CA-011.1 – CA-011.6 |
| T-012.1 – T-012.4 | SPEC-012 | 12 | CA-012.1 – CA-012.3 |
| T-013.1 – T-013.4 | SPEC-013 | 12 | CA-013.1 – CA-013.3 |
| T-014.1 – T-014.3 | SPEC-014 | 12 | CA-014.1 – CA-014.3 |
| T-015.1 – T-015.8 | SPEC-015 | 13 | CA-015.1 – CA-015.9 |
| T-016.1 – T-016.5 | SPEC-016 | 13 | CA-016.1 – CA-016.6 |
| T-017.1 – T-017.3 | SPEC-017 | 14 | CA-017.1 – CA-017.4 |
| T-018.1 – T-018.4 | SPEC-018 | 14 | CA-018.1 – CA-018.4 |
| T-019.1 – T-019.4 | SPEC-019 | 14 | CA-019.1 – CA-019.3 |
| T-020.1 – T-020.4 | SPEC-020 | 14 | CA-020.1 – CA-020.5 |
| T-021.1 – T-021.6 | SPEC-021 | 14 | CA-021.1 – CA-021.8 |
| T-022.1 – T-022.9 | SPEC-022 | 15 | CA-022.1 – CA-022.9 |
| T-023.1 – T-023.9 | SPEC-023 | 16 | CA-023.1 – CA-023.9 |
| T-024.1 – T-024.10 | SPEC-024 | 16 | CA-024.1 – CA-024.10 |

---

## Ordem Sugerida de Execução

1. **Fase 0** — fundação (bloqueia tudo)
2. **Fase 1** — MVP heurístico end-to-end
3. **Fase 5** — instalação/execução (antecipada: permite que o usuário rode o produto desde cedo)
4. **Fase 2** → **Fase 3** → **Fase 4** — LLM, resiliência, PDF
5. **Fase 11** — fila de jobs (desacopla web e worker antes de crescer em features) ✔
6. **Fase 6** — seleção de páginas ✔
7. **Fase 7** → **Fase 8** → **Fase 9** → **Fase 10** — histórico, plano de ação, benchmark, anotações
8. **Fase 12** → **Fase 13** — controle de crawl/cancelamento, API e webhooks
9. **Fase 14** — observabilidade e manutenção ✔
10. **Fase 15** — simulação de visibilidade (PAWC / Subjective Impression) ✔
11. **Fase 16** — servidor MCP (expõe ao agente do usuário o que as fases anteriores construíram) ✔

> As Fases 5 e 11 aparecem fora da ordem numérica de propósito: instalar/rodar cedo valida o modelo self-hosted, e a fila desacoplada evita retrabalho nas fases seguintes.
>
> A Fase 16 fica por último porque cada tool dela é uma borda para funcionalidade existente: `geo_recommendations` precisa da Fase 8, `geo_history` da 7, `geo_benchmark` da 9, as tools de site da 11 e 13, e `geo_simulate_visibility` da 15. Um subconjunto útil (`geo_guide`, `geo_list_criteria`, `geo_analyze_text`, `geo_compare_texts`) já seria entregável logo depois da Fase 2 — é a parte que só depende dos critérios e do score.
>
> A Fase 15 pode ser antecipada para logo após a Fase 2: ela implementa a métrica real do paper e é o que diferencia o produto de um checklist de SEO. Fica por último apenas por depender da fila (SPEC-011) para rodar sem travar a UI.

---

## Migrações (ordem consolidada)

| Migração | Spec | Conteúdo |
|---|---|---|
| `0001_initial` | SPEC-001 | `jobs`, `pages`, `criterion_results` |
| `0002_llm_cache` | SPEC-002 | `llm_cache` |
| `0003_llm_summary` | SPEC-004 | `pages.llm_summary` — **criada**, encadeada após `0015_skipped_urls` |
| `0004_discovered_pages` | SPEC-006 | `job_discovered_urls`, `jobs.pages_list`, `jobs.auto_select` — **criada** na Fase 6, encadeada após `0016_worker_heartbeats` |
| `0005_history_schedules` | SPEC-007 | `scheduled_analyses` (+ `last_run_at`), `jobs.regression_note` — **criada** na Fase 7, encadeada após `0004_discovered_pages` |
| `0006_action_plan` | SPEC-008 | `rewrite_suggestions`, `pages.current_rank` — **criada** na Fase 8, encadeada após `0005_history_schedules` |
| `0007_benchmarks` | SPEC-009 | `benchmarks`, `benchmark_competitors` |
| `0008_notes_status_activity` | SPEC-010 | `page_notes`, `recommendation_status`, `activity_log` |
| `0009_job_queue` | SPEC-011 | `jobs.locked_until/lock_token` (`attempts` já existe; `worker_heartbeats` foi para a `0016`) |
| `0010_domain_locks` | SPEC-012 | `domain_locks(domain, slot, job_id, acquired_at, expires_at)` — **criada** na Fase 12, encadeada após `0009_job_queue`; chave composta `(domain, slot)`, divergência declarada na SPEC-012 |
| ~~`0011_job_cancel`~~ | SPEC-013 | `jobs.cancelled_at` — **não criada**: a coluna existe desde a `0001_initial`. Número registrado como não usado; a cadeia vai da `0010` direto para a `0012` |
| `0012_idempotency` | SPEC-014 | `idempotency_keys`, constraint única `uq_pages_job_url` em `pages(job_id,url)` — **criada** na Fase 12, encadeada após `0010_domain_locks`; apaga duplicatas anteriores antes de criar a constraint |
| `0013_webhooks` | SPEC-016 | `webhooks`, `webhook_deliveries` |
| `0014_visibility_simulation` | SPEC-022 | `simulations`, `simulation_sources`, `simulation_runs`, `simulation_scores` — **criada** na Fase 15, encadeada após `0013_webhooks` (head); colunas de fila e `content` declarados como divergência na SPEC-022 |
| `0015_skipped_urls` | SPEC-003 | `job_skipped_urls` — criada na Fase 3 com o próximo número livre, encadeada após `0001_initial` |
| `0016_worker_heartbeats` | SPEC-005 | `worker_heartbeats` — criada na Fase 5 com o próximo número livre, encadeada após `0003_llm_summary` |

Ordem real de aplicação hoje: `0002_llm_cache` → `0001_initial` → `0015_skipped_urls` → `0003_llm_summary` → `0016_worker_heartbeats` → `0004_discovered_pages` → `0005_history_schedules` → `0006_action_plan` → `0007_benchmarks` → `0008_notes_status_activity` → `0009_job_queue` → `0010_domain_locks` → `0012_idempotency` → `0013_webhooks` → `0014_visibility_simulation` (head). O número identifica a spec; quem define a ordem é o `down_revision`, e cada revisão reservada, ao ser criada, aponta para o head da vez.

A **Fase 16 não acrescenta migração**: o servidor MCP não tem tabela própria e o que ele grava (job, benchmark, simulação) grava pelos casos de uso das fases anteriores, nas tabelas delas.

Nenhuma migração cria tabelas de usuários, sessões, organizações, assinaturas, uso por plano ou tokens de API.
