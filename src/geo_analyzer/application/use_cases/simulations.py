"""Montagem e rodadas de uma simulacao de visibilidade (SPEC-022).

Tres casos de uso, todos por porta — nenhum deles conhece httpx, SQLAlchemy ou
OpenRouter:

- `CreateSimulationUseCase` monta a simulacao em `draft`, com as fontes na ordem
  em que serao numeradas no prompt. Ela fica parada ate a confirmacao explicita
  do custo (CA-022.7);
- `ConfirmSimulationUseCase` recebe essa confirmacao e enfileira a rodada;
- `AddVariantUseCase` monta a rodada de comparacao (CA-022.6): copia as fontes
  da rodada original e substitui **apenas** a fonte alvo, que e exatamente o
  desenho experimental do paper. O controle `identity` copia tudo sem trocar
  nada, e o "ganho" dele e, por construcao, o ruido da engine.

Sem `OPENROUTER_API_KEY` nenhum dos tres acontece: a simulacao e a unica
funcionalidade do produto sem fallback heuristico (CA-022.7), e criar uma que
jamais poderia rodar seria pior que recusar com a explicacao.
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime

from geo_analyzer.application.errors import ApplicationError
from geo_analyzer.domain.entities.simulation import (
    MAX_COMPETITORS,
    MAX_SOURCES,
    Simulation,
    SimulationSource,
    SimulationStatus,
    SubjectiveMetric,
    content_fingerprint,
)
from geo_analyzer.domain.errors import (
    InvalidSimulationSources,
    SimulationNotConfirmed,
    SimulationUnavailable,
)
from geo_analyzer.domain.metrics.comparison import VariantLabel
from geo_analyzer.domain.ports.repositories import SimulationRepository
from geo_analyzer.settings import Settings

EMPTY_QUERY = "Escreva a pergunta que o seu público faria a um motor generativo."
NO_TARGET = "Informe a URL da página que você quer medir."
TOO_MANY = f"A simulação aceita no máximo {MAX_COMPETITORS} concorrentes (5 fontes, como no paper)."
DUPLICATED = "A mesma URL aparece duas vezes: cada fonte precisa ser distinta."
MAX_QUERY_CHARS = 500


class SimulationNotFound(ApplicationError):
    """Nenhuma simulacao com o id informado (SPEC-022)."""


@dataclass(frozen=True, slots=True)
class CreateSimulationUseCase:
    """Monta a simulacao e as cinco fontes, sem baixar nada ainda (CA-022.1)."""

    simulations: SimulationRepository
    settings: Settings
    engine_enabled: bool = True
    """Reflete `OPENROUTER_API_KEY`; False recusa com a explicacao (CA-022.7)."""

    async def execute(
        self,
        *,
        query: str,
        target_url: str,
        competitor_urls: Sequence[str] = (),
    ) -> Simulation:
        if not self.engine_enabled:
            raise SimulationUnavailable(NO_API_KEY)

        pergunta = query.strip()[:MAX_QUERY_CHARS]
        if not pergunta:
            raise InvalidSimulationSources(EMPTY_QUERY)
        if not target_url.strip():
            raise InvalidSimulationSources(NO_TARGET)

        urls = _ordered_sources(target_url, competitor_urls)
        simulation = Simulation(
            id=str(uuid.uuid4()),
            query=pergunta,
            model=self.settings.OPENROUTER_MODEL,
            judge_model=self.settings.judge_model,
            temperature=self.settings.SIM_TEMPERATURE,
            num_answers=max(1, self.settings.SIM_NUM_ANSWERS),
            weight_profile=self.settings.WEIGHT_PROFILE,
            subjective_metrics=active_metrics(self.settings),
            status=SimulationStatus.DRAFT,
            total_answers=max(1, self.settings.SIM_NUM_ANSWERS),
            created_at=datetime.now(UTC),
        )
        saved = await self.simulations.add(simulation)
        await self.simulations.set_sources(
            [
                SimulationSource(
                    id=str(uuid.uuid4()),
                    simulation_id=saved.id,
                    idx=index,
                    url=url,
                    is_target=index == 0,
                    variant_label=VariantLabel.ORIGINAL,
                )
                for index, url in enumerate(urls)
            ]
        )
        return saved


@dataclass(frozen=True, slots=True)
class ConfirmSimulationUseCase:
    """Confirma o custo e enfileira a rodada (CA-022.7).

    Confirmacao ausente nao vira default: a CA-022.7 exige o ato explicito, e
    uma simulacao de 40 chamadas disparada por engano e dinheiro gasto que nao
    volta.
    """

    simulations: SimulationRepository
    engine_enabled: bool = True

    async def execute(self, simulation_id: str, *, confirmed: bool) -> Simulation:
        if not self.engine_enabled:
            raise SimulationUnavailable(NO_API_KEY)
        simulation = await self.simulations.get(simulation_id)
        if simulation is None:
            raise SimulationNotFound(simulation_id)
        if not confirmed:
            raise SimulationNotConfirmed("Marque a confirmação de custo para executar a simulação.")
        if not simulation.awaiting_confirmation:
            # Ja confirmada: devolver o estado atual e idempotente de proposito,
            # porque o segundo clique no botao nao pode enfileirar a mesma
            # rodada duas vezes.
            return simulation
        return await self.simulations.save(simulation.confirmed(now=datetime.now(UTC)))


@dataclass(frozen=True, slots=True)
class AddVariantUseCase:
    """Monta a rodada de comparacao antes/depois (CA-022.6).

    As outras quatro fontes sao copiadas **com o conteudo ja baixado**: o paper
    otimiza uma fonte por vez e mantem o resto igual, e rebaixar os concorrentes
    arriscaria atribuir a reescrita um ganho que veio de um site que mudou.

    `content` e `url` sao alternativas para a fonte alvo:

    - com `content`, a reescrita e o texto colado pelo usuario e nada e baixado;
    - com `url`, a fonte alvo aponta para o endereco novo e o worker baixa so
      ela na hora de rodar.
    """

    simulations: SimulationRepository
    settings: Settings
    engine_enabled: bool = True

    async def execute(
        self,
        simulation_id: str,
        *,
        variant: VariantLabel = VariantLabel.VARIANT,
        content: str | None = None,
        url: str | None = None,
    ) -> Simulation:
        if not self.engine_enabled:
            raise SimulationUnavailable(NO_API_KEY)
        simulation = await self.simulations.get(simulation_id)
        if simulation is None:
            raise SimulationNotFound(simulation_id)

        originais = await self.simulations.list_sources(
            simulation_id, variant=VariantLabel.ORIGINAL
        )
        if not originais:
            raise InvalidSimulationSources(
                "A simulação original ainda não tem fontes para comparar."
            )
        if variant is VariantLabel.VARIANT and not (content or url):
            raise InvalidSimulationSources(
                "Informe o texto reescrito ou a URL da versão nova da página alvo."
            )

        novas = [
            _variant_source(
                source,
                variant=variant,
                content=content,
                url=url,
                max_chars=self.settings.SIM_MAX_SOURCE_CHARS,
            )
            for source in originais
        ]
        await self.simulations.set_sources(novas)
        return await self.simulations.save(simulation.with_round(variant, now=datetime.now(UTC)))


NO_API_KEY = (
    "Simulação de visibilidade indisponível: ela exige OPENROUTER_API_KEY. "
    "Não há fallback heurístico possível para esta métrica."
)
"""Recusa da CA-022.7, repetida na UI e na recusa do caso de uso."""


def _variant_source(
    source: SimulationSource,
    *,
    variant: VariantLabel,
    content: str | None,
    url: str | None,
    max_chars: int,
) -> SimulationSource:
    """Copia a fonte para a rodada nova; so a alvo muda, e so se houver troca."""
    copia = SimulationSource(
        id=str(uuid.uuid4()),
        simulation_id=source.simulation_id,
        idx=source.idx,
        url=source.url,
        content=source.content,
        content_hash=source.content_hash,
        is_target=source.is_target,
        variant_label=variant,
    )
    if not source.is_target or variant.is_control:
        return copia
    if content and content.strip():
        texto = content.strip()[: max(0, max_chars)]
        return SimulationSource(
            id=copia.id,
            simulation_id=copia.simulation_id,
            idx=copia.idx,
            url=url.strip() if url and url.strip() else source.url,
            content=texto,
            content_hash=content_fingerprint(texto),
            is_target=True,
            variant_label=variant,
        )
    # So a URL mudou: o conteudo e esvaziado para que o worker baixe a versao
    # nova. Manter o texto antigo aqui compararia a pagina com ela mesma.
    return SimulationSource(
        id=copia.id,
        simulation_id=copia.simulation_id,
        idx=copia.idx,
        url=(url or source.url).strip(),
        is_target=True,
        variant_label=variant,
    )


def _ordered_sources(target_url: str, competitor_urls: Sequence[str]) -> tuple[str, ...]:
    """Alvo primeiro, concorrentes na ordem informada, sem repeticao (CA-022.1).

    O alvo e o indice 0 por decisao de produto, espelhando o `sugg_idx` do
    `geo-bench`: o estudo identifica a fonte otimizada por posicao, e fixar a
    posicao torna o relatorio legivel sem procurar qual coluna e a sua.
    """
    alvo = target_url.strip()
    limpos = [alvo]
    for raw in competitor_urls:
        url = raw.strip()
        if not url:
            continue
        if url in limpos:
            raise InvalidSimulationSources(DUPLICATED)
        limpos.append(url)
    if len(limpos) > MAX_SOURCES:
        raise InvalidSimulationSources(TOO_MANY)
    return tuple(limpos)


def active_metrics(settings: Settings) -> tuple[SubjectiveMetric, ...]:
    """Rubricas ligadas em `SIM_SUBJECTIVE_METRICS`, na ordem da spec.

    Nome desconhecido e ignorado em silencio, e nao erro de subida: a lista e
    configuracao de usuario, e um `.env` com um nome errado nao pode impedir o
    app de rodar — ele perde aquela rubrica, o que a tela mostra.
    """
    escolhidas = set(settings.subjective_metrics)
    return tuple(metric for metric in SubjectiveMetric if metric.value in escolhidas)
