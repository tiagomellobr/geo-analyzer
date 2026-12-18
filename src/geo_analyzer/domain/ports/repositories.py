"""Portas de persistencia.

O dominio declara o que precisa; a infraestrutura implementa com SQLAlchemy.
Nenhuma assinatura aqui menciona sessao, conexao ou SQL — e isso que permite
testar os casos de uso com dublês em memoria.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import datetime
from typing import Any, Protocol

from geo_analyzer.domain.entities.activity import ActivityAction, ActivityEntity, ActivityEntry
from geo_analyzer.domain.entities.annotation import PageNote, RecommendationStatus, RecStatus
from geo_analyzer.domain.entities.benchmark import Benchmark, BenchmarkCompetitor
from geo_analyzer.domain.entities.criterion import CriterionName, CriterionResult
from geo_analyzer.domain.entities.job import AnalyzedSite, Job, JobPage, JobStatus
from geo_analyzer.domain.entities.page import Page
from geo_analyzer.domain.entities.rewrite import RewriteSuggestion
from geo_analyzer.domain.entities.schedule import ScheduledAnalysis
from geo_analyzer.domain.entities.simulation import (
    Simulation,
    SimulationRun,
    SimulationScore,
    SimulationSource,
)
from geo_analyzer.domain.entities.skipped_url import SkippedUrl
from geo_analyzer.domain.entities.webhook import Webhook, WebhookDelivery, WebhookEvent
from geo_analyzer.domain.metrics.comparison import VariantLabel


class JobRepository(Protocol):
    """Ciclo de vida dos jobs."""

    async def add(self, job: Job) -> Job: ...

    async def get(self, job_id: str) -> Job | None: ...

    async def save(self, job: Job) -> Job:
        """Persiste o estado atual do job (status, contadores, mensagens)."""
        ...

    async def list_recent(self, *, limit: int = 20) -> Sequence[Job]: ...

    async def list_by_site(
        self,
        site_url: str,
        *,
        status: JobStatus | None = None,
        limit: int = 100,
        offset: int = 0,
    ) -> Sequence[Job]: ...

    async def delete(self, job_id: str) -> bool:
        """Remove o job e, em cascata, paginas e resultados. True se existia."""
        ...

    async def add_skipped(self, job_id: str, skipped: Sequence[SkippedUrl]) -> None:
        """Registra as URLs ignoradas na descoberta (CA-003.3).

        Idempotente por `(job_id, url)`: um job reassumido descobre de novo e
        nao pode duplicar a lista (CA-014.3).
        """
        ...

    async def list_skipped(self, job_id: str) -> Sequence[SkippedUrl]:
        """URLs ignoradas do job, na ordem em que foram descobertas."""
        ...

    async def add_discovered(self, job_id: str, urls: Sequence[str]) -> None:
        """Registra as URLs encontradas na descoberta, sem truncar (CA-006.2).

        Idempotente por `(job_id, url)`: um job reassumido descobre de novo e
        nao pode duplicar a lista (CA-014.3).
        """
        ...

    async def list_discovered(self, job_id: str) -> Sequence[str]:
        """URLs descobertas do job, na ordem de descoberta (CA-006.4)."""
        ...

    async def search(
        self,
        *,
        site: str | None = None,
        status: JobStatus | None = None,
        limit: int = 100,
        offset: int = 0,
    ) -> JobPage:
        """Pagina de jobs filtrada por site e status, com o total (CA-015.4).

        `site` e comparado com o **host** da URL do job, nao com a URL inteira:
        a API recebe `site=exemplo.com` e os jobs gravam
        `https://exemplo.com/`. Aceita tambem a URL completa, de onde so o host
        e aproveitado.

        O `total` conta o filtro inteiro, nao a pagina: sem ele quem pagina nao
        tem como saber se ha proxima. Por isso a porta devolve `JobPage`, e nao
        uma sequencia — duas chamadas separadas poderiam discordar entre si se
        um job terminasse entre elas.
        """
        ...

    async def list_analyzed_sites(self, *, limit: int = 50) -> Sequence[AnalyzedSite]:
        """Sites com analise concluida, da mais recente para a mais antiga (CA-009.1).

        Um registro por URL, nao um por job: a tela de benchmark oferece *sites*
        para comparar, e um site reanalisado toda semana apareceria dezenas de
        vezes na mesma lista.

        Agregada no banco (`GROUP BY url`), nao filtrada em memoria sobre
        `list_recent`: as execucoes mais recentes podem ser todas do mesmo site,
        e a lista sairia com uma opcao so.
        """
        ...

    async def previous_completed(self, site_url: str, *, before: datetime) -> Job | None:
        """O job `completed` mais recente do site, anterior a `before` (CA-007.2).

        Consulta dirigida, nao uma pagina de historico filtrada em memoria: o
        site pode ter centenas de execucoes, e o vizinho de um job antigo nao
        estaria entre as mais recentes. Devolve None quando nao ha execucao
        concluida antes dessa data.
        """
        ...

    async def claim_next_ready(self, *, max_attempts: int | None = None) -> Job | None:
        """Assume o job pronto mais antigo, ou devolve None com a fila vazia.

        Dois estados tornam um job pronto para um worker:

        - `pending`, que ainda nao foi descoberto (`Job.claimed`);
        - `selecting` com `pages_list` gravado, que ja teve a selecao enviada e
          espera a analise (`Job.claimed_for_analysis`).

        Atomico nos dois casos: o job muda de status e ganha o lease
        (`locked_until`/`lock_token`) na mesma operacao que o seleciona, de modo
        que dois workers nunca assumem o mesmo job.

        `max_attempts` reprova o job que ja gastou as tentativas, em vez de
        assumi-lo, e segue para o proximo da fila (CA-011.5). `None` = sem limite.
        """
        ...

    async def renew_lease(self, job_id: str, *, token: str) -> bool:
        """Estende o lease do job em andamento (CA-011.3).

        False quando `token` nao e o lease em vigor: o job foi reassumido por
        outro worker ou ja terminou, e quem chamou tem de abortar — continuar
        escreveria por cima do trabalho de outro worker.
        """
        ...

    async def release_lease(self, job_id: str, *, token: str) -> bool:
        """Solta o lease ao fim do processamento, sem mexer no status.

        O worker nao detem mais o job: ou ele terminou, ou parou em um estado de
        espera (`selecting`, aguardando a escolha do usuario). Enquanto o lease
        ficar gravado, a segunda metade do job espera o prazo vencer para
        encontrar um worker, e nada mais aconteceria pelos proximos cinco
        minutos.

        So solta o lease que e de `token`: um job ja reassumido por outro worker
        nao pode ser destravado por quem o perdeu.
        """
        ...

    async def requeue_expired(self) -> int:
        """Devolve para a fila os jobs com lease vencido; quantos voltaram.

        E assim que o job de um worker morto volta a ser processado (CA-011.3) e
        que um job interrompido por queda de maquina retoma na subida seguinte
        (CA-011.5): quem para de dar sinal perde o job no fim do prazo.
        """
        ...

    async def return_to_queue(self, job_id: str) -> bool:
        """Devolve um job em andamento para a fila (`Job.returned_to_queue`).

        Volta para `pending`, ou para `selecting` quando a selecao do usuario ja
        esta gravada. False se o job nao existe ou ja terminou.
        """
        ...

    async def wait_for_domain_slot(self, job_id: str, *, retry_after_secs: float) -> bool:
        """Para o job em `queued_domain_limit` por `retry_after_secs` (CA-012.1).

        Chamado quando o worker assumiu o job e nao conseguiu o slot de crawl do
        dominio. O prazo e contado pelo relogio do banco, a mesma fonte que a
        fila consulta: o worker nao decide sozinho quando o job volta a ser
        candidato. False se o job nao existe ou ja terminou — um job cancelado
        enquanto esperava nao volta para a espera.
        """
        ...

    async def active_for_url(self, url: str, *, within_secs: float) -> Job | None:
        """Job ainda ativo criado para `url` nos ultimos `within_secs` (CA-014.1).

        E a deduplicacao do `POST /analyze`: o mais recente, se houver. Ativo =
        status nao terminal, de modo que reanalisar um site logo depois de a
        analise terminar continua valendo — o que a CA recusa e a segunda
        submissao do mesmo formulario, nao a reanalise.
        """
        ...


class DomainLocks(Protocol):
    """Slots de crawl simultaneo por dominio (SPEC-012).

    Estado no banco, nunca em memoria: o limite tem de valer para todos os
    workers, inclusive o separado em outra maquina.
    """

    async def acquire(self, domain: str, *, job_id: str, slots: int, ttl_secs: float) -> bool:
        """Toma um dos `slots` do dominio para `job_id`; False se nao houver livre.

        Idempotente para o mesmo job: um job que ja detem um slot o retoma em
        vez de esperar por si mesmo (a segunda passada de worker do mesmo job,
        CA-006.3). Slot com `expires_at` vencido e tomado de quem parou de
        renovar, que e o que impede o deadlock da CA-012.3.
        """
        ...

    async def renew(self, domain: str, *, job_id: str, ttl_secs: float) -> bool:
        """Empurra o vencimento do slot deste job; False se ele nao o detem mais."""
        ...

    async def release(self, domain: str, *, job_id: str) -> bool:
        """Devolve o slot que `job_id` detem. False se o slot ja e de outro job."""
        ...

    async def holders(self, domain: str) -> Sequence[str]:
        """Jobs que detem slot vigente do dominio, para teste e diagnostico."""
        ...


class IdempotencyKeys(Protocol):
    """Chaves `Idempotency-Key` ja usadas e o job que cada uma criou (CA-014.2)."""

    async def remember(self, key: str, *, job_id: str) -> str:
        """Grava `key -> job_id` e devolve o job_id **que vale**.

        Devolve o job gravado antes quando a chave ja existia: e isso que faz a
        mesma chave enviada dez vezes criar um job so, mesmo com as dez
        requisicoes em paralelo — quem perde a corrida do INSERT recebe de volta
        o job de quem ganhou.
        """
        ...

    async def job_for(self, key: str, *, within_secs: float) -> str | None:
        """Job criado por `key` nas ultimas `within_secs`; None se nao houver.

        Chave mais velha que a janela nao e replay: ela volta a ser uma chave
        livre, como manda a limpeza de 24h da CA-014.2.
        """
        ...

    async def forget(self, key: str) -> bool:
        """Desfaz o vinculo da chave. False se ela nao estava gravada.

        Existe para um caso so: a chave aponta para um job que foi excluido
        (CA-001.10). Devolver "o job original" e impossivel ai, e manter o
        vinculo faria toda repeticao da chave apontar para um job que nao
        existe — entao ela e liberada e a requisicao seguinte cria um job novo.
        """
        ...


class WorkerHeartbeats(Protocol):
    """Sinais de vida dos workers (CA-005.3, CA-005.7).

    A idade do ultimo sinal e medida pela mesma fonte que gravou o sinal (o
    relogio do banco), para que relogios divergentes entre web e worker nao
    produzam falso "stale".
    """

    async def beat(self, worker_id: str) -> None:
        """Registra que o worker esta vivo agora."""
        ...

    async def remove(self, worker_id: str) -> None:
        """Retira o worker encerrado de forma limpa."""
        ...

    async def seconds_since_last_beat(self) -> float | None:
        """Segundos desde o sinal mais recente de qualquer worker; None se nenhum."""
        ...

    async def prune(self, *, older_than_secs: float) -> int:
        """Apaga registros de workers mortos ha mais de `older_than_secs`."""
        ...


class PageRepository(Protocol):
    """Paginas analisadas e os resultados por criterio."""

    async def add(
        self,
        page: Page,
        results: Sequence[CriterionResult] = (),
    ) -> Page: ...

    async def get(self, page_id: str) -> Page | None: ...

    async def list_for_job(self, job_id: str) -> Sequence[Page]: ...

    async def results_for_page(self, page_id: str) -> dict[CriterionName, CriterionResult]: ...

    async def results_for_job(
        self, job_id: str
    ) -> Mapping[str, Mapping[CriterionName, CriterionResult]]:
        """Os resultados de todas as paginas do job, por `page_id`, em uma consulta.

        Existe para os documentos que cobrem o job inteiro — o relatorio
        estatico (CA-010.3) e o PDF detalhado (CA-004.2). Com
        `results_for_page` por pagina, um site de 200 paginas custava 200
        consultas sequenciais para montar um documento so.

        Pagina sem nenhum resultado fica **fora** do mapa, em vez de vir com um
        dicionario vazio; quem monta o documento ja trata ausencia como
        "pagina sem analise".
        """
        ...

    async def delete(self, job_id: str, page_id: str) -> bool:
        """Remove a pagina **daquele** job e tudo que pende dela (CA-001.11).

        Em cascata: resultados por criterio, notas, sugestoes de reescrita e
        status de recomendacao caem com a pagina. True se ela existia.

        O `job_id` faz parte da condicao, e nao so o `page_id`: a rota recebe os
        dois da URL, e sem ele um id de pagina de outro job apagaria a pagina
        errada e ainda devolveria sucesso para quem pediu.
        """
        ...

    async def exists(self, job_id: str, url: str) -> bool:
        """Evita reanalisar pagina ja processada quando um job e reassumido (CA-014.3)."""
        ...

    async def set_rank(self, page_id: str, rank: int | None) -> Page | None:
        """Grava a posicao informada da pagina no ranking (CA-008.4).

        `None` apaga a informacao e devolve a pagina ao estado "desconhecido".
        Devolve None se a pagina nao existe.
        """
        ...

    async def average_scores(self, job_ids: Sequence[str]) -> dict[str, float]:
        """GEO Score medio de cada job, so das paginas analisadas (CA-007.1).

        Uma consulta para todos os jobs, nao uma por job: o historico de um
        dominio pode ter dezenas de execucoes. Job sem nenhuma pagina
        analisada fica **fora** do resultado, em vez de aparecer com zero —
        um job que falhou no download nao tem score medio igual a zero, nao
        tem score medio nenhum.
        """
        ...

    async def get_job_criterion_averages(self, job_id: str) -> Mapping[CriterionName, float]:
        """Media de cada criterio nas paginas analisadas do job (CA-009.2).

        Base da tabela comparativa do benchmark. Paginas com `fetch_error`
        ficam de fora, pela mesma razao de `average_scores`: pagina que nao
        baixou nao tem criterio avaliado, e conta-la como zero faria o site
        parecer pior por um problema de rede.

        Devolve todos os criterios gravados, pontuaveis e nao pontuaveis; quem
        chama escolhe quais mostrar. Criterio que nenhuma pagina tem fica
        **fora** do mapa, em vez de vir com zero.

        Nao filtra por status do job: a CA-009.2 fala de job concluido, e quem
        tem a entidade `Job` na mao — o caso de uso — e que sabe disso. O
        repositorio responde sobre as paginas que existem.
        """
        ...


class RewriteSuggestionRepository(Protocol):
    """Sugestoes de reescrita geradas sob demanda (CA-008.2)."""

    async def add(self, suggestion: RewriteSuggestion) -> RewriteSuggestion: ...

    async def list_for_page(self, page_id: str) -> Sequence[RewriteSuggestion]:
        """Sugestoes da pagina, da mais recente para a mais antiga."""
        ...

    async def replace_for_page(
        self, page_id: str, suggestions: Sequence[RewriteSuggestion]
    ) -> Sequence[RewriteSuggestion]:
        """Troca as sugestoes da pagina pelas novas, em uma transacao.

        Gerar de novo substitui: duas rodadas do mesmo criterio empilhadas na
        tela nao dizem ao usuario qual e a vigente, e a segunda e sempre a que
        ele acabou de pedir.
        """
        ...


class ScheduleRepository(Protocol):
    """Reanalises agendadas (CA-007.4)."""

    async def add(self, schedule: ScheduledAnalysis) -> ScheduledAnalysis:
        """Cria o agendamento. Levanta `ScheduleAlreadyExists` se o site ja tem um."""
        ...

    async def get(self, schedule_id: str) -> ScheduledAnalysis | None: ...

    async def save(self, schedule: ScheduledAnalysis) -> ScheduledAnalysis: ...

    async def list_all(self) -> Sequence[ScheduledAnalysis]:
        """Todos os agendamentos, do proximo a rodar para o mais distante."""
        ...

    async def delete(self, schedule_id: str) -> bool:
        """True se existia."""
        ...

    async def claim_due(self, *, now: datetime) -> Sequence[ScheduledAnalysis]:
        """Assume os agendamentos vencidos e ja os reagenda (CA-007.4).

        Atomico como o claim da fila: o `next_run_at` avanca no mesmo commit em
        que o agendamento e selecionado, de modo que dois workers nunca
        enfileiram a mesma reanalise. Devolve o estado **anterior** ao avanco,
        que e o que descreve a execucao a disparar.
        """
        ...


class BenchmarkRepository(Protocol):
    """Benchmarks competitivos e seus concorrentes (CA-009.1)."""

    async def add(self, benchmark: Benchmark) -> Benchmark: ...

    async def get(self, benchmark_id: str) -> Benchmark | None: ...

    async def list_all(self) -> Sequence[Benchmark]:
        """Todos os benchmarks, do mais recente para o mais antigo.

        Sem escopo de usuario ou organizacao (premissa global 2).
        """
        ...

    async def delete(self, benchmark_id: str) -> bool:
        """Remove o benchmark e, em cascata, os concorrentes. True se existia."""
        ...

    async def add_competitor(self, competitor: BenchmarkCompetitor) -> BenchmarkCompetitor:
        """Levanta `CompetitorAlreadyExists` se a URL ja esta no benchmark."""
        ...

    async def set_competitor_job(
        self, benchmark_id: str, competitor_id: str, job_id: str
    ) -> BenchmarkCompetitor | None:
        """Aponta o concorrente para a analise que vai medi-lo. None se nao existe.

        Existe para que o cadastro aconteca **antes** de qualquer crawl ser
        disparado: um `POST` repetido do mesmo concorrente tem de ser recusado
        pela chave unica sem ter enfileirado uma analise que ninguem vai ler.
        """
        ...

    async def list_competitors(self, benchmark_id: str) -> Sequence[BenchmarkCompetitor]:
        """Concorrentes do benchmark, na ordem em que foram cadastrados."""
        ...

    async def delete_competitor(self, benchmark_id: str, competitor_id: str) -> bool:
        """Remove o concorrente **daquele** benchmark. True se existia.

        O `benchmark_id` nao e decorativo: sem ele a rota aninhada apagaria o
        concorrente de outro benchmark se recebesse o id errado.
        """
        ...

    async def count_competitors(self, benchmark_ids: Sequence[str]) -> Mapping[str, int]:
        """Quantos concorrentes cada benchmark tem, em uma consulta so.

        A tela de listagem mostra esse numero por linha; uma consulta por
        benchmark multiplicaria idas ao banco pelo tamanho da lista. Benchmark
        sem concorrente fica fora do mapa.
        """
        ...


class PageNoteRepository(Protocol):
    """Anotacoes livres por pagina (CA-010.1)."""

    async def add(self, note: PageNote) -> PageNote: ...

    async def list_for_page(self, page_id: str) -> Sequence[PageNote]:
        """Notas da pagina em ordem cronologica, da mais antiga para a mais nova.

        E a ordem que a CA-010.1 pede, e ela e a leitura certa: as notas contam
        o historico do trabalho sobre a pagina, e historico se le do comeco.
        """
        ...

    async def list_for_job(self, job_id: str) -> Mapping[str, Sequence[PageNote]]:
        """As notas de todas as paginas do job, por `page_id`, em uma consulta.

        O relatorio estatico (CA-010.3) traz as anotacoes de cada pagina; uma
        consulta por pagina multiplicaria idas ao banco pelo tamanho do site.
        Pagina sem nota fica **fora** do mapa, em vez de vir com lista vazia.
        """
        ...

    async def delete(self, page_id: str, note_id: str) -> bool:
        """Remove a nota **daquela** pagina. True se existia.

        O `page_id` nao e decorativo, pela mesma razao do `delete_competitor`:
        sem ele a rota aninhada apagaria a nota de outra pagina se recebesse o
        id errado.
        """
        ...


class RecommendationStatusRepository(Protocol):
    """Status operacional das recomendacoes (CA-010.2)."""

    async def set_status(
        self, page_id: str, criterion: CriterionName, status: RecStatus
    ) -> RecommendationStatus:
        """Grava o status de `(page_id, criterion)`, criando ou substituindo.

        Upsert, nao insert: a chave primaria e o par, e marcar "concluida" duas
        vezes nao pode virar duas linhas nem um erro de integridade.
        """
        ...

    async def for_page(self, page_id: str) -> Mapping[CriterionName, RecommendationStatus]:
        """Status gravados da pagina. Criterio sem registro fica fora do mapa.

        Ausencia significa `pendente` (`DEFAULT_STATUS`), e quem monta a tela
        resolve isso: gravar uma linha `pendente` por criterio de cada pagina
        encheria a tabela de registros que nao dizem nada.
        """
        ...

    async def for_job(
        self, job_id: str
    ) -> Mapping[str, Mapping[CriterionName, RecommendationStatus]]:
        """Os status de todas as paginas do job, por `page_id`, em uma consulta.

        Mesma razao de `PageNoteRepository.list_for_job`: o relatorio estatico
        cobre o job inteiro.
        """
        ...

    async def counts_for_job(self, job_id: str) -> Mapping[RecStatus, int]:
        """Quantas recomendacoes do job estao em cada status (CA-010.2).

        Contagem agregada no banco (`GROUP BY status`), nao em memoria: o
        dashboard a mostra em toda carga, e um site de 100 paginas tem mais de
        mil pares `(pagina, criterio)` possiveis. Status sem nenhuma marca fica
        **fora** do mapa.
        """
        ...


class ActivityLog(Protocol):
    """Log local de atividades do operador (CA-010.4).

    Sem identidade de autor: ha um unico operador (premissa global 2).
    """

    async def record(
        self,
        action: ActivityAction,
        entity: ActivityEntity,
        entity_id: str,
        *,
        details: Mapping[str, Any] | None = None,
    ) -> ActivityEntry:
        """Registra **uma** linha para a acao que acabou de acontecer."""
        ...

    async def list_recent(self, *, limit: int = 200) -> Sequence[ActivityEntry]:
        """As ultimas acoes, da mais recente para a mais antiga (CA-010.4)."""
        ...


class WebhookRepository(Protocol):
    """Webhooks cadastrados e o historico de entregas (SPEC-016)."""

    async def add(self, webhook: Webhook) -> Webhook: ...

    async def get(self, webhook_id: str) -> Webhook | None: ...

    async def save(self, webhook: Webhook) -> Webhook:
        """Persiste `active`, `status` e `failure_count`. A URL e o segredo nao mudam."""
        ...

    async def list_all(self) -> Sequence[Webhook]:
        """Todos os webhooks, do mais recente para o mais antigo (CA-016.1)."""
        ...

    async def delete(self, webhook_id: str) -> bool:
        """Remove o webhook e, em cascata, as entregas dele. True se existia."""
        ...

    async def for_event(self, event: WebhookEvent) -> Sequence[Webhook]:
        """Webhooks que recebem `event` agora (CA-016.2).

        Filtra no banco por ativo, nao suspenso e assinante do evento: percorrer
        tudo em memoria faria o fim de cada job ler a tabela inteira so para
        descartar quase todas as linhas.
        """
        ...

    async def enqueue(self, delivery: WebhookDelivery) -> WebhookDelivery:
        """Grava a entrega pendente, ainda sem nenhum envio.

        O fim do job so faz isto — um INSERT rapido — e volta: quem envia e o
        laco do dispatcher, de modo que um receptor lento nao atrasa a analise
        (CA-016.2) e um worker que cai nao perde o evento (CA-016.4).
        """
        ...

    async def claim_due(self, *, limit: int = 50) -> Sequence[WebhookDelivery]:
        """Assume as entregas com reenvio vencido e as tira da fila.

        Atomico como o claim da fila de jobs: `next_retry_at` e zerado no mesmo
        commit que seleciona a linha, de modo que dois workers nunca enviem a
        mesma entrega. Quem assume grava o resultado com `record_attempt`.
        """
        ...

    async def record_attempt(self, delivery: WebhookDelivery) -> WebhookDelivery:
        """Grava o resultado de um envio (status, tempo, erro, proximo reenvio)."""
        ...

    async def list_deliveries(
        self, webhook_id: str, *, limit: int = 20
    ) -> Sequence[WebhookDelivery]:
        """As ultimas tentativas do webhook, da mais recente para a mais antiga (CA-016.6)."""
        ...


class SimulationRepository(Protocol):
    """Simulacoes de visibilidade, fontes, respostas e notas (SPEC-022).

    A fila das simulacoes e separada da fila de jobs porque a unidade de
    trabalho e outra: uma simulacao nao baixa um site inteiro nem precisa de
    slot de crawl por dominio — ela gasta chamadas de LLM. Dividir a mesma
    tabela faria um lote de simulacoes lentas segurar as analises atras delas.
    """

    async def add(self, simulation: Simulation) -> Simulation: ...

    async def get(self, simulation_id: str) -> Simulation | None: ...

    async def save(self, simulation: Simulation) -> Simulation:
        """Persiste o estado (status, progresso, mensagens). Nao escreve lease."""
        ...

    async def delete(self, simulation_id: str) -> bool: ...

    async def list_recent(
        self,
        *,
        limit: int = 50,
        query: str | None = None,
        target_url: str | None = None,
    ) -> Sequence[Simulation]:
        """Historico, mais recente primeiro, filtravel por query e alvo (CA-022.9)."""
        ...

    async def targets_for(self, simulation_ids: Sequence[str]) -> Mapping[str, str]:
        """URL alvo de cada simulacao, para a lista (CA-022.9).

        Em uma consulta so, e nao uma por linha: a lista mostra ate 50
        simulacoes, e a URL medida e justamente o que distingue duas execucoes
        da mesma pergunta.
        """
        ...

    async def find_cached(self, cache_key: str) -> Simulation | None:
        """Simulacao concluida com a mesma chave de cache (CA-022.9)."""
        ...

    async def set_sources(self, sources: Sequence[SimulationSource]) -> None:
        """Grava ou atualiza as fontes de uma rodada, por `(idx, variant_label)`."""
        ...

    async def list_sources(
        self, simulation_id: str, *, variant: VariantLabel | None = None
    ) -> Sequence[SimulationSource]:
        """Fontes da simulacao; sem `variant`, as da rodada original."""
        ...

    async def add_run(self, run: SimulationRun, scores: Sequence[SimulationScore]) -> SimulationRun:
        """Grava uma resposta e as notas dela no mesmo commit.

        Juntas de proposito: uma resposta sem notas apareceria no relatorio como
        fonte que nao pontuou nada, que e indistinguivel de uma fonte ignorada
        pelo motor.
        """
        ...

    async def list_runs(
        self, simulation_id: str, *, variant: VariantLabel | None = None
    ) -> Sequence[SimulationRun]: ...

    async def scores_for(self, simulation_id: str) -> Mapping[str, Sequence[SimulationScore]]:
        """Notas por `run_id`, para agregar media e desvio na camada de leitura."""
        ...

    async def claim_next_pending(self, *, max_attempts: int | None = None) -> Simulation | None:
        """Assume a proxima simulacao pronta, com `FOR UPDATE SKIP LOCKED`.

        Mesma regra de esgotamento da fila de jobs (CA-011.5): quem ja gastou
        `max_attempts` e reprovada com a razao escrita, em vez de voltar para a
        fila e derrubar o worker de novo.
        """
        ...

    async def renew_lease(self, simulation_id: str, *, token: str) -> bool: ...

    async def release_lease(self, simulation_id: str, *, token: str) -> bool: ...

    async def requeue_expired(self) -> int:
        """Devolve para a fila as simulacoes de worker morto; quantas voltaram."""
        ...

    async def return_to_queue(self, simulation_id: str) -> bool:
        """Devolve a simulacao em andamento para `pending` (encerramento do worker)."""
        ...
