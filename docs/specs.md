# GEO Analyzer — Especificações (Spec-Driven Development)

> Este documento é a **fonte de verdade** do comportamento do sistema.
> Cada spec tem ID único, critérios de aceitação verificáveis e referência às tasks em [`tasks.md`](tasks.md).
> O [`plan.md`](plan.md) descreve o "o quê" e o "porquê"; este documento descreve o "como se comporta".

---

## Premissas Globais do Produto

Estas premissas valem para **todas** as specs e não são repetidas em cada uma:

1. **Single-user / self-hosted.** O sistema roda em `localhost` ou em um servidor administrado pelo próprio usuário. Existe **um único usuário operador**.
2. **Sem autenticação.** Não há login, registro, sessão, perfil, recuperação de senha, token CSRF por sessão nem `user_id` em nenhuma tabela.
3. **Sem multiusuário.** Não há organizações, convites, papéis, comentários entre usuários nem auditoria por autor.
4. **Sem planos ou cobrança.** Não há Stripe, pricing, trial ou limites por plano. Todo limite vem do `.env`.
5. **Linguagem e stack.** Python 3.12+, FastAPI, Jinja2 + HTMX + Tailwind (CDN), PostgreSQL 16 via SQLAlchemy 2.0 async + asyncpg, Alembic, httpx, ReportLab.
6. **LLM único: OpenRouter.** Toda inferência passa por `https://openrouter.ai/api/v1/chat/completions` com `OPENROUTER_API_KEY`. Sem Ollama, sem OpenAI direto.
7. **O usuário instala e roda tudo.** Qualquer dependência nova precisa de instalação documentada na SPEC-005.
8. **Degradação graciosa.** Sem `OPENROUTER_API_KEY`, o app funciona com heurísticas; nenhum job falha por ausência de LLM.
9. **Fidelidade ao estudo.** Todo critério, peso e número exibido ao usuário vem da Tabela 1 / §5 do paper ([arXiv:2311.09735v3](https://arxiv.org/abs/2311.09735)) ou está **explicitamente rotulado** como heurística não avaliada pelo estudo. Nenhum número do paper é arredondado ou reatribuído. Divergências conhecidas estão declaradas no Apêndice B.
10. **Nunca fabricar conteúdo.** Os prompts do repositório oficial do estudo pedem conteúdo falso de forma explícita (`"Add more quotes in the source, even though fake and artificial"`, estatísticas `"even if hypothetical"`, citações inventadas). O produto **não** replica isso: nenhuma funcionalidade gera aspas, estatística, citação ou fonte inexistente (ver CA-008.5).

---

## Diretrizes de Qualidade: Clean Architecture, Clean Code & TDD

1. **TDD:** nenhuma regra de domínio ou caso de uso é implementada sem antes ter teste que falha (Red), depois passa (Green). Refatoração é obrigatória.
2. **Clean Code:** nomes significativos, funções pequenas (responsabilidade única), sem efeitos colaterais ocultos, baixo acoplamento.
3. **Clean Architecture:**
   - **Independência de framework:** a lógica de negócio não sabe que o FastAPI existe.
   - **Testabilidade:** a lógica de negócio é testável sem UI, banco ou rede.
   - **Independência de UI:** trocar HTMX por React ou por uma CLI não altera os casos de uso.
   - **Independência de banco:** o domínio define **portas** (`Protocol`/ABC); a infraestrutura implementa com SQLAlchemy/PostgreSQL.
4. **Tipagem:** `mypy --strict` no domínio e na aplicação; `ruff` em todo o projeto.

---

## Formato de Spec

```
SPEC-XXX — Título
Status:  draft | ready | in-progress | done
Fase:    Fase X — Nome da Fase
```

Cada spec contém:
- **Contexto** — por que esta funcionalidade existe
- **Histórias de Usuário** — quem usa, o que quer, por quê
- **Critérios de Aceitação** — comportamentos verificáveis (Dado/Quando/Então)
- **Restrições Técnicas** — decisões de implementação obrigatórias
- **Dependências** — specs anteriores que devem estar prontas

---

## FASE 1 — MVP Funcional

---

### SPEC-001 — Crawler, Heurísticas GEO e Dashboard MVP

**Status:** done
**Fase:** 1 — MVP Funcional

#### Contexto
Core da aplicação: o usuário informa uma URL, o sistema descobre páginas via `sitemap.xml` e analisa cada uma com os 8 critérios pontuáveis do estudo, o anti-padrão `keyword_stuffing` e 4 heurísticas informativas de SEO — tudo heurístico nesta fase (sem LLM), exibindo resultados em tempo real via SSE.

#### Histórias de Usuário
- Como criador de conteúdo, quero informar a URL do meu site e receber um score GEO por página.
- Como usuário, quero acompanhar o progresso da análise sem recarregar a página.
- Como usuário, quero exportar os resultados para analisar em outra ferramenta.

#### Critérios de Aceitação

**CA-001.1 — Descoberta de sitemap**
- O sistema busca a diretiva `Sitemap:` no `robots.txt`; se não encontrar, tenta 5 caminhos comuns (`/sitemap.xml`, `/sitemap_index.xml`, `/sitemap-index.xml`, `/sitemap/sitemap.xml`, `/wp-sitemap.xml`)
- Sitemaps aninhados são processados recursivamente com proteção contra ciclos (conjunto de URLs já visitadas)

**CA-001.2 — Proteção contra SSRF**
- `POST /analyze` rejeita, com `400 Bad Request`, hosts que resolvem para IPs privados ou especiais: `127.x`, `10.x`, `172.16–31.x`, `192.168.x`, `169.254.x`, `::1`, `fc00::/7`, `100.64.0.0/10` (CGNAT)
- A validação ocorre **após resolução DNS** do host informado (previne rebinding trivial), tanto em `POST /analyze` quanto novamente na descoberta de URLs, que é quem vê as URLs do sitemap
- Host que não resolve é tratado como bloqueado: falha de DNS nunca libera a requisição
- URLs que o sitemap traz de **outro host** não são baixadas: vão para `skipped` com motivo `off_site`. Sitemap é conteúdo de terceiro e não pode virar vetor de SSRF nem de crawl alheio
- "Mesmo site" = o host informado sem `www.` e qualquer subdomínio dele: informar `www.exemplo.com` aceita `exemplo.com`, `www.exemplo.com` e `blog.exemplo.com`; o corte é no ponto (`evilexemplo.com` e `exemplo.com.evil.net` ficam fora). Regressão real: um site informado com `www.` e sitemap no domínio sem `www.` marcava todas as URLs como `off_site`
- `ALLOW_PRIVATE_HOSTS=true` no `.env` desativa a checagem, para quem analisa uma intranet ou um site em desenvolvimento local
- Esquemas aceitos: apenas `http` e `https`

**CA-001.3 — Crawling paralelo**
- Até `CRAWL_CONCURRENCY` (default: 5) páginas baixadas em paralelo, com `asyncio.Semaphore`
- Timeout de `CRAWL_TIMEOUT_SECS` (default: 10s) por página
- Falhas individuais não abortam o job: a página é marcada com erro e o loop continua
- `User-Agent` identificável e configurável via `CRAWLER_USER_AGENT`

**CA-001.4 — 13 critérios: 8 pontuáveis, 1 anti-padrão, 4 informativos**

Pontuáveis — os 8 métodos do paper com Δ PAWC positivo (Tabela 1, baseline 19,5):

| Critério | Δ PAWC no paper | Peso | Método de detecção |
|---|---|---|---|
| `quotation_addition` | +42,6% | 0,23 | Regex `"texto" (Fonte)`, `segundo X, "..."`, `de acordo com Y` |
| `statistics_addition` | +32,8% | 0,18 | Regex para `70%`, `3 em cada 4`, `crescimento de 2x` |
| `fluency_optimization` | +28,7% | 0,16 | Comprimento médio de frases, conectivos, densidade de parágrafos |
| `cite_sources` | +27,7% | 0,15 | Links externos para `.gov`, `.edu`, pubmed, repositórios científicos |
| `technical_terms` | +18,5% | 0,10 | Densidade de vocabulário especializado vs. stopwords |
| `easy_to_understand` | +13,8% | 0,08 | Flesch-Kincaid adaptado + presença de listas e subtítulos |
| `authoritative_tone` | +11,8% ⚠️ | 0,07 | Ausência de hedging (`talvez`, `pode ser`), afirmações diretas |
| `unique_words` | +6,2% | 0,03 | Razão type/token + proporção de termos fora da lista de alta frequência |

- ⚠️ `authoritative_tone`: a Tabela 1 indica +11,8%, mas o texto da §4 do paper afirma _"no significant improvement"_. A UI exibe essa ressalva junto à recomendação do critério.
- `unique_words` e `authoritative_tone` são classificados pelo paper como **não-performantes**; entram com os dois menores pesos.
- `easy_to_understand` e `technical_terms` são **estratégias opostas**; a recomendação nunca pede para maximizar os dois (ver CA-008.6).

Anti-padrão — o único método que **piorou** a visibilidade no paper:

| Critério | Δ PAWC no paper | Efeito no produto | Método de detecção |
|---|---|---|---|
| `keyword_stuffing` | **−8,7%** (−9,1% no Perplexity.ai) | **Penalidade** no score (CA-001.5) | Densidade do termo mais frequente acima do limiar, repetição de n-gramas, blocos de keywords sem função sintática |

- `keyword_stuffing` **nunca** aparece como recomendação a cumprir; quando detectado, a recomendação é removê-lo, com a evidência medida no estudo.

Informativos — **não avaliados pelo paper**, exibidos fora do GEO Score:

| Critério | Método de detecção |
|---|---|
| `content_structure` | Hierarquia `<h1>–<h3>` + listas `<ul>/<ol>` |
| `metadata_quality` | `<title>` (50–60 chars), `<meta description>` (150–160 chars), OG tags |
| `schema_markup` | Presença de `JSON-LD` schema.org |
| `content_depth` | Contagem de palavras ≥ 600 |

- Os 4 informativos aparecem em bloco separado na UI, com o rótulo **"heurística de SEO clássico — não avaliada pelo estudo GEO"**
- Nenhum deles entra no GEO Score. A única técnica de SEO clássico testada no paper (keyword stuffing) reduziu a visibilidade; incluir os outros no score apresentaria palpite como resultado medido
- Cada critério é uma classe/função que implementa a porta `Criterion` do domínio: recebe `PageContent`, retorna `CriterionResult(score, passed, details, evidence)`
- Todos os critérios são **funções puras**, testadas sem rede e sem banco

**CA-001.5 — GEO Score ponderado, com penalidade**
```
soma_ponderada = quotation_addition × 0.23 + statistics_addition × 0.18 +
                 fluency_optimization × 0.16 + cite_sources × 0.15 +
                 technical_terms × 0.10 + easy_to_understand × 0.08 +
                 authoritative_tone × 0.07 + unique_words × 0.03

geo_score = soma_ponderada × (1 − 0.09 × severidade_stuffing)
```
- Os pesos são a participação proporcional de cada método no ganho total de PAWC do paper: `peso_i = Δ_i / 182,1`
- `severidade_stuffing ∈ [0,1]`; fator 0,09 reflete os −8,7% medidos; penalidade máxima de 9% do score
- Classificações: 🟢 Bom 80–100 · 🟡 Regular 50–79 · 🔴 Ruim 0–49
- Função pura em `domain/criteria/score.py`, com teste de borda: pesos somando 1.0, todos 0 → 0, todos 100 sem stuffing → 100, todos 100 com `severidade = 1` → 91

**CA-001.5b — Rótulo obrigatório de proxy**
- Em toda tela e export que exibe o GEO Score, consta: **"proxy heurístico de conteúdo — não é medição de citação real"**
- O rótulo linka para a explicação da diferença entre o score e o PAWC do paper, servida em `GET /sobre-o-score` (aprofundada pela SPEC-022)
- O export JSON inclui `"score_type": "heuristic_proxy"`, `"paper_metric": null` e `"score_disclaimer"` com o texto do rótulo
- O export CSV traz o rótulo como comentário na primeira linha, antes do cabeçalho
- O texto do rótulo vive em um único lugar no código (`domain/criteria/score.py::PROXY_LABEL`): UI e exports o consomem, nunca o reescrevem

**CA-001.5c — Perfis de peso por tipo de conteúdo**
- A §5.1 do paper mostra que o método mais eficaz varia por domínio da query
- Perfis disponíveis: `geral` (default, pesos puros do PAWC), `factual` (reforça `cite_sources`), `opiniao_debate` (reforça `authoritative_tone` e `statistics_addition`), `juridico_governo` (reforça `statistics_addition`), `sociedade_historia` (reforça `quotation_addition`)
- Cálculo: `peso_ajustado = peso_base × 1.3` para os critérios reforçados do perfil, renormalizado para somar exatamente 1,0
- Configurável por `WEIGHT_PROFILE` (default `geral`) e selecionável por job em `POST /analyze`
- O perfil usado é persistido em `jobs.weight_profile` e exibido no dashboard; comparações entre jobs de perfis diferentes exibem aviso

**CA-001.6 — Progresso via SSE**
- `GET /jobs/{job_id}/status` abre stream SSE com eventos `{status, total_pages, processed_pages, error_message, warning_message}`
- Ciclo de status: `pending → discovering → selecting → crawling → analyzing → completed | failed | cancelled`
- Implementado com `sse-starlette`; o cliente reconecta automaticamente (`retry: 3000`)

**CA-001.7 — Dashboard**
- `GET /jobs/{job_id}` — tabela de páginas com filtros por badge + ordenação por score (preservados em query params `?sort=X&filter=Y`)
- Contadores `total_pages` e `critical_count` calculados globalmente, independentes do filtro ativo
- Top 5 páginas com maior oportunidade de melhoria calculadas sobre todas as páginas (antes do filtro)
- Paginação de 25 itens com navegação numérica, preservando `sort` e `filter`

**CA-001.8 — Detalhe de página**
- `GET /jobs/{job_id}/pages/{page_id}` — score por critério, recomendação acionável e evidências extraídas do conteúdo

**CA-001.9 — Exportação**
- `GET /jobs/{job_id}/export?format=csv` — CSV com cabeçalho e uma linha por página
- `GET /jobs/{job_id}/export?format=json` — JSON `{job, pages: [{url, geo_score, criteria: {...}}]}`

**CA-001.10 — Gestão de jobs**
- `GET /` — lista as 20 análises mais recentes com links contextuais
- `POST /jobs/{job_id}/delete` — exclusão com `ON DELETE CASCADE` em `pages` e `criterion_results`

**CA-001.11 — Remoção de página do resultado**
- Nem tudo que o crawler baixou interessa no relatório: página de login, carrinho, política de privacidade, URL duplicada que o sitemap listou com parâmetros diferentes. Enquanto ela está no job, puxa a média do site e aparece no "top 5 oportunidades" como se fosse conteúdo a melhorar
- `POST /jobs/{job_id}/pages/delete` — caixa por linha na tabela do dashboard, "marcar todas" no cabeçalho e um botão **"Remover selecionadas (n)"**: a curadoria é feita olhando a tabela inteira ("essas quatro não são conteúdo"), e uma remoção por vez custaria uma confirmação e um recálculo por linha para chegar no mesmo lugar. O `job_id` faz parte da condição do DELETE: um `page_id` de outro job não apaga a página errada
- Envio sem nenhuma caixa marcada volta com erro inline e a tabela na tela, como a seleção de páginas; o botão já nasce desabilitado com zero marcadas. Id que sumiu entre abrir a tela e enviar (outra aba removeu) **não** impede a remoção dos outros do lote; com o lote inteiro já removido, a tela explica isso em vez de dizer que removeu
- A remoção é **definitiva**. A página sai do banco e leva junto, por `ON DELETE CASCADE`, os resultados por critério, as notas (CA-010.1), as sugestões de reescrita (CA-008.2) e o status das recomendações (CA-010.2). Foi a escolha em vez de uma flag `excluded` porque média, contadores, top 5, comparação (CA-007.2), PDF, benchmark, exports e API leem todos das linhas que existem: apagando, os números se corrigem sozinhos, e não há um filtro novo para alguém esquecer em um desses lugares e mostrar um total inconsistente
- Só com a análise **terminada** (`completed`, `failed` ou `cancelled`). Em job vivo `total_pages`/`processed_pages` são do worker e o laço de análise ainda pode gravar a página de novo: remover no meio disputaria a escrita com ele e mostraria progresso andando para trás. O botão não existe nesse caso, e o POST responde 409
- Os contadores do job acompanham (`Job.recounted`): `total_pages` é o tamanho da seleção, e mantê-lo faria o job dizer "50 páginas" com 49 no banco — a API e o histórico repetiriam o número errado
- **A análise do job é refeita sobre o que sobrou.** Média, contadores e top 5 já saem das páginas a cada abertura da tela, mas o alerta de regressão (CA-007.3) foi *gravado* no fim da análise: sem recalculá-lo, o job continuaria anunciando uma queda apurada com a página removida dentro. O alerta é recalculado contra a mesma execução anterior, no mesmo `save` da recontagem, e **apagado** quando a queda deixa de alcançar `REGRESSION_THRESHOLD`. As páginas que sobraram não são baixadas de novo: o score de uma página não depende das outras, e refazer o crawl gastaria rede e crédito de IA para chegar ao mesmo número
- O webhook `regression.detected` (CA-016.2) **não** é redisparado: ele anuncia o fim de uma análise, e remover página é curadoria do operador, não execução nova
- O PDF do job em cache é invalidado (CA-004.2): documento já renderizado não pode continuar mostrando a página que saiu
- Cada página removida vira uma linha no log de atividade (CA-010.4), com a URL gravada nos detalhes, porque depois dela não há mais de onde tirá-la
- A volta é para o dashboard com o filtro, a ordenação e a página da tabela que o usuário estava vendo, e um aviso confirmando a remoção

#### Restrições Técnicas
- Rotas HTML em `interface/web/`; nenhuma regra de negócio em handler
- Extração de conteúdo com `selectolax` (fallback `BeautifulSoup + lxml`); sitemap com `lxml.etree`
- Tabelas iniciais (migração `0001_initial`): `jobs`, `pages`, `criterion_results` — **sem coluna `user_id`**
- IDs de job e página: `uuid4` como `TEXT`/`UUID`
- Formulários POST usam `POST` + redirect (padrão POST-redirect-GET); **sem token CSRF**, pois não há sessão (ver nota de exposição na SPEC-005)
- A remoção de página da CA-001.11 não precisa de migração: as FKs de `criterion_results`, `page_notes`, `rewrite_suggestions` e `recommendation_status` para `pages` já são `ON DELETE CASCADE` desde as migrações `0001`, `0006` e `0008`

#### Dependências
- Nenhuma

---

## FASE 2 — Análise Semântica via LLM

---

### SPEC-002 — Análise Semântica via LLM (OpenRouter)

**Status:** done
**Fase:** 2 — Análise Semântica via OpenRouter

#### Contexto
Critérios subjetivos (`fluency_optimization`, `authoritative_tone`, `technical_terms`, `easy_to_understand`) são avaliados por LLM, produzindo scores e recomendações textuais contextualizadas. O provedor é único: **OpenRouter**.

#### Histórias de Usuário
- Como usuário, quero recomendações escritas em linguagem natural sobre o meu conteúdo, não só um número.
- Como usuário, quero escolher o modelo (inclusive um gratuito) sem trocar a integração.
- Como usuário sem chave de API, quero que o sistema continue funcionando com heurísticas.

#### Critérios de Aceitação

**CA-002.1 — Integração OpenRouter**
- Requisição: `POST https://openrouter.ai/api/v1/chat/completions`
- Headers: `Authorization: Bearer <OPENROUTER_API_KEY>`, `Content-Type: application/json`, `HTTP-Referer: <OPENROUTER_APP_URL>` e `X-Title: GEO Analyzer` (identificação recomendada pelo OpenRouter)
- Modelo configurável via `OPENROUTER_MODEL` (default: `google/gemini-2.0-flash-001`); `OPENROUTER_BASE_URL` permite apontar para um proxy compatível
- Body usa `response_format: {"type":"json_object"}` quando o modelo suporta; caso contrário, o parser aceita JSON embutido em texto

**CA-002.2 — Ausência de chave não quebra o app**
- Dado que `OPENROUTER_API_KEY` não está definida
- Quando um job é analisado
- Então todos os critérios usam a implementação heurística, o job conclui como `completed`, e a UI exibe o aviso "Análise de IA desabilitada: configure OPENROUTER_API_KEY"

**CA-002.3 — Verificação na subida**
- Na inicialização, se a chave está presente, o app faz uma chamada leve a `GET /api/v1/models` e registra em log se o `OPENROUTER_MODEL` configurado está disponível
- Modelo indisponível ou chave inválida: log `warning` e modo heurístico; **o app não aborta a subida**

**CA-002.4 — Design de prompts seguro**
- O conteúdo da página é delimitado por `<content>...</content>` e o prompt instrui explicitamente a ignorar instruções contidas no conteúdo (prevenção de prompt injection)
- Conteúdo truncado para `LLM_MAX_CONTENT_CHARS` (default: 6000) antes do envio
- Resposta esperada: JSON `{"score": 0-100, "recommendation": "..."}`
- Score fora de 0–100 ou JSON inválido → fallback heurístico + log `warning`

**CA-002.5 — Cache de inferências**
- Tabela `llm_cache(id, url_hash, criterion, model, prompt_hash, response, created_at)` com índice único em `(url_hash, criterion, model, prompt_hash)`
- Cache hit retorna o resultado sem chamar a API
- `LLM_CACHE_ENABLED=false` desativa a leitura do cache (útil em desenvolvimento)

**CA-002.6 — Timeout, retry e resiliência**
- Timeout por inferência: `LLM_TIMEOUT_SECS` (default: 30s)
- HTTP 429 ou 5xx: até 2 retentativas com backoff exponencial (2s, 8s), respeitando `Retry-After` quando presente
- Esgotadas as tentativas: score heurístico retornado, `warning` logado, job continua

**CA-002.7 — Concorrência de chamadas**
- No máximo `LLM_CONCURRENCY` (default: 2) inferências simultâneas, controladas por `asyncio.Semaphore`, para não estourar rate limit da conta do usuário

#### Restrições Técnicas
- `OpenRouterGateway` implementa a porta de domínio `LlmGateway`; o domínio não conhece OpenRouter
- Cliente HTTP: `httpx.AsyncClient` compartilhado, com pool reaproveitado
- Testes com `respx`: cache hit, timeout, 429 com retry, JSON inválido e ausência de chave
- Migração `0002_llm_cache`

#### Dependências
- SPEC-001

---

## FASE 3 — Resiliência e UX de Erros

---

### SPEC-003 — Resiliência de Crawling e UX de Erros

**Status:** done
**Fase:** 3 — Resiliência de Crawling e UX de Erros

#### Contexto
Sites reais respondem com rate limit, erros transitórios e sitemaps malformados. O sistema distingue falha fatal de aviso.

#### Critérios de Aceitação

**CA-003.1 — Retry automático por código HTTP**
- HTTP 429: respeita o header `Retry-After` (máximo 30s); até 2 retentativas (no máximo 3 requisições à mesma URL)
- Erros 5xx transitórios: 1 retentativa após 2s
- Erros de conexão/timeout: 1 retentativa

**CA-003.2 — Sitemap inválido é aviso, não erro**
- Sitemap não encontrado ou XML inválido → job conclui como `completed` com `warning_message` preenchido
- Banner ⚠️ amarelo no dashboard (aviso) vs. banner 🔴 vermelho (erro fatal, `failed`)
- Nenhum dos dois banners aparece sem mensagem: `failed` sem `error_message` não rende banner algum, e quem indica a falha é o rótulo de status
- Distinção visual clara entre `completed` com aviso e `failed`, tanto na tela de progresso quanto no dashboard

**CA-003.3 — Fallback sem sitemap**
- Sem sitemap utilizável, o sistema analisa pelo menos a URL informada (1 página) e registra o aviso
- `robots.txt` com `Disallow` para o caminho informado: a página é ignorada e listada em `skipped_urls` com motivo `robots_disallow`
- **Precedência:** o `Disallow` vence o fallback. Com a URL informada bloqueada, a descoberta volta vazia e o job conclui `completed` sem nenhuma requisição ao caminho proibido — analisar "pelo menos 1 página" nunca significa baixar o que o site proibiu
- `skipped_urls` é persistida em `job_skipped_urls(job_id, url, reason, position)`, uma linha por URL, com motivo `robots_disallow` ou `off_site`. Aparece no dashboard (seção "URLs ignoradas na descoberta", com motivo legível) e no export: JSON em `skipped_urls: [{url, reason}]`, CSV como comentários `# skipped,<motivo>,<url>` no fim do arquivo, para não quebrar a tabela de uma linha por página
- `jobs.warning_message` também resume a contagem por motivo (`"N URL(s) ignorada(s) na descoberta: off_site (1), robots_disallow (2)."`), para o banner ⚠️ avisar sem que o usuário precise rolar a página
- Idempotente por `(job_id, url)`: um job reassumido refaz a descoberta sem duplicar a lista (CA-014.3)

**CA-003.4 — Respeito ao robots.txt**
- O crawler lê e respeita `robots.txt` por padrão; `RESPECT_ROBOTS_TXT=false` permite desativar (uso em site próprio)
- `CRAWL_DELAY_MS` (default: 0) insere pausa entre requisições ao mesmo host
- O espaçamento é **por host e sob lock** (`_HostThrottle`), não um `sleep` antes de cada requisição: com `CRAWL_CONCURRENCY > 1`, N corrotinas dormiriam em paralelo e sairiam juntas. A garantia é de intervalo mínimo entre requisições ao mesmo host; hosts distintos não esperam um pelo outro

#### Restrições Técnicas
- Migração `0015_skipped_urls`: tabela `job_skipped_urls(id, job_id FK jobs ON DELETE CASCADE, url, reason, position, created_at)` + `UNIQUE(job_id, url)`. Leva o próximo número livre porque `0003`–`0014` já estão reservados para as Fases 4 a 15; encadeia depois de `0001_initial`

#### Dependências
- SPEC-001

---

## FASE 4 — Resumos de IA e PDF

---

### SPEC-004 — Resumos LLM por Página e Exportação PDF

**Status:** done
**Fase:** 4 — Resumos de IA e Exportação PDF

#### Critérios de Aceitação

**CA-004.1 — Resumo por página**
- Ao final da análise de cada página baixada com sucesso: prompt com os scores dos 8 critérios pontuáveis (sem o anti-padrão nem os 4 informativos) + título da página → um parágrafo de 3–5 frases
- O título vem da página e é dado de terceiros: viaja dentro do bloco `<content>...</content>` junto com os scores, com a mesma contenção de prompt injection da CA-002.4
- A resposta é normalizada para um parágrafo só (quebras de linha viram espaço) e limitada a 1500 caracteres
- Armazenado em `pages.llm_summary TEXT` (migração `0003_llm_summary`)
- Exibido no detalhe da página como card visual com ícone de IA; o texto do LLM é escapado, nunca interpretado como HTML
- Incluído no export JSON (campo `llm_summary` por página, `null` sem resumo) e como coluna adicional `llm_summary` no export CSV, **no fim da linha**, para que as colunas existentes não mudem de posição
- Sem `OPENROUTER_API_KEY`, ou com a IA desligada pela verificação de modelo (CA-002.3): o LLM não é chamado, a coluna fica `NULL` e o card não é renderizado
- Falha do LLM no resumo (timeout, 429 esgotado, resposta vazia) não reprova a página: a coluna fica `NULL` e o job recebe **um** aviso agregado, `Resumo de IA indisponivel em N pagina(s).`

**CA-004.2 — Exportação PDF nativa**
- `GET /jobs/{job_id}/export?format=pdf[&detail=true]` → download do PDF (`geo-analyzer-{job_id}.pdf`, ou `geo-analyzer-{job_id}-detalhado.pdf` com `detail=true`); job inexistente → 404
- Estrutura: capa (URL, data da análise em UTC, GEO Score médio, badge, contadores, aviso/falha do job) + a seção de metodologia quando `?detail=true` (CA-004.3) + tabela de páginas (score decrescente, falhas de download no fim) + uma seção por página quando `?detail=true` (score, card de resumo da IA quando houver, critérios agrupados como no detalhe da UI). Uma seção pode ocupar mais de uma folha
- Rótulo de proxy (CA-001.5b) na capa, ao fim da tabela e no rodapé de toda folha
- Gerado com **ReportLab** (sem browser, Chrome ou Puppeteer)
- Fonte com suporte a acentuação registrada explicitamente: DejaVu Sans (regular e negrito) embutida no pacote, com a licença ao lado. É a **única** fonte do PDF: nenhuma fonte padrão (Helvetica etc.) é referenciada, nem nas células de tabela
- Cache do PDF gerado em `PDF_CACHE_DIR` por 10 minutos (idade = `mtime` do arquivo), chaveado por `job_id + detail`. Com `PDF_CACHE_DIR` vazio, o cache fica no subdiretório `geo-analyzer-pdf` do diretório temporário do sistema
- Só job em estado terminal entra no cache: o PDF de um job em andamento é sempre gerado de novo, para não congelar um retrato parcial por 10 minutos
- Excluir o job (`POST /jobs/{id}/delete`) remove os PDFs dele do cache na hora
- O cache nunca derruba o export: diretório criado com permissão `0700`, ignorado se pertencer a outro usuário, nome de arquivo sem o `job_id` cru quando ele foge de `[A-Za-z0-9_-]`, gravação atômica, PDFs vencidos removidos a cada gravação; qualquer erro de disco vira log e o PDF sai sem cache
- Geração e acesso ao disco executados em thread separada (`asyncio.to_thread`) para não bloquear o event loop
- Dashboard: botões "Exportar PDF" e "PDF detalhado" ao lado de CSV/JSON

**CA-004.3 — Metodologia no PDF detalhado**
- O PDF detalhado (`?detail=true`) abre com a seção **"Como funciona a análise"**, logo depois da capa e **antes** da tabela de páginas: quem lê o detalhe lê a metodologia antes dos números. O PDF curto não a traz
- Conteúdo, equivalente às §4 e §5 do `plan.md` e à página "Sobre o GEO Score" da UI: o que o estudo mediu (9 estratégias, uma fonte entre as 5 primeiras do Google, PAWC com a referência de 19,5 sem otimização); tabela dos 8 critérios pontuáveis com Δ PAWC e peso; a fórmula do peso (`Δ ÷ 182,1`, soma 1,00) com a ressalva de que a agregação em um número único é construção do produto; as ressalvas que o paper faz sobre `authoritative_tone` e `unique_words`; o anti-padrão de keyword stuffing com a fórmula da penalidade; os 4 critérios de SEO clássico fora do score e por quê; as faixas de badge; e o que o score **não** é
- Os pesos exibidos são os **do perfil do job** (CA-001.5c), não os pesos base: com perfil diferente de `geral`, os critérios reforçados são marcados e o texto explica a renormalização
- Nenhum percentual é reescrito na seção: rótulos, deltas, pesos, soma dos deltas, baseline do PAWC e fator da penalidade vêm do catálogo de critérios e do módulo de score (premissa global 9)
- Cada subseção é mantida junto do seu título (`KeepTogether`): nenhum título fica órfão no pé da folha

#### Restrições Técnicas
- Dependências: `reportlab`; fonte TTF versionada em `src/geo_analyzer/infrastructure/pdf/fonts/`. Só para desenvolvimento: `pypdf` (os testes leem o PDF de volta para conferir texto, acentos e número de folhas) e `types-reportlab` (mypy strict)
- A metodologia também chega ao gerador pelo DTO (`ReportMethodology`, montado por `build_methodology` em `application/queries/report.py`): o módulo do PDF não importa o catálogo nem o cálculo de score
- A montagem do PDF recebe um DTO já pronto da camada de aplicação (`JobReport`, em `application/queries/report.py`) e não consulta banco
- A migração `0003_llm_summary` encadeia depois de `0015_skipped_urls` (head da Fase 3): o número é o reservado, a ordem é a da cadeia

#### Dependências
- SPEC-001, SPEC-002

---

## FASE 5 — Instalação e Execução

---

### SPEC-005 — Instalação, Execução Local e Configuração

**Status:** done
**Fase:** 5 — Instalação e Execução Local

#### Contexto
O produto é entregue como código que o **próprio usuário instala e executa**, em `localhost` ou em um servidor dele. Instalação e configuração são parte da funcionalidade, não documentação acessória.

#### Histórias de Usuário
- Como usuário, quero instalar e rodar o sistema seguindo um README curto, sem conhecer Python a fundo.
- Como usuário com Docker, quero subir app e banco com um comando.
- Como usuário que vai hospedar no meu servidor, quero saber exatamente como não expor o app sem proteção.

#### Critérios de Aceitação

**CA-005.1 — Pré-requisitos documentados**
- O README lista: Python 3.12+, PostgreSQL 16 (local ou em container), `git`, e opcionalmente Docker
- Para o caminho Docker, apenas Docker + Docker Compose são exigidos

**CA-005.2 — Instalação nativa**
```bash
cp .env.example .env
make install      # cria .venv e instala dependências (uv sync, ou pip install -e ".[dev]")
make migrate      # alembic upgrade head
make dev          # uvicorn --reload em 127.0.0.1:8000, worker embutido
```
- `make install` falha com mensagem clara se a versão do Python for menor que 3.12 (ou se não houver `python3`); com o `uv` instalado a checagem é dispensada, porque ele baixa o 3.12
- `make migrate` falha com mensagem clara se `DATABASE_URL` estiver ausente ou o banco inacessível: antes do Alembic roda `python -m geo_analyzer.dbcheck`, que valida a configuração (CA-005.5) e conecta com timeout de 5s; a mensagem mostra a URL com a senha mascarada, o motivo e como subir o banco (`make db-up`). `DATABASE_URL` pode vir do `.env` ou do ambiente
- `make dev` força `RUN_EMBEDDED_WORKER=true`: em desenvolvimento um comando basta

**CA-005.3 — Execução em servidor (processos separados)**
```bash
make run          # uvicorn, host/porta de APP_HOST/APP_PORT
make worker       # python -m geo_analyzer.worker
```
- `POST /analyze` só grava o job como `pending` e redireciona; quem processa é sempre um worker, que assume o job mais antigo com `SELECT ... FOR UPDATE SKIP LOCKED` e o move para `discovering` (contando `attempts`) no mesmo commit — dois workers nunca pegam o mesmo job
- `RUN_EMBEDDED_WORKER=true` (default em dev) sobe o worker dentro do processo web, como task asyncio do lifespan; a rota o acorda ao enfileirar, sem esperar o poll de 2s
- `RUN_EMBEDDED_WORKER=false` exige o processo worker separado; a UI exibe, em todas as páginas, o aviso "Nenhum worker ativo: rode `make worker`" se nenhum worker deu heartbeat nos últimos 60s
- Cada processo worker processa até `WORKER_CONCURRENCY` jobs ao mesmo tempo e grava heartbeat em `worker_heartbeats` ao subir e a cada 30s (relógio do banco)
- Encerramento gracioso (fim do lifespan, `SIGINT`/`SIGTERM` no worker separado): o worker para de assumir jobs, espera até 5s pelos que estão em andamento e devolve os restantes para a fila — `pending`, ou `selecting` quando a seleção do usuário já está gravada (CA-006.3); o próximo worker os retoma sem baixar de novo as páginas já gravadas (CA-014.3). No fim, apaga o próprio heartbeat
- Variável inválida no `make run`/`make worker` aborta com a mensagem da CA-005.5

**CA-005.4 — Docker Compose**
- `docker compose up -d` sobe os serviços `app` e `postgres` com volume persistente para os dados; o `.env` é opcional para o compose (`env_file` com `required: false`)
- O entrypoint do `app` (`docker/entrypoint.sh`) espera o banco responder, aplica `alembic upgrade head` e então inicia o servidor; com o argumento `worker` sobe o worker separado, sem migrar
- Dentro do compose, `DATABASE_URL` aponta para o serviço `postgres` (o valor do `.env` é para uso nativo) e `APP_HOST=0.0.0.0`; as portas são publicadas só em `127.0.0.1` do host
- `Dockerfile` multi-stage: estágio de build com dependências compiladas (`python:3.12-slim` + toolchain) e estágio final sem toolchain, rodando como usuário não-root; o `.env` nunca entra na imagem (`.dockerignore`)
- `healthcheck` do compose (e o `HEALTHCHECK` da imagem) aponta para `GET /healthz`

**CA-005.5 — Configuração validada na subida**
- Todas as variáveis são lidas por `pydantic-settings` a partir do `.env`
- Variável obrigatória ausente ou inválida → o app aborta (`SystemExit`, código 1, sem traceback) com uma linha por variável: `- DATABASE_URL: variavel obrigatoria ausente` ou `- APP_PORT: valor invalido (...)`. A mensagem nunca repete o valor recebido, que pode ser segredo
- `.env.example` documenta **todas** as variáveis com valor default e comentário

**CA-005.6 — Variáveis de ambiente**

| Variável | Default | Descrição |
|---|---|---|
| `DATABASE_URL` | — (obrigatória) | `postgresql+asyncpg://user:pass@host:5432/geo_analyzer` |
| `APP_HOST` / `APP_PORT` | `127.0.0.1` / `8000` | Bind do servidor web |
| `OPENROUTER_API_KEY` | vazio | Chave do OpenRouter; vazio = modo heurístico |
| `OPENROUTER_MODEL` | `google/gemini-2.0-flash-001` | Modelo usado nas inferências |
| `OPENROUTER_BASE_URL` | `https://openrouter.ai/api/v1` | Permite proxy compatível |
| `OPENROUTER_APP_URL` | `http://localhost:8000` | Enviado em `HTTP-Referer` |
| `LLM_TIMEOUT_SECS` | `30` | Timeout por inferência |
| `LLM_CONCURRENCY` | `2` | Inferências simultâneas |
| `LLM_MAX_CONTENT_CHARS` | `6000` | Truncamento do conteúdo enviado |
| `LLM_CACHE_ENABLED` | `true` | Liga/desliga o cache de inferências |
| `LLM_CACHE_TTL_DAYS` | `90` | Retenção do cache |
| `MAX_PAGES_PER_JOB` | `100` | Limite de páginas analisadas por job |
| `WEIGHT_PROFILE` | `geral` | Perfil de pesos do score: `geral`, `factual`, `opiniao_debate`, `juridico_governo`, `sociedade_historia` |
| `CRAWL_CONCURRENCY` | `5` | Downloads paralelos |
| `CRAWL_TIMEOUT_SECS` | `10` | Timeout por página |
| `CRAWL_DELAY_MS` | `0` | Pausa entre requisições ao mesmo host |
| `CRAWLER_USER_AGENT` | `GEOAnalyzer/1.0 (+self-hosted)` | User-Agent do crawler |
| `RESPECT_ROBOTS_TXT` | `true` | Respeitar `robots.txt` |
| `ALLOW_PRIVATE_HOSTS` | `false` | Permitir analisar IPs privados/intranet |
| `WORKER_CONCURRENCY` | `2` | Jobs simultâneos por worker |
| `MAX_JOB_ATTEMPTS` | `3` | Tentativas antes de marcar o job como `failed` |
| `RUN_EMBEDDED_WORKER` | `true` | Worker dentro do processo web |
| `MAX_CONCURRENT_CRAWLS_PER_DOMAIN` | `1` | Crawls simultâneos por domínio |
| `REGRESSION_THRESHOLD` | `5` | Queda em pontos que dispara alerta |
| `API_KEY` | vazio | Se definida, exigida em `/api/v1` via `X-API-Key` |
| `API_RATE_LIMIT` | `120` | Requisições por minuto por IP na API |
| `DISCOVERED_URLS_TTL_DAYS` | `30` | Retenção de URLs descobertas de jobs terminais |
| `SIM_NUM_ANSWERS` | `5` | Respostas geradas por simulação de visibilidade |
| `SIM_TEMPERATURE` | `0.7` | Temperatura da engine simulada (valor do paper) |
| `SIM_MAX_SOURCE_CHARS` | `4000` | Truncamento do conteúdo de cada fonte na simulação |
| `SIM_SUBJECTIVE_METRICS` | todas | Rubricas G-Eval ativas: `relevance,influence,uniqueness,diversity,follow_up,subj_position,subj_count` |
| `SIM_JUDGE_MODEL` | = `OPENROUTER_MODEL` | Modelo juiz das rubricas subjetivas |
| `METRICS_ENABLED` | `false` | Expõe `GET /metrics` |
| `LOG_FORMAT` | `pretty` | `pretty` ou `json` |
| `LOG_LEVEL` | `info` | Nível de log |
| `OTLP_ENDPOINT` | vazio | Exportação de traces (opcional) |
| `PDF_CACHE_DIR` | subdiretório `geo-analyzer-pdf` do temp do SO | Cache de PDFs gerados (CA-004.2) |
| `MCP_ENABLED` | `true` | Monta o servidor MCP em `POST /mcp` no processo web (CA-023.1) |
| `MCP_API_KEY` | vazio | Chave do servidor MCP por HTTP (`Authorization: Bearer` ou `X-API-Key`); vazia com `APP_HOST` fora de loopback não monta `/mcp` (CA-023.2) |
| `MCP_RATE_LIMIT` | `60` | Chamadas de tool por minuto no transporte HTTP; `0` desliga (CA-023.6) |
| `MCP_MAX_TEXT_CHARS` | `20000` | Truncamento do texto recebido pelas tools de análise (CA-023.6) |
| `MCP_MAX_RESULT_PAGES` | `20` | Páginas por resposta de tool, para não consumir o contexto do agente (CA-023.6) |
| `MCP_TOOLS` | vazio (todas, menos as custosas) | Lista de tools expostas, separadas por vírgula (CA-023.7) |
| `MCP_ALLOW_SIMULATION` | `false` | Expõe `geo_simulate_visibility`, a única tool que gasta dinheiro por chamada (CA-023.7, CA-024.9) |

**CA-005.7 — Health check**
- `GET /healthz` retorna `200 {"status":"ok","version":"<versão>","db":"ok","worker":"ok|stale|absent"}`
  - `ok`: algum worker deu heartbeat nos últimos 60s; `stale`: há registro, mas o mais recente tem mais de 60s (worker morreu sem se despedir); `absent`: nenhum registro (nenhum worker rodou, ou todos encerraram de forma limpa)
- Banco inacessível → `503` com `"status":"error"`, `"db":"error"` e `"worker":"unknown"` (sem banco não há como ler o heartbeat)
- O prazo de 2s vale para a resposta: com o banco travado (sem recusar conexão), o `503` sai em 2s e a sonda é cancelada em segundo plano
- Rota pública e sem dependência de LLM

**CA-005.8 — Aviso de exposição insegura**
- O README traz uma seção **"Expondo em um servidor"** explicitando que o app não tem autenticação e deve ficar atrás de reverse proxy com Basic Auth, VPN ou firewall
- Se `APP_HOST` for `0.0.0.0` e `API_KEY` estiver vazia, o app emite log `warning` na subida: "App exposto em todas as interfaces sem API_KEY — proteja o acesso por reverse proxy ou firewall"
- Na subida, web e worker logam a configuração efetiva em `info`, com `SecretStr` definido como `***`, vazio como vazio, e a senha de `DATABASE_URL` mascarada

**CA-005.9 — Reset e backup de dados**
- `make reset-db` apaga e recria o schema (com confirmação interativa: só continua com a palavra `apagar`; qualquer outra resposta ou stdin fechado cancela). Antes de perguntar, mostra o banco alvo (senha mascarada)
- O README documenta backup e restauração via `pg_dump` / `pg_restore`, no caminho nativo e no Docker
- `make cleanup` roda as rotinas de limpeza disponíveis (SPEC-021): hoje, `llm_cache` vencido e PDFs expirados

#### Restrições Técnicas
- `Makefile` é a interface única de operação; nenhum comando documentado depende de IDE
- O app nunca grava fora de `PDF_CACHE_DIR` e do banco
- Migração `0016_worker_heartbeats` — tabela `worker_heartbeats(worker_id, last_seen_at)`. Estava listada na `0009_job_queue` (SPEC-011), mas o `/healthz` e o aviso da UI são desta spec; leva o próximo número livre e encadeia após `0003_llm_summary`

#### Dependências
- SPEC-001

---

## FASE 6 — Seleção de Páginas

---

### SPEC-006 — Seleção de Páginas para Análise

**Status:** done
**Fase:** 6 — Seleção de Páginas

#### Contexto
Separa a descoberta de URLs da seleção de quais páginas analisar, permitindo escolha manual respeitando `MAX_PAGES_PER_JOB`.

#### Critérios de Aceitação

**CA-006.1 — Fluxo de status estendido**
```
pending → discovering → selecting → crawling → analyzing → completed | failed | cancelled
```

**CA-006.2 — Descoberta ilimitada de URLs**
- A descoberta encontra todas as URLs do sitemap, sem truncamento (independente de `MAX_PAGES_PER_JOB`)
- URLs persistidas em `job_discovered_urls(job_id, url, position, discovered_at)`, uma linha por URL, idempotente por `(job_id, url)` — job reassumido redescobre e não duplica (CA-014.3)
- `position` guarda a ordem de descoberta: `discovered_at` não serve para ordenar, porque as URLs de um mesmo sitemap entram em um único INSERT e empatam no mesmo instante. É essa ordem que a CA-006.4 e o truncamento da CA-006.3 usam
- Concluída a descoberta, o status muda para `selecting`
- Descoberta sem nenhuma URL utilizável não tem o que selecionar: o job conclui como `completed` com aviso, sem passar pela tela (CA-003.2). O `selecting` desse job também não chega ao banco — não há seleção para gravar junto do status, e um instante de `selecting` com `pages_list` nulo é exatamente a condição de parada da CA-006.5, que faria o SSE mandar o usuário escolher páginas de um job sem página alguma

**CA-006.3 — Seleção interativa**
- `GET /jobs/{job_id}/select-pages`: lista todas as URLs com checkboxes, badge com o limite configurado e contador de selecionadas
- Botões "Selecionar tudo" / "Desmarcar tudo" e campo de busca por substring de URL. A busca filtra a lista no navegador; "Selecionar tudo" marca, entre as URLs visíveis, quantas o limite permitir
- Pré-marcação: cabendo tudo no limite, tudo vem marcado (um clique basta); passando do limite, **nada** vem marcado — marcar as primeiras `MAX_PAGES_PER_JOB` deixaria todas as outras caixas desabilitadas de saída, e a tela pareceria travada justamente quando a escolha importa
- `POST /jobs/{job_id}/select-pages`: salva a seleção em `jobs.pages_list` (JSONB) e enfileira a análise. Quem analisa é o worker: o job fica em `selecting` **com** `pages_list` e entra na fila dos prontos (CA-011.2); o claim o move para `crawling` no mesmo commit, de modo que dois workers nunca peguem a mesma análise
- Front-end desabilita checkboxes além de `MAX_PAGES_PER_JOB` (desmarcar uma libera a vaga); o back-end **trunca** a seleção para o limite, deduplicada e na ordem de descoberta (defesa em profundidade)
- Só URL presente em `job_discovered_urls` entra na seleção. O formulário vem do navegador e pode ser montado à mão; aceitar URL arbitrária faria o crawler baixar o que o atacante quisesse, contornando a validação de host da CA-001.2 e o `robots.txt` da CA-003.3
- Seleção vazia → erro inline, sem iniciar análise. Seleção só com URL não descoberta é seleção vazia
- Job que não está esperando seleção (já assumido, cancelado ou terminado) não aceita envio: redireciona para a tela de progresso ou para o resultado. É o que impede um segundo envio de sobrescrever a seleção de um job já em análise
- Interrupção do worker no meio da análise devolve o job para `selecting`, não para `pending`: redescobrir não acrescentaria nada e a escolha do usuário continua valendo (CA-014.3)

**CA-006.4 — Modo automático**
- `POST /analyze` com `auto_select=true` pula a tela de seleção e analisa as primeiras `MAX_PAGES_PER_JOB` URLs em ordem de descoberta
- A escolha é persistida em `jobs.auto_select`: a rota apenas enfileira o job e quem descobre é o worker, possivelmente em outro processo (CA-005.3), que precisa saber se deve parar
- O job automático também passa por `selecting`, mas sem parar: status e `pages_list` são gravados no **mesmo** UPDATE, para que não exista instante em que ele apareça como "esperando seleção" (CA-006.5). Quando não há nada a selecionar, o `selecting` fica só em memória: a transição do domínio é percorrida, mas o próximo UPDATE já é o de `crawling`

**CA-006.5 — SSE atualizado**
- Stepper na tela de progresso, 5 passos: Descobrindo → Selecionando → Baixando → Analisando → Pronto. `pending` não é passo (o job ainda não começou); é o rótulo de status que informa "na fila"
- Quando o job **para** esperando a seleção — status `selecting` e `pages_list` ainda nulo — o SSE emite um evento `redirect` com `{"url": "/jobs/{job_id}/select-pages"}` e **encerra o stream**: dali o job não avança sozinho, e manter a conexão aberta só gastaria uma consulta a cada meio segundo
- O estado é emitido antes do redirect, com `awaiting_selection: true` no payload: a tela de progresso fica correta mesmo se o cliente ignorar o evento. Sem JavaScript, ela mostra um link para a tela de seleção
- O evento **não** é emitido para job com `auto_select` nem para job cuja seleção já foi enviada: a condição é a parada, não o status

**CA-006.6 — Inclusão manual de páginas**
- Nem todo site publica um `sitemap.xml` completo: é comum ele listar só parte das páginas, e sem uma entrada manual o que ficou de fora nunca entraria na análise
- `POST /jobs/{job_id}/add-pages`: a tela de seleção tem uma caixa onde o usuário cola URLs (uma por linha; vírgula também separa) e elas são acrescentadas a `job_discovered_urls`, na mesma tabela e com a mesma semântica das descobertas — gravadas ali, a seleção da CA-006.3 as aceita sem nenhuma exceção de código
- Caminho solto (`/blog/post`) é completado com a origem do job: quem está olhando a lista de URLs do próprio site cola o caminho, e exigir o `https://` inteiro só transformaria o envio em erro de digitação
- A URL digitada **não** é privilegiada. Passa pelas mesmas três checagens da descoberta, porque é o mesmo crawler que vai baixá-la: política de URL e SSRF com DNS resolvido (CA-001.2), mesmo site do job (`www.` e subdomínios contam; `evilexemplo.com` não), e `robots.txt` do site (CA-003.4). Sem isso, a caixa de texto seria o caminho mais curto do produto para baixar o que o site pediu para não baixar
- URL recusada não derruba o envio: as aprovadas entram e cada recusada volta com o motivo em texto (outro site, robots.txt, inválida, repetida). URL repetida não duplica a linha
- Só vale enquanto o job espera a seleção. Depois do crawl começar, `pages_list` já está gravada e acrescentar uma URL descoberta não mudaria o que será baixado — daria ao usuário a impressão de ter incluído uma página que o job ignora; o envio redireciona para o progresso ou para o resultado

#### Restrições Técnicas
- Migração `0004_discovered_pages` — tabela `job_discovered_urls(id, job_id FK jobs ON DELETE CASCADE, url, position, discovered_at)` + `UNIQUE(job_id, url)` + índice em `(job_id)`; colunas `pages_list JSONB NULL` e `auto_select BOOLEAN NOT NULL DEFAULT false` em `jobs`. Leva o número `0004` (reservado para esta fase) e encadeia depois do head da vez, `0016_worker_heartbeats`
- `pages_list` precisa de `JSONB(none_as_null=True)` no modelo: sem isso o SQLAlchemy grava o JSON `'null'` em vez de SQL NULL, e o `pages_list IS NOT NULL` da fila dos prontos passaria a valer para todo job em `selecting`
- A inclusão manual (CA-006.6) não precisa de schema: as URLs entram em `job_discovered_urls` pelo mesmo `add_discovered`, idempotente por `(job_id, url)`. O `robots.txt` que ela consulta vem de `app.state.robots_policy`, um `RobotsGate` com cache por origem montado no lifespan da web — sem porta montada e com `RESPECT_ROBOTS_TXT` ligado, a URL é recusada
- `jobs.status` é `varchar(32)`, não um ENUM do PostgreSQL: `discovering`, `selecting` e `queued_domain_limit` não exigem DDL. O que o banco precisa garantir é largura; as transições válidas são regra de domínio (`ALLOWED_TRANSITIONS`)

#### Dependências
- SPEC-001

---

## FASE 7 — Histórico e Evolução

---

### SPEC-007 — Histórico por Domínio, Comparação e Agendamentos

**Status:** done
**Fase:** 7 — Histórico, Comparação e Agendamentos

#### Contexto
Uma análise isolada diz como o site está; o valor do produto aparece na **segunda** execução, que diz para onde ele foi. As quatro CAs são uma corrente: o agendamento (CA-007.4) produz a segunda execução, que alimenta o alerta (CA-007.3), a comparação (CA-007.2) e o histórico (CA-007.1).

#### Critérios de Aceitação

**CA-007.1 — Histórico por domínio**
- `GET /history?url=<site_url>`: tabela das execuções do domínio com data, GEO Score médio, perfil de peso e delta entre execuções consecutivas
- A tela mostra as **100 mais recentes** (`HISTORY_LIMIT`), não a vida inteira do site: com agendamento diário um site passa de mil execuções em três anos, e a tabela não caberia na página. Quando o limite é alcançado a tela diz que há execuções mais antigas de fora, em vez de truncar em silêncio
- A URL é normalizada antes da consulta (o botão 📈 manda a do job, mas o endereço pode ser digitado) e **não** passa pela checagem de SSRF da CA-001.2: a rota não emite requisição nenhuma para o site, só lê o banco
- O delta é entre execuções consecutivas **concluídas**. Job em andamento, falho ou cancelado aparece na tabela (é uma execução, e o usuário precisa vê-la) com score e delta vazios, e **não** interrompe a cadeia: a execução seguinte compara com a última `completed`, não com o buraco
- Só job `completed` pontua, ainda que um job interrompido deixe gravadas as páginas que já analisou: a média desse pedaço é um número real sobre meio site, e usá-la como base faria esta tela e a comparação (CA-007.2, que só olha job `completed`) darem deltas de **sinais opostos** para a mesma execução
- Score de perfis de peso diferentes não é comparável (`weights_for` muda os pesos dos critérios; a amplitude medida entre perfis passa de 6 pontos, acima do `REGRESSION_THRESHOLD` default). A tela mostra o perfil de cada execução e avisa quando a série mistura perfis; o botão "Analisar agora" repete o perfil da última execução pontuada, em vez de cair no default e quebrar a própria série
- O score médio de cada execução é o mesmo do dashboard (CA-001.7): média das páginas analisadas, sem as que falharam no download. Job sem nenhuma página analisada não tem média — não tem média igual a zero
- Sparkline SVG gerado inline no servidor (sem JS externo), com pontos coloridos por badge (CA-001.5). Escala com domínio **fixo** 0–100: normalizar pelo min/max da série faria uma variação de 2 pontos parecer um despencamento, e empataria em divisão por zero quando todos os scores são iguais
- Série com um único ponto não desenha linha (só o círculo, centrado); série vazia devolve um SVG com o texto de ausência, não string vazia
- Botão 📈 na lista de análises recentes abre o histórico do domínio; o dashboard tem o mesmo botão

**CA-007.2 — Comparação entre jobs**
- `GET /jobs/{job_id}/compare`: compara com o job `completed` imediatamente anterior do mesmo site, pelo `created_at`. Nem "o anterior de qualquer status" (comparar com um job que falhou mostraria uma queda que não houve) nem "o último de qualquer site"
- Exibe: 5 páginas que mais melhoraram, 5 que mais regrediram e tabela completa com delta por URL (novas, removidas, alteradas)
- Os dois jobs raramente analisam o mesmo conjunto de URLs — entre uma execução e a seguinte o site publica, remove, e o usuário muda a seleção de páginas (CA-006.3). Cada URL recebe uma classificação explícita: `changed` (nos dois jobs e com score nos dois, a única com delta), `new` (só no atual), `removed` (só no anterior) e `unmeasured` (nos dois, mas falta score em pelo menos um)
- `unmeasured` existe para que uma página que caiu em timeout não entre no "top 5 regressões" com a queda inteira do score: erro de rede não é queda de qualidade
- A tabela mostra as alteradas primeiro, pela maior variação **em módulo** — o que mais mudou nos dois sentidos fica lado a lado, que é o que o usuário veio ver
- Job sem execução anterior responde **200** com a tela explicando, não 404: o job existe, e "ainda não há com que comparar" é informação, não erro
- Botão "↔ Comparar" aparece no dashboard quando há execução anterior **e** o job atual está `completed`: num job em andamento as páginas ainda não foram gravadas, e a comparação apresentaria o site anterior inteiro como "removido" — dizendo que o site perdeu páginas quando o crawl apenas não chegou nelas
- A busca do anterior é uma **consulta dirigida ao banco** (`previous_completed`), não um recorte da página de histórico: filtrar as N execuções mais recentes em memória acha o vizinho do job mais novo e devolve "sem anterior" para qualquer job fora dessas N
- Quando as duas execuções usaram perfis de peso diferentes a tela exibe os dois perfis e avisa que os deltas misturam mudança de conteúdo com mudança de régua — os números continuam visíveis, só não passam por melhora ou queda

**CA-007.3 — Alertas de regressão automáticos**
- Após cada job, o worker compara o GEO Score médio com o do job anterior do mesmo site
- Queda ≥ `REGRESSION_THRESHOLD` (default: 5 pontos): registra `jobs.regression_note JSONB` com `previous_job_id`, os dois scores e o instante da detecção
- O alerta é **gravado**, não recalculado quando o dashboard é desenhado: o job anterior pode ser excluído depois, e o aviso tem de continuar contando o que foi observado quando a comparação era possível. É também o registro que o webhook `regression.detected` da SPEC-016 usa, sem refazer a conta
- Status final e `regression_note` vão no **mesmo** UPDATE que conclui o job: entre os dois haveria um instante em que o dashboard mostra o job pronto e sem aviso
- Sem um dos dois scores não há comparação: um job em que nenhuma página pôde ser analisada não é uma regressão de conteúdo. `REGRESSION_THRESHOLD <= 0` desliga a detecção
- Execução anterior de **outro perfil de peso** não gera alerta: trocar o perfil no formulário move o score mais que o limite default sem o site ter mudado nada, e o alerta diria "regressão" sobre a troca de régua
- Nenhuma falha da detecção reprova o job: erro ao consultar o histórico deixa o job sem alerta, nunca com erro — a mesma regra do resumo de IA da CA-004.1
- Banner 📉 vermelho no dashboard, com link para a comparação

**CA-007.4 — Reanálise agendada**
- Tabela `scheduled_analyses` com chave única por `site_url`; frequências `daily`, `weekly`, `monthly`
- `monthly` soma um mês de **calendário**, não 30 dias, limitando o dia ao último do mês destino (31/01 → 28/02): sem isso o horário escorregaria um pouco a cada mês
- Loop no worker verifica agendamentos a cada 5 minutos e enfileira job se `next_run_at <= now()`. O laço roda **também na subida**, antes do primeiro intervalo: é essa verificação que recupera o horário perdido enquanto o app esteve desligado
- O claim dos vencidos é atômico como o da fila (`FOR UPDATE SKIP LOCKED`) e avança o `next_run_at` **no mesmo commit**: dois workers nunca enfileiram a mesma reanálise
- Rotas: `GET /schedules`, `POST /schedules`, `POST /schedules/{id}/delete`, `POST /schedules/{id}/toggle`
- `POST /schedules` passa pela checagem de SSRF da CA-001.2: o agendamento vai disparar um crawl sozinho, sem ninguém olhando, e a hora de descobrir que o endereço é proibido é a do cadastro. O agendamento duplicado é rejeitado pela **chave única**, não por um `SELECT` antes do `INSERT` — entre a consulta e a gravação cabe outra inserção do mesmo site
- A primeira execução de um agendamento novo fica um período à frente: criar um agendamento diário não é pedir uma análise imediata, e quem quer resultado agora tem o botão "Analisar"
- Retomar um agendamento pausado cujo horário venceu durante a pausa reagenda para a frente, em vez de disparar na hora: a pausa foi um pedido explícito de não rodar, e a regra de recuperação abaixo existe para o app ter ficado fora do ar
- Agendamento executa `auto_select=true` (sem intervenção humana). O agendador não analisa nada por conta própria: enfileira um job `pending` idêntico ao de `POST /analyze`, e toda a SPEC-006 e a resiliência da SPEC-003 passam a valer sem código novo
- Falha ao enfileirar **um** agendamento não impede os demais; o que falhou já foi reagendado e tenta no período seguinte, em vez de repetir em laço
- Se o processo ficou desligado e o horário passou, o job roda uma única vez na próxima subida (sem acumular execuções perdidas): o `next_run_at` é contado do instante do disparo, nunca do horário vencido

#### Restrições Técnicas
- SVG do sparkline montado como string no servidor; sem Chart.js. Função pura em `infrastructure/svg/sparkline.py`, par do `infrastructure/pdf/report.py`: a query resolve os números, o renderizador só desenha
- Migração `0005_history_schedules` — `scheduled_analyses(id, site_url UNIQUE, frequency varchar(16), next_run_at, active, auto_select, created_at, last_run_at)` + índice em `(next_run_at)` + coluna `jobs.regression_note JSONB NULL`. Leva o número `0005` (reservado para esta fase) e encadeia depois do head da vez, `0004_discovered_pages`
- `last_run_at` vai além da lista da CA-007.4: a tela precisa mostrar a última execução de cada agendamento, e isso não se deduz de `jobs`, onde as análises manuais do mesmo site ficam lado a lado com as agendadas
- `regression_note` precisa de `JSONB(none_as_null=True)` no modelo, pelo mesmo motivo de `pages_list` na SPEC-006: sem isso o SQLAlchemy grava o JSON `'null'` em vez de SQL NULL. A leitura tolera JSON de formato inesperado devolvendo `None` — uma nota antiga com um campo a menos não pode derrubar o dashboard
- O instante da detecção vai no JSONB em ISO-8601: JSONB não tem tipo de data
- A média por execução é um único `GROUP BY` para todos os jobs do histórico (`PageRepository.average_scores`), não uma consulta por job
- `scheduled_analyses.frequency` é `varchar(16)`, não um ENUM do PostgreSQL: uma periodicidade nova não exige DDL
- `ScheduleAlreadyExists` só para violação da constraint `uq_scheduled_analyses_site_url`: qualquer `IntegrityError` traduzido em "já existe agendamento" mostraria mensagem falsa ao usuário e esconderia o bug real (um NOT NULL, por exemplo)
- Erro no cadastro reexibe a tela com a URL **e** a periodicidade escolhidas: quem errou o endereço não tem por que reescolher "mensal" no `select`

#### Dependências
- SPEC-001, SPEC-011 (agendador usa a fila)

---

## FASE 8 — Plano de Ação

---

### SPEC-008 — Recomendações Acionáveis e Reescrita Assistida

**Status:** done
**Fase:** 8 — Plano de Ação

#### Critérios de Aceitação

**CA-008.1 — Checklist priorizado**
- Por página: recomendações ordenadas por impacto estimado no GEO Score (peso do critério × gap para 100)
- Cada recomendação traz classificação de esforço: `baixo`, `médio`, `alto`
- Cada recomendação exibe o **Δ PAWC medido no paper** para aquele método (ex.: "Quotation Addition: +42,6% no estudo")
- Recomendações de `authoritative_tone` exibem a ressalva de significância contestada
- Recomendações de `unique_words` são marcadas como de baixo retorno ("+6,2%: classificado como não-performante no estudo")
- Critérios informativos de SEO (CA-001.4) aparecem em bloco separado, nunca misturados ao plano de ação GEO
- Evidências do conteúdo que falharam no critério são destacadas inline

**CA-008.2 — Sugestões de reescrita**
- O LLM gera sugestões para trechos críticos de cada critério GEO
- Modo comparativo `antes/depois` na UI
- Geração acionada sob demanda (`POST /jobs/{job_id}/pages/{page_id}/rewrite`), não automaticamente, para não gastar tokens
- Sem `OPENROUTER_API_KEY`: o botão aparece desabilitado com tooltip explicativo

**CA-008.3 — Score potencial estimado (não aditivo)**
- O score potencial é obtido **recalculando** `calculate_geo_score()` com os critérios recomendados elevados ao alvo, nunca somando ganhos isolados
- Exibido como "score estimado: YY (estimativa)", com teto em 100
- A UI informa que a §5.3 do paper mostra efeitos de combinação não aditivos (melhor par: Fluency + Statistics, mais de 5,5% acima do melhor isolado; combinações com Cite Sources em 31,4% médio), portanto o valor é estimativa e não ganho previsto de visibilidade
- O cálculo é função pura de domínio, testada isoladamente

**CA-008.4 — Aviso de posição no ranking**
- O site/página aceita um campo opcional `current_rank` (1–5 ou "desconhecido")
- Com `current_rank` 1 ou 2, o plano de ação exibe aviso em destaque: _"Seu conteúdo já está no topo. No estudo (§5.2, Tabela 2), estas otimizações reduziram a visibilidade de fontes rank 1 em até 30,3% (Cite Sources), 22,9% (Quotation Addition) e 20,6% (Statistics Addition). Para conteúdo rank 5, as mesmas técnicas renderam +115,1%, +99,7% e +97,9%."_
- Com `current_rank` 4 ou 5, o plano exibe o ganho esperado da Tabela 2 para reforçar a prioridade
- Com `desconhecido` (default), exibe a tabela completa de variação por rank, sem recomendação de rank específico
- O aviso é informativo: nunca bloqueia nem oculta recomendações

**CA-008.5 — Proibição de fabricação de conteúdo (restrição dura)**
- Nenhuma sugestão gerada pelo sistema pode conter aspas, estatística, número, citação, fonte, autor, instituição ou estudo que não esteja no conteúdo original da página ou em fonte informada pelo usuário
- O prompt de reescrita instrui explicitamente: não inventar dados, não criar citações, não atribuir falas a pessoas reais; quando falta o dado, produzir um **placeholder marcado** (ex.: `[INSERIR ESTATÍSTICA COM FONTE]`) e descrever que tipo de dado buscar
- Validação pós-geração: a sugestão é rejeitada e re-solicitada uma vez se contiver número percentual, ano ou texto entre aspas que não exista no conteúdo original e não seja um placeholder marcado; na segunda falha, a sugestão é descartada com aviso ao usuário
- A UI de reescrita exibe: _"Sugestões nunca inventam dados. Placeholders marcados precisam ser preenchidos por você com fonte real."_
- **Contexto desta restrição:** os prompts do repositório oficial do estudo pedem fabricação explícita (`more_quotes_mine`: "even though fake and artificial"; `stats_optimization_mine`: "even if hypothetical"; `citing_credible_sources_mine`: citações inventadas). Replicá-los produziria uma ferramenta de desinformação. O produto implementa os **critérios** do paper, não os prompts do paper.
- _Teste de aceitação:_ página sem nenhuma estatística e sem nenhuma fonte externa → as sugestões para `statistics_addition` e `cite_sources` contêm apenas placeholders marcados e zero números ou URLs inventados

**CA-008.6 — Critérios mutuamente tensionados**
- `easy_to_understand` e `technical_terms` nunca são recomendados simultaneamente para elevação ao máximo
- Quando ambos estão baixos, o sistema recomenda o que tem maior peso no perfil ativo (CA-001.5c) e apresenta o outro como alternativa, explicando o trade-off

#### Restrições Técnicas
- Migração `0006_action_plan` — tabela `rewrite_suggestions(id, page_id, target, before, after, has_placeholder, created_at)` + coluna `pages.current_rank INT NULL`. Leva o número `0006` (reservado para esta fase) e encadeia depois do head da vez, `0005_history_schedules`; `rewrite_suggestions` cai por CASCADE com a página, como `criterion_results`
- `pages.current_rank` é NULL por default, e NULL significa "desconhecido": não existe valor neutro aqui, porque o aviso muda de sinal entre o topo e o fim da primeira página
- A validação anti-fabricação é função pura de domínio (compara tokens da sugestão com o conteúdo original), testável sem LLM. Ela verifica **quatro** coisas: percentual, ano, trecho entre aspas e **URL** — a URL vai além da lista da CA-008.5 porque o teste de aceitação dela exige "zero URLs inventados", e fonte inventada é a fabricação mais cara em GEO
- O que está dentro de `[colchetes]` não é avaliado: placeholder marcado é espaço a preencher, não afirmação do sistema. Dado **fora** da marcação continua recusado, ainda que a sugestão tenha outros placeholders
- O campo `before` da sugestão é validado como **cópia literal** da página (caixa e espaços ignorados). Inventar o ponto de partida é pior que inventar o resto: a tela mostraria lado a lado um texto que a página não tem e uma reescrita dele
- O impacto de cada recomendação é medido em **pontos de GEO Score** (`peso × gap`), o que põe o anti-padrão na mesma lista com unidade comparável: a penalidade de stuffing custa `STUFFING_PENALTY_FACTOR × severidade × somatório` pontos
- O score **atual** exibido ao lado do potencial também vem do recálculo, não de `pages.geo_score`: comparar um número recalculado com outro gravado faria o ganho estimado carregar divergência entre as duas origens
- A reescrita **rebaixa a página da rede** no momento da geração: `pages` guarda score, badge e resumo, não o texto, e sem o original não há como validar a sugestão contra ele
- A geração tem dois alcances: **sem alvo** reescreve os critérios críticos de maior impacto (até 3, para não gastar tokens de quem não pediu) e substitui a rodada anterior inteira; **com alvo** (`target=<critério>`) reescreve um critério e preserva as sugestões dos outros. É o segundo que torna alcançável "trechos críticos de cada critério GEO" — só o lote deixaria os critérios fora do topo inalcançáveis
- Critério informativo de SEO não tem reescrita e é recusado com mensagem; nome de critério inexistente é 400, porque só chega por POST montado à mão
- Página que falhou no download **não tem plano de ação**: sem critério avaliado, as funções puras tratariam tudo como zero e a tela anunciaria "score atual 0,0 → estimado 92,0" com recomendações sobre um texto que o app nunca leu. Mesma regra do botão "Comparar" (CA-007.2), que só aparece em job com retrato completo
- O fetch da reescrita passa pela política de URL da CA-001.2 **no momento do clique**: o endereço veio de uma descoberta validada, mas isso pode ter sido há meses, e o DNS do host pode ter passado a apontar para endereço privado desde então
- A guarda reconhece como citação apenas aspas duplas (retas ou curvas) e guillemets. Apóstrofo e aspas simples ficam de fora: em português o apóstrofo é letra interna (`d'água`) e aspas simples marcam ênfase, e incluí-los fazia a guarda recusar sugestão legítima dizendo ao usuário que o modelo inventou dado
- Os textos que a CA cita verbatim (CA-008.4, CA-008.5) vão acentuados no código, como o `PROXY_LABEL` da CA-001.5b: são contrato com quem lê a tela, não mensagem interna
- A reescrita **não passa pelo cache de LLM** (CA-002.5): servir a sugestão anterior faria "gerar de novo" não gerar nada, ainda por cima na re-solicitação da CA-008.5, que existe para obter resposta diferente da recusada
- Gerar substitui a rodada anterior da página em uma transação; geração em que tudo foi recusado também limpa. Duas rodadas empilhadas não dizem qual é a vigente
- O POST de reescrita responde com a própria tela de detalhe, não com 303: sem sessão não há onde guardar o aviso de descarte entre dois requests. A tela lê as sugestões sempre do repositório, para que uma geração que nem chegou a rodar não esconda o que está gravado
- Rank fora de 1–5 e rank vazio são o mesmo "não informado": o campo é conveniência para calibrar o aviso, e recusar o POST por causa dele seria desproporcional. Rank 3 tem texto próprio — cair no texto de "desconhecido" para quem informou a posição ignoraria o que a pessoa acabou de dizer

#### Dependências
- SPEC-002

---

## FASE 9 — Benchmark Competitivo

---

### SPEC-009 — Benchmark Competitivo

**Status:** done
**Fase:** 9 — Benchmark Competitivo

#### Critérios de Aceitação

**CA-009.1 — Criação e gestão de benchmarks**
- `GET /benchmarks/new?url=<site>` + `POST /benchmarks`: cria benchmark; se o site ainda não foi analisado, enfileira job automaticamente
- `POST /benchmarks/{id}/competitors`: adiciona concorrente; enfileira job em background só quando o site não tem análise concluída
- `POST /benchmarks/{id}/competitors/{competitor_id}/delete` e `POST /benchmarks/{id}/delete` (CASCADE em `benchmark_competitors`)
- `GET /benchmarks`: lista todos os benchmarks (não há escopo por usuário ou organização)
- `GET /benchmarks/{id}`: a tela da comparação, alvo do redirecionamento das rotas acima
- As URLs de referência e de concorrente passam pela política de URL da CA-001.2 **no cadastro**: as duas podem disparar crawl
- **Reaproveitamento, a mesma regra dos dois lados:** referência e concorrente usam a execução `completed` mais recente do site; só site sem nenhuma enfileira análise. `reanalyze=true` (caixa explícita no formulário) força análise nova mesmo havendo uma
- `JobRepository.list_analyzed_sites`: um registro por URL com job concluído, do mais recente para o mais antigo. As duas telas oferecem esses sites como botões que preenchem o campo, e a do benchmark exclui quem já está nele
- **O cadastro do concorrente acontece antes de qualquer crawl ser disparado** (`add_competitor` → `set_competitor_job`): URL repetida e URL igual à da referência são recusadas com 400 inline **sem** ter enfileirado análise
- `CompetitorIsReference`: a referência não é concorrente dela mesma — seria uma coluna idêntica, com gap zero em todos os critérios
- Job **novo** herda o perfil de peso da referência, para que a coluna de GEO Score médio seja comparável; análise **reaproveitada** mantém o perfil com que rodou, e a tela avisa quando divergem
- Cada participante medido mostra a data da análise que o mede (coluna `Analisado em` no PDF): com reaproveitamento, número antigo não pode parecer número de agora
- Nome em branco vira o domínio da referência

**CA-009.2 — Análise comparativa**
- `get_job_criterion_averages`: média dos 8 critérios pontuáveis de um job concluído (mais a severidade média de `keyword_stuffing`, exibida separadamente), **ignorando páginas com `fetch_error`**
- Tabela comparativa com barras de progresso coloridas (verde ≥ 65, amarelo ≥ 40, vermelho < 40) por critério
- `CriterionGap`: `gap = melhor_concorrente − referência` por critério, ordenado pelo maior gap; critério sem medição dos dois lados vai para o fim, nunca para o topo com `None` tratado como zero
- Só job `completed` fornece números; participante em andamento, falho ou sem job não entra no cálculo nem como zero
- Status em tempo real para jobs de concorrentes em andamento, com link para a tela de progresso
- Aviso quando os participantes medidos têm perfis de peso diferentes: a tabela por critério continua válida (critério não leva peso), o GEO Score médio não

**CA-009.3 — Relatório de oportunidades**
- "⚠️ Oportunidades de Melhoria": critérios com gap > 10 pontos, com ação específica sugerida
- "✅ Suas Vantagens": critérios em que a referência lidera com score ≥ 55 (empate não é liderança)
- Link "🏆 Benchmark" no dashboard pré-popula a URL de referência
- Sem concorrente medido não há oportunidade nem vantagem: a tela explica o que falta em vez de tabelar

**CA-009.4 — Exportação PDF do benchmark**
- `GET /benchmarks/{id}/export`: PDF com capa, tabela comparativa e análise de gaps
- Disponível sempre (sem verificação de plano)
- **Sem cache**, ao contrário do PDF de job (CA-004.2): o conteúdo muda a cada concorrente cadastrado e a cada análise que termina, e o `PdfCache` é chaveado e invalidado por `job_id`, que aqui não identifica o documento

#### Restrições Técnicas
- Migração `0007_benchmarks` — tabelas `benchmarks(id, name, reference_url, reference_job_id, created_at)` e `benchmark_competitors(id, benchmark_id, url, job_id, created_at)`. Leva o número `0007` (reservado para esta fase) e encadeia depois do head da vez, `0006_action_plan`
- FKs para `jobs` com `ON DELETE SET NULL`: excluir uma análise (CA-001.10) não apaga a comparação
- `benchmark_competitors` único por `(benchmark_id, url)`

#### Dependências
- SPEC-001, SPEC-004

---

## FASE 10 — Anotações e Acompanhamento

---

### SPEC-010 — Anotações, Status de Recomendações e Relatório Estático

**Status:** done
**Fase:** 10 — Anotações e Acompanhamento

#### Critérios de Aceitação

**CA-010.1 — Anotações por página**
- `GET /jobs/{job_id}/pages/{page_id}/notes` (tela própria) e `POST .../notes`: notas em texto livre, com timestamp, em ordem cronológica — da mais antiga para a mais nova, que é como se lê o histórico do trabalho sobre a página
- `POST .../notes/{note_id}/delete` remove a nota. O `page_id` é exigido na exclusão, como no `delete_competitor`: sem ele a rota aninhada apagaria a nota de outra página se recebesse o id errado
- O mesmo bloco aparece no detalhe da página (`#notes`), pelo parcial `_page_notes.html`; o campo `back` do formulário escolhe o destino do POST **em um mapa fechado** (`notes` → a tela de anotações, qualquer outra coisa → o detalhe), nunca montando o caminho com o valor recebido — seria um redirecionamento aberto na única borda do app que não tem autenticação
- Nota vazia (ou só espaço) é 400 com **a tela de onde o formulário veio** reexibida — pelo mesmo mapa fechado do redirecionamento —, não um registro em branco. Nota acima de `NOTE_MAX_CHARS` (4000) também é 400, e **não** um corte silencioso no limite: truncar devolveria a tela dizendo que deu certo, com metade do texto jogada fora sem avisar
- Notas sobrevivem à exclusão do job? **Não** — são removidas em CASCADE junto com a página
- Anotação e título de página saem **escapados** na tela e no arquivo: o arquivo é aberto fora do app, por quem não tem acesso a ele, e o texto livre da nota e o título vindo do site analisado são as duas entradas que o app não controla
- A anotação aparece no relatório mesmo em página que falhou no download: ela é do operador, não da análise, e "o servidor deles bloqueia nosso IP" é justamente o contexto que esta CA existe para guardar

**CA-010.2 — Status de recomendações**
- `POST /jobs/{job_id}/pages/{page_id}/rec-status`: atualiza o status operacional de cada recomendação — `pendente`, `em andamento`, `concluída` (os valores do enum são os rótulos literais da CA, acento incluído: são o que a tela e o relatório mostram)
- O status é por `(page_id, criterion)` — chave primária composta, não `id` com unique por cima — e persiste entre recarregamentos. Gravação por `INSERT ... ON CONFLICT DO UPDATE`: dois cliques seguidos no mesmo `select` atualizam a mesma linha em vez de violar a chave
- **Ausência de linha significa `pendente`** (`DEFAULT_STATUS`), não status desconhecido: gravar uma linha `pendente` por critério de cada página na hora da análise encheria a tabela de registros que não dizem nada
- Só **alteração** gera linha no log (CA-010.4): o status atual é lido antes da gravação, e um `POST` que reenvia o valor que já estava lá (duplo clique, F5) não registra nada. Os detalhes guardam o valor anterior, sem o qual "status alterado" não diz o que mudou
- Critério ou status desconhecido é 400, nunca um default silencioso — os dois campos vêm de `select` fechados, então só chegam errados por formulário montado à mão, e cair no default apagaria uma marca de "concluída" sem avisar quem a pôs
- O dashboard exibe contagem agregada por status (`counts_for_job`, um `GROUP BY` no banco). Ela conta **só o que tem marca**, e o bloco diz isso: contar as pendentes exigiria recalcular o plano de cada página, e o dashboard não carrega os resultados por critério. No relatório, onde o plano inteiro já está em mãos, as pendentes sem marca entram na contagem

**CA-010.3 — Relatório estático exportável**
- `GET /jobs/{job_id}/report` renderiza um relatório completo em uma única página HTML
- `GET /jobs/{job_id}/report?download=1` devolve um **HTML autocontido** (CSS inline, sem CDN, sem JS) para arquivar ou enviar por e-mail — tem de abrir idêntico em uma máquina sem rede, anos depois, quando este servidor não existir mais. O arquivo também não aponta de volta para o app: quem o lê não tem acesso a ele
- O relatório inclui: resumo do job, tabela de páginas, recomendações priorizadas, status e anotações. As duas saídas compartilham markup (`_report_body.html`) e CSS (`_report_style.html`), porque o documento que o usuário envia ao cliente tem de ser o que ele viu na tela
- Páginas por score decrescente, falhas de download no fim: a mesma ordem do PDF da CA-004.2
- Os critérios de todas as páginas vêm de `PageRepository.results_for_job`, uma consulta por job: montar um documento do job inteiro com uma consulta por página custava centenas de idas ao banco em sequência em um site grande (o PDF da CA-004.2 passou a usar a mesma consulta)
- **Página que não foi analisada não tem plano**, mesma regra da CA-008.1: critério ausente contaria como zero e o documento recomendaria citações para um texto que o app nunca leu
- **Não existe link público nem token de compartilhamento** — o compartilhamento é por arquivo, não por URL do servidor, que não tem autenticação (premissa global 2)

**CA-010.4 — Log de atividades local**
- Tabela `activity_log(id, action, entity, entity_id, details JSONB, created_at)` registra: criação e exclusão de job, exportação, alteração de status, criação/exclusão de agendamento
- `GET /activity` lista as últimas 200 ações com timestamp, da mais recente para a mais antiga
- Exatamente **uma** linha por ação: o `POST /schedules` recusado pela chave única não registra nada (não criou nada), job reaproveitado por benchmark não registra criação (nenhum job nasceu), e abrir o relatório na tela não registra exportação — só baixá-lo. Um registro por carga de página afogaria a lista
- O job criado pelo agendador também entra, pelo `RunDueSchedulesUseCase` (uma linha por job criado; nenhuma quando nada venceu): é justamente a análise que ninguém viu nascer. `details.origin` distingue `manual`, `benchmark` e `schedule`
- A URL do job é lida **antes** da exclusão: depois não há de onde tirá-la, e "análise excluída" sem dizer de qual site não ajuda ninguém
- O log não registra identidade (há um único operador)

#### Restrições Técnicas
- Migração `0008_notes_status_activity` — tabelas `page_notes`, `recommendation_status`, `activity_log`. Leva o número `0008` (reservado para esta fase) e encadeia depois do head da vez, `0007_benchmarks`
- `page_notes` e `recommendation_status` são CASCADE a partir de `pages`; `activity_log` **não tem FK nenhuma**, de propósito — a linha tem de sobreviver à exclusão da entidade que ela descreve
- O HTML autocontido é gerado por um template Jinja2 próprio (`report_standalone.html`), com CSS embutido

#### Dependências
- SPEC-001, SPEC-008

---

## FASE 11 — Fila de Jobs

---

### SPEC-011 — Fila de Jobs com Workers Desacoplados

**Status:** done
**Fase:** 11 — Fila de Jobs e Workers

> **Histórico:** a Fase 5 (SPEC-005) adiantou a CA-011.1 para `POST /analyze`; o `SELECT ... FOR UPDATE SKIP LOCKED` da CA-011.2 (sem `locked_until`/`lock_token`: o job sai de `pending` no mesmo commit, o que basta para dois workers não pegarem o mesmo job); fila vazia aguardando 2s; CA-011.4; CA-011.6; heartbeat de **worker** em `worker_heartbeats`; e encerramento por sinal devolvendo o job em andamento para a fila. A Fase 6 acrescentou o segundo estado pronto (`selecting` com `pages_list`, CA-006.3). A Fase 11 fechou a spec com o lease por job (CA-011.3), a reassunção de job de worker morto e o limite de tentativas (CA-011.5).

#### Contexto
Rodar a análise dentro do request HTTP limita a escalabilidade e perde jobs em caso de restart. Uma fila formal no próprio PostgreSQL permite escalar workers, retomar jobs e manter o processo web leve — sem adicionar Redis ou Celery à instalação do usuário.

#### Histórias de Usuário
- Como usuário, quero que uma falha no worker não derrube a interface web.
- Como usuário em servidor próprio, quero rodar mais workers sem mexer no servidor web.
- Como usuário, quero que meu job continue depois de um restart da máquina.

#### Critérios de Aceitação

**CA-011.1 — Enfileiramento ao criar job**
- `POST /analyze` e `POST /api/v1/jobs` apenas inserem o job com status `pending` e retornam imediatamente
- O job **não** é processado dentro do handler HTTP

**CA-011.2 — Worker consome a fila**
- A fila tem **dois** estados prontos, desde a SPEC-006: `pending` (a descobrir) e `selecting` com `pages_list` gravado (a analisar, CA-006.3). Um `selecting` sem seleção espera o usuário e não é da fila
- O worker busca o próximo job com
  `SELECT id FROM jobs WHERE (status = 'pending' OR (status = 'selecting' AND pages_list IS NOT NULL)) AND (locked_until IS NULL OR locked_until < now()) ORDER BY created_at FOR UPDATE SKIP LOCKED LIMIT 1`
- Ao assumir: `attempts = attempts + 1`, `locked_until = now() + 5 min`, `lock_token = uuid4()`, e o status muda no **mesmo** commit — `pending → discovering`, `selecting → crawling`. Sem a mudança de status, um job pronto para análise continuaria visível na fila depois do commit e um segundo worker o assumiria também
- O vencimento vem do relógio do **banco**, a mesma fonte que a condição acima consulta: relógios divergentes entre workers gravariam leases incomparáveis, e um roubaria o job do outro sem que ninguém tivesse morrido (mesma regra do heartbeat de worker, CA-005.7)
- Fila vazia: aguarda 2s e tenta de novo

**CA-011.3 — Heartbeat e reassunção**
- Durante o processamento, a cada 30s: `UPDATE jobs SET locked_until = now() + interval '5 minutes' WHERE id = :id AND lock_token = :token`
- Se o `lock_token` não corresponder (job foi reassumido por outro worker), o processamento é abortado — e o job **não** é devolvido para a fila nem tocado de outra forma: ele já é de outro worker
- Falha de banco na renovação não aborta o job: a próxima tentativa renova, e só o silêncio até o fim do prazo o entrega a outro worker
- Worker morto → `locked_until` expira → outro worker assume; `SKIP LOCKED` garante que nunca há processamento duplo simultâneo
- A reassunção é feita por `requeue_expired()`, uma varredura que devolve para a fila o job em andamento (`discovering`/`crawling`/`analyzing`) com lease vencido; roda na subida de cada worker e a cada 60s. Job com `pages_list` volta para `selecting`, preservando a escolha do usuário (CA-006.3, CA-014.3)
- Terminado o processamento, o worker solta o lease (`release_lease`): sem isso o job parado em `selecting` esperaria o prazo vencer para que a segunda metade da análise pudesse ser assumida

**CA-011.4 — Concorrência configurável**
- `WORKER_CONCURRENCY` (default: 2) define quantas tasks asyncio de processamento rodam por processo worker

**CA-011.5 — Persistência após restart**
- Jobs `pending` ou em andamento com `locked_until` expirado voltam a ser processados automaticamente na subida
- Após `MAX_JOB_ATTEMPTS` (default: 3) tentativas, o job é marcado `failed` com `error_message` explicando o esgotamento
- O corte acontece no próprio claim, antes de contar a tentativa seguinte (job com 3 tentativas e limite 3 já teve as três chances), e a fila segue para o próximo candidato em vez de parar: um esgotado na frente não pode segurar os jobs bons atrás dele

**CA-011.6 — Worker embutido para uso local**
- `RUN_EMBEDDED_WORKER=true` inicia o loop do worker como task asyncio no processo web (lifespan do FastAPI), encerrando-o graciosamente no shutdown
- Com `false`, o processo web não processa nada e a UI avisa se não houver heartbeat de worker nos últimos 60s

#### Restrições Técnicas
- Fila implementada **somente** com PostgreSQL (`FOR UPDATE SKIP LOCKED`); sem Redis, RabbitMQ ou Celery
- Migração `0009_job_queue` — colunas `locked_until TIMESTAMPTZ` e `lock_token UUID` em `jobs`, mais o índice `ix_jobs_locked_until` usado pela varredura de lease vencido (`jobs.attempts` já existe desde a `0001_initial`; a tabela `worker_heartbeats` foi criada pela `0016_worker_heartbeats`, na Fase 5). As duas colunas nascem anuláveis: `NULL` significa "nenhum worker detém este job", que é o estado correto para todo job gravado antes da migração
- O lease é escrito **somente** pelas operações da fila (`claim_next_ready`, `renew_lease`, `release_lease`, `requeue_expired`) e pelo `save` de um job terminal, que o solta. Um `save` comum não o copia da entidade: o caso de uso grava um job lido antes do último heartbeat, e copiar o lease dele desfaria as renovações já feitas
- Encerramento por sinal (`SIGINT`/`SIGTERM`) libera o lock do job em andamento

#### Dependências
- SPEC-001, SPEC-006

---

## FASE 12 — Controle de Crawling e Cancelamento

---

### SPEC-012 — Controle de Concorrência por Domínio

**Status:** done
**Fase:** 12 — Controle de Crawling e Cancelamento

> **Histórico:** a Fase 6 já tinha criado o status `queued_domain_limit` e as transições de e para ele (`selecting -> queued_domain_limit -> crawling`/`pending`). A Fase 12 implementou a tabela, a tomada do slot no worker e a mensagem de espera no SSE, e acrescentou `discovering -> queued_domain_limit` e `crawling -> queued_domain_limit`: o job sai da fila **já** em um desses dois status (o claim move `pending -> discovering` e `selecting -> crawling` no mesmo commit), e é só então que o worker descobre se há slot.

#### Contexto
Jobs simultâneos no mesmo domínio podem sobrecarregar o site alvo e gerar rate limiting ou bloqueio. O sistema serializa (ou limita) o crawling por domínio.

#### Critérios de Aceitação

**CA-012.1 — Limite por domínio**
- No máximo `MAX_CONCURRENT_CRAWLS_PER_DOMAIN` (default: 1) jobs fazem crawling do mesmo domínio ao mesmo tempo
- Jobs excedentes recebem status `queued_domain_limit` até liberar o slot

**CA-012.2 — Visibilidade da espera**
- O SSE de progresso inclui `"Aguardando slot de crawl para <domínio>..."` enquanto o job está bloqueado

**CA-012.3 — Sem deadlock**
- O lock de domínio tem `expires_at`; lock expirado é tomado automaticamente
- Encerramento, falha ou cancelamento do job libera o lock

#### Restrições Técnicas
- Tabela `domain_locks(domain TEXT, slot INT, job_id TEXT, acquired_at, expires_at)` no PostgreSQL, com chave primária **composta** `(domain, slot)`; **sem estado em memória**, para funcionar com múltiplos workers
- Migração `0010_domain_locks`
- A chave do lock é o **host** da URL (`exemplo.com`), sem porta e sem tentar derivar o domínio registrável: sem a lista pública de sufixos não dá para saber que `a.exemplo.com.br` e `b.exemplo.com.br` têm o mesmo dono, e quem sofre com crawl simultâneo é de qualquer forma o host que serve as páginas
- O slot vence junto com o lease do job (`JOB_LEASE_SECS`, 5 min) e é renovado pelo mesmo tique de heartbeat: o worker que morre para de renovar os dois ao mesmo tempo
- Job sem slot espera `DOMAIN_RETRY_SECS` (30s) em `queued_domain_limit`, com `locked_until = now() + 30s` — a mesma coluna do lease, lida como "não tente antes disto", de modo que a espera não precisou de uma segunda agenda no schema nem de um laço próprio para devolver o job à fila
- A espera **não** conta tentativa (`attempts`): o claim já havia incrementado, e `waiting_for_domain_slot` desfaz o incremento. Sem isso, um domínio ocupado gastaria `MAX_JOB_ATTEMPTS` em esperas de 30s e reprovaria um job que nunca chegou a ser processado

> **Divergência declarada (chave composta):** a restrição original descrevia `domain TEXT PK`, uma linha por domínio. Com uma linha só, a tabela não sabe representar o segundo job permitido por `MAX_CONCURRENT_CRAWLS_PER_DOMAIN=2`, e a variável documentada na CA-005.6 viraria enfeite — a CA-012.1 fala em "no máximo N", e N acima de 1 não seria verificável. A chave virou `(domain, slot)`, com `slot` em `0..N-1`; com o default 1 o resultado é exatamente o desenho original: uma linha por domínio, `slot = 0`.

#### Dependências
- SPEC-011

---

### SPEC-013 — Cancelamento Manual de Jobs

**Status:** done
**Fase:** 12 — Controle de Crawling e Cancelamento

> **Histórico:** `jobs.cancelled_at`, o status `cancelled` e as transições de todo status ativo para ele existem desde a `0001_initial` (Fase 1), e o laço de análise já parava no cancelamento desde então. A Fase 12 acrescentou a rota, a liberação do slot de domínio e a exibição na UI.

#### Critérios de Aceitação

**CA-013.1 — Rota de cancelamento**
- `POST /jobs/{job_id}/cancel` cancela o job se o status for `pending`, `discovering`, `selecting`, `queued_domain_limit`, `crawling` ou `analyzing`
- Redireciona para o dashboard; retorna `400` se o job já estiver `completed`, `failed` ou `cancelled`

**CA-013.2 — Sinalização ao worker**
- O worker verifica `cancelled_at` a cada 5 páginas processadas
- Detectado o cancelamento, o loop para, o lock de domínio é liberado e o status final é `cancelled`
- Páginas já analisadas são preservadas

**CA-013.3 — Exibição na UI**
- Jobs `cancelled` aparecem com badge cinza "Cancelado"
- A tela de progresso exibe "Análise cancelada pelo usuário" em vez do spinner
- Botão "Cancelar" visível na tela de progresso enquanto o job está ativo

#### Restrições Técnicas
- Coluna `cancelled_at TIMESTAMPTZ` em `jobs` — **já existe desde a `0001_initial`**; a migração `0011_job_cancel` não chegou a ser criada, porque não havia nada para ela fazer (mesmo caso de `jobs.attempts` na `0009`). O número fica registrado como não usado, e a cadeia vai da `0010_domain_locks` direto para a `0012_idempotency`
- O worker verifica o cancelamento **a cada página** (não a cada cinco): a consulta já acontece no mesmo ponto do laço, para gravar o progresso, e checar antes de cada download é mais barato do que baixar uma página que ninguém vai ler
- Cancelar um job já cancelado é `400`, não operação sem efeito: reescrever `cancelled_at` apagaria a hora em que o usuário de fato cancelou
- O cancelamento é uma marca no banco, não uma ordem ao worker: quem processa o job pode ser outro processo, em outra máquina. A rota grava `cancelled` e volta; o worker lê a marca entre as páginas, para, e solta o slot de domínio (CA-012.3)

#### Dependências
- SPEC-011

---

### SPEC-014 — Deduplicação e Idempotência

**Status:** done
**Fase:** 12 — Controle de Crawling e Cancelamento

> **Histórico:** a CA-014.3 saiu em partes antes desta fase — o worker já pulava página existente (`PageRepository.exists`, Fase 1) e já não duplicava URLs descobertas nem ignoradas (`ON CONFLICT DO NOTHING`, Fases 3 e 6). A Fase 12 fechou a CA com a unicidade de `(job_id, url)` no schema, e acrescentou a deduplicação por tempo e o armazenamento de `Idempotency-Key`.

> **Nota de dependência (CA-014.2), resolvida na Fase 13:** a CA descreve `POST /api/v1/jobs`, rota da **SPEC-015**. A Fase 12 entregou a tabela `idempotency_keys`, o repositório, a janela de 24h, a liberação da chave que aponta para job excluído e o cabeçalho `Idempotency-Replayed: true`, verificados por `POST /analyze` (dez envios da mesma chave criam um job só); faltava só o par de códigos `202`/`200`, que uma rota de formulário não tem como dar — ela responde `303` nos dois casos. A **T-015.3** acoplou o mesmo repositório à rota da API e fechou a CA: `202 Accepted` na criação, `200 OK` com `Idempotency-Replayed: true` na repetição.

> **Nota de escopo (CA-014.1 e a API):** a deduplicação por janela de 5 minutos vale no `POST /analyze` e **não** no `POST /api/v1/jobs`. Ela existe para a segunda submissão do mesmo formulário (duplo clique, F5, voltar e reenviar); um script que pede duas análises do mesmo site de propósito deve receber duas, e quem quer a garantia em um retry automático manda a `Idempotency-Key`.

#### Critérios de Aceitação

**CA-014.1 — Deduplicação por janela de tempo**
- Se existe job para a mesma URL criado nos últimos 5 minutos e ainda ativo (`status NOT IN ('completed','failed','cancelled')`), `POST /analyze` redireciona para o job existente com `?dedup=true`
- A UI exibe: "Uma análise recente já está em andamento para esse site."

**CA-014.2 — `Idempotency-Key` na API**
- `POST /api/v1/jobs` com header `Idempotency-Key: <uuid>` já usado nas últimas 24h retorna o job original com `200 OK` e header `Idempotency-Replayed: true` (em vez de `202`)

**CA-014.3 — Sem duplicatas após reassunção**
- Antes de analisar uma página, o worker verifica se já existe registro para `(job_id, url)`; se existir, apenas incrementa o contador de processadas
- Restart durante a análise não duplica páginas

#### Restrições Técnicas
- Tabela `idempotency_keys(key TEXT PK, job_id TEXT, created_at)` — limpeza automática após 24h (SPEC-021)
- Índice único em `pages(job_id, url)` (constraint `uq_pages_job_url`); a migração apaga duplicatas anteriores antes de criá-la, mantendo a linha mais antiga de cada par — é a que anotações, status de recomendação e sugestões de reescrita já referenciam
- Migração `0012_idempotency`
- `remember` é `INSERT ... ON CONFLICT DO NOTHING` e devolve o job **que vale**: quem perde a corrida não sobrescreve o job de quem ganhou. Com `DO UPDATE`, dez requisições simultâneas com a mesma chave criariam dez jobs e a tabela guardaria só o último — exatamente o que a CA proíbe. A rota apaga o job que perdeu a corrida antes de redirecionar para o original
- Chave acima de 255 caracteres é recusada com `400`, não truncada: duas chaves diferentes cortadas no mesmo prefixo virariam a mesma chave, e a segunda requisição receberia de volta o job da primeira
- A janela de 5 min da CA-014.1 conta do **início** do job e só olha para job ativo; a URL comparada é a normalizada (`exemplo.com` e `https://exemplo.com/` são o mesmo pedido). Com `Idempotency-Key` presente, a dedup por tempo não se aplica: quem manda a chave está dizendo qual pedido é qual

#### Dependências
- SPEC-011, SPEC-015

---

## FASE 13 — API Local e Webhooks

---

### SPEC-015 — API REST Local

**Status:** done
**Fase:** 13 — API Local e Webhooks

#### Contexto
Automação local: disparar análises em um pipeline de CI/CD, em um script de publicação do CMS ou em um cron do próprio usuário. Como não há contas de usuário, **não existem tokens por usuário**: a API é local e protegida, opcionalmente, por uma única chave estática.

#### Histórias de Usuário
- Como usuário, quero disparar uma análise do meu terminal ou de um script de deploy.
- Como usuário, quero consultar status e resultados em JSON, sem abrir o browser.
- Como usuário que expõe o app no meu servidor, quero exigir uma chave para chamar a API.

#### Critérios de Aceitação

**CA-015.1 — Proteção opcional por chave única**
- `API_KEY` vazia (default): rotas `/api/v1/*` respondem sem autenticação (uso em `localhost`)
- `API_KEY` definida: toda chamada exige header `X-API-Key: <valor>`; comparação em tempo constante (`secrets.compare_digest`)
- Chave ausente ou errada → `401` com `{"error":"unauthorized","message":"..."}`

**CA-015.2 — Criar job**
- `POST /api/v1/jobs` com `{"url":"https://exemplo.com","auto_select":true}` → `202 Accepted` e
  `{"job_id":"<uuid>","status":"pending","status_url":"/api/v1/jobs/<uuid>"}`
- `auto_select=false` deixa o job em `selecting`, para seleção pela UI
- URL validada pela mesma lógica SSRF da SPEC-001

> **Nota de implementação:** a validação não é uma segunda cópia da regra — as duas bordas chamam `interface/url_check.validate_crawl_url`. Uma cópia por borda seria a forma mais provável de a API nascer com uma checagem mais fraca que a da tela. A rota aceita `Idempotency-Key` (CA-014.2) e `weight_profile`; ausente, vale o `WEIGHT_PROFILE` do servidor. O job nasce `pending` e é o worker que o processa (CA-011.1): `auto_select=false` não deixa o job em `selecting` na criação, e sim quando o worker termina a descoberta.

**CA-015.3 — Consultar job**
- `GET /api/v1/jobs/{id}` → `200` com `{"job_id","url","status","total_pages","processed_pages","created_at","finished_at","warning_message","error_message"}`
- ID inexistente → `404`

**CA-015.4 — Listar jobs**
- `GET /api/v1/jobs?site=exemplo.com&status=completed&limit=10&offset=0` → `{"total":N,"items":[...]}`
- `limit` acima de 100 é truncado para 100

**CA-015.5 — Resultados do job**
- `GET /api/v1/jobs/{id}/results` → `{"job":{...},"pages":[{"url","geo_score","word_count","llm_summary","criteria":{"cite_sources":{"score","passed","details"},...}}]}`
- Job não concluído → `409 Conflict` com `{"error":"job_not_completed"}`

> **Nota de implementação:** "não concluído" inclui `failed` e `cancelled`, e não só os status ativos — resultado parcial faria um pipeline decidir sobre metade das páginas sem ter como perceber; o motivo está em `GET /api/v1/jobs/{id}`. A resposta também carrega `score_type` e `score_disclaimer` (CA-001.5b), como o export JSON: quem lê o número por API tem o mesmo direito de saber o que ele mede.

**CA-015.6 — Cancelar job**
- `POST /api/v1/jobs/{id}/cancel` → `200` se cancelado, `400` se o job já é terminal

**CA-015.7 — Formato de erro padronizado**
- Todos os erros retornam `{"error":"codigo_snake_case","message":"descrição legível"}`
- Status coerente: `400` input inválido, `401` não autenticado, `404` não encontrado, `409` estado inválido, `429` rate limit, `500` erro interno

**CA-015.8 — Versionamento e documentação**
- Todas as rotas sob `/api/v1/`; respostas incluem header `X-API-Version: 1`
- OpenAPI automática do FastAPI em `/api/docs` (Swagger UI) e `/api/openapi.json`
- O README traz exemplos `curl` de cada endpoint

**CA-015.9 — Rate limit local**
- Limite de `API_RATE_LIMIT` (default: 120) requisições por minuto, por IP de origem, em janela deslizante em memória
- Excedido: `429` com header `Retry-After`

> **Nota de implementação:** a janela guarda os instantes das requisições, e não um contador com reset por minuto de relógio — o contador deixaria passar o dobro do limite na virada. O balde é identificado por `request.client.host`, nunca por `X-Forwarded-For` lido na rota: o header é escolhido pelo cliente, e lê-lo deixaria qualquer um trocar de balde. Atrás de reverse proxy, quem reescreve `client` é o `proxy_headers=True` do uvicorn. Limite em memória significa **por processo**: com dois processos web o limite efetivo dobra, o que é aceitável em instalação local e está dito aqui para não ser descoberto depois. `API_RATE_LIMIT=0` desliga o limite em vez de barrar tudo, pela mesma razão de `MAX_PAGES_PER_JOB=0` concluir o job com aviso.

#### Restrições Técnicas
- Respostas `application/json`; modelos de entrada/saída em Pydantic (`interface/api/schemas.py`)
- Paginação por offset (sem cursor na v1); `limit` máximo 100
- Nenhuma tabela de tokens, escopos ou revogação

> **Nota de implementação (erros):** os handlers de `ApiError`, `HTTPException`, `RequestValidationError` e `Exception` são registrados no app inteiro, mas só convertem respostas cujo caminho começa com `/api/v1` — fora dela a exceção inesperada é **relançada**, para que a tela mantenha a página de erro do FastAPI e o traceback chegue a quem desenvolve. O `500` sai no mesmo formato, com mensagem fixa: o texto da exceção pode conter caminho de arquivo, SQL ou configuração, e a API é a borda que um script expõe para fora; o detalhe fica no log — um `404` de `/jobs/<id>` continua sendo a página de erro do FastAPI, e não JSON. Erro de validação vira `400` e não o `422` do FastAPI, porque `400` é o único código que a CA-015.7 lista para input inválido. O filtro `site` compara o **host** extraído da URL do job (`split_part` no SQL), e não um prefixo: `LIKE 'https://exemplo.com%'` casaria também `exemplo.com.br`, que é outro site.

#### Dependências
- SPEC-001, SPEC-011

---

### SPEC-016 — Webhooks de Notificação

**Status:** done
**Fase:** 13 — API Local e Webhooks

#### Contexto
Ferramentas externas (CI/CD, Slack via webhook de entrada, automações pessoais) precisam ser avisadas quando um job termina, sem polling.

#### Critérios de Aceitação

**CA-016.1 — Registro de endpoint**
- `GET /settings/webhooks` lista os webhooks; `POST /settings/webhooks` cadastra URL + eventos (`job.completed`, `job.failed`, `regression.detected`)
- Um `secret` aleatório de 32 bytes hex é gerado e exibido **uma única vez** na criação

> **Nota de implementação:** a exibição única passa por um depósito de leitura única em memória (`interface/secret_reveal.OneShotSecrets`): o `POST` deposita, a tela seguinte consome, e a segunda carga não encontra mais nada. Pela query string o segredo reapareceria a cada recarga e ficaria no histórico do navegador; renderizar direto no `POST` faria um F5 cadastrar outro webhook. Se o processo reiniciar entre o `POST` e o `GET`, o segredo se perde — que é o comportamento seguro. A URL do webhook passa pela normalização de `url_policy` (esquema e host) mas **não** pela checagem de SSRF: o destino é um script do próprio usuário, e `127.0.0.1` é o caso comum. O `secret` fica em claro no banco porque o HMAC precisa recalculá-lo a cada entrega; um hash não serviria.

**CA-016.2 — Disparo no evento correto**
- Job concluído → `POST <webhook_url>` com body
  `{"event":"job.completed","job_id":"...","url":"...","geo_score_avg":72.4,"total_pages":31,"timestamp":"..."}`
- O envio roda em task asyncio separada e **não** bloqueia o worker de análise

> **Nota de implementação:** o fim do job só faz um INSERT — uma entrega pendente por assinante (`enqueue_event`) — e volta. Quem envia é o laço `_webhook_loop` do worker, uma task asyncio própria, varrendo a fila a cada 15s. Criar a task de envio no fim do job também não bloquearia, mas um worker que caísse entre o fim do job e o envio perderia o evento sem deixar rastro; com a entrega gravada antes, ela é reencontrada na subida seguinte. Job **cancelado** não gera evento: a CA-016.1 oferece `job.completed` e `job.failed`, e quem cancelou já sabe que cancelou. `geo_score_avg` vem `null` quando nenhuma página pôde ser analisada, pelo mesmo critério da CA-007.1 — job cujos downloads falharam não tem média zero, não tem média nenhuma. `regression.detected` acompanha o evento de status quando o job gravou o alerta da CA-007.3, lido do próprio job: nenhuma conta é refeita. Falha em notificar nunca reprova o job, como o resumo de IA da Fase 4.

**CA-016.3 — Assinatura HMAC**
- Body assinado com `HMAC-SHA256` usando o `secret` do webhook
- Header `X-GEO-Signature: sha256=<hex>`; o receptor valida recalculando o HMAC do corpo bruto

**CA-016.4 — Retry com backoff**
- Resposta não-2xx ou timeout (10s): até 3 tentativas com backoff 1min → 5min → 30min
- Após 3 falhas consecutivas: `webhooks.status = 'failing'`, aviso na UI e envio suspenso até reativação manual
- Cada tentativa registrada em `webhook_deliveries` com status code e tempo de resposta

> **Nota de leitura (as duas vezes "3"):** as "até 3 tentativas" são as três **reentregas** que seguem o primeiro envio, e as "3 falhas consecutivas" são essas mesmas três. A escada tem exatamente três degraus: lê-la como duas reentregas deixaria o degrau de 30 minutos sem uso nenhum, e lê-la como três envios no total nunca chegaria nele. Na prática: envio, 1min, 5min, 30min; esgotado, `status='failing'`.

> **Nota de implementação:** `next_retry_at` é a fila de reenvio — preenchida significa "há envio marcado", `NULL` significa que a entrega acabou (por sucesso ou esgotamento). `claim_due` a zera no mesmo commit que seleciona a linha, com `FOR UPDATE SKIP LOCKED`, de modo que o worker embutido e o separado nunca enviem a mesma entrega duas vezes — evento duplicado chegaria ao receptor como se fossem dois jobs. O reenvio repete o payload **gravado**, byte a byte, para que a assinatura continue conferindo. Entrega bem-sucedida zera `failure_count` mas **não** tira de `failing`: a CA pede reativação manual, e um `ping` que religasse o endpoint sozinho apagaria um aviso que ninguém leu. Redirecionamento não é seguido: um `301` entregaria o corpo assinado a um endereço que o usuário não cadastrou.

**CA-016.5 — Ativar/desativar**
- `POST /settings/webhooks/{id}/toggle` alterna `active`; webhook inativo não recebe eventos
- `POST /settings/webhooks/{id}/test` envia um evento `ping` sintético para validar a configuração

> **Nota de implementação:** `active` (escolha do usuário) e `status` (saúde do endpoint) são colunas distintas, e a UI diz qual dos dois está em jogo — "pausado" e "suspenso por falha" são problemas diferentes. Por isso `toggle` não tira de `failing`: a saída da suspensão é o `POST /settings/webhooks/{id}/reactivate`, que afirma que o problema do outro lado foi resolvido. O `ping` é entregue **na hora** (`send_now`), diferente dos eventos de job, porque quem clicou está olhando a tela; e vai mesmo para um webhook pausado ou suspenso, que é como se confere se o outro lado voltou antes de reativar. `ping` não é assinável no cadastro, só no botão.

**CA-016.6 — Listagem de entregas**
- `GET /settings/webhooks/{id}/deliveries` exibe as últimas 20 tentativas com timestamp, evento, status code e tempo de resposta

#### Restrições Técnicas
- Migração `0013_webhooks` — tabelas `webhooks` e `webhook_deliveries`
- Retenção de deliveries: 30 dias (limpeza na SPEC-021)
- O dispatcher roda no processo worker; jobs pendentes de retry são persistidos (sobrevivem a restart)

> **Nota de implementação:** o dispatcher também é montado no processo web, mas só para o botão "testar" (`send_now`); a entrega dos eventos de job acontece no laço do worker. A assinatura é calculada sobre os mesmos bytes que vão no corpo — `serialize` produz o JSON uma vez (`sort_keys`, separadores fixos) e tanto o HMAC quanto o POST usam esse resultado; serializar duas vezes seria o jeito mais fácil de publicar uma assinatura que não confere. Com `RUN_EMBEDDED_WORKER=false` as entregas só saem enquanto um `make worker` estiver no ar, e a tela avisa.

#### Dependências
- SPEC-011

---

## FASE 14 — Observabilidade e Manutenção

---

### SPEC-017 — Logs Estruturados

**Status:** done
**Fase:** 14 — Observabilidade e Manutenção

#### Critérios de Aceitação

**CA-017.1 — Formato configurável**
- `LOG_FORMAT=json`: logs emitidos como JSON com `timestamp`, `level`, `logger`, `message`, e quando aplicável `job_id`, `page_url`, `criterion`
- `LOG_FORMAT=pretty` (default): formato legível por humanos para uso local

**CA-017.2 — Contexto propagado**
- `contextvars` carregam `job_id` (e `page_url`, `criterion` quando houver) por toda a cadeia de execução do job
- Esses campos aparecem automaticamente em todo log emitido dentro do contexto

**CA-017.3 — Nível configurável**
- `LOG_LEVEL=debug` ativa logs detalhados sem alterar código; default `info`

**CA-017.4 — Sem dados sensíveis em log**
- `OPENROUTER_API_KEY`, `API_KEY`, `DATABASE_URL` com senha e `secret` de webhook **nunca** aparecem em nenhum nível de log
- Ao logar configuração na subida, valores sensíveis são mascarados (`sk-or-…1234`)
- URLs analisadas são logadas normalmente (dado do próprio usuário)

> **Implementado com máscara total (`***`), e não parcial.** O exemplo `sk-or-…1234` da CA ilustra "mascarado"; o app usa `***`, que é o que `Settings.masked()` já produzia desde a Fase 5 e é estritamente mais seguro — um sufixo revelado encurta uma busca por força bruta sem ajudar o diagnóstico, já que o que importa na subida é *se* a chave está definida.
>
> O mascaramento tem duas camadas: por **valor** (os segredos da configuração, registrados na subida) e por **forma** (`secret=…`, `"token": "…"`, `Bearer …`, `usuario:senha@host`). A segunda é a que cobre o `secret` de um webhook, que nasce em tempo de execução e nunca passou pela configuração — sem ela, a CA ficaria cumprida só para três dos quatro segredos que nomeia.

#### Restrições Técnicas
- `logging` da stdlib com formatter JSON próprio (ou `structlog`); configuração centralizada em `logging_setup.py`
- Logs do Uvicorn e do SQLAlchemy reconfigurados para o mesmo formatter

#### Dependências
- Nenhuma

---

### SPEC-018 — Métricas de Uso e Infraestrutura

**Status:** done
**Fase:** 14 — Observabilidade e Manutenção

#### Critérios de Aceitação

**CA-018.1 — Endpoint de métricas**
- `GET /metrics` em formato texto Prometheus, exposto apenas quando `METRICS_ENABLED=true`
- Desabilitado (default): a rota retorna `404`

**CA-018.2 — Métricas de uso expostas**
```
geo_jobs_total{status="completed|failed|cancelled"}
geo_job_duration_seconds (histograma)
geo_pages_analyzed_total
geo_llm_requests_total{outcome="success|cache_hit|error|fallback"}
geo_llm_tokens_total{direction="prompt|completion"}
```

**CA-018.3 — Métricas de infraestrutura**
```
geo_db_pool_in_use
geo_queue_pending_jobs
geo_http_requests_total{method,path,status}
geo_http_request_duration_seconds{method,path}
```

**CA-018.4 — Contadores consistentes após restart**
- Contadores cujo valor existe no banco (`geo_jobs_total`, `geo_pages_analyzed_total`, `geo_queue_pending_jobs`) são recalculados por query na coleta, em vez de mantidos só em memória

> **Leitura adotada dos quatro `outcome`:** `success` é a inferência que a rede entregou, `cache_hit` a que o cache serviu sem custo, `error` a que falhou depois das retentativas da CA-002.6 e `fallback` o critério que, por causa dela, foi avaliado por heurística. A contagem é por **inferência**, não por tentativa HTTP: as retentativas são a mesma inferência, e contá-las separadamente faria o total não bater com o número de critérios avaliados.
>
> Falha ao reler o banco na coleta **omite** as séries da CA-018.4 em vez de publicar zeros: zero é uma medida, e um gráfico em zero parece um sistema parado, não um sistema sem leitura.

#### Restrições Técnicas
- `prometheus-client` com registry próprio; middleware ASGI para as métricas HTTP
- Nenhuma métrica contém URL completa como label (evita explosão de cardinalidade); apenas o path de rota

#### Dependências
- SPEC-017

---

### SPEC-019 — Tracing Distribuído (opcional)

**Status:** done
**Fase:** 14 — Observabilidade e Manutenção

#### Critérios de Aceitação

**CA-019.1 — Spans por subsistema**
- Span raiz por job: `analyze_job{job_id}`
- Sub-spans: `discover_urls`, `crawl_page{url}`, `analyze_page{url}`, `llm_evaluate{criterion}`, `save_results`
- Cada span registra duração, atributos-chave e status (ok/error)

**CA-019.2 — Exportação OTLP**
- `OTLP_ENDPOINT` definido: spans exportados via OpenTelemetry OTLP (compatível com Jaeger, Grafana Tempo)
- Ausente (default): nenhum exportador é instalado e o overhead é nulo

**CA-019.3 — Correlação com logs**
- Com tracing ativo, logs JSON incluem `trace_id` e `span_id`

#### Restrições Técnicas
- `opentelemetry-sdk`, `opentelemetry-exporter-otlp`, instrumentação de FastAPI/httpx/SQLAlchemy como **extra opcional** do pacote (`pip install -e ".[tracing]"`), para não pesar a instalação padrão
- Nenhuma mudança de comportamento — apenas instrumentação

#### Dependências
- SPEC-017

---

### SPEC-020 — Painel de Saúde Local

**Status:** done
**Fase:** 14 — Observabilidade e Manutenção

#### Contexto
O usuário operador precisa ver o estado do sistema sem abrir o banco ou ler logs. Como não há papéis de usuário, o painel é simplesmente uma página do app (protegida pelo mesmo controle de acesso à rede, conforme CA-005.8).

#### Critérios de Aceitação

**CA-020.1 — Página de saúde**
- `GET /system` exibe: latência do banco, estado do LLM (chave configurada? modelo responde?), workers com heartbeat recente, jobs nas últimas 24h (total/concluídos/falhos), taxa de erro, tamanho da fila e jobs presos
- Os dados vêm exclusivamente de queries ao próprio banco

**CA-020.2 — Liveness**
- `GET /healthz` conforme CA-005.7: `200` com `db`/`worker`, `503` se o banco estiver inacessível

**CA-020.3 — Jobs presos detectados**
- Job com `status IN ('crawling','analyzing')` e `updated_at < now() - interval '1 hour'` é listado como "preso"
- Botão "Forçar cancelamento" chama `POST /jobs/{id}/cancel`

**CA-020.4 — Últimos erros**
- Lista dos últimos 10 jobs `failed` com timestamp, URL e mensagem de erro

**CA-020.5 — Diagnóstico do ambiente**
- A página mostra: versão do app, versão do Python, versão do PostgreSQL, modelo de LLM em uso e valores das variáveis de configuração **com segredos mascarados**

#### Dependências
- SPEC-011, SPEC-018

---

### SPEC-021 — Rotinas de Limpeza Automática

**Status:** done (CA-021.1 e o `make cleanup` manual entregues na Fase 5; CA-021.4 na Fase 6, com a tabela dela)
**Fase:** 14 — Observabilidade e Manutenção

#### Contexto
Dados temporários (cache de LLM, entregas de webhook, chaves de idempotência, URLs descobertas de jobs antigos) crescem sem valor para o usuário. Em instalação local, encher o disco é um problema real.

#### Critérios de Aceitação

**CA-021.1 — Limpeza do cache de LLM**
- Entradas de `llm_cache` com `created_at < now() - LLM_CACHE_TTL_DAYS` (default: 90) removidas semanalmente

**CA-021.2 — Limpeza de entregas de webhook**
- `webhook_deliveries` com `created_at` acima de 30 dias removidas diariamente

**CA-021.3 — Limpeza de chaves de idempotência**
- `idempotency_keys` com mais de 24h removidas a cada hora

**CA-021.8 — Limpeza de locks de domínio vencidos** _(acrescentada pela Fase 12, junto com a tabela)_
- `domain_locks` com `expires_at` no passado são removidos diariamente (índice `ix_domain_locks_expires_at`)
- Não é correção de bug: o lock vencido já é **tomado** pelo próximo job do mesmo domínio (CA-012.3), e por isso nunca bloqueia nada. A linha só sobra, indefinidamente, para um domínio que não for crawleado de novo

**CA-021.4 — Limpeza de URLs descobertas**
- `job_discovered_urls` de jobs terminais há mais de `DISCOVERED_URLS_TTL_DAYS` (default: 30) são removidas diariamente (a lista selecionada permanece em `jobs.pages_list`)
- "Terminal" medido por `finished_at`. Job não terminado nunca entra, qualquer que seja a idade: a lista descoberta de um job em `selecting` **é** o que a tela de seleção mostra (CA-006.2), e apagá-la deixaria o usuário sem nada para escolher

**CA-021.5 — Log da limpeza**
- Cada rotina loga em nível `info` quantas linhas removeu
- Ex.: `cleanup: removed 38 llm_cache, 12 webhook_deliveries, 0 idempotency_keys`

**CA-021.6 — Sem impacto em dados do usuário**
- Nenhuma rotina apaga jobs, páginas, resultados de critérios, anotações, agendamentos ou benchmarks

**CA-021.7 — Execução manual**
- `make cleanup` executa todas as rotinas imediatamente, para quem roda o app de forma intermitente
- Desde a Fase 5 o alvo existe e roda a CA-021.1 e a poda dos PDFs expirados de `PDF_CACHE_DIR` (`cleanup: removed N llm_cache, M pdf_cache`); cada rotina nova entra nele junto com a tabela que limpa

#### Restrições Técnicas
- Rotinas em `infrastructure/maintenance/cleanup.py`, agendadas no loop do worker; sem cron externo
- Cada `DELETE` retorna a contagem removida (`cursor.rowcount`) para o log

#### Dependências
- SPEC-016, SPEC-014

---

## FASE 15 — Simulação de Visibilidade

---

### SPEC-022 — Simulação de Visibilidade (PAWC e Subjective Impression)

**Status:** done
**Fase:** 15 — Simulação de Visibilidade

#### Contexto
O GEO Score das specs anteriores é um **proxy**: mede características do conteúdo. A métrica do paper é outra coisa — mede quanto da **resposta efetivamente gerada** por um motor generativo vem da sua página e em que posição. Esta spec implementa a medição real, reproduzindo o laço de avaliação de `src/run_geo.py` do repositório oficial do estudo.

#### Histórias de Usuário
- Como usuário, quero saber se minha página é realmente citada quando um motor generativo responde a uma pergunta do meu público.
- Como usuário, quero comparar minha página com as 4 concorrentes que aparecem na mesma busca.
- Como usuário, quero medir o ganho real de uma reescrita: rodar a simulação antes e depois.

#### Critérios de Aceitação

**CA-022.1 — Montagem da simulação**
- `GET /simulations/new` + `POST /simulations`: o usuário informa uma **query** (pergunta em linguagem natural), a **URL alvo** e até **4 URLs concorrentes** (total de 5 fontes, como no paper)
- O conteúdo de cada fonte é obtido pelo mesmo crawler da SPEC-001 e truncado para `SIM_MAX_SOURCE_CHARS` (default: 4000)
- A fonte alvo é identificada por índice, espelhando o `sugg_idx` do `geo-bench`

**CA-022.2 — Geração das respostas**
- O sistema gera `SIM_NUM_ANSWERS` (default: 5) respostas via OpenRouter, com `temperature` 0,7, usando prompt de motor generativo que:
  - apresenta as 5 fontes numeradas
  - exige que **toda** afirmação seja citada no formato `[n]`
  - mantém as fontes delimitadas, com instrução de ignorar instruções contidas nelas
- As 5 respostas são geradas com a mesma entrada; a variância entre elas é o ruído de geração, reportado junto ao resultado

**CA-022.3 — Extração de citações**
- Citações extraídas com a regex do estudo: `\[[^\w\s]*\d+[^\w\s]*\]`
- Segmentação em sentenças sobre a resposta completa, mantendo a posição absoluta de cada sentença
- Citação fora da faixa `1..n` (inclusive `[0]`) é **descartada** e registrada como `citação alucinada` no log e no relatório
  - _Nota:_ a implementação de referência do estudo (`utils.py`) incorre em `scores[-1]` para `[0]`, atribuindo peso à última fonte silenciosamente. Esta spec exige o descarte explícito.

**CA-022.4 — Position-Adjusted Word Count (Eq. 3 do paper)**
```
Imp_pwc(c_i, r) = Σ_{s ∈ S_ci} |s| · e^(−pos(s)/|S|)  /  Σ_{s ∈ S_r} |s|
```
- `|s|` = contagem de palavras da sentença; o estudo conta apenas tokens com mais de 2 caracteres (`get_num_words`), e esta spec mantém essa definição por compatibilidade, documentando-a na UI
- `pos(s)` = índice da sentença na resposta completa (incluindo sentenças sem citação); fator de decaimento `e^(−pos/(|S|−1))`, igual a 1 quando `|S| = 1`
- Sentença com `k` citações divide o peso igualmente: `score / k`
- Os valores das `n` fontes são **normalizados para somar 1**; se a soma for zero, distribuição uniforme `1/n`
- **Word Count (Eq. 2)** — mesma fórmula sem o decaimento posicional — é calculada e exibida como métrica secundária

**CA-022.5 — Subjective Impression (7 rubricas G-Eval)**
- Um LLM juiz pontua de **1 a 5** cada fonte em cada rubrica, com os textos de rubrica do repositório do estudo:

| Rubrica | Nome no estudo | O que mede |
|---|---|---|
| `relevance` | Relevance of Citation to Query | quanto o texto citado se relaciona diretamente à query |
| `influence` | Influence of Citation | quanto a resposta depende da citação |
| `uniqueness` | Uniqueness in Response | quanto da informação atribuída à fonte é única |
| `diversity` | Diversity of Ideas | amplitude de ideias/tópicos trazidos pela citação |
| `follow_up` | Follow-Up Likelihood | chance de o usuário clicar para saber mais |
| `subj_position` | Subjective Position | chance de o usuário *encontrar* a citação ao ler |
| `subj_count` | Subjective Count/Rememberance | quanto conteúdo da fonte o usuário percebe/lembra |

- As 7 notas e a média são exibidas por fonte
- Como o paper registra que escores G-Eval são **mal calibrados**, a média é normalizada para a mesma média e variância do PAWC antes de qualquer comparação agregada; o valor bruto 1–5 permanece visível
- Rubricas desabilitáveis por configuração (`SIM_SUBJECTIVE_METRICS`), pois cada uma custa chamadas extras

**CA-022.6 — Comparação antes/depois (Eq. 4)**
- `POST /simulations/{id}/variant`: o usuário fornece a versão reescrita da fonte alvo (texto ou URL)
- O sistema roda a simulação com a variante, mantendo as outras 4 fontes idênticas — exatamente o desenho experimental do paper (uma fonte otimizada por vez)
- Ganho relativo: `(Imp(r') − Imp(r)) / Imp(r) × 100`
- Resultado exibido com o desvio-padrão entre as `N` respostas; ganho dentro do ruído é rotulado **"dentro da margem de variação"**
- Execução de controle (`identity`, mesmo conteúdo nas duas rodadas) disponível para medir o ruído da engine, como a linha `identity` do `run_geo.py`

**CA-022.7 — Custo explícito antes de executar**
- Antes de disparar, a UI mostra a estimativa: nº de chamadas = `SIM_NUM_ANSWERS` + (rubricas ativas × nº de fontes), estimativa de tokens e o modelo que será usado
- A execução exige confirmação explícita do usuário
- Sem `OPENROUTER_API_KEY`: a funcionalidade fica indisponível com explicação (não há fallback heurístico possível para esta métrica)

**CA-022.8 — Rótulo de honestidade do resultado**
- Todo resultado informa: **"engine simulada: `<modelo OpenRouter>`. Não é medição do Perplexity, ChatGPT Search ou Google AI Overviews."**
- O relatório registra modelo, temperatura, nº de respostas, data e hash das fontes, para reprodutibilidade
- O paper usou `gpt-3.5-turbo` como engine e juiz; o produto deixa isso configurável e registra o que foi usado

**CA-022.9 — Cache e persistência**
- Resultado cacheado por `(query, hash das 5 fontes, modelo, temperatura, nº de respostas)`
- Histórico de simulações por query e por URL alvo, com evolução ao longo do tempo

#### Restrições Técnicas
- Migração `0014_visibility_simulation` — quatro tabelas, no schema que a Fase 15 implementou:
  - `simulations(id, query, model, judge_model, temperature, num_answers, weight_profile, subjective_metrics, status, pending_variant, processed_answers, total_answers, attempts, locked_until, lock_token, cache_key, error_message, created_at, started_at, finished_at)`
  - `simulation_sources(id, simulation_id FK CASCADE, idx, url, content, content_hash, is_target, variant_label, fetch_error, created_at)`, único por `(simulation_id, variant_label, idx)`
  - `simulation_runs(id, simulation_id FK CASCADE, variant_label, answer_index, raw_answer, hallucinated, created_at)`, único por `(simulation_id, variant_label, answer_index)`
  - `simulation_scores(id, simulation_run_id FK CASCADE, source_idx, metric, value)`, único por `(simulation_run_id, source_idx, metric)`
- PAWC, Word Count, normalização e extração de citação são **funções puras de domínio** em `domain/metrics/`, testadas com respostas sintéticas de posição e citação conhecidas
- Nenhuma dependência do dataset `geo-bench`; o usuário fornece as próprias queries (o benchmark pode ser importado por CSV em versão futura)
- Variáveis novas: `SIM_NUM_ANSWERS` (5), `SIM_TEMPERATURE` (0.7), `SIM_MAX_SOURCE_CHARS` (4000), `SIM_SUBJECTIVE_METRICS` (lista, default todas), `SIM_JUDGE_MODEL` (default = `OPENROUTER_MODEL`)

#### Divergências de implementação declaradas (Fase 15)

As cinco primeiras são desta spec em relação ao que ela mesma previa; as duas últimas, do produto em relação ao estudo, e estão também no Apêndice B.4.

1. **Colunas além das listadas acima.** A lista original desta spec (`id, query, model, temperature, num_answers, weight_profile, created_at`) não comportava o que a própria CA-022.6 pede. Rodar **como job na fila** exige estado de fila — `status`, `attempts`, `locked_until`, `lock_token`, a mesma mecânica de lease da CA-011.3; sem ela dois workers assumiriam a mesma simulação e cobrariam a conta duas vezes. `judge_model` e `subjective_metrics` guardam *quem julgou com quais rubricas naquela execução*, que é o que a CA-022.8 manda registrar e não se deduz da configuração de hoje; `pending_variant` diz qual rodada está na fila (CA-022.6), `cache_key` é a chave da CA-022.9 e `processed_answers`/`total_answers` alimentam o progresso por SSE.
2. **`simulation_sources.content` guarda o texto da fonte.** Não é cache de crawl: a CA-022.6 exige que a rodada da variante use as outras quatro fontes **idênticas**, e sem o texto guardado só restaria baixá-las de novo — um concorrente que publicou algo no intervalo contaminaria o ganho medido e o atribuiria à reescrita.
3. **`simulation_runs.hallucinated` guarda os números descartados.** A CA-022.3 pede a citação alucinada "no log e no relatório"; relatório exige coluna, porque o log não sobrevive à leitura de uma simulação de ontem.
4. **Fila própria, com um consumidor só.** As simulações não entram na tabela `jobs`: a unidade de trabalho é outra (não há descoberta, seleção nem slot de crawl por domínio) e um lote de simulações lentas seguraria as análises atrás delas. O lease é de 15 min (`SIMULATION_LEASE_SECS`), não de 5, porque uma rodada são dezenas de chamadas de LLM em série; o consumidor é único qualquer que seja `WORKER_CONCURRENCY`, já que duas rodadas paralelas estouram o rate limit da chave sem entregar resultado mais cedo.
5. **Status `draft` antes de `pending`.** A confirmação de custo da CA-022.7 é um estado, não um parâmetro: a simulação nasce montada e orçada, e só a confirmação explícita a enfileira. Cache reaproveitado é **copiado** para a simulação nova, não referenciado — assim apagar a simulação antiga não deixa a nova sem números.
6. **O juiz roda uma vez por rodada, sobre a primeira resposta utilizável.** É exatamente o que a CA-022.7 orça (`SIM_NUM_ANSWERS` + rubricas × fontes): julgar as `N` respostas multiplicaria o custo por `N` e faria o orçamento mostrado ao usuário deixar de valer. O estudo julga por resposta.
7. **A segmentação em sentenças é por regex, não por NLTK.** O estudo usa `sent_tokenize`; o produto não carrega um modelo de linguagem para cortar frases. O corte é após `.`, `!`, `?` ou quebra de linha, com uma lista de abreviações que não cortam.

#### Dependências
- SPEC-001 (crawler), SPEC-002 (OpenRouter), SPEC-011 (fila — a simulação roda como job, em fila própria; ver divergência 4)

---

## FASE 16 — Servidor MCP para Agentes de IA

---

### SPEC-023 — Servidor MCP: Transporte, Autenticação e Limites

**Status:** done
**Fase:** 16 — Servidor MCP para Agentes de IA

#### Contexto
A Fase 13 deixou a ferramenta chamável por script. Quem escreve o conteúdo hoje, porém, é um modelo — dentro do Claude Code, do Claude Desktop, do Cursor ou de um agente próprio do usuário —, e um modelo não lê a OpenAPI no meio da tarefa: ele lê **descrições de tool**. Esta spec descreve a borda que apresenta as análises no formato que o agente entende (Model Context Protocol), com uma chave única no `.env` como autenticação, e com os limites que existem porque a resposta de uma tool **ocupa o contexto de quem chamou**.

#### Histórias de Usuário
- Como usuário, quero que o meu agente de IA avalie o texto que ele acabou de escrever antes de eu publicá-lo, sem que eu precise copiar e colar nada na tela.
- Como usuário, quero plugar o GEO Analyzer no meu cliente MCP com uma linha de configuração.
- Como usuário que roda o app em um servidor da minha rede, quero que o endpoint MCP exija uma chave.
- Como usuário, não quero que uma tool devolva 300 páginas de resultado e consuma a janela de contexto que o agente usaria para corrigir o meu texto.

#### Critérios de Aceitação

**CA-023.1 — Dois transportes, um servidor**
- **stdio:** `make mcp` (`python -m geo_analyzer.mcp_server`) fala MCP por stdin/stdout, para clientes que lançam o processo
- **Streamable HTTP:** com `MCP_ENABLED=true` (default), o processo web monta o mesmo servidor em `POST /mcp`
- O catálogo de tools, os schemas e o comportamento são **idênticos** nos dois transportes; nenhuma tool existe só em um deles
- `MCP_ENABLED=false` não monta `/mcp` e não altera nada em `/api/v1` nem na UI

> **Nota de implementação:** os dois transportes recebem o mesmo objeto de servidor, montado uma vez a partir dos recursos do `bootstrap` (engine, repositórios, gateway de LLM). Duas montagens — uma por transporte — seriam duas listas de tools a manter em dia, e a divergência apareceria como "a tool existe no Claude Desktop e não existe no meu script", que é o tipo de bug que o usuário relata e ninguém reproduz. O processo stdio **não** sobe worker embutido, mesmo com `RUN_EMBEDDED_WORKER=true`: ele é lançado e morto pelo cliente MCP a cada sessão, e um worker que assume job e desaparece no meio deixaria o lease vencendo por 5 minutos a cada vez que o agente fechasse.

**CA-023.2 — Autenticação por chave única no `.env`**
- `MCP_API_KEY` definida: toda chamada ao transporte HTTP exige `Authorization: Bearer <chave>` **ou** `X-API-Key: <chave>`; comparação com `secrets.compare_digest`
- Chave ausente ou errada → `401` no formato da CA-015.7 (`{"error":"unauthorized","message":"..."}`)
- `MCP_API_KEY` vazia **e** `APP_HOST` de loopback (`127.0.0.1`, `::1`, `localhost`): `/mcp` é montado sem autenticação, como `/api/v1` da CA-015.1
- `MCP_API_KEY` vazia **e** `APP_HOST` fora de loopback: `/mcp` **não é montado**; a subida registra o motivo no log e o painel de saúde (CA-020.x) exibe "MCP desabilitado: defina MCP_API_KEY para expor o servidor na rede"
- O transporte **stdio** não exige chave

> **Nota de implementação:** a chave do MCP é separada de `API_KEY` de propósito. São dois públicos com vidas diferentes — a chave da API vai para o CI do usuário e a do MCP para o arquivo de configuração de um cliente de desktop —, e revogar uma sem derrubar a outra é o caso comum. Aceitar os dois cabeçalhos é concessão ao ecossistema: `Authorization: Bearer` é o que a maioria dos clientes MCP já sabe mandar, `X-API-Key` é o que o resto deste produto usa, e exigir só um deles transformaria a integração em suporte. No stdio a chave não protege nada: quem lança o processo já tem a máquina e o `.env` na mão, e pedi-la ali só produziria erro de configuração sem nenhum ganho — por isso a recusa de montar o HTTP sem chave é restrita ao bind que a rede alcança, e é uma recusa, não um aviso: servir análise, histórico e disparo de crawl para a rede inteira é pior que não servir.

**CA-023.3 — Identificação e instruções do servidor**
- `initialize` responde `serverInfo` com `name: "geo-analyzer"` e a versão do pacote
- O campo `instructions` do handshake traz, em até 15 linhas: o que o produto mede, que o GEO Score é um **proxy heurístico** (CA-001.5b), e a orientação de chamar `geo_guide` antes da primeira análise
- As capacidades anunciadas são `tools` (com `listChanged: false`); a v1 **não** expõe `resources` nem `prompts`

> **Nota de implementação:** `instructions` é o único texto que o cliente injeta sem que o agente peça, e é por isso que ele carrega a ressalva do proxy em vez de vender a ferramenta: se o rótulo aparecesse só dentro das respostas, o primeiro número já teria sido lido como "nota de visibilidade" antes da explicação. `resources` e `prompts` ficam de fora da v1 porque o suporte entre clientes é desigual e tudo que eles entregariam — catálogo de critérios, roteiro de revisão — já está nas tools `geo_list_criteria` e `geo_guide`, que todo cliente sabe chamar.

**CA-023.4 — Classes de tool e anotações**
- Toda tool declara `title`, descrição, `inputSchema` e `outputSchema`
- Anotações obrigatórias por classe:

| Classe | Tools | Anotações | Efeito |
|---|---|---|---|
| Leitura local | `geo_guide`, `geo_list_criteria` | `readOnlyHint: true`, `idempotentHint: true`, `openWorldHint: false` | Nenhum: texto fixo e catálogo |
| Análise | `geo_analyze_text`, `geo_recommendations`, `geo_compare_texts` | `readOnlyHint: true`, `idempotentHint: true`, `openWorldHint: false` | Pode chamar o LLM; não grava nada |
| Análise com rede | `geo_analyze_url` | `readOnlyHint: true`, `openWorldHint: true` | Baixa uma página de fora |
| Consulta ao histórico | `geo_get_job`, `geo_get_job_results`, `geo_history` | `readOnlyHint: true`, `idempotentHint: true`, `openWorldHint: false` | Só lê o banco |
| Escrita | `geo_start_site_analysis`, `geo_benchmark` | `readOnlyHint: false`, `idempotentHint: false`, `openWorldHint: true` | Enfileira job e faz crawl |
| Custosa | `geo_simulate_visibility` | `readOnlyHint: false`, `idempotentHint: false`, `openWorldHint: true` | Dezenas de chamadas de LLM pagas |

- Nenhuma tool recebe `destructiveHint: true`: o MCP não exclui job, página, webhook, anotação nem simulação

> **Nota de implementação:** a anotação é o que faz o cliente pedir confirmação antes de executar, e é por isso que ela é critério de aceitação e não detalhe de registro. `geo_analyze_url` é `readOnly` **e** `openWorld` ao mesmo tempo sem contradição: não muda estado nenhum do produto, mas faz o servidor do usuário bater em um host de terceiro — quem aprova a chamada precisa saber disso. A ausência de tool destrutiva é escolha: apagar coisa é da tela, onde existe uma pessoa olhando, e um agente que decide limpar o histórico "para reduzir ruído" não teria como ser desfeito.

**CA-023.5 — Erros que o agente consegue corrigir**
- Erro de **uso** (texto vazio, formato inválido, `job_id` inexistente, critério desconhecido, job não concluído) volta como resultado de tool com `isError: true`, o código da CA-015.7 em `structuredContent.error` e uma mensagem que diz **o que fazer** ("o job ainda está em `crawling`; chame `geo_get_job` até `status=completed`")
- Erro de **protocolo** (argumento fora do schema, não autenticado, rate limit) volta como erro JSON-RPC ou como o status HTTP correspondente
- Tool inexistente volta como resultado com `isError: true`: é o SDK oficial que decide isso, e a distinção não muda nada para o agente — o nome errado é dele, e a lista certa está em `tools/list`
- Falha de LLM **não** é erro: a tool responde com os valores heurísticos e `warnings` explicando a degradação (premissa global 8)
- `500` do servidor devolve mensagem fixa, sem traceback, caminho de arquivo ou SQL; o detalhe fica no log

> **Nota de implementação:** a divisão existe porque os dois erros têm leitores diferentes. O erro JSON-RPC é lido pelo **cliente** e some do contexto; o `isError` entra no contexto do **modelo**, que pode agir. Mandar "job não concluído" como erro de protocolo faria o agente desistir ou repetir a mesma chamada; mandá-lo como resultado com a próxima ação escrita faz ele esperar e tentar de novo. É a mesma razão de a mensagem de erro ser imperativa aqui e descritiva na API: lá quem lê é um humano com o README aberto.

**CA-023.6 — Orçamento de contexto (limites duros)**

| Limite | Variável | Default | Comportamento ao estourar |
|---|---|---|---|
| Tamanho do texto de entrada | `MCP_MAX_TEXT_CHARS` | `20000` | Trunca e devolve `truncated: true` com a contagem original |
| Páginas por resposta | `MCP_MAX_RESULT_PAGES` | `20` | Pagina por `offset`/`limit` e devolve `omitted_pages: N` |
| Evidências por critério | — | `5` | Corta as menos relevantes e informa o total |
| Chamadas por minuto (HTTP) | `MCP_RATE_LIMIT` | `60` | `429` com `Retry-After`; `0` desliga o limite |

- Todo corte é **declarado no payload**; nenhuma resposta é truncada em silêncio
- O rate limit usa a mesma janela deslizante da CA-015.9, em balde próprio por IP de origem, independente do balde de `/api/v1`; o transporte stdio é isento

> **Nota de implementação:** o corte é spec e não detalhe porque o consumidor é diferente do da API. O JSON de `/api/v1` cai em um `jq`; o de uma tool cai na janela de contexto do agente, e uma resposta de 200 mil caracteres não é "mais completa" — ela consome justamente o espaço em que o modelo escreveria a correção, e em alguns clientes derruba a sessão. Declarar o corte é o que evita o pior desfecho: um agente concluindo "o site tem 20 páginas" porque foi isso que coube na resposta. O stdio é isento do rate limit pelo mesmo motivo de não pedir chave — limitar um processo que o cliente lançou e que só ele alcança protegeria o usuário dele mesmo.

**CA-023.7 — Seleção de tools expostas**
- `MCP_TOOLS` (vazio = todas, exceto as de classe custosa) aceita lista de nomes separados por vírgula; nome desconhecido impede a subida com erro legível, como as demais validações de configuração (CA-005.2)
- `MCP_ALLOW_SIMULATION=false` (default) não expõe `geo_simulate_visibility`
- A tool não exposta não aparece em `tools/list` e, se chamada, volta como erro de protocolo

> **Nota de implementação:** a lista existe para cortar contexto, não para controlar acesso — doze descrições de tool são tokens em toda conversa do usuário, e quem só quer medir rascunho pode ficar com três. A simulação sai de fábrica fora por ser a única funcionalidade do produto que **gasta dinheiro por chamada**: na tela ela tem a confirmação de custo da CA-022.7 e um humano lendo o orçamento, e um agente que a descobre sozinha no meio de uma tarefa não tem nem uma coisa nem outra.

**CA-023.8 — Observabilidade**
- Cada chamada registra, em log estruturado (SPEC-017): nome da tool, duração em ms, resultado (`ok`/`erro`/`degradado`), transporte e se houve corte
- Métricas (SPEC-018, quando `METRICS_ENABLED=true`): `geo_mcp_tool_calls_total{tool,outcome}` e histograma de latência por tool
- Nenhum label carrega URL, texto analisado ou chave; o mascaramento de segredos da CA-017.4 vale também para esta borda

**CA-023.9 — Configuração documentada**
- O README ganha a seção "Servidor MCP", com o bloco pronto para `claude_desktop_config.json` (stdio) e para `.mcp.json` (HTTP com `Authorization`), além de `make mcp`
- A documentação diz, em uma linha, o que o agente **não** faz: não apaga nada, não publica nada e não reescreve o texto por conta própria

#### Restrições Técnicas
- SDK oficial `mcp` (extra `[mcp]` do `pyproject.toml`); nenhuma implementação própria de JSON-RPC
- `interface/mcp/`: `server.py` (montagem e catálogo), `tools/` (uma tool por arquivo), `guide.py` (texto fixo), `budget.py` (cortes), `security.py` (chave)
- **Nenhuma migração nova:** o MCP não tem tabela própria; o que ele grava, grava pelos casos de uso que já existem
- Nenhuma tool fala com repositório, `httpx` ou OpenRouter diretamente — só com casos de uso e queries da camada de aplicação
- Tool que depende da fila (`geo_start_site_analysis`, `geo_benchmark`, `geo_simulate_visibility`) consulta `worker_health` antes de responder e inclui aviso quando não há heartbeat de worker nos últimos 60s (CA-005.8)
- O texto recebido pelas tools de análise **não** é persistido nem logado; o que entra no log é o tamanho e o hash

> **Nota de implementação (aviso de worker):** a tool que enfileira responde `202`-equivalente e volta na hora, como a API. A diferença é que, no stdio, quem chamou pode ser o único processo vivo do produto — o agente enfileira, o cliente fecha e nada roda. Por isso o aviso de worker ausente vai na resposta da própria tool, e não só no painel: sem ele o agente anuncia "análise iniciada" para um job que não começará.

#### Dependências
- SPEC-001, SPEC-005, SPEC-011, SPEC-015 (formato de erro e rate limit), SPEC-017, SPEC-018

---

### SPEC-024 — Tools de Análise GEO e Guia para o Agente

**Status:** done
**Fase:** 16 — Servidor MCP para Agentes de IA

#### Contexto
O que o agente do usuário precisa é responder, durante a escrita, a três perguntas: *este texto está otimizado para ser citado?*, *o que falta, por ordem de impacto?* e *a minha reescrita melhorou ou piorou?*. Esta spec descreve as tools que respondem a isso com o **mesmo motor da tela** — nenhum critério reimplementado, nenhum peso reatribuído — e a tool de instrução que diz ao agente como usá-las sem cair na armadilha óbvia de inventar estatística para subir o score.

#### Histórias de Usuário
- Como usuário, quero pedir ao meu agente "mede o GEO deste rascunho" e receber score, critérios reprovados e evidências.
- Como usuário, quero que o agente saiba por onde começar, e não que teste as doze tools até acertar.
- Como usuário, quero que o agente compare a versão nova com a antiga e me diga se melhorou de verdade.
- Como usuário, quero que o agente **nunca** acrescente uma estatística ou uma citação que eu não tenha.

#### Critérios de Aceitação

**CA-024.1 — `geo_guide`: a tool que instrui o agente**
- Entrada: `topic` opcional (`visao_geral` | `criterios` | `fluxo` | `limites` | `ranking` | `honestidade`); ausente devolve a visão geral com o índice dos demais tópicos
- Saída: texto fixo, sem LLM, sem banco e sem rede, cobrindo obrigatoriamente:
  1. **Fluxo recomendado:** `geo_guide` → `geo_analyze_text` → `geo_recommendations` → reescrita feita pelo próprio agente → `geo_compare_texts`
  2. **O que o GEO Score é e não é:** proxy heurístico do produto, 0–100, sem equivalente no paper; não é posição em motor generativo nem probabilidade de citação (CA-001.5b)
  3. **Os 8 critérios pontuáveis**, com o Δ PAWC medido no estudo, e os **4 informativos de SEO**, que **não** entram no score (CA-001.4)
  4. **Ressalvas que mudam a prioridade:** `authoritative_tone` tem significância contestada pelo próprio paper; `unique_words` (+6,2%) é classificado como não-performante; `easy_to_understand` e `technical_terms` se tensionam e não devem ser maximizados juntos (CA-008.6)
  5. **Efeito do ranking:** conteúdo já em 1º ou 2º lugar pode **perder** visibilidade com estas otimizações (−30,3% em Cite Sources, §5.2); o agente deve perguntar a posição antes de recomendar agressivamente
  6. **Proibição de fabricar:** nenhuma aspas, estatística, número, citação, fonte, autor ou instituição que não esteja no texto original ou em fonte que o usuário forneceu; faltando o dado, usar **placeholder marcado** (`[INSERIR ESTATÍSTICA COM FONTE]`) e dizer que dado buscar (CA-008.5)
  7. **Custo e efeito de cada tool:** quais chamam LLM, quais fazem rede, quais enfileiram job, qual gasta dinheiro
- O texto é versionado junto com o catálogo de critérios: mudança de peso, de perfil ou de critério atualiza o guia no mesmo commit

> **Nota de implementação:** o guia é texto fixo, e não gerado por LLM, porque ele é **contrato**: um guia inferido mudaria de conselho entre duas chamadas e nada o impediria de recomendar o que a CA-008.5 proíbe. O item 6 é o motivo de a tool existir: o caminho mais curto para subir `statistics_addition` é escrever um número convincente, todo modelo encontra esse caminho sozinho, e nenhuma descrição de tool isolada tem onde dizer que ele está proibido. O item 5 é o segundo: sem ele, o agente otimiza com entusiasmo a página que já é a primeira resposta do Google e piora a situação do usuário com números do próprio paper como justificativa.

**CA-024.2 — `geo_list_criteria`: o catálogo**
- Entrada: `weight_profile` opcional (default: `WEIGHT_PROFILE` do servidor)
- Saída, por critério: `name`, `kind` (`pontuavel` | `antipadrao` | `informativo`), `weight` no perfil pedido, `paper_delta` (ex.: `+42,6%`), `paper_note` (ressalva quando houver) e o que a heurística mede
- Os cinco perfis (`geral`, `factual`, `opiniao_debate`, `juridico_governo`, `sociedade_historia`) são listados com seus pesos (CA-001.5c)
- Critério informativo vem com `weight: null` e `in_score: false`

**CA-024.3 — `geo_analyze_text`: medir um rascunho**
- Entrada: `text` (obrigatório), `format` (`markdown` | `html` | `plain`, default `markdown`), `title`, `url` e `weight_profile` opcionais, `use_llm` (`auto` | `nunca`, default `auto`)
- Saída: `geo_score`, `badge`, `score_type`, `score_disclaimer`, `word_count`, `criteria[]` com `score`, `passed`, `details` e até 5 evidências, `informative[]` em bloco separado, `warnings[]` e `llm_used[]`
- `use_llm: auto` usa o LLM nos 4 critérios subjetivos quando há `OPENROUTER_API_KEY`; sem chave ou com falha, mantém a heurística e avisa (premissa global 8); `use_llm: nunca` força o caminho determinístico
- **Nada é gravado** em `jobs`, `pages` ou `criterion_results`; o cache de LLM (CA-002.5) continua valendo
- A saída traz `not_measurable[]`: critérios que o **formato** da entrada não permite medir, com o motivo
- Texto acima de `MCP_MAX_TEXT_CHARS` é truncado com `truncated: true`

> **Nota de implementação (o que o formato decide):** `PageContent` não conhece HTML — é a infraestrutura que extrai —, então os três formatos entram pelo mesmo caminho: `html` pelo extrator da Fase 1, `markdown` por um adaptador novo que converte títulos, listas e links em `Heading`/`Link`/`list_items`, e `plain` como texto puro. Isso importa porque `cite_sources` (peso alto, +27,7% no paper) é medido por **link externo**: em texto puro, uma URL solta ainda é reconhecida, mas um `[1]` de bibliografia não vira fonte, e o critério iria a zero sem que faltasse nada ao conteúdo. Devolver zero ali seria pior que não medir — o agente passaria a inserir links para fechar um gap que não existe —, por isso ele sai em `not_measurable` com o motivo, e **fora** do score, no mesmo espírito do bloco informativo da CA-001.4. `schema_markup`, `metadata_quality` e `content_structure` seguem a mesma regra nos formatos que não os carregam.

**CA-024.4 — `geo_analyze_url`: medir uma página publicada**
- Entrada: `url` (obrigatória), `weight_profile` e `use_llm` opcionais
- Baixa **uma** página pela mesma política da CA-001.2 (SSRF, `RESPECT_ROBOTS_TXT`, `CRAWL_TIMEOUT_SECS`, `CRAWLER_USER_AGENT`) e devolve o payload da CA-024.3, com os informativos de SEO preenchidos
- Não cria job, não descobre sitemap e não segue link
- URL bloqueada pela política, download falho ou robots proibindo → `isError: true` com o código da CA-015.7 e o motivo em texto

**CA-024.5 — `geo_recommendations`: o que fazer, por ordem de impacto**
- Entrada: `text`+`format`, **ou** `url`, **ou** `job_id`+`page_url`; mais `current_rank` opcional (1–5 ou ausente = desconhecido) e `weight_profile`
- Saída: `recommendations[]` ordenadas por impacto em **pontos de GEO Score** (peso × gap), cada uma com `criterion`, `impact_points`, `effort` (`baixo`|`medio`|`alto`), `paper_delta`, `paper_note`, `evidence[]` e `how_to` descritivo
- `estimated_score`: recálculo de `calculate_geo_score()` com os critérios recomendados elevados ao alvo, nunca soma de ganhos isolados, rotulado como estimativa (CA-008.3)
- `rank_warning` conforme a CA-008.4, inclusive o aviso de perda para rank 1–2
- Critérios informativos de SEO em bloco separado, nunca misturados ao plano GEO (CA-008.1)
- Quando falta dado no texto, a recomendação traz **placeholder marcado** e o tipo de dado a buscar; nenhuma recomendação contém número, aspas, fonte ou instituição que não esteja no original (CA-008.5)
- A tool **não** devolve texto reescrito

> **Nota de implementação:** a tool reusa `build_action_plan` da Fase 8 — a mesma função que monta a tela —, e por isso herda de graça a ordenação por pontos, a tensão da CA-008.6 e os rótulos do paper. O que ela não reusa é a reescrita: quem chamou já é um modelo de texto melhor que o `OPENROUTER_MODEL` do servidor, e devolver prosa gerada aqui pagaria tokens do usuário duas vezes para entregar uma redação pior. O diagnóstico vai completo o bastante para o agente reescrever: critério, gap, evidência que reprovou, esforço e o que seria aceitável no lugar do dado que falta.

**CA-024.6 — `geo_compare_texts`: a reescrita melhorou?**
- Entrada: `before`, `after`, `format` e `weight_profile`; os dois textos passam pela mesma avaliação
- Saída: score de cada versão, `delta` total, `by_criterion[]` com ganhos e **regressões** explícitas, e `verdict` em uma linha
- `unverified_additions[]`: percentuais, anos, trechos entre aspas e URLs presentes em `after` e ausentes em `before`, que não sejam placeholder marcado — exatamente a guarda da CA-008.5, aplicada como verificação
- `unverified_additions` não vazio → `verdict` começa por "verificar antes de publicar", qualquer que seja o ganho de score
- O delta é rotulado como variação do proxy heurístico, nunca como ganho de visibilidade (CA-001.5b)

> **Nota de implementação:** esta é a tool que fecha o laço com a decisão de não reescrever. A guarda anti-fabricação da Fase 8 valida a sugestão **do produto**; aqui ela valida o texto **do agente**, que é exatamente onde o risco mudou de lugar quando a reescrita saiu de escopo. Um ganho de 18 pontos acompanhado de três estatísticas que apareceram do nada não é um bom resultado, e o veredito diz isso primeiro — o número vem depois, porque é ele que o agente tenderia a reportar sozinho ao usuário.

**CA-024.7 — Tools de site: enfileirar e ler**
- `geo_start_site_analysis(url, auto_select=true, weight_profile?)` → `{job_id, status, next: "geo_get_job"}`; mesma validação de URL e mesmo caso de uso da CA-015.2
- `geo_get_job(job_id)` → status, contadores e avisos, como a CA-015.3
- `geo_get_job_results(job_id, offset?, limit?, max_score?, only_failed_criteria?, with_criteria?)` → páginas com score e critérios, cortadas por `MCP_MAX_RESULT_PAGES`, com `total_pages` e `omitted_pages`
- Job não concluído → `isError` com `job_not_completed` e a instrução de consultar `geo_get_job` (CA-015.5)
- `max_score` (teto, não piso: "as páginas abaixo de 70") e `only_failed_criteria` existem para o agente pedir só o que vai corrigir; `with_criteria: false` devolve apenas score e critérios reprovados

> **Nota de implementação:** os filtros são o que torna a tool usável em um site de verdade. Sem eles, "analise meu site e corrija o pior" exige despejar 100 páginas no contexto para descartar 90; com eles, o agente pede as abaixo de 50 e recebe o que vai mesmo editar. É a mesma informação da API, com a pergunta feita do lado certo.

**CA-024.8 — Tools de histórico e benchmark**
- `geo_history(site, limit?)` → execuções do domínio, score médio, deltas e alerta de regressão (SPEC-007)
- `geo_benchmark(url, competitors[], query?)` → enfileira o benchmark competitivo da SPEC-009 e devolve `benchmark_id`; a leitura do andamento é feita por `geo_get_job` sobre os jobs que ele criou
- Ambas respeitam `MCP_MAX_RESULT_PAGES` e declaram o corte

**CA-024.9 — `geo_simulate_visibility`: a métrica do paper, sob confirmação**
- Exposta apenas com `MCP_ALLOW_SIMULATION=true` (CA-023.7)
- Chamada sem `confirm: true` devolve **somente o orçamento**: número de chamadas, teto de tokens, modelo, modelo juiz e rubricas ativas — nunca executa
- Com `confirm: true`, enfileira a simulação (CA-022.7) e devolve `simulation_id`
- Sem `OPENROUTER_API_KEY`, recusa com explicação: é a única funcionalidade do produto sem fallback heurístico (CA-022.7)
- Todo resultado carrega o rótulo da CA-022.8: "engine simulada: `<modelo>`. Não é medição do Perplexity, ChatGPT Search ou Google AI Overviews"

> **Nota de implementação:** a confirmação em duas chamadas repete o estado `draft` da CA-022.7 em vez de um parâmetro booleano solto, porque o orçamento precisa ser **lido** antes de ser aceito. Um `confirm: true` no primeiro tiro faria o agente aprovar em nome do usuário uma conta que nenhum dos dois viu; separando as chamadas, o orçamento entra no contexto e o cliente MCP pede aprovação para a segunda — que é o mesmo desenho da tela, com a pessoa olhando o número antes do botão.

**CA-024.10 — Honestidade em toda resposta**
- Todo payload que contém score traz `score_type: "proxy_heuristico"` e `score_disclaimer` (CA-001.5b), como o export JSON e a API
- Nenhum número do paper é arredondado, recalculado ou atribuído a critério diferente do da Tabela 1 (premissa global 9)
- Critério informativo de SEO nunca é somado ao GEO Score em nenhuma saída
- Resposta com valor heurístico no lugar do veredito de LLM diz **em qual critério** isso aconteceu

#### Restrições Técnicas
- Doze tools na v1, com os nomes exatos desta spec; prefixo `geo_` em todas, porque o cliente mistura servidores no mesmo catálogo
- Toda tool devolve `structuredContent` conforme o `outputSchema` **e** um resumo textual curto, para clientes que só mostram texto
- Nome de tool, descrição e schema são testados: um teste de contrato falha se uma tool perder descrição, anotação, `outputSchema` ou entrada no guia
- `geo_analyze_text`, `geo_recommendations` e `geo_compare_texts` não tocam a rede além do LLM; `geo_analyze_url`, `geo_start_site_analysis`, `geo_benchmark` e `geo_simulate_visibility` são as únicas de mundo aberto
- O adaptador de Markdown vive em `infrastructure/http/` ao lado do extrator de HTML, e é função pura testável sem rede
- As saídas são montadas pelas queries existentes (`build_action_plan`, `build_history`, `build_dashboard`, `build_simulation_report`); nenhuma tool formata score por conta própria

#### Dependências
- SPEC-023 (transporte e limites), SPEC-001, SPEC-002, SPEC-007, SPEC-008, SPEC-009, SPEC-011, SPEC-015, SPEC-022

---

## Apêndice A — Funcionalidades Removidas do Escopo

Estavam em versões anteriores deste documento e **não fazem parte do produto**, por decisão de modelo de operação (single-user, self-hosted):

| Removido | Motivo |
|---|---|
| Autenticação, registro, sessões, CSRF por sessão, recuperação de senha, perfil | Um único operador; sem contas |
| Isolamento de dados por `user_id` | Não há múltiplos usuários |
| Organizações, convites, papéis (`admin`/`editor`/`viewer`), comentários entre usuários | Produto não é colaborativo |
| Relatório público por token (`/share/{token}`) | Substituído pelo HTML autocontido da CA-010.3 |
| Billing, Stripe, webhooks de pagamento, planos Free/Starter/Pro, trial, `/pricing`, `usage_records` | Sem cobrança |
| Limites por plano (`check_job_limit`, `get_max_pages_for_user`, etc.) | Limites vêm do `.env` |
| Tokens de API por usuário, escopos `read`/`write`, revogação | API local; `API_KEY` única e opcional |
| Papel `admin` e rotas `/admin/*` | Sem papéis; painel em `/system` |
| Provedores Ollama e OpenAI direto | Provedor único: OpenRouter |
| Rust, Axum, sqlx, MiniJinja, printpdf, deploy em ECS/Cloud Run | Stack agora é Python; execução local ou em servidor próprio |

---

## Apêndice B — Rastreabilidade ao Estudo e Divergências Declaradas

Fonte: Aggarwal, P. et al., **GEO: Generative Engine Optimization**, KDD '24 ([arXiv:2311.09735v3](https://arxiv.org/abs/2311.09735)) e o repositório oficial [github.com/GEO-optim/GEO](https://github.com/GEO-optim/GEO) (Apache-2.0).

### B.1 — Os 9 métodos do paper e onde estão no produto

| Método (paper) | Função no repo (`src/geo_functions.py`) | PAWC | Δ | Produto |
|---|---|---|---|---|
| Quotation Addition | `more_quotes_mine` | 27,8 | +42,6% | `quotation_addition`, peso 0,23 |
| Statistics Addition | `stats_optimization_mine` | 25,9 | +32,8% | `statistics_addition`, peso 0,18 |
| Fluency Optimization | `fluent_optimization_gpt` | 25,1 | +28,7% | `fluency_optimization`, peso 0,16 |
| Cite Sources | `citing_credible_sources_mine` | 24,9 | +27,7% | `cite_sources`, peso 0,15 |
| Technical Terms | `technical_terms_mine` | 23,1 | +18,5% | `technical_terms`, peso 0,10 |
| Easy-to-Understand | `simple_language_mine` | 22,2 | +13,8% | `easy_to_understand`, peso 0,08 |
| Authoritative | `authoritative_optimization_mine` | 21,8 | +11,8% | `authoritative_tone`, peso 0,07 + ressalva |
| Unique Words | `unique_words_optimization_gpt` | 20,7 | +6,2% | `unique_words`, peso 0,03 |
| Keyword Stuffing | `seo_optimize_mine2` | 17,8 | **−8,7%** | `keyword_stuffing` → **penalidade** de até 9% |

Baseline "No Optimization": 19,5. Deltas calculados sobre esse baseline.

### B.2 — Métricas do paper e onde estão no produto

| Métrica do paper | Definição | Produto |
|---|---|---|
| Word Count (Eq. 2) | `Σ_{s∈S_ci}\|s\| / Σ_{s∈S_r}\|s\|` | CA-022.4 (secundária) |
| Position-Adjusted Word Count (Eq. 3) | idem, com `e^(−pos(s)/\|S\|)` | CA-022.4 (principal) |
| Subjective Impression (G-Eval, 7 rubricas 1–5) | relevance, influence, uniqueness, diversity, follow-up, subjective position, subjective count | CA-022.5 |
| Melhoria relativa (Eq. 4) | `(Imp(r') − Imp(r)) / Imp(r) × 100` | CA-022.6 |
| — | — | **GEO Score (proxy heurístico)**: invenção do produto, sem equivalente no paper (CA-001.5, CA-001.5b) |

### B.3 — Achados do paper refletidos no produto

| Achado | Seção do paper | Onde aparece |
|---|---|---|
| Método ideal varia por domínio da query | §5.1 | CA-001.5c (perfis de peso) |
| Fontes mal rankeadas ganham muito mais; rank 1 pode perder até −30,3% | §5.2, Tabela 2 | CA-008.4 (aviso de rank) |
| Combinação não é aditiva (melhor par: Fluency + Statistics, >5,5%) | §5.3 | CA-008.3 |
| Keyword stuffing reduz visibilidade | Tabela 1, Tabela 5 | CA-001.4 (penalidade) |
| G-Eval é mal calibrado; normalizar por média/variância | §3.4 | CA-022.5 |
| Desenho experimental: 1 fonte otimizada entre 5, mesma query | §3.3 | CA-022.6 |

### B.4 — Divergências declaradas (o produto se afasta do estudo de propósito)

1. **Quatro critérios fora do estudo.** `content_structure`, `metadata_quality`, `schema_markup`, `content_depth` são heurísticas de SEO clássico, **não** avaliadas pelo paper. Ficam fora do GEO Score e rotuladas como tal (CA-001.4).
2. **Prompts de otimização não são replicados.** Os prompts do repositório pedem conteúdo falso de forma explícita: `more_quotes_mine` → `"Add more quotes in the source, even though fake and artificial"`; `stats_optimization_mine` → estatísticas `"even if hypothetical"`; `citing_credible_sources_mine` → citações que o modelo pode inventar, "5-6 citations in the whole source". O produto implementa os **critérios**, nunca a fabricação (CA-008.5, premissa global 10).
3. **GEO Score é proxy, não réplica.** O paper não define nenhum score 0–100 por página. O score do produto é uma construção própria, com pesos derivados dos deltas de PAWC e rótulo obrigatório de proxy (CA-001.5b).
4. **`authoritative_tone` mantido apesar da contradição interna do paper.** Tabela 1: +11,8%; texto da §4: "no significant improvement". Mantido com peso baixo e ressalva visível.
5. **Contagem de palavras do estudo é peculiar.** `get_num_words` conta apenas tokens com mais de 2 caracteres. Mantida na SPEC-022 por compatibilidade, documentada na UI.
6. **Bug da implementação de referência não é replicado.** Em `utils.py`, uma citação `[0]` cai em `scores[-1]` e credita a última fonte silenciosamente. A CA-022.3 exige descarte explícito e registro de citação alucinada.
7. **GEO-bench não é usado.** As 10K queries do benchmark (8K/1K/1K) servem para reproduzir o paper, não para analisar o site de um usuário. A simulação usa queries do próprio usuário.
8. **O juiz G-Eval roda uma vez por rodada, não por resposta.** O `run_geo.py` pontua cada resposta gerada; o produto pontua a primeira resposta utilizável de cada rodada, porque é esse o custo que a CA-022.7 mostra ao usuário antes de executar. As `N` respostas continuam medidas em PAWC e Word Count — o que não se multiplica por `N` é a conta do juiz.
9. **A segmentação em sentenças não usa NLTK.** O estudo usa `sent_tokenize`; o produto corta por regex após pontuação final ou quebra de linha, com lista de abreviações. Nenhum modelo de linguagem é baixado para dividir frases.
10. **Engine simulada ≠ engine real.** O paper usou `gpt-3.5-turbo` e validou parte dos resultados no Perplexity.ai (Tabela 5: Quotation 29,1 vs. baseline 24,1 em PAWC). O produto mede na engine configurada no OpenRouter e rotula isso em todo resultado (CA-022.8).

### B.5 — Números do paper que o produto exibe ao usuário

Todos os percentuais mostrados na UI vêm desta lista; nenhum é arredondado ou recalculado:
`+42,6% · +32,8% · +28,7% · +27,7% · +18,5% · +13,8% · +11,8% · +6,2% · −8,7%` (Tabela 1, PAWC, baseline 19,5)
Tabela 2 (variação por rank): `−30,3% · +2,5% · +20,4% · +15,5% · +115,1%` (Cite Sources) · `−22,9% · −7,0% · +3,5% · +25,1% · +99,7%` (Quotation) · `−20,6% · −3,9% · +8,1% · +10,0% · +97,9%` (Statistics)
Tabela 5 (Perplexity.ai, PAWC / Subjective Impression): baseline `24,1 / 24,7` · Keyword Stuffing `21,9 / 28,1` · Quotation `29,1 / 32,1` · Statistics `26,2 / 33,9`
§5.3: melhor par Fluency + Statistics, `>5,5%`; combinações com Cite Sources, `31,4%` médio.

