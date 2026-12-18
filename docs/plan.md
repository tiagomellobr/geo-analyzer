# GEO Analyzer — Plano de Desenvolvimento

> Analisador de conteúdo para **Generative Engine Optimization (GEO)**, baseado no artigo científico [_"GEO: Generative Engine Optimization"_ (Aggarwal et al., KDD '24)](https://dl.acm.org/doi/abs/10.1145/3637528.3671900).

> **Metodologia:** [Spec-Driven Development](https://martinfowler.com/articles/spec-driven-development.html) apoiado por **Clean Architecture** (Arquitetura em Camadas) e **Test-Driven Development (TDD)**. Cada funcionalidade possui spec formal em [`docs/specs.md`](specs.md) e tarefas executáveis em [`docs/tasks.md`](tasks.md). O plano descreve o **o quê** e o **porquê**; as specs descrevem o **comportamento esperado**; as tasks descrevem o **como fazer**.

---

## 1. Visão Geral

O **GEO Analyzer** é uma aplicação web **de uso local / self-hosted** que permite a um criador de conteúdo avaliar se suas páginas estão otimizadas para serem citadas por motores de busca generativos (Perplexity, ChatGPT Search, Bing Copilot, Google AI Overviews, etc.).

### 1.1. Modelo de Operação (decisão fundamental)

O sistema é **single-user e self-hosted**. Ele roda:

- na máquina do próprio usuário (`localhost`), ou
- em um servidor que o próprio usuário administra.

Consequências diretas em todo o projeto:

| Decisão | Implicação |
|---|---|
| **Sem autenticação** | Não existe login, registro, sessão, CSRF por sessão, recuperação de senha nem perfil de usuário |
| **Sem multiusuário** | Não existem organizações, convites, papéis (`admin`/`editor`/`viewer`) nem isolamento por `user_id` |
| **Sem planos / billing** | Não existe Stripe, plano Free/Starter/Pro, trial, limite de uso por plano nem página de pricing |
| **Sem tokens de API por usuário** | A API é local; proteção opcional por uma única chave estática (`API_KEY`) para quem expõe o app na rede |
| **O usuário instala tudo** | A documentação de instalação é parte do produto: Python, PostgreSQL, dependências, migrações e execução |
| **Limites são configuração, não cobrança** | `MAX_PAGES_PER_JOB`, `WORKER_CONCURRENCY` etc. vêm do `.env`, sem verificação de plano |

> ⚠️ **Nota de segurança.** Por não ter autenticação, o app **não deve ser exposto publicamente sem proteção**. Quem publicar em um servidor próprio deve colocá-lo atrás de um reverse proxy (nginx/Caddy) com Basic Auth, VPN ou firewall restringindo o acesso, e/ou habilitar `API_KEY`. Isso está documentado na SPEC-005.

### 1.2. O que o sistema faz

1. O usuário informa a URL de um site.
2. O sistema descobre as páginas via `sitemap.xml` (com fallback de caminhos comuns).
3. O usuário escolhe quais páginas analisar.
4. Cada página é analisada pelos **8 critérios do estudo** (heurísticos + LLM), pelo anti-padrão `keyword_stuffing` e por 4 heurísticas informativas de SEO.
5. O resultado aparece em um dashboard, com recomendações acionáveis, histórico, comparação entre execuções, benchmark competitivo e exportação (CSV/JSON/PDF).

---

## 2. Tecnologias

| Camada | Tecnologia | Justificativa |
|---|---|---|
| Linguagem | **Python 3.12+** | Ecossistema maduro para scraping, NLP e integração com LLMs; fácil de instalar e rodar localmente |
| Web framework | **FastAPI** + **Uvicorn** | Async nativo (crawling e LLM são I/O-bound), tipagem com Pydantic, SSE simples |
| Frontend | **HTML** + **HTMX** + **TailwindCSS** (via CDN) | UI reativa sem build de JS; zero Node no ambiente do usuário |
| Templates | **Jinja2** | Renderização server-side, padrão do ecossistema Python |
| Banco de dados | **PostgreSQL 16** | Robusto, concorrência real, JSONB, `SELECT ... FOR UPDATE SKIP LOCKED` para fila de jobs |
| Acesso a dados | **SQLAlchemy 2.0 (async)** + **asyncpg** | Repositórios tipados; permite SQL explícito quando necessário |
| Migrações | **Alembic** | Versionamento de schema reproduzível na máquina do usuário |
| LLM | **OpenRouter** (`https://openrouter.ai/api/v1`) | Um único provedor, um único `OPENROUTER_API_KEY`, acesso a múltiplos modelos (inclusive gratuitos) sem trocar de integração |
| Cliente HTTP | **httpx** (async) | Crawling paralelo e chamadas ao OpenRouter com timeout por requisição |
| Parsing HTML | **selectolax** (ou **BeautifulSoup + lxml**) | Extração rápida de texto, headings, links e metadados |
| Parsing XML | **lxml** | Sitemaps e sitemap index |
| SSE | **sse-starlette** | Progresso em tempo real sem WebSocket |
| PDF | **ReportLab** | Geração nativa de PDF, sem browser/Chrome/Puppeteer |
| Protocolo de agentes | **MCP Python SDK** (`mcp`, extra `[mcp]`) | Implementação oficial do Model Context Protocol; expõe as mesmas análises ao agente de IA do usuário por stdio e HTTP, sem reimplementar o protocolo |
| Validação / config | **Pydantic v2** + **pydantic-settings** | `.env` tipado e validado na subida |
| Testes | **pytest** + **pytest-asyncio** + **respx** | TDD com mocks de HTTP (crawler e LLM) sem rede |
| Qualidade | **ruff** (lint + format) + **mypy** | Clean Code verificável em CI local |
| Empacotamento | **uv** (ou `pip` + `venv`) + `pyproject.toml` | Instalação de uma linha para o usuário final |
| Execução | **Makefile** + **docker-compose** (opcional) | Dois caminhos de instalação: nativo ou containerizado |

### 2.1. Dependências explicitamente **não** usadas

- Stripe, qualquer SDK de pagamento
- Qualquer biblioteca de autenticação/sessão (`authlib`, `fastapi-users`, etc.)
- Redis / RabbitMQ / Celery — a fila de jobs é implementada no próprio PostgreSQL
- Node.js / build de frontend — Tailwind entra por CDN
- Chrome / Playwright / Puppeteer — PDF é gerado nativamente

---

## 3. Arquitetura (Clean Architecture)

O sistema é organizado em círculos concêntricos onde as dependências apontam para dentro. A lógica de negócio reside no centro, protegida de mudanças em framework ou banco de dados.

### 3.1. Camadas

1. **Domain (centro) — `src/geo_analyzer/domain/`**
   - **Entidades:** `dataclass`es puras (`Job`, `Page`, `CriterionResult`, `GeoScore`).
   - **Regras de negócio:** funções puras que calculam scores, validam domínios e classificam badges.
   - **Portas (interfaces):** `Protocol`s / ABCs que as camadas externas devem satisfazer (`JobRepository`, `PageRepository`, `HtmlFetcher`, `SitemapSource`, `LlmGateway`).
   - **Zero dependências externas** (apenas stdlib: `dataclasses`, `datetime`, `uuid`, `enum`).

2. **Application (casos de uso) — `src/geo_analyzer/application/`**
   - Orquestração do fluxo (`DiscoverUrlsUseCase`, `RunAnalysisUseCase`, `EvaluatePageUseCase`, `GenerateLlmSummaryUseCase`, `SelectPagesUseCase`, `CompareJobsUseCase`, `DetectRegressionUseCase`, `RunDueSchedulesUseCase`).
   - Depende **apenas** do domínio. Recebe as portas por injeção no construtor.
   - Consultas de leitura são funções puras em `application/queries/` (`build_dashboard`, `build_csv`/`build_json`, `build_report`, `build_history`, `build_comparison`): recebem entidades e devolvem view model ou DTO. O PDF da Fase 4 nasce assim — `build_report` monta o `JobReport` e o gerador em `infrastructure/pdf/` só desenha, sem consultar banco. A sparkline da Fase 7 segue o mesmo par: `build_history` resolve deltas e série, e `render_sparkline` em `infrastructure/svg/` só desenha.
   - `GenerateLlmSummaryUseCase` (Fase 4) roda ao fim da análise de cada página, chamado pelo `RunAnalysisUseCase`; como a avaliação, devolve `None` em vez de falhar quando a IA falta.
   - `DetectRegressionUseCase` (Fase 7) roda ao fim do job, também pelo `RunAnalysisUseCase`, e obedece à mesma regra: falha ao consultar o histórico devolve `None` e o job conclui sem alerta, nunca com erro.
   - `EvaluatePageUseCase` (implementado na Fase 2, previsto aqui como `AnalyzePageUseCase`) é onde o LLM entra e, principalmente, onde ele pode faltar: avalia os 13 critérios pela heurística e substitui os 4 subjetivos pelo veredito do LLM quando ele responde. Nenhuma falha de LLM reprova uma página.

3. **Infrastructure (adaptadores técnicos) — `src/geo_analyzer/infrastructure/`**
   - Implementações dos repositórios (SQLAlchemy/asyncpg).
   - Clientes HTTP: `HttpxHtmlFetcher`, `OpenRouterGateway`.
   - Conversão entre modelos de banco (DBO/ORM) e entidades de domínio.
   - Geração de PDF, cache de LLM, dispatcher de webhooks.
   - O cache de LLM é um **decorador** da porta (`CachedLlmGateway` embrulha `OpenRouterGateway`): quem chama não sabe se a resposta veio da rede ou do banco, e desligar o cache não muda nenhuma assinatura.

4. **Interface (web / delivery) — `src/geo_analyzer/interface/`**
   - Rotas FastAPI, templates Jinja2, endpoints SSE, API REST local.
   - Ponto de entrada "sujo" que monta as dependências e chama os casos de uso.

```mermaid
graph TD
    Interface[Interface: FastAPI/Jinja2/HTMX] --> UseCase[Application: Use Cases]
    UseCase --> Domain[Domain: Entities + Ports]
    InfraDB[Infrastructure: PostgreSQL/SQLAlchemy] -- implementa --> Domain
    InfraHTTP[Infrastructure: httpx + OpenRouter] -- implementa --> Domain
    Worker[Worker: processo separado] --> UseCase
```

### 3.2. Estrutura de pastas

```
geo-analyzer/
├── pyproject.toml
├── Makefile
├── .env.example
├── docker-compose.yml           # opcional: app + postgres (ou só o postgres, `make db-up`)
├── Dockerfile                   # multi-stage: build com toolchain, final python:3.12-slim não-root
├── .dockerignore                # .env nunca entra na imagem
├── docker/entrypoint.sh         # web: espera o banco + alembic upgrade head + servidor · worker
├── alembic.ini
├── migrations/                  # versões Alembic
├── docs/
│   ├── plan.md · specs.md · tasks.md
├── src/geo_analyzer/
│   ├── main.py                  # app FastAPI: lifespan, worker embutido, /healthz
│   ├── bootstrap.py             # recursos comuns a web e worker (engine, repos, LLM, runner), log da subida
│   ├── worker.py                # laço da fila (embutido ou `python -m geo_analyzer.worker`)
│   ├── server.py                # `make run`: uvicorn em APP_HOST/APP_PORT
│   ├── dbcheck.py               # `make migrate`/`reset-db`: erro legível sem banco
│   ├── settings.py              # pydantic-settings (.env), carga com erro legível, máscara de segredos
│   ├── domain/
│   │   ├── entities/ · criteria/ · ports/ · errors.py
│   │   └── metrics/             # citations · pawc (Eq. 2 e 3) · subjective · comparison (Eq. 4)
│   ├── application/
│   │   ├── use_cases/           # discover_urls · evaluate_page · run_analysis · generate_summary
│   │   │                        # · select_pages · compare_jobs · detect_regression · schedules
│   │   │                        # · notify_webhooks (eventos do job terminado)
│   │   │                        # · simulations (montagem/confirmação/variante) · run_simulation
│   │   └── queries/             # dashboard · export (CSV/JSON) · report (DTO do PDF) · worker_health
│   │                            # · select_pages · history (delta + série) · compare
│   │                            # · simulation (relatório da simulação)
│   ├── infrastructure/
│   │   ├── db/                  # base · engine · models (DBOs) · repositories
│   │   ├── llm/                 # openrouter · prompts · sim_prompts (engine + 7 rubricas)
│   │   │                        # · parsing · cache · sql_cache
│   │   │                        # · availability (check do modelo) · factory (montagem)
│   │   ├── pdf/                 # report (ReportLab) · cache (PDF_CACHE_DIR) · fonts/ (DejaVu + LICENSE)
│   │   ├── svg/                 # sparkline (string SVG do histórico, sem JS)
│   │   ├── maintenance/         # cleanup (`make cleanup`: llm_cache vencido + PDFs expirados)
│   │   ├── http/                # fetcher · extractor · markdown_extractor (rascunho em Markdown)
│   │   │                        # · sitemap · robots (robots.txt por origem) · resolver
│   │   └── webhooks/            # dispatcher (fila, assinatura, backoff) · poster (POST com timeout)
│   └── interface/
│       ├── web/ (rotas HTML) · templates/ · static/
│       ├── api/                 # routes.py (SSE + export) · v1.py (API REST) · schemas.py
│       │                        # · security.py (API_KEY) · ratelimit.py · errors.py
│       ├── mcp/                 # server.py (montagem) · catalog.py (as 12 tools) · tools/ (uma família por arquivo)
│       │                        # · guide.py (texto da tool de instrução) · budget.py (corte por contexto)
│       │                        # · envelope.py · schemas.py · security.py · middleware.py · asgi.py (/mcp)
│       ├── runner.py · deps.py  # AnalysisRunner (monta o caso de uso) · injeção nas rotas
│       ├── simulation_runner.py # SimulationRunner (monta a rodada de simulação)
│       ├── url_check.py         # política de URL compartilhada pelo formulário e pela API
│       ├── secret_reveal.py     # segredo de webhook exibido uma única vez
│       └── deadline.py          # prazo duro das sondas (/healthz em 2s com banco travado)
└── tests/
    ├── unit/                    # domínio + casos de uso (sem rede, sem banco)
    └── integration/             # rotas + banco de teste
```

### 3.3. Modelo de processos

| Processo | Comando | Responsabilidade |
|---|---|---|
| **web** | `make dev` / `make run` (`uvicorn geo_analyzer.main:app`) | Serve HTML, SSE, export e a API `/api/v1`; só **enfileira** jobs (`pending`, e `selecting` ao receber a seleção de páginas) |
| **worker** | `make worker` (`python -m geo_analyzer.worker`) | Assume jobs da fila no PostgreSQL (`FOR UPDATE SKIP LOCKED`), faz crawl + análise; heartbeat de worker e de job a cada 30s |
| **simulações** | embutido no worker | Consumidor único da fila de simulações (`simulations`), qualquer que seja `WORKER_CONCURRENCY`: uma rodada são dezenas de chamadas de LLM em série e duas em paralelo estouram o rate limit da chave (Fase 15). Lease de 15 min, renovado pelo mesmo tique de 30s |
| **lease reaper** | embutido no worker | Laço paralelo: na subida e a cada 60s devolve para a fila os jobs cujo worker parou de renovar o lease (Fase 11) |
| **scheduler** | embutido no worker | Laço paralelo ao de heartbeat: a cada 5 min (e na subida) enfileira as reanálises agendadas vencidas (Fase 7). Um segundo laço, no mesmo passo de 5 min, roda as rotinas de limpeza que venceram (Fase 14) |
| **webhooks** | embutido no worker | Laço paralelo: na subida e a cada 15s envia as entregas de webhook vencidas, com a escada de reenvio gravada no banco (Fase 13) |
| **MCP (HTTP)** | embutido no processo web (`/mcp`) | Serve o Model Context Protocol por Streamable HTTP para agentes na mesma máquina ou na rede do usuário; exige `MCP_API_KEY` para subir fora do loopback (Fase 16) |
| **MCP (stdio)** | `make mcp` (`python -m geo_analyzer.mcp_server`) | O mesmo servidor MCP falando por stdin/stdout, para clientes que lançam o processo (Claude Desktop, Claude Code, Cursor) |

Para uso simples em `localhost`, `RUN_EMBEDDED_WORKER=true` (default) sobe o mesmo `Worker` como task asyncio dentro do processo web (uma única linha de comando). Em servidor, `false` separa os processos; sem heartbeat de worker nos últimos 60s a UI avisa. Encerramento gracioso nos dois modos: o worker para de assumir jobs, espera 5s e devolve para a fila o que não terminou (`Job.returned_to_queue`); o próximo worker retoma sem baixar de novo as páginas gravadas. Desde a Fase 11, enquanto processa, o worker renova o lease do job a cada 30s; parando de renovar, o lease vence em 5 min e outro worker devolve o job para a fila e o retoma — na subida ou na varredura de cada minuto.

### 3.4. Fluxo de desenvolvimento TDD

1. **Red:** escrever um teste unitário (pytest) para a entidade ou caso de uso que falha.
2. **Green:** escrever o código mínimo para o teste passar.
3. **Refactor:** melhorar seguindo Clean Code (nomes expressivos, funções pequenas, sem efeito colateral oculto).

Regras de teste:
- Domínio e casos de uso: **100% sem rede e sem banco** (mocks das portas).
- Crawler e LLM: mockados com `respx`.
- Rotas: `httpx.AsyncClient` contra o app, com PostgreSQL de teste.

---

## 4. Critérios de Análise GEO

### 4.1. O que o estudo mediu (e o que isso implica)

O paper avaliou **9 estratégias** de otimização de conteúdo. Cada estratégia foi aplicada por um LLM a **uma única fonte** entre as 5 primeiras do Google para uma query; o ganho foi medido pelo quanto aquela fonte passou a ser **citada na resposta de um motor generativo** (`gpt-3.5-turbo`, 5 respostas por query, temperatura 0,7).

Resultados da **Tabela 1**, coluna **Position-Adjusted Word Count (PAWC)** — baseline sem otimização: **19,5**:

| # | Método (nome do paper) | PAWC | Δ vs. baseline | Critério no produto | Peso |
|---|---|---|---|---|---|
| 1 | Quotation Addition | 27,8 | **+42,6%** | `quotation_addition` | 0,23 |
| 2 | Statistics Addition | 25,9 | **+32,8%** | `statistics_addition` | 0,18 |
| 3 | Fluency Optimization | 25,1 | **+28,7%** | `fluency_optimization` | 0,16 |
| 4 | Cite Sources | 24,9 | **+27,7%** | `cite_sources` | 0,15 |
| 5 | Technical Terms | 23,1 | **+18,5%** | `technical_terms` | 0,10 |
| 6 | Easy-to-Understand | 22,2 | **+13,8%** | `easy_to_understand` | 0,08 |
| 7 | Authoritative | 21,8 | **+11,8%** ⚠️ | `authoritative_tone` | 0,07 |
| 8 | Unique Words | 20,7 | **+6,2%** | `unique_words` | 0,03 |
| 9 | Keyword Stuffing | 17,8 | **−8,7%** ❌ | `keyword_stuffing` (penalidade) | — |

⚠️ **Authoritative:** a Tabela 1 mostra +11,8%, mas a §4 do paper afirma textualmente _"no significant improvement"_ e o classifica entre os métodos não-performantes. O produto mantém o critério com peso baixo por causa dessa contradição na própria fonte.

❌ **Keyword Stuffing é o único método que piorou a visibilidade** (−8,7% no PAWC; −9,1% medido no Perplexity.ai real). No produto ele não é um critério a maximizar, e sim um **anti-padrão detectado e penalizado**.

Validações de referência do paper: legenda da Tabela 1 → os melhores métodos melhoram **41%** no PAWC e **28%** no Subjective Impression; §4 → métodos do topo ficam em **30–40%** (PAWC) e **15–30%** (Subjective Impression); abstract → _"up to 40%"_.

### 4.2. Critérios derivados do estudo

#### Citações Diretas / Aspas (`quotation_addition`) — +42,6% · _validado pelo paper_
- **O que verificar:** há frases entre aspas atribuídas a especialistas ou fontes identificáveis?
- **Como detectar:** regex para `"texto" (Fonte)`, `segundo X, "..."`, `de acordo com Y`.
- **Impacto:** maior de todos os métodos do paper.
- **Recomendação se ausente:** _"Inclua citações diretas de especialistas, pesquisas ou publicações, com atribuição clara da fonte."_

#### Adição de Estatísticas (`statistics_addition`) — +32,8% · _validado pelo paper_
- **O que verificar:** há dados numéricos, percentuais, pesquisas ou métricas?
- **Como detectar:** regex para números com contexto (`70%`, `3 em cada 4`, `crescimento de 2x`).
- **Recomendação se ausente:** _"Adicione dados quantitativos, percentuais e estatísticas para embasar suas afirmações."_

#### Fluidez / Legibilidade (`fluency_optimization`) — +28,7% · _validado pelo paper_
- **O que verificar:** o texto flui bem, com boa estrutura de frases e parágrafos e transições claras?
- **Como detectar:** comprimento médio de frases, uso de conectivos, densidade de parágrafos (e avaliação por LLM — ver SPEC-002).

#### Adição de Citações a Fontes (`cite_sources`) — +27,7% · _validado pelo paper_
- **O que verificar:** o conteúdo referencia fontes externas confiáveis (estudos, publicações, dados oficiais)?
- **Como detectar:** hyperlinks externos para domínios de autoridade (`.gov`, `.edu`, revistas científicas, instituições reconhecidas).
- **Recomendação se ausente:** _"Adicione referências a fontes externas confiáveis, como estudos, dados governamentais ou publicações reconhecidas."_

#### Termos Técnicos (`technical_terms`) — +18,5% · _validado pelo paper_
- **O que verificar:** o conteúdo usa vocabulário técnico e fatos específicos do assunto?
- **Como detectar:** densidade de vocabulário especializado vs. stopwords.

#### Fácil de Entender (`easy_to_understand`) — +13,8% · _validado pelo paper_
- **O que verificar:** a linguagem é simples e acessível, sem perder informação?
- **Como detectar:** Flesch-Kincaid adaptado + presença de listas e subtítulos.
- **Atenção:** este critério **tensiona** com `technical_terms`. No paper os dois melhoraram isoladamente, mas são estratégias opostas — o produto nunca recomenda maximizar os dois ao mesmo tempo (ver §5.6).

#### Tom Autoritativo (`authoritative_tone`) — +11,8% · _significância contestada pelo próprio paper_
- **O que verificar:** o conteúdo usa linguagem confiante e especializada, sem hedging excessivo?
- **Como detectar:** ausência de hedging (`talvez`, `pode ser`), presença de afirmações diretas.
- **Ressalva:** a Tabela 1 indica +11,8%, mas o texto do paper diz "no significant improvement". A UI exibe essa ressalva junto à recomendação.

#### Vocabulário Único (`unique_words`) — +6,2% · _classificado como não-performante_
- **O que verificar:** o texto emprega palavras raras/distintivas em vez de repetir vocabulário genérico?
- **Como detectar:** razão type/token + proporção de termos fora da lista de alta frequência do idioma.
- **Classificação do paper:** método **não-performante**; entra no score com o menor peso.

#### Keyword Stuffing (`keyword_stuffing`) — **−8,7%** · _anti-padrão: única técnica que piorou_
- **O que verificar:** repetição artificial de palavras-chave, listas de keywords, densidade anômala de um termo?
- **Como detectar:** densidade do termo mais frequente acima do limiar, repetição de n-gramas, blocos de keywords sem função sintática.
- **Efeito no produto:** **penaliza** o GEO Score (ver §5.2). Nunca é apresentado como recomendação.
- **Recomendação se detectado:** _"Remova a repetição artificial de palavras-chave: no estudo, essa é a única técnica que reduziu a visibilidade em motores generativos."_

### 4.3. Heurísticas complementares de SEO (**não avaliadas pelo paper**)

Estes 4 critérios **não fazem parte do estudo**. São heurísticas de SEO clássico que o produto exibe como **diagnóstico informativo**, **fora do GEO Score**:

| Critério | Método de detecção | Status |
|---|---|---|
| `content_structure` | Hierarquia `<h1>–<h3>` + listas `<ul>/<ol>` | Informativo — não avaliado no paper |
| `metadata_quality` | `<title>` (50–60 chars), `<meta description>` (150–160 chars), OG tags | Informativo — não avaliado no paper |
| `schema_markup` | Presença de `JSON-LD` schema.org | Informativo — não avaliado no paper |
| `content_depth` | Contagem de palavras ≥ 600 | Informativo — não avaliado no paper |

> **Por que ficam fora do score.** A única técnica de SEO clássico que o paper testou — Keyword Stuffing — foi a única que **reduziu** a visibilidade. Não há evidência no estudo de que metadados, schema.org, profundidade ou hierarquia de headings aumentem citação em motores generativos. Incluí-los no GEO Score seria apresentar palpite como resultado medido. Eles permanecem no produto porque são úteis para SEO tradicional, claramente rotulados como tal.

---

## 5. Modelo de Score

### 5.1. Pesos derivados do PAWC

Cada página recebe um **GEO Score Global (0–100)** sobre os **8 critérios pontuáveis**. Os pesos não são arbitrários: são a **participação proporcional de cada método no ganho total de PAWC** medido na Tabela 1 do paper.

```
peso_i = Δ_PAWC_i / Σ Δ_PAWC     (Σ Δ = 182,1 pontos percentuais)

quotation_addition   × 0.23      (42,6 / 182,1)
statistics_addition  × 0.18      (32,8 / 182,1)
fluency_optimization × 0.16      (28,7 / 182,1)
cite_sources         × 0.15      (27,7 / 182,1)
technical_terms      × 0.10      (18,5 / 182,1)
easy_to_understand   × 0.08      (13,8 / 182,1)
authoritative_tone   × 0.07      (11,8 / 182,1)
unique_words         × 0.03      ( 6,2 / 182,1)
                                 ──────────────
                                 Σ = 1.00
```

Classificações: 🟢 Bom 80–100 · 🟡 Regular 50–79 · 🔴 Ruim 0–49

### 5.2. Penalidade de keyword stuffing

```
geo_score = soma_ponderada × (1 − 0.09 × severidade_stuffing)
```

`severidade_stuffing ∈ [0,1]`; o fator 0,09 reflete os −8,7% medidos no paper. Penalidade máxima: 9% do score.

### 5.3. O que o GEO Score **não** é

O GEO Score é um **proxy heurístico de características do conteúdo**. Ele **não** é a métrica do paper.

A métrica do paper (PAWC, Eq. 3) mede a participação citacional da sua página **dentro de uma resposta efetivamente gerada** por um motor generativo:

```
Imp_pwc(c_i, r) = Σ_{s ∈ S_ci} |s| · e^(−pos(s)/|S|)  /  Σ_{s ∈ S_r} |s|
```

onde `S_ci` são as sentenças da resposta que citam a fonte `c_i`, `pos(s)` é a posição da sentença e sentenças com `k` citações dividem o peso por `k`. Isso exige **rodar uma engine generativa sobre um conjunto de queries** — é o que a [SPEC-022](specs.md#spec-022--simulação-de-visibilidade-pawc-e-subjective-impression) implementa, como funcionalidade separada e opcional.

Toda a UI que exibe o GEO Score traz o rótulo: _"proxy de conteúdo — não é medição de citação real"_.

### 5.4. Perfis de peso por tipo de conteúdo

A §5.1 do paper mostra que o método mais eficaz **varia por domínio da query**:

| Domínio / tipo (paper) | Método que se destaca |
|---|---|
| Perguntas factuais | Cite Sources |
| Debate · histórico | Authoritative |
| Law & Government · opinião | Statistics Addition |
| People & Society · explicação · história | Quotation Addition |

O produto suporta **perfis de peso**: `peso_ajustado = peso_base × fator_do_perfil`, renormalizado para somar 1,0 (fator 1,3 para o método reforçado do perfil). Perfis: `geral` (default, pesos puros do PAWC), `factual`, `opiniao_debate`, `juridico_governo`, `sociedade_historia`. Configurável por `WEIGHT_PROFILE` e selecionável por job.

### 5.5. Efeito da posição no ranking (crítico)

A §5.2 do paper (Tabela 2) mede a variação de visibilidade **por posição da fonte no Google**:

| Método | Rank 1 | Rank 2 | Rank 3 | Rank 4 | Rank 5 |
|---|---|---|---|---|---|
| Cite Sources | **−30,3%** | +2,5% | +20,4% | +15,5% | **+115,1%** |
| Quotation Addition | −22,9% | −7,0% | +3,5% | +25,1% | **+99,7%** |
| Statistics Addition | −20,6% | −3,9% | +8,1% | +10,0% | **+97,9%** |
| Fluency Optimization | −2,0% | +5,2% | +3,6% | −4,4% | +2,2% |
| Authoritative | −6,0% | +4,1% | −0,6% | +12,6% | +6,1% |

Conclusão do paper: _"lower-ranked websites ... benefit significantly more"_. Para conteúdo **já no topo**, as mesmas otimizações podem **reduzir** a visibilidade.

O produto trata isso com um campo opcional de rank aproximado por página/site e um aviso explícito no plano de ação quando o rank informado é 1 ou 2.

### 5.6. Combinação de métodos não é aditiva

A §5.3 do paper mostra efeitos de combinação: o melhor par é **Fluency Optimization + Statistics Addition** (mais de 5,5% acima do melhor método isolado), e combinações envolvendo Cite Sources ficam em 31,4% médio. Portanto, o "score potencial" do produto **não** soma ganhos independentemente — ele aplica o recálculo do score com teto e marca o resultado como estimativa, nunca como ganho previsto (ver CA-008.3).

O cálculo do score, da penalidade, dos perfis e do potencial são **funções puras de domínio** (`domain/criteria/score.py`), testadas isoladamente.

---

## 6. Fases de Desenvolvimento

> **Estado do projeto (2026-12-15):** Fases 0 a 16 concluídas (166/166 tasks). O progresso real é rastreado no painel de [`tasks.md`](tasks.md#painel-de-progresso) — só o `[x]` de uma task significa código escrito e teste passando.

### Fase 1 — MVP Funcional
**Status:** `concluída` — roda end-to-end: crawl do sitemap, 13 critérios, GEO Score, SSE, dashboard, detalhe e export. Na Fase 1 o job rodava em `BackgroundTasks`; desde a Fase 5 a rota só enfileira e o worker (embutido ou separado) processa
**Nota de curadoria do resultado (CA-001.11):** o dashboard ganhou remoção de páginas em lote, porque nem tudo que o crawler baixou interessa no relatório (login, carrinho, política de privacidade, URL duplicada com parâmetros). A remoção é um DELETE de verdade, não uma flag `excluded`: média, contadores, top 5, comparação, PDF, benchmark, exports e API leem todos das linhas existentes, então apagar corrige os números sozinho, enquanto uma flag criaria um filtro novo para esquecer em um desses lugares. Só com job terminado — em job vivo os contadores são do worker e o laço ainda grava páginas — e `Job.recounted` ajusta `total_pages`/`processed_pages`, senão a API diria 50 com 49 no banco. A remoção é **em lote**: a curadoria é feita olhando a tabela inteira, e uma remoção por vez custaria uma confirmação e um recálculo por linha. O que a remoção refaz é a parte da análise que estava *gravada*: o alerta de regressão da CA-007.3 é recalculado contra a mesma execução anterior e apagado quando a queda deixa de alcançar o limite — média, contadores e top 5 já saem das páginas a cada abertura da tela. As páginas que sobraram não são baixadas de novo: o score de uma página não depende das outras
**Objetivo:** app roda end-to-end localmente com critérios heurísticos (sem LLM): crawl do sitemap, os 8 critérios pontuáveis + anti-padrão + 4 informativos, GEO Score, progresso por SSE, dashboard, detalhe de página, export CSV/JSON.
**Specs:** [SPEC-001](specs.md#spec-001--crawler-heurísticas-geo-e-dashboard-mvp)

### Fase 2 — Análise Semântica via OpenRouter
**Status:** `concluída` ✔ — gateway, prompts, cache, retry, verificação de modelo e fallback heurístico; o aviso de IA desabilitada aparece no dashboard da Fase 1. Verificada contra a API real e de ponta a ponta pela rota `POST /analyze`
**Nota de schema:** a migração `0002_llm_cache` é a primeira revisão aplicável do projeto, porque esta fase saiu antes da `0001_initial`. A tabela não tem FK para `jobs` nem `pages`, então não houve dependência real; a `0001_initial` declara `down_revision = "0002_llm_cache"`, mantendo head único.
**Objetivo:** critérios subjetivos avaliados por LLM via OpenRouter, com cache, timeout e fallback heurístico.
**Specs:** [SPEC-002](specs.md#spec-002--análise-semântica-via-llm-openrouter)

### Fase 3 — Resiliência de Crawling e UX de Erros
**Status:** `concluída` ✔ — retry por código HTTP, sitemap inválido como aviso, banners ⚠️/🔴 em progresso e dashboard, URLs ignoradas persistidas e listadas com motivo (dashboard + export), `robots.txt` respeitado também no fallback de 1 página e `CRAWL_DELAY_MS` por host. Verificada contra servidores HTTP reais em `127.0.0.1` pela rota `POST /analyze`
**Nota de precedência:** `Disallow` vence o fallback "analisa pelo menos a URL informada". Era o inverso: sem sitemap, a descoberta devolvia a URL informada sem olhar o `robots.txt` e o crawler baixava o caminho proibido. Analisar uma página a menos é melhor que desrespeitar o site
**Nota de schema:** a migração `0015_skipped_urls` (tabela `job_skipped_urls`) leva o próximo número livre porque `0003`–`0014` já estão reservados para as Fases 4 a 15. Ela encadeia depois de `0001_initial`; as reservadas, quando criadas, apontam para o head da vez
**Objetivo:** retry por código HTTP, sitemap inválido como aviso (não erro), distinção visual entre aviso e falha.
**Specs:** [SPEC-003](specs.md#spec-003--resiliência-de-crawling-e-ux-de-erros)

### Fase 4 — Resumos de IA e Exportação PDF
**Status:** `concluída` ✔ — resumo de 3–5 frases por página gravado em `pages.llm_summary` (card no detalhe, campo no JSON, coluna no CSV) e PDF nativo via ReportLab com capa, seção de metodologia no detalhado, tabela e seção por página (`?detail=true`), DejaVu embutida e cache de 10 min em `PDF_CACHE_DIR`. Verificada contra a API real e de ponta a ponta pela rota `POST /analyze`
**Nota de metodologia:** o PDF detalhado abre com "Como funciona a análise" (CA-004.3), a §4 e a §5 deste plano resumidas para o leitor do relatório. Todos os números dela saem do catálogo de critérios e do módulo de score, pelo DTO: mudar um peso ou um delta aqui muda o texto do PDF, nunca o contrário
**Nota de schema:** `0003_llm_summary` leva o número reservado mas encadeia depois de `0015_skipped_urls`, o head da Fase 3. A ordem real de aplicação é `0002` → `0001` → `0015` → `0003`; as próximas reservadas apontam para o head da vez
**Nota de cache:** só job terminal entra no cache de PDF, e excluir o job remove os PDFs dele (`PdfCache.invalidate`). Qualquer operação que venha a alterar um job já concluído usa o mesmo `invalidate`
**Objetivo:** resumo por página gerado pelo LLM e PDF nativo via ReportLab.
**Specs:** [SPEC-004](specs.md#spec-004--resumos-llm-por-página-e-exportação-pdf)

### Fase 5 — Instalação e Execução Local
**Status:** `concluída` ✔ — README de instalação (Docker e nativo, servidor, exposição segura, curl, backup), `.env.example` comentado, Makefile com erros legíveis, Dockerfile multi-stage + compose com migração no entrypoint e healthcheck, `/healthz` com `worker`, avisos de subida e worker embutido/separado consumindo a fila no PostgreSQL. Verificada de ponta a ponta em cópia limpa do repositório e via `docker compose up -d`
**Nota de fila:** para `RUN_EMBEDDED_WORKER=false` funcionar, `POST /analyze` passou a só gravar o job `pending`, e o `Worker` o assume com `SELECT ... FOR UPDATE SKIP LOCKED` (o job sai de `pending` no mesmo commit). Isso adianta CA-011.1, o núcleo da CA-011.2, a CA-011.4 e a CA-011.6. A Fase 11 acrescentou o lease (`locked_until`/`lock_token`), a reassunção de job de worker morto e o limite de tentativas
**Nota de schema:** `worker_heartbeats` estava na `0009_job_queue`, mas o `/healthz` e o aviso da UI são da Fase 5: foi criada como `0016_worker_heartbeats` (próximo número livre), encadeada após `0003_llm_summary`. A `0009` fica só com as colunas de lock (`jobs.attempts` já existe desde a `0001`)
**Objetivo:** o usuário instala e roda tudo: pré-requisitos, `.env`, migrações, `make dev`, docker-compose opcional, `GET /healthz`, orientações de exposição segura.
**Specs:** [SPEC-005](specs.md#spec-005--instalação-execução-local-e-configuração)

### Fase 6 — Seleção de Páginas
**Status:** `concluída` ✔ — descoberta ilimitada gravada em `job_discovered_urls`, parada em `selecting`, tela de seleção (badge do limite, contador, selecionar/desmarcar, busca por substring, caixas desabilitadas no teto), `jobs.pages_list` truncado no back-end, `auto_select` pulando a tela, stepper de 5 passos, evento `redirect` no SSE e inclusão manual de páginas para sitemap incompleto (CA-006.6). Verificada de ponta a ponta no app real, com site local de 7 páginas e `MAX_PAGES_PER_JOB=3`
**Nota de fila:** a análise passou a acontecer em **duas** passadas de worker. `claim_next_pending` virou `claim_next_ready` e cobre dois estados prontos: `pending` (a descobrir) e `selecting` com `pages_list` gravado (a analisar), movendo o job para `crawling` no mesmo commit do `SKIP LOCKED`. Interrupção devolve o job para `selecting`, não para `pending`, para não redescobrir o site nem perder a escolha do usuário. A CA-011.2 foi reescrita com a consulta dos dois estados
**Nota de schema:** a `0004` leva duas colunas além da lista da CA-006.2 — `job_discovered_urls.position` (ordem de descoberta; `discovered_at` empata dentro do mesmo INSERT) e `jobs.auto_select` (a rota só enfileira; quem descobre é o worker, possivelmente em outro processo). `pages_list` usa `JSONB(none_as_null=True)`: sem o flag, o SQLAlchemy grava o JSON `'null'` e a fila dos prontos passaria a assumir job que espera o usuário
**Nota de limpeza:** `cleanup_discovered_urls()` (T-021.4 / CA-021.4) entrou aqui, pela regra firmada na Fase 5 de que cada rotina da SPEC-021 entra com a tabela dela. Apaga as URLs descobertas de jobs **terminados** há mais de `DISCOVERED_URLS_TTL_DAYS`, preservando `jobs.pages_list`; o agendamento diário segue na T-021.5
**Nota de corrida:** nenhum `save` deixa o job em `selecting` com `pages_list` nulo fora da parada real — essa combinação é a condição de "esperando o usuário" da CA-006.5, e um instante dela faria o SSE redirecionar para a seleção de um job que já está analisando. No modo automático status e seleção vão no mesmo `save`; no caminho sem nada a analisar (descoberta vazia ou `MAX_PAGES_PER_JOB=0`) o `selecting` fica só em memória, e o próximo `save` já é o de `crawling`
**Nota de teste:** o JavaScript da tela é executado pelo `make test`, não inspecionado — `tests/js/select_pages_driver.mjs` roda em `node` o `<script>` recortado da tela que o app renderizou, e o teste em Python afirma o estado do DOM após cada interação. Pulado onde não houver `node`
**Nota de inclusão manual (CA-006.6):** sitemap incompleto é comum, então a tela de seleção tem uma caixa que acrescenta URLs coladas à mão a `job_discovered_urls`. A entrada manual não é um atalho: `AddPagesUseCase` aplica nela a política de SSRF, o mesmo-site e o `robots.txt`, as três checagens que a descoberta aplica. O critério de mesmo-site saiu da descoberta para `url_policy.same_site`, puro e compartilhado — duas cópias seriam a forma mais provável de a borda manual aceitar um host que a descoberta recusa. Gravada a URL, a seleção da CA-006.3 a trata como qualquer descoberta, sem exceção de código
**Nota de segurança:** só URL presente em `job_discovered_urls` entra na seleção. O formulário vem do navegador, e sem essa interseção um POST montado à mão faria o crawler baixar qualquer endereço, contornando a validação de host da CA-001.2 e o `robots.txt` da CA-003.3
**Objetivo:** descoberta ilimitada de URLs e seleção manual do que analisar, respeitando `MAX_PAGES_PER_JOB`.
**Specs:** [SPEC-006](specs.md#spec-006--seleção-de-páginas-para-análise)

### Fase 7 — Histórico, Comparação e Agendamentos
**Status:** `concluída` ✔ — histórico por domínio com delta por execução e sparkline SVG montada no servidor, comparação com a execução anterior (top 5 melhoras, top 5 regressões e tabela por URL), alerta 📉 de regressão gravado em `jobs.regression_note` e reanálise agendada (`daily`/`weekly`/`monthly`) disparada pelo laço do worker. Verificada de ponta a ponta no app real, com site local em duas versões e o agendamento vencido recuperado na subida
**Nota de agendador:** o laço roda **no worker**, junto com o de heartbeat, e verifica os agendamentos na subida antes do primeiro intervalo de 5 minutos — é essa verificação que recupera o horário perdido enquanto o app esteve desligado (CA-007.4). O agendamento não analisa nada por conta própria: enfileira um job `pending` com `auto_select=true`, idêntico ao que `POST /analyze` cria, e a Fase 6 e a resiliência da Fase 3 passam a valer sem uma linha a mais. Quem garante a execução **única** é o `claim_due`, que avança o `next_run_at` no mesmo commit do `FOR UPDATE SKIP LOCKED` — contado do instante do disparo, nunca do horário vencido
**Nota de regressão:** o alerta é **gravado** ao fim do job, no mesmo `save` que o conclui, e não recalculado quando o dashboard é desenhado. Dois motivos: o job anterior pode ser excluído depois, e o aviso tem de continuar contando o que foi observado quando a comparação era possível; e é o registro que a Fase 13 usa para o webhook `regression.detected`, sem refazer a conta. Nenhuma falha da detecção reprova o job — vale a mesma regra do resumo de IA da Fase 4
**Nota de comparação:** entre duas execuções o site publica, remove e o usuário muda a seleção de páginas (CA-006.3), então cada URL recebe uma classificação explícita — `changed`, `new`, `removed` e `unmeasured`. A última existe para que uma página que caiu em timeout não entre no "top 5 regressões" com a queda inteira do score: erro de rede não é queda de qualidade. **Quem é a execução anterior** sai de uma consulta dirigida ao banco (`JobRepository.previous_completed`), não de um recorte da página de histórico: as N mais recentes filtradas em memória acham o vizinho do job mais novo e perdem o de qualquer job fora das N
**Nota de comparabilidade:** três telas da fase respondem sobre a mesma série, e elas têm de concordar. Duas regras garantem isso: **só job `completed` pontua** (um job interrompido deixa gravada a média de meio site, e usá-la fazia o histórico dizer `+18.0` onde a comparação dizia `-2.0` para a mesma execução) e **score de perfis de peso diferentes não se compara** — a amplitude medida entre os perfis é de 6,57 pontos, acima do `REGRESSION_THRESHOLD` default, então trocar o perfil bastava para levantar um 📉 sem o site ter mudado nada. A detecção suprime o alerta entre perfis, a comparação e o histórico avisam, e o "Analisar agora" do histórico repete o perfil da última execução pontuada
**Nota de schema:** `0005_history_schedules` leva o número reservado e, desta vez, coincide com a posição na cadeia (o head da vez era a `0004_discovered_pages`). `scheduled_analyses.last_run_at` vai além da lista da CA-007.4: a tela precisa mostrar a última execução de cada agendamento, e isso não se deduz de `jobs`, onde as análises manuais do mesmo site ficam lado a lado com as agendadas. `jobs.regression_note` usa `JSONB(none_as_null=True)` pelo mesmo motivo de `jobs.pages_list`
**Objetivo:** histórico por domínio com sparkline, comparação entre execuções, alerta de regressão e reanálise agendada.
**Specs:** [SPEC-007](specs.md#spec-007--histórico-por-domínio-comparação-e-agendamentos)

### Fase 8 — Plano de Ação
**Status:** `concluída` ✔ — plano priorizado por impacto em pontos de score, score potencial obtido por recálculo, aviso de posição no ranking com a Tabela 2 do paper, sugestões de reescrita sob demanda com guarda anti-fabricação e bloco separado de SEO clássico. Verificada de ponta a ponta no app real, com site local de 2 páginas e geração contra o OpenRouter
**Nota de unidade:** o impacto de cada recomendação é medido em **pontos de GEO Score** (`peso × gap`), não em rótulos de prioridade — é a conta literal da CA-008.1, e é o que dá ao anti-padrão uma posição honesta na mesma lista: o `keyword_stuffing` não tem peso, mas custa `STUFFING_PENALTY_FACTOR × severidade × somatório` pontos, que é o quanto removê-lo devolve. Por isso ele aparece como recomendação de **remoção**, nunca de adição
**Nota de estimativa:** o score potencial **recalcula** `calculate_geo_score` com os critérios recomendados no alvo, em vez de somar impactos. A diferença não é cosmética: com stuffing remanescente (severidade abaixo do corte de recomendação) a penalidade multiplica o somatório, e a soma dos ganhos isolados deixa de bater com o recálculo. O score **atual** da tela sai do mesmo recálculo, e não de `pages.geo_score`, para que o "ganho estimado" não carregue divergência entre duas origens. A UI rotula o número como estimativa e exibe o achado de combinação não aditiva da §5.3
**Nota de fabricação:** os prompts do repositório oficial do estudo pedem invenção explícita (`more_quotes_mine`: "even though fake and artificial"; `stats_optimization_mine`: "even if hypothetical"). O produto implementa os **critérios** do paper, não os prompts: o prompt de reescrita proíbe inventar dado e exige placeholder marcado, e uma função pura de domínio (`validate_no_fabrication`) verifica o que voltou — percentual, ano, citação entre aspas e URL ausentes do original e fora de colchetes são recusados. Uma re-solicitação com prompt reforçado; a segunda recusa descarta com aviso. O `before` também é validado como cópia literal: inventar o ponto de partida é pior que inventar o resto
**Nota de reescrita:** a geração tem dois alcances — sem alvo, os critérios críticos de maior impacto (até 3), substituindo a rodada inteira; com alvo, um critério por vez, preservando os demais. Os dois existem porque a CA-008.2 pede "cada critério GEO" e o lote sozinho deixava inalcançável tudo fora do topo, enquanto gerar o plano inteiro por clique gastaria tokens que ninguém pediu. A geração é sob demanda (CA-008.2), rebaixa a página da rede (o texto não é persistido, e sem o original não há o que validar), não passa pelo cache de LLM (servir a sugestão anterior faria "gerar de novo" não gerar nada) e substitui a rodada anterior em uma transação. Os alvos saem do **mesmo** `build_recommendations` da tela, senão o app recomendaria uma coisa e reescreveria outra
**Nota de tensão:** `easy_to_understand` e `technical_terms` só se excluem quando **os dois** estão baixos — um deles já alto não cria contradição. Nesse caso vence o de maior peso no perfil ativo e o outro acompanha como alternativa, com o trade-off escrito; o lado suprimido também fica de fora do score potencial, que por isso raramente chega a 100
**Nota de página sem análise:** página que falhou no download não tem plano, score estimado, aviso de rank nem bloco de reescrita. Critério ausente conta como zero nas funções puras, então a tela anunciaria "score atual 0,0 → estimado 92,0" e recomendaria citações para um texto que o app nunca leu — diagnóstico inventado sobre análise que não existe. Mesma regra do botão "Comparar" da Fase 7
**Nota de SSRF:** o fetch da reescrita passa pela política de URL da CA-001.2 **no clique**, e não só no cadastro do job. O endereço veio de uma descoberta validada, mas isso pode ter sido há meses, e nada impede que o DNS do host tenha passado a apontar para um endereço privado — é a mesma razão que levou a Fase 7 a validar no `POST /schedules`
**Nota de schema:** `0006_action_plan` leva o número reservado e coincide com a posição na cadeia (head da vez: `0005_history_schedules`). `pages.current_rank` é NULL por default, e NULL significa "desconhecido": o aviso muda de sinal entre o topo e o fim da primeira página, então chutar uma posição seria pior que admitir que ela não foi informada
**Objetivo:** recomendações priorizadas por impacto, sugestões de reescrita via LLM e score potencial simulado.
**Specs:** [SPEC-008](specs.md#spec-008--recomendações-acionáveis-e-reescrita-assistida)

### Fase 9 — Benchmark Competitivo
**Status:** `concluída` ✔ — benchmarks com referência e concorrentes, tabela comparativa por critério com barras coloridas, gap contra o melhor concorrente, oportunidades com ação sugerida, vantagens, acompanhamento das análises em andamento e exportação em PDF. Verificada de ponta a ponta no app real, com dois sites locais — um fraco em critérios GEO e um com dados, citações e fontes
**Nota de comparabilidade:** o benchmark compara **critério a critério**, não GEO Score contra GEO Score. A regra firmada na Fase 7 continua valendo — score de perfis de peso diferentes não se compara —, mas ela fala do *score*, que leva peso; a nota de um critério é 0–100 crua e significa a mesma coisa nos dois lados da tabela. Por isso a comparação é honesta mesmo entre jobs de perfis distintos, e o GEO Score médio aparece só como contexto, com aviso quando os perfis divergem. O job do concorrente é criado no perfil da referência justamente para que essa coluna de contexto costume ser comparável
**Nota de medição:** só job `completed` fornece números, pela mesma razão da Fase 7: um job interrompido deixa gravada a média de meio site, e ela faria o participante parecer melhor ou pior do que é por um crawl que não terminou. Concorrente em andamento, falho ou sem job **não entra como zero** — ele não é um concorrente ruim, é um concorrente desconhecido, e `gap = melhor_concorrente − referência` exige os dois lados. Páginas com `fetch_error` ficam fora da média de cada critério: erro de rede não é nota baixa
**Nota de anti-padrão:** `keyword_stuffing` fica **fora** da tabela de gaps e aparece em bloco separado, em severidade média. Ele não tem peso e sua leitura é invertida (maior severidade é pior); misturá-lo às oito linhas em que "maior é melhor" faria a mesma coluna significar duas coisas opostas
**Nota de reaproveitamento:** os dois lados seguem a **mesma** regra — referência e concorrente reaproveitam a execução `completed` mais recente do site e só enfileiram análise quando não há nenhuma. Montar um benchmark a partir do que já foi analisado é o caso comum: quem acabou de analisar o próprio site e três concorrentes não deveria disparar quatro crawls de novo só para compará-los. A tela oferece os sites já analisados como botões que preenchem o campo, diz literalmente que eles entram sem nova análise, e traz uma caixa `Analisar de novo` para quem sabe que o conteúdo mudou — escolha explícita, nunca default silencioso. A regra vive em `_UsesAnalyses._resolve_job`, uma base comum aos dois casos de uso: enquanto cada lado tinha a sua, a tela prometia reaproveitamento e cumpria metade das vezes
**Nota de ordem de efeitos:** no cadastro de concorrente o registro vem **antes** do enfileiramento. Na ordem inversa — enfileirar, depois gravar — um duplo clique no formulário era recusado pela chave única só depois de já ter disparado um crawl que ninguém ia ler. A busca pela análise existente pode acontecer antes porque reaproveitar não tem efeito colateral; o `job_id` do concorrente nasce nulo e é gravado num segundo passo (`set_competitor_job`). A mesma ordem protege a recusa de `CompetitorIsReference`, que não existia e deixava cadastrar a referência como concorrente dela mesma — uma coluna idêntica, com gap zero em tudo
**Nota de acompanhamento:** o formulário de concorrente fica **fora** de `#benchmark-report`. O htmx troca aquele bloco inteiro a cada poll, e enquanto uma análise rodava o endereço digitado e a caixa `Analisar de novo` eram apagados a cada 5 segundos. Dentro do bloco fica só o que muda com a medição: cards, tabela, anti-padrão, oportunidades e vantagens
**Nota de data da análise:** cada card de participante mostra **quando** a análise que o mede terminou, e o PDF tem a coluna `Analisado em`. É consequência direta do reaproveitamento: sem a data, números de meses atrás ficam indistinguíveis de números de agora, e quem lê a tabela não tem como saber que precisa marcar `Analisar de novo`. Uma análise reaproveitada também **mantém o perfil de peso com que rodou** — reescrevê-lo mentiria sobre como aqueles números foram calculados; só job novo nasce no perfil da referência
**Nota de exclusão:** as FKs para `jobs` são `ON DELETE SET NULL`. Excluir um job é uma ação sobre aquela análise (CA-001.10); apagar com ela a comparação inteira, ou o concorrente que o usuário cadastrou, seria uma consequência que ninguém pediu. O benchmark sobrevive sem números daquele lado e volta a tê-los na próxima análise. Já `benchmark_competitors.benchmark_id` é CASCADE, porque ali a dependência é real
**Nota de cache:** o PDF do benchmark **não** passa pelo `PdfCache` da Fase 4. O conteúdo muda a cada concorrente cadastrado e a cada análise que termina, e o cache é chaveado e invalidado por `job_id` — que aqui não identifica o documento. Gerar na hora é o comportamento correto, não uma omissão
**Nota de schema:** `0007_benchmarks` leva o número reservado e coincide com a posição na cadeia (head da vez: `0006_action_plan`). `benchmark_competitors` é único por `(benchmark_id, url)`: o mesmo concorrente duas vezes repetiria uma coluna idêntica na tabela e dobraria o crawl sobre o site dele — mesma regra do `site_url` único dos agendamentos
**Objetivo:** comparação de scores e gaps por critério entre o site de referência e concorrentes.
**Specs:** [SPEC-009](specs.md#spec-009--benchmark-competitivo)

### Fase 10 — Anotações e Acompanhamento
**Status:** `concluída` ✔ — anotações por página (tela própria e bloco no detalhe), status operacional por `(página, critério)` com contagem agregada no dashboard, relatório completo em uma página e em HTML autocontido, e log local das ações do operador. Verificada de ponta a ponta no app real, com um site local: nota criada, lida, apagada; status gravado e relido; relatório baixado sem nenhuma referência externa; e uma linha de log por ação
**Nota de propriedade do dado:** o que esta fase guarda é **o trabalho sobre a análise**, não a análise. Por isso a nota e o status morrem em CASCADE com a página (resposta explícita da CA-010.1), e o log de atividades, que fala de ações, **não tem chave estrangeira nenhuma** — um "análise excluída" que caísse junto com o job seria justamente o registro que o log existe para guardar
**Nota de ausência:** recomendação sem linha em `recommendation_status` está `pendente`, não em estado desconhecido. Gravar uma linha `pendente` por critério de cada página na hora da análise encheria a tabela de registros que não dizem nada, e é por isso que o default mora no domínio (`DEFAULT_STATUS`) e não no schema. A consequência honesta aparece na tela: o dashboard conta **só o que tem marca** e diz isso com todas as letras, porque contar as pendentes exigiria recalcular o plano de cada página; já o relatório, que tem o plano inteiro em mãos, conta as pendentes também
**Nota de recusa em vez de corte:** nota acima do limite é 400, não um truncamento em 4000 caracteres. Cortar devolveria a tela dizendo que deu certo, com metade do que a pessoa escreveu jogada fora em silêncio — a mesma razão pela qual status desconhecido não cai no default
**Nota de default silencioso:** status ou critério desconhecido no `POST` é 400, e não "cai no pendente". Os dois campos vêm de `select` fechados, então só chegam errados por formulário montado à mão — e tratar isso como default apagaria uma marca de "concluída" sem dizer nada a quem a pôs. Mesma régua do `_rewrite_target` da Fase 8
**Nota de redirecionamento:** o campo `back` dos formulários de anotação e de status escolhe o destino em um **mapa fechado** (`notes` ou o detalhe da página), nunca montando o caminho com o valor recebido. Esta é a única borda do app sem autenticação (premissa global 2), e um redirecionamento aberto aqui sairia de graça
**Nota de documento do job inteiro:** o relatório lê os critérios de todas as páginas em **uma** consulta (`results_for_job`). Com uma consulta por página, um site de 200 páginas custava 200 idas ao banco em sequência para montar um documento só — e o PDF da Fase 4, que tem a mesma forma, carregava o mesmo custo; os dois passaram a usar a consulta por job
**Nota de autocontenção:** o relatório baixado não tem `<script>`, não aponta para CDN e não linka de volta para este servidor. O que foi digitado também não vira marcação: anotação e título de página saem escapados, e são justamente as duas entradas que o app não controla — uma escrita pelo operador, a outra vinda do site analisado. Ele é lido por quem **não** tem acesso ao app — um cliente, meses depois —, então cada link seria um link quebrado. Markup e CSS são compartilhados com a versão em tela (`_report_body.html` e `_report_style.html`): duas cópias divergiriam na primeira correção, e o arquivo deixaria de ser o que o usuário viu antes de enviar
**Nota de página sem análise:** a mesma regra da Fase 8 vale no relatório — página que falhou no download não ganha plano, porque critério ausente conta como zero nas funções puras. A **anotação** dela continua aparecendo: ela é do operador, não da análise, e "o servidor deles bloqueia nosso IP" é exatamente o contexto que a CA-010.1 existe para guardar
**Nota de "exatamente uma linha":** o critério da T-010.5 é o que define onde o registro mora. Ele também decide o que *é* uma ação: a CA-010.4 registra **alteração** de status, então reenviar o valor que já estava gravado (duplo clique, F5) não gera linha — se gerasse, um botão clicado duas vezes empurraria para fora das últimas 200 as ações que mudaram alguma coisa. Agendamento recusado pela chave única não registra nada (não criou nada); benchmark que reaproveitou análise não registra criação de job (nenhum nasceu); abrir o relatório na tela não é exportação, baixá-lo é. E o job criado pelo agendador registra no `RunDueSchedulesUseCase`, não na rota: é a única análise que nasce sem ninguém olhando, e é a que mais precisa de explicação na lista
**Nota de schema:** `0008_notes_status_activity` leva o número reservado e coincide com a posição na cadeia (head da vez: `0007_benchmarks`). A chave primária de `recommendation_status` é composta `(page_id, criterion)`, não um `id` com unique por cima: o status é do par, e marcar "concluída" duas vezes tem de atualizar a mesma linha — daí o `ON CONFLICT DO UPDATE` em vez de `SELECT` seguido de `INSERT`
**Objetivo:** notas por página, status operacional das recomendações (`pendente`/`em andamento`/`concluída`), relatório estático exportável e log de atividades local.
**Specs:** [SPEC-010](specs.md#spec-010--anotações-status-de-recomendações-e-relatório-estático)

### Fase 11 — Fila de Jobs e Workers
**Status:** `concluída` ✔ — a Fase 5 entregou a fila básica (rota só enfileira, `claim_next_ready` com `SKIP LOCKED`, `WORKER_CONCURRENCY`, devolução à fila no encerramento, heartbeat de worker e aviso na UI) e a Fase 6 lhe acrescentou o segundo estado pronto (`selecting` com `pages_list`). Esta fase fechou a spec: lease por job (`locked_until`/`lock_token`, renovado a cada 30s), reassunção de job de worker morto e limite `MAX_JOB_ATTEMPTS`
**Nota de lease:** quem escreve `locked_until`/`lock_token` são **só** as operações da fila, nunca o `save` do caso de uso. O `RunAnalysisUseCase` guarda a entidade lida no início do job e a grava a cada página; se o `save` copiasse o lease dela, cada gravação desfaria as renovações feitas desde a leitura e entregaria a outro worker um job que está sendo processado agora. A exceção é o job terminal, cujo `save` solta o lease — ele não está mais nas mãos de ninguém
**Nota de reassunção:** o job de worker morto está em `discovering`/`crawling`/`analyzing`, e não nos dois estados prontos. Em vez de alargar a consulta da fila para aceitar job em andamento, uma varredura devolve o vencido para a fila e o claim normal o assume em seguida — a retomada passa então pelo mesmo caminho da devolução no encerramento, que a Fase 5 já tinha, inclusive a regra de voltar para `selecting` quando a seleção está gravada. E `claim_next_ready` continua sendo exatamente a consulta da CA-011.2
**Nota de lease perdido:** renovação recusada tem duas causas, e só uma é perda do job: o job pode ter **concluído** entre uma renovação e a seguinte, e ao concluir ele solta o próprio lease — abortar aí cancelaria a finalização e anunciaria uma reassunção que ninguém fez. Fora esse caso, recusa significa que outro worker já assumiu o job. O worker aborta o processamento e **não** o devolve para a fila: devolvê-lo, ou gravar qualquer coisa nele, atrapalharia o novo dono. Falha de banco na renovação é outra coisa — não aborta nada, porque só o silêncio até o fim do prazo deve custar o job
**Nota de tentativas:** o corte do `MAX_JOB_ATTEMPTS` é feito no claim, antes de contar a tentativa seguinte, e a fila segue para o próximo candidato em vez de parar no esgotado. Um job que derruba o worker deixa de derrubá-lo para sempre, e um esgotado na frente não segura os jobs bons atrás dele
**Objetivo:** desacoplar web e worker usando o PostgreSQL como fila (`FOR UPDATE SKIP LOCKED`), com heartbeat e retomada após restart.
**Specs:** [SPEC-011](specs.md#spec-011--fila-de-jobs-com-workers-desacoplados)

### Fase 12 — Controle de Crawling e Cancelamento
**Status:** `concluída` ✔ — limite de crawls simultâneos por domínio com slots no banco (`domain_locks`), espera visível em `queued_domain_limit`, cancelamento manual por rota com parada do worker entre as páginas, deduplicação de 5 minutos no `POST /analyze` e `Idempotency-Key` com janela de 24h. Verificada com PostgreSQL real: dois jobs do mesmo domínio não crawleiam juntos, slot vencido é tomado automaticamente, job cancelado para preservando o que analisou, dois POSTs seguidos criam um job só e a mesma chave enviada dez vezes também
**Nota de chave composta:** `domain_locks` tem chave primária `(domain, slot)`, e não `domain` sozinho como a SPEC-012 descrevia — divergência declarada na própria spec. Com uma linha por domínio, a tabela não sabe representar o segundo job permitido por `MAX_CONCURRENT_CRAWLS_PER_DOMAIN=2`, e uma variável documentada na CA-005.6 viraria enfeite. Com o default 1 o schema é exatamente o desenho original: uma linha por domínio
**Nota de agenda única:** a espera por slot reusa `locked_until`, lido como "não tente antes disto", e `queued_domain_limit` virou o **terceiro estado pronto** da fila, ao lado de `pending` e `selecting` com `pages_list`. Uma coluna `retry_at` com laço próprio acrescentaria agenda e varredura para repetir o que a consulta da fila já faz, comparando a mesma coluna com o mesmo `now()` do banco — e a volta do job passa pelo mesmo `returned_to_queue` de sempre, que preserva a seleção do usuário
**Nota de tentativa:** esperar não é tentar. `waiting_for_domain_slot` desfaz o `attempts` que o claim incrementou; sem isso, três esperas de 30s em um domínio ocupado reprovariam o job por `MAX_JOB_ATTEMPTS` com a mensagem "esgotou as tentativas de processamento" — sobre um job que nunca chegou a baixar uma página
**Nota de prazo compartilhado:** o slot de domínio vence junto com o lease do job (5 min) e é renovado pelo mesmo tique de heartbeat. Um prazo próprio exigiria um segundo heartbeat com exatamente o mesmo dono, e um worker que morre deve perder as duas coisas ao mesmo tempo. O slot é devolvido no `finally` do processamento — conclusão, falha, cancelamento ou encerramento (CA-012.3)
**Nota de cancelamento como marca:** quem processa o job pode ser outro processo, em outra máquina, e não há canal para interrompê-lo. A rota grava `cancelled` e responde na hora; o worker lê a marca **antes de cada página** (não a cada cinco: a consulta já estava ali para gravar o progresso) e para, soltando o slot. Cancelar um job já cancelado é 400, não operação sem efeito — reescrever `cancelled_at` apagaria a hora em que o usuário de fato cancelou
**Nota de ação não registrada:** o cancelamento **não** gera linha no log de atividades. A CA-010.4 enumera as ações registradas e cancelamento não está entre elas; acrescentar uma sétima ação mudaria o contrato da SPEC-010 por conta própria. O que ele deixa gravado é `cancelled_at`, no próprio job
**Nota de corrida de chave:** `remember` é `INSERT ... ON CONFLICT DO NOTHING` e devolve o job **que vale**; a rota descarta o job que perdeu a corrida. Com `DO UPDATE`, dez requisições simultâneas com a mesma chave criariam dez jobs e a tabela guardaria só o último — o oposto da CA-014.2. Chave acima de 255 caracteres é 400, não truncamento: cortar faria duas chaves diferentes com o mesmo prefixo virarem a mesma, e a segunda requisição receberia o job da primeira
**Nota de schema:** a `0011` não existe. Ela estava reservada para `jobs.cancelled_at`, coluna que nasceu na `0001_initial` junto com o status `cancelled`; uma revisão vazia só para ocupar o número não mudaria banco nenhum e esconderia isso de quem lê a cadeia, que vai da `0010_domain_locks` direto para a `0012_idempotency` — mesmo tratamento dado a `jobs.attempts` na `0009`
**Nota de CA parcial, fechada na Fase 13:** a CA-014.2 descreve `POST /api/v1/jobs`, rota da SPEC-015, e a própria SPEC-014 declara essa dependência. Esta fase entregou a tabela, o repositório, a janela de 24h e o cabeçalho `Idempotency-Replayed: true`, verificados pelo `POST /analyze`; faltava só o par de códigos `202`/`200`, que não existe em uma rota de formulário — ela responde `303` nos dois casos. A T-015.3 acoplou o mesmo repositório à rota da API e fechou a CA
**Objetivo:** limite de crawls simultâneos por domínio, cancelamento manual de jobs e deduplicação/idempotência.
**Specs:** [SPEC-012](specs.md#spec-012--controle-de-concorrência-por-domínio) · [SPEC-013](specs.md#spec-013--cancelamento-manual-de-jobs) · [SPEC-014](specs.md#spec-014--deduplicação-e-idempotência)

### Fase 13 — API Local e Webhooks
**Status:** `concluída` ✔ — API REST `/api/v1` com chave única opcional, rate limit por IP, OpenAPI em `/api/docs` e formato único de erro; webhooks assinados com HMAC-SHA256, reenvio persistido com backoff e histórico de entregas. Verificada com PostgreSQL real: a mesma `Idempotency-Key` devolve `202` e depois `200` com `Idempotency-Replayed: true`, `limit=500` é truncado para 100, job em andamento devolve `409` no resultado, a assinatura confere recalculando o HMAC do corpo bruto, e a entrega marcada para daqui a 30 minutos sobrevive a um restart do worker
**Nota de borda compartilhada:** a validação de URL da CA-001.2 virou `interface/url_check.validate_crawl_url`, chamada pelo formulário **e** pela API. Uma cópia por borda seria a forma mais provável de a API nascer com uma checagem de SSRF mais fraca que a da tela — e é a API que um script aponta para onde quiser
**Nota de erro só na API:** os handlers de `ApiError`, `HTTPException` e `RequestValidationError` são registrados no app inteiro, mas conferem o caminho antes de agir: só `/api/v1` vira JSON. Registrar um app separado (sub-app montado) daria o mesmo isolamento ao custo de duplicar `app.state`, dependências e lifespan. Erro de validação sai como `400`, e não como o `422` do FastAPI, porque `400` é o único código que a CA-015.7 lista para input inválido
**Nota de deduplicação não herdada:** a janela de 5 minutos da CA-014.1 vale no formulário e **não** na API. Ela existe para o duplo clique; um script que pede duas análises do mesmo site de propósito deve receber duas, e quem quer a garantia em um retry automático manda a `Idempotency-Key` — que é exatamente o mecanismo para isso
**Nota de host, não prefixo:** o filtro `site=exemplo.com` compara o host extraído da URL do job (`split_part` no SQL), porque `LIKE 'https://exemplo.com%'` casaria também `exemplo.com.br`. O mesmo filtro aceita a URL inteira, de onde só o host é aproveitado: exigir um dos dois formatos seria uma pegadinha para quem monta a chamada a partir da URL que já tem na mão
**Nota de janela deslizante:** o rate limit guarda os instantes das requisições, não um contador com reset por minuto de relógio — o contador deixaria passar o dobro do limite na virada. O balde é `request.client.host` e nunca `X-Forwarded-For` lido na rota: o header é escolhido pelo cliente, e lê-lo deixaria qualquer um trocar de balde. Em memória significa **por processo**, o que é aceitável em instalação local e está declarado na spec para não ser descoberto depois
**Nota de fila em vez de task solta:** o fim do job só grava uma entrega pendente por assinante e volta; quem envia é um laço próprio do worker, varrendo a cada 15s. Criar a task de envio no fim do job também não bloquearia a análise, mas um worker que caísse entre o fim do job e o envio perderia o evento sem deixar rastro. Com a entrega gravada antes, ela é reencontrada na subida seguinte — e é o mesmo registro que dá os reenvios da CA-016.4 de graça
**Nota de assinatura sobre os bytes:** `serialize` produz o JSON uma vez (`sort_keys`, separadores fixos) e tanto o HMAC quanto o POST usam aquele resultado; o reenvio repete o payload gravado, byte a byte. Serializar duas vezes — uma para assinar, outra para enviar — seria o jeito mais fácil de publicar uma assinatura que não confere, e o receptor não teria como saber de quem é a culpa
**Nota de dois estados de "não envia":** `active` é escolha do usuário e `status` é saúde do endpoint, em colunas separadas. A tela diz qual dos dois está em jogo, porque "pausado" e "suspenso por falha" pedem ações diferentes; por isso `toggle` não tira de `failing` e a reativação tem rota própria. Entrega bem-sucedida zera a contagem mas não religa o endpoint: a CA pede reativação manual, e um `ping` que religasse sozinho apagaria um aviso que ninguém leu
**Nota de leitura da CA-016.4:** as "até 3 tentativas" são as três reentregas depois do primeiro envio, e as "3 falhas consecutivas" são essas mesmas três. A escada tem três degraus (1min, 5min, 30min): lê-la como duas reentregas deixaria o degrau de 30 minutos sem uso, e lê-la como três envios no total nunca chegaria nele
**Nota de segredo de uma vez só:** o segredo recém-criado passa por um depósito de leitura única em memória — o `POST` deposita, a tela seguinte consome, a segunda carga não encontra nada. Pela query string ele reapareceria a cada recarga e ficaria no histórico do navegador; renderizado direto na resposta do `POST`, um F5 cadastraria outro webhook. Perder o segredo em um restart entre as duas requisições é o comportamento seguro
**Nota de SSRF que não se aplica:** a URL do webhook passa pela normalização de esquema e host, mas não pela checagem de endereço privado. O destino é um script do próprio usuário, e `127.0.0.1:9000` é o caso comum; a proteção de SSRF existe para URLs que o crawler visita por conta de um sitemap, que é outra coisa
**Objetivo:** API REST `/api/v1` para automação local (CI/CD, scripts, CMS) e webhooks de notificação assinados com HMAC.
**Specs:** [SPEC-015](specs.md#spec-015--api-rest-local) · [SPEC-016](specs.md#spec-016--webhooks-de-notificação)

**Nota de camada da observabilidade:** o pacote `observability/` fica fora de `infrastructure/` porque o núcleo também o usa — `log_context` e `span` são chamados de dentro dos casos de uso. Nenhum dos dois arrasta dependência externa no import: o OpenTelemetry só é importado quando `OTLP_ENDPOINT` existe, e sem ele `span()` é um contexto vazio de verdade. A métrica que **só** o núcleo observa (`outcome="fallback"`) entra por uma porta (`MetricsSink`), não por import; as outras três moram na infraestrutura que as vê acontecer
**Nota de contador que não pode mentir:** `geo_jobs_total`, `geo_pages_analyzed_total` e `geo_queue_pending_jobs` são recontados por consulta a cada raspagem, e não acumulados em memória. Um contador em memória zera no restart e passa a divergir do que o banco guarda; é a CA-018.4 pedindo que a métrica tenha a mesma fonte da tela. `count_ready()` reusa a condição do `claim_next_ready` pelo mesmo motivo: duas definições de "está na fila" divergiriam no primeiro status novo
**Nota de cardinalidade:** nenhum label carrega URL. O `path` das métricas HTTP é o padrão da rota (`/jobs/{job_id}`) lido do `scope` depois do roteamento, e o que não casou com rota nenhuma vira `<desconhecido>` — sem isso, um varredor de URLs criaria uma série de Prometheus por caminho inventado
**Nota de mascaramento em duas camadas:** segredo conhecido (chave, senha do banco) sai por valor; `secret=…`, `Bearer …` e `usuario:senha@host` saem por forma. A segunda camada é o que cobre o segredo de um webhook, que nasce em execução e nunca passou pela configuração. Os formatters mascaram a própria saída final porque o traceback não passa por filtro algum — e é ele que costuma carregar a URL do banco inteira
**Nota de página que abre com o banco fora:** o `/system` é a tela que o usuário abre **porque** algo quebrou. Banco inacessível vira diagnóstico na própria página, nunca `500`: uma página de saúde que cai junto com o banco é inútil no único momento em que importa
**Nota de limpeza sem cron:** as rotinas são agendadas no laço do worker, com relógio do processo e sem tabela de "última limpeza". Um app reiniciado de hora em hora roda as rotinas diárias em toda subida — cinco `DELETE` indexados que não encontram nada —, e em troca o app que ficou dias desligado limpa tudo na volta, sem depender de agendador do sistema operacional

### Fase 14 — Observabilidade e Manutenção
**Status:** `concluída` ✔ — `cleanup_llm_cache` (CA-021.1) e o `make cleanup` manual saíram na Fase 5 e a poda de `job_discovered_urls` (CA-021.4) na Fase 6, com as tabelas delas
**Objetivo:** logs estruturados, métricas Prometheus, tracing OTLP opcional, painel de saúde local e rotinas de limpeza.
**Specs:** [SPEC-017](specs.md#spec-017--logs-estruturados) a [SPEC-021](specs.md#spec-021--rotinas-de-limpeza-automática)

### Fase 15 — Simulação de Visibilidade (métrica do paper)
**Status:** `concluída` ✔
**Objetivo:** implementar a medição real do estudo — rodar uma engine generativa sobre queries com as fontes concorrentes e calcular **Position-Adjusted Word Count** e **Subjective Impression** (7 rubricas G-Eval), comparando conteúdo original vs. otimizado.
**Specs:** [SPEC-022](specs.md#spec-022--simulação-de-visibilidade-pawc-e-subjective-impression)

**Nota de fila própria:** as simulações não entram na tabela `jobs`. A unidade de trabalho é outra — não há descoberta, seleção de páginas nem slot de crawl por domínio, e o que a rodada consome são chamadas de LLM —, então um lote de simulações lentas seguraria as análises atrás dele. A mecânica é a mesma (claim com `FOR UPDATE SKIP LOCKED`, lease com token, devolução por lease vencido, esgotamento de tentativas); o que muda é o prazo, 15 min em vez de 5, e o consumidor único
**Nota de decaimento que diverge da equação impressa:** a Eq. 3 do paper traz `e^(−pos/|S|)`, mas a implementação de referência normaliza a posição pelo **último índice**. O produto segue a implementação (`e^(−pos/(|S|−1))`, igual a 1 com uma sentença só): assim a primeira sentença pesa `e^0` e a última `e^(−1)` qualquer que seja o tamanho da resposta, que é o comportamento contra o qual os números do paper foram produzidos
**Nota de citação que não pode creditar a fonte errada:** em `utils.py` do estudo, um `[0]` vira índice `-1` em Python e credita silenciosamente a última fonte. Aqui a citação fora de `1..n` é descartada e registrada como alucinada, em `simulation_runs.hallucinated` e no relatório: um erro de indexação que inverte o resultado de uma simulação inteira sem avisar ninguém é pior que uma citação a menos
**Nota de conteúdo guardado:** `simulation_sources.content` não é cache de crawl. A comparação antes/depois do paper otimiza **uma** fonte e mantém as outras quatro idênticas; rebaixá-las na rodada da variante deixaria um concorrente que publicou algo no intervalo contaminar o ganho e atribuí-lo à reescrita
**Nota de custo que o usuário aprova antes:** a confirmação da CA-022.7 é um estado (`draft`), não um parâmetro. A simulação nasce montada e orçada — nº de chamadas, teto de tokens e modelo — e só a confirmação explícita a enfileira. Sem `OPENROUTER_API_KEY` a funcionalidade recusa com explicação: é a única do produto sem fallback heurístico, porque não existe como medir a resposta de um motor generativo sem chamar um
**Nota de juiz uma vez por rodada:** as `N` respostas são todas medidas em PAWC e Word Count, mas as 7 rubricas pontuam só a primeira resposta utilizável. É exatamente o que a CA-022.7 mostra ao usuário (`SIM_NUM_ANSWERS` + rubricas × fontes); julgar todas multiplicaria a conta por `N` e faria o orçamento exibido deixar de valer. Divergência declarada no Apêndice B.4 das specs
**Nota de ganho que não se vende como resultado:** o ganho da Eq. 4 é comparado ao ruído — o desvio entre as respostas, ou o da rodada de controle `identity` quando ela existe — e, dentro dele, sai rotulado "dentro da margem de variação" em vez de virar um número a comemorar

### Fase 16 — Servidor MCP para Agentes de IA
**Status:** `concluída` ✔ — servidor MCP com os dois transportes (stdio por `make mcp` e Streamable HTTP em `POST /mcp`), 12 tools montadas de um catálogo único, chave `MCP_API_KEY` com recusa de montar fora do loopback sem chave, orçamento de contexto declarado em toda resposta, e o guia `geo_guide` como contrato de uso. Verificado no protocolo real: `initialize` → `tools/list` → `tools/call` pelos dois transportes, recusa de uso chegando como `isError` com o próximo passo, `401`/`403`/`429` no formato de erro da API, e o mesmo score pela tool e pelo caso de uso da tela
**Objetivo:** expor a análise GEO como **servidor MCP** (Model Context Protocol), para que o agente de IA do próprio usuário (Claude Code, Claude Desktop, Cursor, um script com o SDK) consulte a qualidade GEO de um texto **antes de publicá-lo**, receba o plano de ação priorizado do mesmo motor que a tela usa, e saiba **como** usar tudo isso por uma tool de instrução. Autenticação por chave única no `.env` (`MCP_API_KEY`).
**Specs:** [SPEC-023](specs.md#spec-023--servidor-mcp-transporte-autenticação-e-limites) · [SPEC-024](specs.md#spec-024--tools-de-análise-geo-e-guia-para-o-agente)

**Nota do porquê de existir, tendo API REST:** a Fase 13 já deixa qualquer script chamar o produto, mas quem escreve o texto hoje é um modelo, e um modelo não lê documentação de API no meio da tarefa — ele lê descrições de tool. O que o MCP acrescenta não é um segundo transporte e sim **o contrato que o próprio agente entende**: nome, descrição, schema de entrada e saída de cada operação, no formato que o cliente injeta no contexto dele. A mesma análise, pela API, exige que alguém tenha escrito antes o código que a chama.

**Nota de camada:** `interface/mcp/` é mais uma borda, ao lado de `web/` e `api/`. Nenhuma tool fala com repositório ou com `httpx`: todas chamam os casos de uso e as queries que já existem (`EvaluatePageUseCase`, `build_action_plan`, `build_history`, `JobRepository.search`). Uma tool que montasse a própria avaliação faria o número do agente divergir do número da tela — e seria o agente, não o usuário, a descobrir isso tarde.

**Nota da tool de instrução:** `geo_guide` existe porque a ordem importa e a descrição de cada tool não tem onde dizê-la. O que o agente precisa saber não cabe em 12 descrições isoladas: que critério informativo de SEO não entra no GEO Score, que `authoritative_tone` tem significância contestada pelo próprio paper, que `unique_words` rende pouco, que `easy_to_understand` e `technical_terms` se tensionam, que otimização derruba a visibilidade de quem já é rank 1, e que **nada disso autoriza inventar uma estatística**. Sem a tool, cada agente reconstrói essa ordem por conta — e os que erram, erram para o lado de fabricar dado, porque é o caminho que mais sobe o score.

**Nota de tool que não existe (reescrita):** o produto **não** oferece ao agente a reescrita da Fase 8. Quem chama já é um modelo de texto: devolver prosa gerada pelo `OPENROUTER_MODEL` do servidor seria trocar um modelo melhor por um mais barato, pagando tokens do usuário duas vezes. O MCP devolve diagnóstico — onde falta, quanto vale, que evidência o reprovou, e que placeholder marcado seria aceitável — e a reescrita fica com o agente, que depois mede o resultado em `geo_compare_texts`. A guarda anti-fabricação da CA-008.5 vira, aqui, **instrução e verificação**: o texto reescrito volta pela análise e as aspas e estatísticas que não estavam no original são apontadas.

**Nota de análise que não vira job:** `geo_analyze_text` não grava nada em `jobs`/`pages`. Um job carrega URL, descoberta, seleção e histórico de domínio; um rascunho que o agente mede oito vezes seguidas enquanto edita não é nada disso, e enfileirá-lo encheria o dashboard e o histórico de ruído que o usuário não pediu. O cache de LLM (CA-002.5) continua valendo, que é onde a repetição realmente custa.

**Nota de contexto como recurso escasso:** a resposta de uma tool entra no contexto do agente, diferente do JSON da API, que entra em um `jq`. Por isso o corte é parte da spec e não detalhe: evidências limitadas por critério, páginas paginadas com teto baixo, texto de entrada truncado em `MCP_MAX_TEXT_CHARS`. Uma tool que devolve 300 páginas com todas as evidências não é mais completa — ela gasta a janela que o agente usaria para corrigir o texto.

**Nota de autenticação de dois transportes:** a chave protege o **HTTP**, que é o transporte que alguém pode alcançar pela rede. No stdio ela não protege nada: quem lança o processo já tem a máquina e o `.env`, e exigir a chave ali só produziria um erro de configuração sem ganho de segurança. Por isso o HTTP não sobe sem chave quando `APP_HOST` não é loopback — recusar a montagem é melhor que servir análise, histórico e disparo de crawl para a rede inteira.

---

## 7. Instalação (visão geral)

O detalhe verificável está na [SPEC-005](specs.md#spec-005--instalação-execução-local-e-configuração). Resumo dos dois caminhos:

**Nativo (recomendado para uso local):**
```bash
# pré-requisitos: Python 3.12+, PostgreSQL 16 rodando
git clone <repo> && cd geo-analyzer
cp .env.example .env            # editar DATABASE_URL e OPENROUTER_API_KEY
make install                    # cria venv e instala dependências
make db-up                      # opcional: PostgreSQL 16 via Docker na porta 5433
make migrate                    # aplica migrações Alembic (erro legível sem banco)
make dev                        # sobe web + worker embutido em http://127.0.0.1:8000
```

**Servidor (processos separados):** `RUN_EMBEDDED_WORKER=false`, `make run` + `make worker`. Exposição, backup/restauração e solução de problemas estão no [`README.md`](../README.md).

**Docker Compose (app + PostgreSQL):**
```bash
cp .env.example .env
docker compose up -d            # migrações rodam no entrypoint; app em http://127.0.0.1:8000
```

Sem `OPENROUTER_API_KEY` o app funciona: os critérios subjetivos caem no **fallback heurístico** e os resumos de IA ficam desabilitados. O mesmo vale quando a chave existe mas o `OPENROUTER_MODEL` não está disponível para ela: a verificação de subida desliga a IA e o job explica o motivo, em vez de tentar — e falhar — uma chamada por critério e por página.

---

## 8. Referências

- Aggarwal, P. et al. (2024). **GEO: Generative Engine Optimization**. KDD '24, Barcelona. [generative-engines.com/GEO](https://generative-engines.com/GEO/) · [arXiv:2311.09735v3](https://arxiv.org/abs/2311.09735)
- Repositório oficial do estudo (Apache-2.0): [github.com/GEO-optim/GEO](https://github.com/GEO-optim/GEO) — `src/geo_functions.py` (prompts dos 9 métodos), `src/utils.py` (implementação do PAWC), `geval_prompts/` (7 rubricas de Subjective Impression), `src/run_geo.py` (laço de avaliação)
- Benchmark: [huggingface.co/datasets/GEO-optim/geo-bench](https://huggingface.co/datasets/GEO-optim/geo-bench) — 10K queries (8K/1K/1K), 9 fontes de queries, top-5 resultados do Google por query
- Liu, N. F. et al. (2023). **Evaluating Verifiability in Generative Search Engines** — prompt da engine usada no paper
- Liu, Y. et al. (2023). **G-Eval: NLG Evaluation using GPT-4 with Better Human Alignment** — base das métricas subjetivas
- Robert C. Martin. **Clean Architecture: A Craftsman's Guide to Software Structure and Design**.
- Kent Beck. **Test Driven Development: By Example**.
- [OpenRouter API Reference](https://openrouter.ai/docs)
