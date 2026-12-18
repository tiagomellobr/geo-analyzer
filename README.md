# GEO Analyzer

Analisador de conteúdo para **Generative Engine Optimization (GEO)**, baseado no paper
[_GEO: Generative Engine Optimization_](https://arxiv.org/abs/2311.09735) (Aggarwal et al., KDD '24).
Você informa um site; o app descobre as páginas pelo sitemap, você escolhe quais analisar, e ele
baixa cada uma, avalia os critérios do estudo e mostra um GEO Score por página, com exportação em
CSV, JSON e PDF.

Aplicação **self-hosted e single-user**: roda na sua máquina ou no seu servidor.
Sem login, sem contas, sem planos — você instala e roda tudo.

> Plano: [`docs/plan.md`](docs/plan.md) · Especificações: [`docs/specs.md`](docs/specs.md) ·
> Tarefas: [`docs/tasks.md`](docs/tasks.md)

**Sumário:** [Pré-requisitos](#pré-requisitos) · [Instalação com Docker](#instalação-com-docker) ·
[Instalação nativa](#instalação-nativa) · [Configuração](#configuração) ·
[Escolhendo as páginas](#escolhendo-as-páginas) ·
[Simulação de visibilidade](#simulação-de-visibilidade-a-métrica-do-paper) ·
[Rodando em um servidor](#rodando-em-um-servidor) · [Expondo em um servidor](#expondo-em-um-servidor) ·
[API local](#api-local-apiv1) · [Servidor MCP](#servidor-mcp-para-agentes-de-ia) · [Webhooks](#webhooks) ·
[Usando a interface por curl](#usando-a-interface-pela-linha-de-comando-curl) ·
[Health check](#health-check) ·
[Backup e restauração](#backup-e-restauração) · [Atualizando](#atualizando) ·
[Problemas comuns](#problemas-comuns) · [Desenvolvimento](#desenvolvimento)

---

## Pré-requisitos

Escolha **um** dos dois caminhos.

**Caminho Docker** (o mais simples): só **Docker** e **Docker Compose** (v2.24 ou mais novo,
o `docker compose` que vem com o Docker atual). Python e PostgreSQL rodam dentro dos containers.

**Caminho nativo:**

| Ferramenta | Versão | Observação |
|---|---|---|
| Python | 3.12 ou mais novo | Ou o [uv](https://docs.astral.sh/uv/), que baixa o Python 3.12 sozinho |
| PostgreSQL | 16 | Local, num servidor seu, ou em container (`make db-up` sobe um com Docker) |
| git | qualquer | Para baixar o código |
| make | qualquer | Já vem no Linux e no macOS (Xcode Command Line Tools) |
| Docker | opcional | Só se quiser o PostgreSQL em container |

Para usar a análise por IA você precisa de uma chave do [OpenRouter](https://openrouter.ai/keys).
Ela é **opcional**: sem chave o app funciona inteiro, com os critérios subjetivos avaliados por
heurística e sem os resumos de IA.

---

## Instalação com Docker

```bash
git clone <url-do-repositorio> geo-analyzer
cd geo-analyzer
cp .env.example .env          # opcional: coloque OPENROUTER_API_KEY aqui
docker compose up -d
```

Pronto: abra <http://127.0.0.1:8000>.

O que acontece:

- sobem dois serviços, `app` e `postgres`; os dados ficam no volume `pgdata` e sobrevivem a
  `docker compose down` e a reinícios;
- o `app` espera o banco, aplica as migrações (`alembic upgrade head`) e só então inicia o servidor;
- o worker roda **dentro** do `app` (`RUN_EMBEDDED_WORKER=true`), então não há um terceiro serviço;
- as duas portas ficam presas a `127.0.0.1` no host: nada fica acessível pela rede.

Comandos do dia a dia:

```bash
docker compose ps                  # estado; o app aparece "healthy" quando /healthz responde 200
docker compose logs -f app         # logs do app
docker compose down                # para tudo (os dados ficam no volume)
docker compose up -d --build       # recompila a imagem depois de atualizar o código
```

Dentro do compose o `DATABASE_URL` do `.env` é ignorado: o app sempre fala com o serviço `postgres`.
Para trocar a senha do banco, defina `POSTGRES_PASSWORD` no `.env` **antes** do primeiro
`docker compose up` (o PostgreSQL só lê essa variável ao criar o volume). Para publicar o app em
outra porta do host, defina `APP_PUBLISH_PORT` (ex.: `APP_PUBLISH_PORT=8080`).

> O log do app mostra, na subida, o aviso *"App exposto em todas as interfaces sem API_KEY"*.
> Ele é verdadeiro **dentro** do container (o servidor escuta em `0.0.0.0` para o Docker
> conseguir encaminhar a porta), mas o compose só publica a porta em `127.0.0.1` do host.
> Antes de mudar isso, leia [Expondo em um servidor](#expondo-em-um-servidor).

---

## Instalação nativa

```bash
git clone <url-do-repositorio> geo-analyzer
cd geo-analyzer
cp .env.example .env     # 1. configuração
make install             # 2. cria .venv e instala as dependências
make db-up               # 3. (opcional) PostgreSQL 16 via Docker, na porta 5433
make migrate             # 4. cria as tabelas
make dev                 # 5. http://127.0.0.1:8000
```

Passo a passo:

1. **`.env`** — o único valor obrigatório é `DATABASE_URL`. O do exemplo já aponta para o banco
   que o `make db-up` sobe. Se você usa um PostgreSQL seu, crie o banco e ajuste a linha:

   ```bash
   createdb geo_analyzer   # ou: psql -c "CREATE DATABASE geo_analyzer"
   ```

   ```dotenv
   DATABASE_URL=postgresql+asyncpg://USUARIO:SENHA@localhost:5432/geo_analyzer
   ```

   O prefixo `postgresql+asyncpg://` é obrigatório.

2. **`make install`** — com o `uv` instalado, ele baixa o Python 3.12 se precisar. Sem o `uv`, usa
   o `python3` do sistema e para com uma mensagem clara se ele for mais velho que 3.12.

3. **`make db-up`** — só se você não tem PostgreSQL. Sobe o serviço `postgres` do
   `docker-compose.yml` em `127.0.0.1:5433` (porta diferente da padrão para não colidir com um
   PostgreSQL já instalado). `make db-down` para; os dados ficam no volume.

4. **`make migrate`** — primeiro confere se `DATABASE_URL` existe e se o banco responde; se não,
   diz o que está errado (sem mostrar a senha) e para. Depois aplica as migrações. É seguro rodar
   de novo a qualquer momento.

5. **`make dev`** — servidor com recarga automática em `127.0.0.1:8000`, com o worker embutido:
   uma análise criada na interface é processada no mesmo processo, sem nada extra para rodar.

`make help` lista todos os alvos.

---

## Configuração

Toda a configuração vem do `.env` (ou de variáveis de ambiente, que têm precedência). O
[`.env.example`](.env.example) lista **todas** as variáveis, cada uma com comentário e valor
padrão; a tabela completa está na CA-005.6 de [`docs/specs.md`](docs/specs.md). As que você mais
deve querer mexer:

| Variável | Padrão | Para quê |
|---|---|---|
| `DATABASE_URL` | — (obrigatória) | Conexão com o PostgreSQL |
| `OPENROUTER_API_KEY` | vazia | Liga a análise por IA. Vazia = modo heurístico |
| `OPENROUTER_MODEL` | `google/gemini-2.0-flash-001` | Modelo usado. Conferido na subida; se não existir para a sua chave, a IA é desligada com aviso |
| `MAX_PAGES_PER_JOB` | `100` | Páginas **analisadas** por job; a descoberta não tem limite ([escolhendo as páginas](#escolhendo-as-páginas)) |
| `WEIGHT_PROFILE` | `geral` | Perfil de pesos padrão do score |
| `RUN_EMBEDDED_WORKER` | `true` | `true`: o servidor web também processa análises. `false`: rode `make worker` |
| `WORKER_CONCURRENCY` | `2` | Análises simultâneas por processo worker |
| `MAX_JOB_ATTEMPTS` | `3` | Vezes que uma análise pode ser retomada antes de ser marcada como falha |
| `MAX_CONCURRENT_CRAWLS_PER_DOMAIN` | `1` | Análises que podem baixar páginas do **mesmo site** ao mesmo tempo. As demais esperam em "na fila do domínio" ([cancelando e esperando](#cancelando-uma-análise)) |
| `REGRESSION_THRESHOLD` | `5` | Queda em pontos que dispara o alerta 📉 ([acompanhando a evolução](#acompanhando-a-evolução-de-um-site)). `0` desliga |
| `APP_HOST` / `APP_PORT` | `127.0.0.1` / `8000` | Endereço do `make run` |
| `SIM_NUM_ANSWERS` | `5` | Respostas geradas por rodada de [simulação](#simulação-de-visibilidade-a-métrica-do-paper). Cada uma é uma chamada paga |
| `SIM_TEMPERATURE` | `0.7` | Temperatura da engine simulada. `0.7` é o valor do paper; a variação entre as respostas é o ruído reportado |
| `SIM_JUDGE_MODEL` | vazio | Modelo que pontua as 7 rubricas subjetivas. Vazio = o mesmo de `OPENROUTER_MODEL` |
| `API_KEY` | vazia | Chave exigida pela [API `/api/v1`](#api-local-apiv1). Vazia = API sem autenticação (uso em `localhost`) |
| `API_RATE_LIMIT` | `120` | Requisições por minuto, por IP, na API |
| `MCP_API_KEY` | vazia | Chave do [servidor MCP](#servidor-mcp-para-agentes-de-ia) em `/mcp`. Vazia = `/mcp` só sobe em `127.0.0.1` |
| `MCP_ALLOW_SIMULATION` | `false` | `true` deixa o agente disparar a simulação paga |
| `LOG_LEVEL` | `info` | `debug`, `info`, `warning` ou `error` |
| `LOG_FORMAT` | `pretty` | `pretty` (legível) ou `json` (uma linha JSON por evento, para coletores) |
| `METRICS_ENABLED` | `false` | `true` expõe `GET /metrics` no formato Prometheus ([observabilidade](#observabilidade)) |
| `OTLP_ENDPOINT` | vazio | Endpoint OTLP para traces. Vazio = sem tracing e sem nenhum custo |

Variável ausente ou com valor inválido impede a subida, com uma mensagem que nomeia a variável:

```text
Configuracao invalida. Corrija o .env (modelo: .env.example) ou o ambiente:
  - APP_PORT: valor invalido (Input should be a valid integer, unable to parse string as an integer)
```

Na subida, o app registra no log a configuração efetiva, com as chaves e a senha do banco trocadas
por `***`.

O app só grava em dois lugares: o banco e o diretório `PDF_CACHE_DIR` (cache de 10 minutos dos PDFs
exportados; por padrão um subdiretório `geo-analyzer-pdf` do temporário do sistema).

---

## Rodando em um servidor

Em servidor, use `make run` (sem recarga automática, endereço de `APP_HOST`/`APP_PORT`) em vez de
`make dev`. Há duas formas de processar as análises:

**Um processo só** (padrão, `RUN_EMBEDDED_WORKER=true`): `make run` atende a interface e processa
as análises.

**Processos separados** (`RUN_EMBEDDED_WORKER=false`): o servidor web só registra as análises na
fila, e um ou mais workers as processam. Útil para reiniciar a interface sem interromper análises,
ou para ter mais workers.

```bash
make run       # terminal 1: servidor web
make worker    # terminal 2: worker (rode quantos quiser; cada análise vai para um só)
```

Sem nenhum worker vivo — nenhum sinal de vida nos últimos 60 segundos — a interface mostra o aviso
**"Nenhum worker ativo: rode `make worker`"** e as análises esperam na fila. O worker para de forma
limpa com `Ctrl+C` ou `SIGTERM`: termina o que está perto de acabar e devolve para a fila o que não
terminou em 5 segundos, para o próximo worker retomar sem baixar de novo as páginas já analisadas.

**Se um worker morre sem se despedir** — máquina desligada no tacape, processo morto com `kill -9`,
contêiner removido —, a análise que ele estava processando não fica presa. Enquanto trabalha, o
worker renova a cada 30 segundos uma reserva sobre a análise; parando de renovar, a reserva vence em
5 minutos e o próximo worker a retoma de onde parou, sem baixar de novo as páginas já analisadas.
A retomada também acontece na subida, então basta religar o app depois de uma queda.

Cada retomada conta como uma tentativa. Depois de `MAX_JOB_ATTEMPTS` (3 por padrão), a análise é
marcada como **falha**, com a explicação na própria tela — assim um site que derruba o worker não o
derruba para sempre, uma retomada depois da outra.

Exemplo com systemd (ajuste usuário e caminho):

```ini
# /etc/systemd/system/geo-analyzer.service
[Unit]
Description=GEO Analyzer (web)
After=network.target postgresql.service

[Service]
User=geo
WorkingDirectory=/opt/geo-analyzer
ExecStart=/usr/bin/make run
Restart=on-failure

[Install]
WantedBy=multi-user.target
```

Com `RUN_EMBEDDED_WORKER=false`, crie um segundo serviço igual com `ExecStart=/usr/bin/make worker`.
No Docker, o mesmo efeito vem de um serviço extra com `command: ["worker"]` e
`RUN_EMBEDDED_WORKER=false` no serviço `app`.

---

## Expondo em um servidor

> ⚠️ **O GEO Analyzer não tem autenticação.** Não há login: qualquer pessoa que alcance a porta do
> app vê todas as análises, cria novas (que fazem o seu servidor baixar sites e gastam a sua chave
> do OpenRouter) e apaga o que quiser.

Por isso o padrão é escutar só em `127.0.0.1`, e o Docker Compose só publica as portas em
`127.0.0.1`. Se o app precisa ser acessado de outra máquina, **coloque uma proteção na frente**,
escolhendo pelo menos uma:

- **VPN** (WireGuard, Tailscale): o app continua em `127.0.0.1` ou no IP da VPN, invisível para a internet;
- **reverse proxy com Basic Auth** (nginx, Caddy) com HTTPS — exemplos abaixo;
- **firewall** liberando a porta apenas para os seus IPs (ex.: `ufw allow from 203.0.113.10 to any port 8000`).

Defina também `API_KEY` no `.env`. Ela protege a [API `/api/v1`](#api-local-apiv1) — toda
chamada passa a exigir o cabeçalho `X-API-Key` —, mas **não** a interface web: sem uma das
proteções acima, a interface continua aberta.

Defina `MCP_API_KEY` no mesmo `.env` se você usa o [servidor MCP](#servidor-mcp-para-agentes-de-ia).
Sem ela, o `/mcp` **não é montado** quando o bind é alcançável pela rede — o transporte fica fora do
ar em vez de atender sem chave, e o motivo aparece no `/system` e no log da subida.

Se o app subir com `APP_HOST=0.0.0.0` e `API_KEY` vazia, ele registra na subida:

```text
WARNING geo_analyzer.bootstrap: App exposto em todas as interfaces sem API_KEY — proteja o acesso por reverse proxy ou firewall
```

**nginx com Basic Auth** — o app continua em `127.0.0.1:8000`, só o nginx fica exposto:

```bash
sudo htpasswd -c /etc/nginx/geo-analyzer.htpasswd voce   # pacote apache2-utils
```

```nginx
server {
    listen 443 ssl;
    server_name geo.seudominio.com;
    # ssl_certificate / ssl_certificate_key: use o certbot

    auth_basic           "GEO Analyzer";
    auth_basic_user_file /etc/nginx/geo-analyzer.htpasswd;

    location / {
        proxy_pass         http://127.0.0.1:8000;
        proxy_set_header   Host $host;
        proxy_set_header   X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_set_header   X-Forwarded-Proto $scheme;
        # progresso ao vivo (Server-Sent Events): sem buffer e sem timeout curto
        proxy_buffering    off;
        proxy_read_timeout 1h;
    }
}
```

**Caddy** (HTTPS automático):

```bash
caddy hash-password   # gera o hash da senha
```

```caddyfile
geo.seudominio.com {
    basic_auth {
        voce <hash-gerado-acima>
    }
    reverse_proxy 127.0.0.1:8000 {
        flush_interval -1
    }
}
```

Deixe o `/healthz` acessível ao seu monitoramento pela rede interna ou pela VPN; ele não exibe
dado de análise nenhum.

---

## Escolhendo as páginas

A descoberta e a análise são etapas separadas. Depois de ler o sitemap, o app **para** e mostra
todas as URLs que encontrou para você marcar quais analisar:

```
na fila → descobrindo → selecionando → baixando → analisando → pronto
                              ↑
                     você escolhe aqui
```

A descoberta não tem limite: se o sitemap tem 5.000 URLs, as 5.000 são listadas. O limite é de
**análise** — `MAX_PAGES_PER_JOB` (default: 100). Na tela de seleção:

- um badge mostra o limite e um contador, quantas você já marcou;
- cabendo tudo no limite, tudo vem marcado e um clique basta; passando dele, nada vem marcado e a
  escolha é sua;
- atingido o limite, as caixas ainda vazias ficam desabilitadas — desmarcar uma libera a vaga;
- o campo de busca filtra por trecho da URL (ex.: `/blog`), e "Selecionar tudo" marca o que cabe
  entre as URLs visíveis.

### Faltou alguma página? Adicione à mão

Muitos sites publicam um `sitemap.xml` incompleto, que não lista tudo. Na tela de seleção há a
caixa **"Faltou alguma página? Adicionar URLs manualmente"**: cole uma URL por linha (ou só o
caminho, como `/blog/post`) e elas entram na lista, selecionáveis como qualquer descoberta.

A URL colada passa pelas mesmas checagens da descoberta, porque é o mesmo crawler que vai baixá-la:
precisa ser do site analisado (`www.` e subdomínios valem), resolver para um endereço público e ser
permitida pelo `robots.txt` do site. O que não passa volta na tela com o motivo, e o que passou
continua na lista.

Marcando **"Analisar automaticamente, sem escolher as páginas"** no formulário inicial, o app pula
essa tela e analisa as primeiras `MAX_PAGES_PER_JOB` URLs na ordem de descoberta. É o modo para
scripts e para quando você só quer um retrato rápido do site.

A análise só começa depois do envio da seleção, então um job pode ficar em `selecting`
indefinidamente — ele aparece na lista da página inicial como "aguardando seleção de páginas",
com link para a tela de escolha.

### Removendo páginas depois da análise

Nem tudo que entrou no relatório interessa: página de login, carrinho, política de privacidade, ou
a mesma página listada duas vezes com parâmetros diferentes. Enquanto elas estão ali, puxam a média
do site para baixo e ocupam vaga no "top 5 oportunidades".

No resultado da análise, cada linha da tabela de páginas tem uma caixa de seleção. Marque quantas
quiser (a caixa do cabeçalho marca a tela inteira) e clique em **Remover selecionadas (n)** — vai
tudo em um envio só, com uma confirmação só.

A remoção é **definitiva**: saem as páginas, os scores por critério, as anotações, as sugestões de
reescrita e o status das recomendações delas. Só uma nova análise as traz de volta.

Depois de remover, a análise é refeita sobre o que sobrou: média, contadores, top 5, comparação,
exports, relatório e o **alerta de regressão** passam a considerar só as páginas restantes — se a
queda contra a execução anterior deixou de alcançar `REGRESSION_THRESHOLD`, o alerta some. As
páginas que ficaram **não** são baixadas de novo: o score de uma página não depende das outras, e
refazer o crawl gastaria rede e crédito de IA para chegar ao mesmo número. O PDF em cache é
descartado na hora, para não continuar mostrando o que saiu.

A remoção só aparece com a análise **terminada**: enquanto ela roda, os contadores são do worker e
remover disputaria a escrita com ele.

---

## Acompanhando a evolução de um site

Uma análise diz como o site está; duas dizem para onde ele foi. O botão **📈 histórico**, na lista
da página inicial e no resultado, abre `/history?url=<site>` com as 100 execuções mais recentes
daquele domínio: data, GEO Score médio, perfil de peso, a variação em relação à execução anterior e
uma sparkline das duas pontas. Execução em andamento ou que falhou aparece na tabela sem score — e
sem quebrar a sequência de variações: a próxima compara com a última **concluída**.

Score de perfis de peso diferentes não se compara — os pesos dos critérios mudam, e o mesmo
conteúdo pontua diferente em `geral` e em `factual`. Por isso o histórico avisa quando a série
mistura perfis, a comparação mostra o perfil dos dois lados, e o botão **Analisar agora** do
histórico repete o perfil da última execução em vez de voltar ao default.

O botão **↔ Comparar**, no resultado, abre a comparação com a execução concluída imediatamente
anterior do mesmo site: as 5 páginas que mais melhoraram, as 5 que mais regrediram e a tabela
completa por URL. Entre duas execuções o site muda, então cada página vem rotulada — *alterada*
(está nas duas), *nova*, *removida* ou *sem medida* (está nas duas, mas o download falhou em uma).
A última categoria existe de propósito: um timeout não é queda de qualidade e não deve aparecer no
topo das regressões.

Quando o score médio cai **5 pontos ou mais** (`REGRESSION_THRESHOLD`) em relação à execução
anterior, o resultado abre com um banner 📉 e link direto para a comparação. O aviso é gravado no
job no momento em que a análise termina, então continua lá mesmo que a execução anterior seja
excluída depois. Trocar o perfil de peso entre duas execuções **não** levanta o alerta: a queda
seria da régua, não do site. Para desligar o alerta, use `REGRESSION_THRESHOLD=0`.

---

## Reanálises agendadas

O link **Agendamentos**, no topo de qualquer página, abre `/schedules`. Um agendamento por site,
com periodicidade **diária**, **semanal** ou **mensal** (mês de calendário, não 30 dias). A primeira
execução fica um período à frente — agendar não é pedir uma análise agora; para isso há o
formulário da página inicial.

O agendamento roda em modo automático: o app escolhe as páginas sozinho, sem passar pela tela de
seleção. Na tabela você vê a próxima e a última execução, pausa, retoma ou exclui. Pausar não perde
o agendamento, e retomar **não** dispara uma análise imediata, mesmo que o horário tenha vencido
durante a pausa.

Quem dispara é o worker, que verifica os agendamentos a cada 5 minutos — e também ao subir. Isso
importa em duas situações:

- **com `RUN_EMBEDDED_WORKER=false`**, os agendamentos só rodam enquanto um `make worker` estiver no
  ar; a tela avisa;
- **se o app ficou desligado** e o horário passou, a reanálise roda **uma vez** quando ele volta,
  não uma vez por horário perdido. O próximo horário é contado do momento do disparo.

Excluir um agendamento não mexe nas análises que ele já criou.

---

## Plano de ação

O detalhe de uma página (clique nela no resultado) traz, além dos scores por critério, o **plano de
ação**: o que mudar, em que ordem e quanto cada mudança devolve.

A ordem é o impacto estimado no GEO Score — `peso do critério × (100 − score)` —, medido em
**pontos de score**, não em rótulos de prioridade. Cada recomendação mostra o esforço estimado
(baixo, médio ou alto), o Δ PAWC que o estudo mediu para aquele método e, quando existe, a ressalva
da própria fonte: `authoritative_tone` carrega a contradição do paper (+11,8%, mas "no significant
improvement" na §4) e `unique_words` vem marcado como de baixo retorno.

O *keyword stuffing* aparece na mesma lista como recomendação de **remoção**, nunca de adição — é a
única técnica medida que reduziu a visibilidade. O impacto dele é o que a penalidade devolve ao
score quando a repetição sai.

Acima da lista fica o **score estimado**: o GEO Score recalculado com os critérios recomendados no
alvo. É recálculo, não soma de ganhos — e é estimativa, não previsão de visibilidade: a §5.3 do
estudo mostra que combinar métodos não é aditivo. Os critérios de SEO clássico ficam em bloco
separado e rotulado, fora do score e fora do plano.

**Facilidade de leitura e densidade técnica não são recomendadas juntas.** Quando as duas estão
baixas, o plano escolhe a de maior peso no perfil ativo e apresenta a outra como alternativa, com o
trade-off explicado: simplificar ao máximo e tecnificar ao máximo são exigências opostas sobre o
mesmo parágrafo.

### Posição no ranking

O seletor **Posição desta página no ranking** calibra um aviso vindo da §5.2 do estudo, onde o
efeito das otimizações muda de sinal conforme a posição da fonte:

- **1º ou 2º lugar:** aviso de perda potencial — nessa faixa as mesmas técnicas reduziram a
  visibilidade em até 30,3% (Cite Sources), 22,9% (Quotation Addition) e 20,6% (Statistics Addition);
- **4º ou 5º lugar:** ganho esperado — +115,1%, +99,7% e +97,9% para fontes em 5º;
- **desconhecido** (default): a tabela completa, sem recomendação de faixa.

O aviso é informativo: ele nunca oculta nem desativa recomendação alguma.

### Sugestões de reescrita

O botão **Gerar sugestões dos críticos** reescreve os trechos dos 3 critérios de maior impacto da
página, em modo antes/depois. Cada recomendação do plano tem também o seu próprio botão **Gerar
sugestão deste critério**, para pedir um critério por vez — inclusive os que não entram no lote —
sem gastar tokens com o resto. Gerar um critério preserva as sugestões dos outros; o lote substitui
a rodada inteira.

A geração é sob demanda — nunca junto da análise — para não gastar tokens de quem não pediu; sem
`OPENROUTER_API_KEY` o botão aparece desabilitado com o motivo. Página que falhou no download não
tem plano de ação nem reescrita: sem análise não há critério, e um plano ali seria chute.

**As sugestões nunca inventam dados.** O prompt proíbe criar estatística, número, ano, citação,
autor, instituição ou URL que não esteja na página, e manda deixar um placeholder marcado no lugar
— `[INSERIR ESTATÍSTICA COM FONTE]` — dizendo que dado buscar. Depois da geração, uma validação
automática recusa qualquer sugestão com percentual, ano, texto entre aspas ou URL que não exista no
conteúdo original e não esteja marcado. Na recusa o app pede **uma** reescrita nova com o aviso
reforçado; se ela voltar inventando de novo, a sugestão é descartada e você é avisado. Nada
fabricado chega a ser gravado.

Isso é uma divergência deliberada do estudo: os prompts do repositório oficial pedem fabricação
explícita ("even though fake and artificial", "even if hypothetical"). O GEO Analyzer implementa os
**critérios** do paper, não os prompts dele.

Gerar de novo substitui as sugestões anteriores da página: a tela mostra sempre a rodada vigente.

---

## Benchmark competitivo

O link **🏆 Benchmark**, no resultado de qualquer análise, abre `/benchmarks/new` com o seu site já
preenchido como referência; **Benchmarks**, no topo de qualquer página, lista todos os que existem.

**Site que você já analisou entra sem nova análise.** As duas telas — a de criar e a do próprio
benchmark — listam os sites com execução concluída como botões que preenchem o campo da URL, e o
benchmark reaproveita a execução mais recente de cada um: montar a comparação a partir do que já foi
analisado não dispara crawl nenhum. Vale igual para a referência e para os concorrentes.

Endereço ainda não analisado entra com uma análise em segundo plano, que escolhe as páginas sozinha
— enquanto ela roda, o card dele mostra o estado atual com link para a tela de progresso, e a página
se atualiza a cada 5 segundos.

Quando o conteúdo mudou desde a última execução, marque **Analisar de novo mesmo que o site já
tenha análise concluída**: aí a análise é refeita mesmo havendo uma. Como a análise reaproveitada
pode ser antiga, cada card mostra a data em que ela terminou — e o PDF, a coluna `Analisado em`.

A comparação é **critério a critério**, com a nota de 0 a 100 que cada site tirou em cada um dos 8
critérios do estudo, e a coluna **Gap** = melhor concorrente − referência, ordenada pelo maior gap.
Daí saem dois blocos de leitura:

- **⚠️ Oportunidades de Melhoria** — critérios em que o melhor concorrente lidera por mais de 10
  pontos, cada um com a ação específica sugerida e o esforço estimado;
- **✅ Suas Vantagens** — critérios em que você lidera com nota 55 ou mais (empate não conta).

O `keyword stuffing` fica num bloco separado, em severidade média: ele é o único método do estudo
que **reduziu** a visibilidade, e ali menor é melhor — misturá-lo à tabela faria a mesma coluna
significar duas coisas opostas.

Duas regras valem a pena saber:

- **só análise concluída entra na conta.** Concorrente com job em andamento, que falhou ou que teve
  o job excluído aparece como "sem medição", e não como nota zero: ele não é um concorrente ruim, é
  um concorrente desconhecido. Páginas que não baixaram ficam fora da média de cada critério;
- **a nota de um critério não depende do perfil de peso**, então a tabela é comparável mesmo entre
  análises de perfis diferentes. O GEO Score médio de cada card *depende*, e a tela avisa quando os
  perfis divergem. Por isso uma análise nova de concorrente roda no perfil da referência; uma
  análise reaproveitada mantém o perfil com que rodou, porque reescrevê-lo mentiria sobre como
  aqueles números foram calculados.

**Exportar PDF** gera o relatório com capa, tabela comparativa e análise de gaps. Ele é gerado na
hora, sem cache: o conteúdo muda a cada concorrente adicionado e a cada análise que termina.

Excluir o benchmark leva os concorrentes junto, mas **não** apaga as análises: os jobs continuam na
lista da página inicial. O inverso também vale — excluir uma análise não apaga o benchmark, que só
fica sem os números daquele lado até o site ser analisado de novo.

---

## Simulação de visibilidade (a métrica do paper)

O GEO Score é um **proxy**: ele mede características do seu conteúdo. A métrica do estudo é outra
coisa — mede quanto da **resposta que um motor generativo realmente produziu** veio da sua página, e
em que posição. É isso que a simulação faz.

**Simulações**, no topo de qualquer página, abre o histórico; **Nova simulação** monta uma:

1. **A pergunta** que o seu público faria a um motor generativo ("qual o melhor plano de saúde para
   autônomos?"), em linguagem natural.
2. **A sua URL** (a fonte alvo) e **até 4 concorrentes** — cinco fontes no total, que é o desenho
   experimental do paper. As URLs passam pela mesma política de segurança das análises.
3. **O custo, antes de executar.** A tela mostra o número de chamadas (`SIM_NUM_ANSWERS` + rubricas ×
   fontes), o teto de tokens e qual modelo vai responder. Nada dispara sem você marcar a confirmação:
   uma simulação de algumas dezenas de chamadas não pode sair de um clique errado.

A simulação roda na fila, como as análises, com progresso em tempo real. O app baixa as cinco fontes
(truncadas em `SIM_MAX_SOURCE_CHARS`), pede `SIM_NUM_ANSWERS` respostas à engine citando `[n]` em
toda afirmação, e sobre cada resposta calcula:

- **PAWC (Position-Adjusted Word Count)** — a métrica principal (Eq. 3 do paper): a fração de
  palavras da resposta atribuída a cada fonte, descontada pela posição em que a citação aparece. Uma
  citação na primeira frase vale mais que a mesma citação na última;
- **Word Count** (Eq. 2) — a mesma fração, sem o desconto de posição, como métrica secundária;
- **Subjective Impression** — as 7 rubricas G-Eval do estudo (relevância, influência, unicidade,
  diversidade, clique, posição e quantidade percebidas), de 1 a 5 por fonte. Você desliga as que não
  quiser pagar em `SIM_SUBJECTIVE_METRICS`. A média aparece crua (1–5) e, quando há **3 ou mais
  fontes julgadas**, também calibrada para a escala da participação — o próprio paper registra que
  escores G-Eval são mal calibrados. Com menos de 3 fontes a coluna calibrada não é exibida: ali ela
  reproduziria a participação por construção, e pareceria uma confirmação que não houve.

Cada resultado traz a **média e o desvio-padrão** entre as respostas: a mesma pergunta com as mesmas
fontes não gera a mesma resposta duas vezes, e essa variação é o ruído da engine.

> A contagem de palavras é a do estudo: só tokens com **mais de 2 caracteres** entram. É uma
> peculiaridade da implementação de referência, mantida para que os números sejam comparáveis com os
> do paper.

**Medindo uma reescrita.** No resultado, o bloco de comparação aceita o texto reescrito da sua
página (ou a URL da versão nova) e roda tudo de novo mantendo as **outras quatro fontes idênticas** —
exatamente como o paper, que otimiza uma fonte por vez. O ganho sai pela Eq. 4
(`(depois − antes) / antes × 100`), ao lado do ruído. **Ganho menor que o ruído é rotulado "dentro da
margem de variação"**, em vez de ser apresentado como resultado. Ao lado da comparação há a ação
**Rodar controle**, que repete o conteúdo atual sem trocar nada e mede o ruído diretamente — é a
linha `identity` do repositório do estudo.

**Honestidade do resultado.** Todo resultado diz, com todas as letras: *engine simulada: `<modelo>`.
Não é medição do Perplexity, ChatGPT Search ou Google AI Overviews.* O relatório guarda modelo,
temperatura, nº de respostas, data e o hash de cada fonte, para você poder reproduzir a medição.
Citação a uma fonte que não existe (um `[7]` com cinco fontes, ou um `[0]`) é **descartada** e
contada como citação alucinada no relatório — o produto não a credita a ninguém.

Simulações idênticas — mesma pergunta, mesmo conteúdo das fontes, mesmo modelo, mesma temperatura e
mesmo número de respostas — reaproveitam o resultado já medido em vez de pagar de novo. O histórico
filtra por pergunta e por URL alvo, para acompanhar a evolução da mesma página ao longo do tempo.

> **Sem `OPENROUTER_API_KEY` a simulação fica indisponível, com a explicação na tela.** É a única
> funcionalidade do app sem fallback heurístico: não existe como medir a resposta de um motor
> generativo sem chamar um.

---

## Anotações, status e relatório

O que esta parte guarda é **o seu trabalho sobre a análise**, não a análise.

No detalhe de qualquer página há um bloco **Anotações**: texto livre, com data e hora, em ordem
cronológica — serve para lembrar do contexto na próxima vez ("o cliente não quer mudar este título",
"o servidor deles bloqueia nosso IP"). O link no fim do bloco abre a tela só das anotações daquela
página. As anotações **somem junto com a análise**: elas comentam aquelas páginas, e sem elas não têm
a que se referir. Cada anotação vai até 4000 caracteres — acima disso o app recusa e avisa, em vez
de cortar o texto em silêncio.

Cada recomendação do plano de ação tem um status — **pendente**, **em andamento** ou **concluída** —
que fica gravado por página e critério e sobrevive a recarregamentos. Recomendação em que ninguém
mexeu está pendente: não é preciso marcar nada para começar. O resultado da análise mostra a
contagem das recomendações **marcadas**, e diz isso com todas as letras: contar as pendentes exigiria
recalcular o plano de todas as páginas, e quem faz essa conta completa é o relatório.

**📄 Relatório**, no resultado de qualquer análise, abre o relatório completo em uma página só:
resumo, tabela de páginas, recomendações priorizadas com o status de cada uma, e as anotações.
**Baixar HTML autocontido** devolve esse mesmo documento como arquivo: CSS embutido, sem CDN e sem
JavaScript, para arquivar ou mandar por e-mail. Ele abre sem internet e não aponta de volta para este
servidor — quem o lê não tem acesso a ele.

> Não existe link público nem token de compartilhamento. O compartilhamento é por arquivo, não por
> endereço deste app, que não tem autenticação nenhuma.

**Atividades**, no topo de qualquer página, lista as últimas 200 ações: análise criada e excluída,
exportação, mudança de status, agendamento criado ou excluído e
[simulação](#simulação-de-visibilidade-a-métrica-do-paper) criada ou excluída — cada uma uma linha só. Reenviar o
mesmo status que já estava lá não entra: a lista guarda o que mudou, não cada clique. O registro de
exclusão sobrevive ao job que ele descreve (é justamente o que ele existe para guardar) e guarda a
URL do site, lida antes de apagar. Não há coluna de autor: a instalação é de uso próprio.

---

## Cancelando uma análise

A tela de progresso tem um botão **Cancelar** enquanto a análise está rodando. O cancelamento não
é um "parar agora": o worker — que pode ser outro processo, em outra máquina — lê a marca antes de
baixar a próxima página e para ali. Na prática isso leva o tempo de uma página.

O que já foi analisado **fica**: a análise aparece com o selo cinza "Cancelado" e o resultado
mostra as páginas que deu tempo de avaliar, com as anotações e os status que você tiver posto
nelas. Análise cancelada não pode ser retomada; para continuar, crie outra (as páginas baixadas
de novo serão as mesmas, então o custo é o tempo do crawl).

**Um site de cada vez.** Duas análises do mesmo site não baixam páginas ao mesmo tempo: a segunda
espera, com o status "na fila do domínio" e a mensagem "Aguardando slot de crawl para
`<domínio>`..." na tela de progresso, e entra sozinha assim que a primeira terminar. É o que evita
que o seu próprio servidor leve dois crawls simultâneos e passe a responder 429. Para permitir
mais de uma, aumente `MAX_CONCURRENT_CRAWLS_PER_DOMAIN` — sites diferentes nunca esperam um pelo
outro.

**Clique duas vezes e nada acontece duas vezes.** Enviar o mesmo site de novo enquanto a análise
está em andamento (duplo clique, F5, voltar e reenviar) não cria uma segunda: o app leva você para
a que já existe, com o aviso "Uma análise recente já está em andamento para esse site.". Depois que
ela termina, reanalisar volta a valer normalmente.

---

## API local (`/api/v1`)

Para automação — um passo de CI/CD, o script de publicação do CMS, um cron seu — use a API REST.
Ela responde JSON, está documentada em **<http://127.0.0.1:8000/api/docs>** (Swagger, com o schema
de cada campo) e o contrato bruto está em `/api/openapi.json`. Toda resposta traz o cabeçalho
`X-API-Version: 1`.

**Chave de acesso.** Com `API_KEY` vazia (o default) a API responde sem autenticação — é o uso em
`localhost`. Definindo `API_KEY`, toda chamada exige o cabeçalho `X-API-Key`; chave errada ou
ausente devolve `401`. **Defina a chave se você expõe o app na rede** (veja
[Expondo em um servidor](#expondo-em-um-servidor)). A interface web continua aberta: a chave
protege a API, não a tela.

**Limite de uso.** `API_RATE_LIMIT` (120 por padrão) requisições por minuto, por IP, em janela
deslizante. Excedido, a resposta é `429` com `Retry-After`.

**Erros.** Sempre no mesmo formato, com o status coerente:

```json
{"error": "job_not_completed", "message": "job esta em 'analyzing'; o resultado so existe quando ele conclui"}
```

| Status | `error` | Quando |
|---|---|---|
| `400` | `invalid_request` | corpo ou query inválidos, URL bloqueada pela política de SSRF |
| `401` | `unauthorized` | `X-API-Key` ausente ou errada |
| `404` | `not_found` | nenhum job com aquele id |
| `409` | `job_not_completed` | pediu o resultado de um job que ainda não concluiu |
| `429` | `rate_limited` | passou de `API_RATE_LIMIT` no último minuto |

```bash
APP=http://127.0.0.1:8000
# com API_KEY definida, acrescente a toda chamada:  -H "X-API-Key: $GEO_API_KEY"

# cria uma análise (202). auto_select=true analisa sozinho; false para na seleção de páginas
JOB=$(curl -s -X POST "$APP/api/v1/jobs" \
        -H 'Content-Type: application/json' \
        -d '{"url":"https://exemplo.com","auto_select":true}' \
      | python3 -c 'import json,sys; print(json.load(sys.stdin)["job_id"])')
echo "$JOB"

# consulta o estado (200) — status, contadores, avisos
curl -s "$APP/api/v1/jobs/$JOB"

# lista as análises, com filtros e paginação (limit máximo 100; acima disso é truncado)
curl -s "$APP/api/v1/jobs?site=exemplo.com&status=completed&limit=10&offset=0"

# resultado completo: páginas, GEO Score e os 13 critérios de cada uma
# 409 enquanto o job não concluir
curl -s "$APP/api/v1/jobs/$JOB/results"

# cancela uma análise em andamento (200); job já terminado devolve 400
curl -s -X POST "$APP/api/v1/jobs/$JOB/cancel"
```

**Retry sem criar análise em duplicidade.** Mande `Idempotency-Key`: a repetição da mesma chave
nas próximas 24 h devolve `200` com o job original e o cabeçalho `Idempotency-Replayed: true`, em
vez de criar outro. É o que torna seguro um `retry` automático no pipeline.

```bash
curl -si -X POST "$APP/api/v1/jobs" \
     -H 'Content-Type: application/json' \
     -H "Idempotency-Key: deploy-$GIT_SHA" \
     -d '{"url":"https://exemplo.com"}' | head -1
# 1a vez: HTTP/1.1 202 Accepted
# 2a vez: HTTP/1.1 200 OK   +   Idempotency-Replayed: true
```

Sem a chave, duas chamadas criam duas análises — a deduplicação de 5 minutos é do formulário da
tela (clique duplo), e um script que pede duas análises de propósito recebe duas.

---

## Servidor MCP (para agentes de IA)

A API REST é para um script que você escreve. O **servidor MCP** é para o assistente que já está
aberto na sua frente: com ele configurado, você pede "mede esse rascunho antes de eu publicar" e o
agente chama o GEO Analyzer, recebe o score, os critérios reprovados e o plano de ação — sem copiar
texto de uma janela para outra, e sem inventar número, porque quem pontua é o produto.

São **12 tools**, as mesmas em qualquer cliente:

| Tool | O que faz | Custo |
|---|---|---|
| `geo_guide` | Explica fluxo, critérios, limites e o que não afirmar. **É a primeira chamada.** | nada |
| `geo_list_criteria` | Os critérios e os pesos do perfil escolhido | nada |
| `geo_analyze_text` | Pontua um rascunho (Markdown, HTML ou texto puro), sem publicar nada | até 4 chamadas de IA |
| `geo_analyze_url` | Pontua uma página já publicada | 1 download + até 4 chamadas de IA |
| `geo_recommendations` | O plano de ação priorizado por impacto | o mesmo da análise |
| `geo_compare_texts` | Antes × depois, com delta por critério e fatos não verificáveis | o dobro da análise |
| `geo_start_site_analysis` | Enfileira a análise de um site inteiro | crawl, rodado pelo worker |
| `geo_get_job` | Andamento de uma análise | nada |
| `geo_get_job_results` | Páginas de uma análise concluída, em janela | nada |
| `geo_history` | Histórico de um domínio | nada |
| `geo_benchmark` | Cria um benchmark e enfileira os concorrentes | crawl de cada site |
| `geo_simulate_visibility` | A métrica do paper, com engine generativa de verdade | **paga**; fora do catálogo por padrão |

**O que o agente não faz por estas tools:** não apaga job, página, anotação ou webhook; não publica
nada; e **não reescreve o seu texto** — reescrever é com ele, com o plano de ação na mão; a
ferramenta mede. Nenhuma tool é destrutiva.

### Configuração

| Variável | Default | O que faz |
|---|---|---|
| `MCP_ENABLED` | `true` | Liga o transporte HTTP em `/mcp` |
| `MCP_API_KEY` | vazio | Chave do MCP. **Obrigatória para expor na rede** |
| `MCP_RATE_LIMIT` | `60` | Chamadas por minuto, por IP (`0` desliga) |
| `MCP_MAX_TEXT_CHARS` | `20000` | Teto do texto de entrada; acima disso a resposta vem com `truncated: true` |
| `MCP_MAX_RESULT_PAGES` | `20` | Páginas por resposta de `geo_get_job_results` |
| `MCP_TOOLS` | vazio | Lista separada por vírgula para servir só algumas tools; nome errado impede a subida |
| `MCP_ALLOW_SIMULATION` | `false` | Libera a única tool que gasta dinheiro |

Com `MCP_API_KEY` vazia o `/mcp` **só sobe em bind de loopback** (`APP_HOST=127.0.0.1`), aberto,
como a API REST sem `API_KEY`. Com `APP_HOST` alcançável pela rede e sem chave, a rota não é montada
e o `/system` explica o motivo — porque `/mcp` entrega análise, histórico e disparo de crawl.

### Cliente de desktop (stdio)

O cliente lança o processo e fala por stdin/stdout. Não precisa de chave: quem lança o processo já
tem o `.env`. Em `claude_desktop_config.json` (ou equivalente):

```json
{
  "mcpServers": {
    "geo-analyzer": {
      "command": "/caminho/para/geo-analyzer/.venv/bin/python",
      "args": ["-m", "geo_analyzer.mcp_server"],
      "env": { "DATABASE_URL": "postgresql+asyncpg://geo:geo@127.0.0.1:5432/geo_analyzer" }
    }
  }
}
```

Esse processo **não roda o worker**: ele vive enquanto o cliente estiver aberto. As tools que
enfileiram avisam na resposta quando nenhum worker deu sinal nos últimos 60 s — deixe `make worker`
ou o app (`RUN_EMBEDDED_WORKER=true`) no ar para as análises de site andarem.

Para testar na mão, sem cliente nenhum:

```bash
make mcp
```

### Cliente por HTTP (`/mcp`)

O mesmo servidor sobe dentro do app web. Em `.mcp.json`:

```json
{
  "mcpServers": {
    "geo-analyzer": {
      "type": "http",
      "url": "http://127.0.0.1:8000/mcp",
      "headers": { "Authorization": "Bearer SUA_MCP_API_KEY" }
    }
  }
}
```

`X-API-Key` também é aceito, para quem já tem um script configurado com a chave da API REST. Chave
ausente ou errada devolve `401`, e requisição com `Origin` de outro site devolve `403` — um site
aberto no seu navegador não fala com o `localhost` da sua máquina.

### O que esperar das respostas

Toda tool responde no mesmo envelope: um `summary` de uma linha (é o primeiro bloco de texto que o
modelo lê), os dados tipados em `data`, e — quando o uso está errado — `error`, `message` e
`next_step`, com o mesmo vocabulário de erro da API REST (`invalid_request`, `not_found`,
`job_not_completed`). Recusa chega marcada como erro no protocolo, não como sucesso com corpo vazio.

Todo corte é declarado: texto truncado traz a contagem original, listagens trazem `total_pages` e
`omitted_pages`, e evidências vêm no máximo 5 por critério, com o total ao lado. Sem
`OPENROUTER_API_KEY` no servidor, os 4 critérios subjetivos saem por heurística e a resposta diz em
quais — degradação declarada, não erro.

E a ressalva de sempre, que o servidor manda no próprio `initialize`: o **GEO Score é um proxy
heurístico de conteúdo, não é medição de citação real**. Nem o produto nem o agente podem afirmar
que uma página foi citada.

---

## Webhooks

Em vez de ficar consultando o status, deixe o app avisar: em **Webhooks** (no menu) você cadastra
uma URL e marca os eventos que ela recebe. Quando o evento acontece, o worker envia um `POST` com o
corpo em JSON para aquele endereço.

| Evento | Quando |
|---|---|
| `job.completed` | a análise terminou (inclusive concluída com aviso) |
| `job.failed` | a análise falhou |
| `regression.detected` | o score médio caiu em relação à execução anterior do mesmo site ([acompanhando a evolução](#acompanhando-a-evolução-de-um-site)) |

Análise **cancelada** não gera evento: quem cancelou já sabe que cancelou.

```json
{
  "event": "job.completed",
  "job_id": "3f2a…",
  "url": "https://exemplo.com/",
  "geo_score_avg": 72.4,
  "total_pages": 31,
  "timestamp": "2026-12-14T11:30:00+00:00"
}
```

`geo_score_avg` vem `null` quando nenhuma página pôde ser analisada — um job cujos downloads
falharam não tem média zero, não tem média nenhuma.

**Confira que a chamada veio daqui.** No cadastro, o app gera um segredo de 32 bytes e o mostra
**uma única vez** — copie na hora, recarregar a página não o traz de volta. Cada envio leva o
cabeçalho `X-GEO-Signature: sha256=<hex>`, que é o HMAC-SHA256 do **corpo bruto** com esse segredo.
Para validar, recalcule sobre os bytes recebidos, antes de qualquer parsing:

```python
import hashlib, hmac


def valido(corpo: bytes, assinatura: str, segredo: str) -> bool:
    esperado = hmac.new(segredo.encode(), corpo, hashlib.sha256).hexdigest()
    return hmac.compare_digest(assinatura, f"sha256={esperado}")
```

**Se o seu endpoint estiver fora do ar.** Resposta fora da faixa `2xx` ou timeout (10 s) é
reenviada em 1 min, 5 min e 30 min. Esgotadas as três reentregas, o webhook fica **suspenso por
falha**: nenhum evento novo sai até você clicar em **Reativar** na tela de entregas. Os reenvios
ficam gravados no banco, então eles sobrevivem a um restart do worker — e, com
`RUN_EMBEDDED_WORKER=false`, só saem enquanto um `make worker` estiver no ar.

Cada tentativa fica registrada: em **entregas** você vê as últimas 20, com horário, evento, status
HTTP e tempo de resposta. O botão **testar** envia um `ping` sintético na hora — ele vai mesmo para
um webhook pausado ou suspenso, que é como se confere se o outro lado voltou antes de reativar.

```bash
# cadastra (a tela seguinte mostra o segredo uma única vez)
curl -X POST "$APP/settings/webhooks" \
     --data-urlencode 'url=https://automacao.exemplo.com/geo' \
     -d 'events=job.completed' -d 'events=regression.detected'

# lista, testa, pausa/retoma, reativa e exclui
curl -s "$APP/settings/webhooks" | grep -o 'data-webhook="[^"]*"'
HOOK="<id do webhook>"
curl -X POST "$APP/settings/webhooks/$HOOK/test"
curl -X POST "$APP/settings/webhooks/$HOOK/toggle"
curl -X POST "$APP/settings/webhooks/$HOOK/reactivate"
curl -s "$APP/settings/webhooks/$HOOK/deliveries" | grep -o 'data-event="[^"]*"'
curl -X POST "$APP/settings/webhooks/$HOOK/delete"
```

---

## Usando a interface pela linha de comando (curl)

As rotas da interface também servem para script, e são as únicas que cobrem seleção de páginas,
benchmark, anotações e export:

```bash
APP=http://127.0.0.1:8000

# cria uma análise já em modo automático (sem a tela de seleção);
# a resposta é um redirect para /jobs/<id>/progress
JOB=$(curl -s -o /dev/null -w '%{redirect_url}' -X POST \
        --data-urlencode 'url=https://exemplo.com' \
        --data-urlencode 'weight_profile=geral' \
        --data-urlencode 'auto_select=true' \
        "$APP/analyze" | cut -d/ -f5)
echo "$JOB"

# acompanha o progresso (Server-Sent Events); o stream fecha quando a análise termina
curl -N "$APP/jobs/$JOB/status"
```

Para escolher as páginas por script, **omita** `auto_select`. O job para em `selecting` e o
stream do progresso fecha com um evento `redirect`:

```bash
JOB=$(curl -s -o /dev/null -w '%{redirect_url}' -X POST \
        --data-urlencode 'url=https://exemplo.com' "$APP/analyze" | cut -d/ -f5)

# as URLs descobertas, em HTML (uma por checkbox) — o stream fecha em `event: redirect`
curl -N "$APP/jobs/$JOB/status"
curl -s "$APP/jobs/$JOB/select-pages" | grep -o 'value="http[^"]*"'

# envia a seleção: um `urls=` por página. Fora do limite, o servidor trunca;
# URL que não foi descoberta é descartada; seleção vazia devolve 400
curl -s -o /dev/null -w '%{http_code}\n' -X POST \
     --data-urlencode 'urls=https://exemplo.com/a' \
     --data-urlencode 'urls=https://exemplo.com/b' \
     "$APP/jobs/$JOB/select-pages"

# daqui em diante é igual: o worker baixa e avalia só o que foi escolhido
curl -N "$APP/jobs/$JOB/status"
```

Pronta a análise, o resultado sai nos três formatos:

```bash
# baixa o resultado
curl -o resultado.json "$APP/jobs/$JOB/export?format=json"
curl -o resultado.csv  "$APP/jobs/$JOB/export?format=csv"
curl -o relatorio.pdf  "$APP/jobs/$JOB/export?format=pdf&detail=true"

# apaga a análise (páginas e resultados vão junto)
curl -X POST "$APP/jobs/$JOB/delete"
```

Para interromper uma análise em andamento, e para não criar duas sem querer:

```bash
# cancela: 303 para o resultado do job; 400 se ele já terminou
curl -s -o /dev/null -w '%{http_code}\n' -X POST "$APP/jobs/$JOB/cancel"

# duas chamadas seguidas para o mesmo site devolvem o MESMO job:
# a segunda vem com ?dedup=true no redirect
curl -s -o /dev/null -w '%{redirect_url}\n' -X POST \
     --data-urlencode 'url=https://exemplo.com' "$APP/analyze"
curl -s -o /dev/null -w '%{redirect_url}\n' -X POST \
     --data-urlencode 'url=https://exemplo.com' "$APP/analyze"

# em script com retry, mande uma chave: a repetição dela (24h) devolve o job
# original com o cabeçalho Idempotency-Replayed: true, sem criar outro
curl -s -D - -o /dev/null -X POST -H "Idempotency-Key: $(uuidgen)" \
     --data-urlencode 'url=https://exemplo.com' \
     --data-urlencode 'auto_select=true' "$APP/analyze" | grep -i 'location\|replayed'
```

Plano de ação, posição no ranking e reescrita, na página de detalhe:

```bash
# id da primeira página do resultado
PAGE=$(curl -s "$APP/jobs/$JOB" | grep -o "/jobs/$JOB/pages/[0-9a-f-]*" | head -1 | cut -d/ -f5)

# a tela de detalhe traz o plano priorizado, o score estimado e o aviso de rank
curl -s "$APP/jobs/$JOB/pages/$PAGE" | grep -o 'id="action-plan"\|id="potential-score"'

# informa a posicao no ranking (1 a 5; vazio ou fora da faixa = desconhecido)
curl -s -o /dev/null -w '%{http_code}\n' -X POST \
     -d "current_rank=5" "$APP/jobs/$JOB/pages/$PAGE/rank"

# gera as sugestoes dos criterios criticos (exige OPENROUTER_API_KEY)
curl -s -X POST "$APP/jobs/$JOB/pages/$PAGE/rewrite" | grep -o 'id="rewrite-warning"'

# gera um criterio so, preservando as sugestoes dos outros
curl -s -X POST -d "target=cite_sources" "$APP/jobs/$JOB/pages/$PAGE/rewrite" > /dev/null
```

Histórico, comparação e agendamentos pelas mesmas rotas:

```bash
# histórico do domínio (HTML, com a sparkline embutida)
curl -s --get --data-urlencode "url=https://exemplo.com/" "$APP/history"

# comparação com a execução anterior; 200 com aviso se não houver anterior
curl -s "$APP/jobs/$JOB/compare"

# agenda uma reanálise semanal (frequency: daily | weekly | monthly)
curl -X POST "$APP/schedules" \
     -d "url=https://exemplo.com" -d "frequency=weekly"

# lista os agendamentos e pega o id de cada um
curl -s "$APP/schedules" | grep -o 'data-schedule="[^"]*"'

# pausa/retoma e exclui
SCH="<id do agendamento>"
curl -X POST "$APP/schedules/$SCH/toggle"
curl -X POST "$APP/schedules/$SCH/delete"
```

Benchmark competitivo:

```bash
# cria o benchmark (reaproveita a analise do site; enfileira uma se nao houver)
curl -i -X POST "$APP/benchmarks" \
     -d "url=https://exemplo.com" -d "name=Eu x concorrentes" | grep -i location

# forca analise nova mesmo havendo uma concluida
curl -i -X POST "$APP/benchmarks" \
     -d "url=https://exemplo.com" -d "reanalyze=true" | grep -i location

# lista os benchmarks e pega o id de cada um
curl -s "$APP/benchmarks" | grep -o 'data-benchmark="[^"]*"'

BM="<id do benchmark>"

# adiciona um concorrente: reaproveita a analise dele, ou dispara uma
curl -X POST "$APP/benchmarks/$BM/competitors" -d "url=https://concorrente.com"

# mesmo concorrente, forcando analise nova
curl -X POST "$APP/benchmarks/$BM/competitors" \
     -d "url=https://concorrente.com" -d "reanalyze=true"

# le os gaps por criterio ja ordenados
curl -s "$APP/benchmarks/$BM" | grep -o 'data-criterion="[^"]*"'

# PDF do benchmark
curl -s -o benchmark.pdf "$APP/benchmarks/$BM/export"

# remove um concorrente (o job dele continua na lista de analises) e o benchmark
curl -X POST "$APP/benchmarks/$BM/competitors/<id do concorrente>/delete"
curl -X POST "$APP/benchmarks/$BM/delete"
```

Anotações, status e relatório:

```bash
PAGE="<id da pagina>"

# anota e lista as anotacoes da pagina
curl -X POST "$APP/jobs/$JOB/pages/$PAGE/notes" --data-urlencode "body=revisar o titulo"
curl -s "$APP/jobs/$JOB/pages/$PAGE/notes" | grep -o 'id="page-notes"'

# marca uma recomendacao como concluida
curl -X POST "$APP/jobs/$JOB/pages/$PAGE/rec-status" \
     --data-urlencode "criterion=cite_sources" --data-urlencode "status=concluída"

# relatorio na tela e o arquivo autocontido
curl -s "$APP/jobs/$JOB/report" > /dev/null
curl -s -o relatorio.html "$APP/jobs/$JOB/report?download=1"

# ultimas acoes registradas
curl -s "$APP/activity" | grep -o 'data-action="[^"]*"'
```

---

## Health check

```bash
curl http://127.0.0.1:8000/healthz
```

```json
{"status":"ok","version":"0.1.0","db":"ok","worker":"ok"}
```

| Campo | Valores |
|---|---|
| HTTP | `200` com o banco respondendo; `503` com o banco inacessível ou sem resposta em 2 s |
| `db` | `ok` ou `error` |
| `worker` | `ok` (sinal de vida nos últimos 60 s), `stale` (havia worker, mas ele parou de responder), `absent` (nenhum worker rodando), `unknown` (banco fora, não dá para saber) |

A rota é pública e não depende da IA. É ela que o `healthcheck` do Docker Compose consulta.

---

## Observabilidade

### Painel de saúde (`/system`)

A página **Sistema**, no topo de qualquer tela, mostra em um lugar só o que normalmente exigiria
abrir o banco ou ler os logs: latência do banco, estado da IA, workers com sinal de vida recente,
análises das últimas 24 h (com taxa de erro), tamanho da fila, análises **presas** e as 10 últimas
que falharam, com a mensagem de erro.

Uma análise é dada como presa quando está em `crawling` ou `analyzing` sem nenhuma atualização há
mais de uma hora; ao lado dela há um botão **Forçar cancelamento**.

O rodapé da página traz o diagnóstico do ambiente — versão do app, do Python e do PostgreSQL,
modelo de IA em uso e a configuração efetiva, com chaves e senhas como `***`.

Tudo vem de consultas ao próprio banco: a página não faz nenhuma chamada de rede, porque ela
precisa abrir justamente quando algo externo está fora do ar. Com o banco inacessível ela ainda
abre e diz o que aconteceu.

> A página não tem controle de acesso próprio, como nenhuma outra: quem protege é a rede
> (veja [Expondo em um servidor](#expondo-em-um-servidor)).

### Logs

`LOG_FORMAT=json` troca o texto legível por uma linha JSON por evento, com `timestamp`, `level`,
`logger` e `message` — mais `job_id`, `page_url` e `criterion` quando o log sai de dentro de uma
análise, sem que nada no código precise passá-los. `LOG_LEVEL=debug` liga o detalhe.

```bash
LOG_FORMAT=json LOG_LEVEL=debug make run | jq 'select(.job_id)'
```

Chaves de API, a senha do `DATABASE_URL` e segredos de webhook **nunca** aparecem em log, em
nenhum nível: eles são mascarados por valor e por formato (`secret=…`, `Bearer …`,
`usuario:senha@host`), inclusive dentro de tracebacks. URLs analisadas são logadas normalmente —
são dado seu.

### Métricas Prometheus (`/metrics`)

Com `METRICS_ENABLED=true`, `GET /metrics` responde no formato texto do Prometheus (sem a
variável, a rota responde `404`):

```
geo_jobs_total{status="completed|failed|cancelled"}
geo_job_duration_seconds           # histograma
geo_pages_analyzed_total
geo_llm_requests_total{outcome="success|cache_hit|error|fallback"}
geo_llm_tokens_total{direction="prompt|completion"}
geo_queue_pending_jobs
geo_db_pool_in_use
geo_http_requests_total{method,path,status}
geo_http_request_duration_seconds{method,path}
```

Os números que existem no banco (análises, páginas, fila) são **recontados a cada raspagem**, e
não mantidos em memória: reiniciar o app não zera o que o banco continua guardando. Nenhum rótulo
carrega URL completa — `path` é o padrão da rota (`/jobs/{job_id}`), para não criar uma série nova
por análise.

### Tracing (opcional)

O tracing é um extra: `make install` não baixa os pacotes do OpenTelemetry.

```bash
pip install -e ".[tracing]"       # dentro do .venv
OTLP_ENDPOINT=http://localhost:4318/v1/traces make dev
```

Com o endpoint definido, cada análise vira um trace `analyze_job` com os sub-spans
`discover_urls`, `crawl_page`, `analyze_page`, `llm_evaluate` e `save_results` — o suficiente para
ver onde o tempo foi —, e os logs JSON passam a carregar `trace_id` e `span_id`. Sem o endpoint
nada é montado e o custo é zero. Se o coletor estiver fora do ar, o app sobe e analisa do mesmo
jeito; só não exporta.

---

## Backup e restauração

Todos os dados estão no PostgreSQL. Faça backup com `pg_dump` no formato custom (`-Fc`) e restaure
com `pg_restore`.

**Instalação nativa** (com as ferramentas cliente do PostgreSQL 16 instaladas):

```bash
# backup
pg_dump --format=custom --file=geo-analyzer-$(date +%F).dump \
        "postgresql://USUARIO:SENHA@localhost:5432/geo_analyzer"

# restauração (substitui o conteúdo atual do banco)
pg_restore --clean --if-exists --no-owner \
           --dbname="postgresql://USUARIO:SENHA@localhost:5432/geo_analyzer" \
           geo-analyzer-2026-12-07.dump
```

Atenção: `pg_dump` e `pg_restore` usam `postgresql://`, **sem** o `+asyncpg` do `DATABASE_URL`.

**Docker Compose / `make db-up`** (as ferramentas já estão no container do banco):

```bash
# backup
docker compose exec -T postgres pg_dump -U geo -d geo_analyzer --format=custom \
    > geo-analyzer-$(date +%F).dump

# restauração
docker compose exec -T postgres pg_restore -U geo -d geo_analyzer --clean --if-exists --no-owner \
    < geo-analyzer-2026-12-07.dump
```

Depois de restaurar um backup de uma versão anterior do app, rode `make migrate` (ou reinicie o
container `app`, que migra sozinho).

**Recomeçar do zero:** `make reset-db` apaga **todos** os dados e recria as tabelas. Ele mostra o
banco que vai apagar e só continua se você digitar `apagar`.

**Limpeza:** o worker roda as rotinas de limpeza sozinho, cada uma no seu intervalo, e
`make cleanup` roda todas agora — útil para quem liga o app de vez em quando:

| O que sai | Depois de | Com que frequência |
|---|---|---|
| Cache de IA (`llm_cache`) | `LLM_CACHE_TTL_DAYS` (90 dias) | semanal |
| Histórico de entregas de webhook | 30 dias | diária |
| Chaves `Idempotency-Key` já usadas | 24 horas | horária |
| URLs descobertas de análises **já terminadas** | `DISCOVERED_URLS_TTL_DAYS` (30 dias) | diária |
| Locks de crawl por domínio já vencidos | — | diária |
| PDFs expirados do `PDF_CACHE_DIR` | 10 minutos | no `make cleanup` |

Nenhuma delas toca análises, páginas, resultados, anotações, agendamentos ou benchmarks — e a
lista de páginas que você escolheu fica, mesmo quando a lista descoberta sai. Cada rotina registra
no log quantas linhas removeu.

---

## Atualizando

```bash
git pull
make install && make migrate     # nativo; depois reinicie o make dev / make run / make worker
docker compose up -d --build     # Docker; as migrações rodam na subida
```

---

## Problemas comuns

| Sintoma | Causa provável e solução |
|---|---|
| `ERRO: banco inacessivel em ...` no `make migrate` | PostgreSQL parado ou `DATABASE_URL` errada. `make db-up` sobe o do compose; confira host, porta (5433 no do compose), usuário e senha |
| `Configuracao invalida ... DATABASE_URL` | Falta o `.env` (`cp .env.example .env`) ou o prefixo não é `postgresql+asyncpg://` |
| `ERRO: Python 3.12+ e obrigatorio` | Instale o Python 3.12 ou o [uv](https://docs.astral.sh/uv/) e rode `make install` de novo |
| `ERRO: ambiente nao instalado` | Rode `make install` antes dos outros alvos |
| Porta 5433 ou 8000 já em uso | Pare o outro serviço, ou troque a porta no `docker-compose.yml` / `APP_PUBLISH_PORT` / `APP_PORT` |
| Análise parada em "na fila" e aviso "Nenhum worker ativo" | `RUN_EMBEDDED_WORKER=false` sem worker: rode `make worker` (ou volte para `true`) |
| Análise com "esgotou as 3 tentativas de processamento" | Ela foi retomada três vezes e nenhuma terminou — em geral o worker morre no meio (veja os logs dele). Analise nova para tentar outra vez; `MAX_JOB_ATTEMPTS` muda o limite |
| Aviso "Análise de IA desabilitada" na análise | Chave inválida ou `OPENROUTER_MODEL` indisponível para ela; o motivo está no aviso e no log da subida |
| `/healthz` responde `503` | O app não alcança o banco: veja `docker compose ps` ou o PostgreSQL local |

---

## Desenvolvimento

```bash
make test        # pytest
make lint        # ruff check + format --check
make typecheck   # mypy strict
make check       # os três
```

Testes de domínio e de caso de uso não tocam rede nem banco. Os que precisam de PostgreSQL levam a
marca `@pytest.mark.db`, usam o banco `geo_analyzer_test` (crie com
`docker compose exec postgres createdb -U geo geo_analyzer_test`, ou aponte `TEST_DATABASE_URL`)
e são pulados quando o banco não está no ar.

O único JavaScript do projeto — o da tela de seleção de páginas — é **executado** pelos testes, não
só inspecionado: `tests/integration/test_select_pages_js.py` pede a tela ao app, recorta dela o
`<script>` e a lista de URLs e entrega os dois a `tests/js/select_pages_driver.mjs`, que monta um
DOM mínimo em `node` e devolve o estado após cada interação. O script testado é sempre o de
produção, com o `const limite` que o Jinja2 escreveu. Não há npm nem jsdom; sem `node` no PATH
esses testes são pulados.

## Licença

MIT
