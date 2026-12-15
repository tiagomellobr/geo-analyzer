"""Execucao de uma rodada de simulacao de visibilidade (CA-022.2 a CA-022.5).

A rodada e uma passada completa: baixar as fontes que faltam, gerar
`SIM_NUM_ANSWERS` respostas com as mesmas cinco fontes, extrair as citacoes de
cada uma, calcular PAWC e Word Count por fonte e pontuar as rubricas de
Subjective Impression.

Decisoes que o fluxo fixa, e por que:

- **As respostas sao geradas em serie.** A variancia entre elas e o dado da
  CA-022.2, nao ruido a eliminar; gera-las em paralelo nao mudaria a medida, mas
  multiplicaria o custo instantaneo na conta do usuario e atropelaria o limite
  de concorrencia da chave. Em serie, uma falha no meio ainda deixa as
  anteriores medidas.
- **O juiz roda uma vez por rodada, sobre a primeira resposta.** E o que a
  CA-022.7 orca: `SIM_NUM_ANSWERS + (rubricas x fontes)` chamadas. Julgar todas
  as respostas multiplicaria o custo por `N` sem que a CA pedisse, e o orcamento
  mostrado ao usuario deixaria de valer.
- **Falha de geracao nao derruba a rodada.** Cada resposta que vier e medida; a
  rodada so falha quando **nenhuma** veio, porque ai nao ha o que medir.
- **A fonte que nao baixou continua na lista, vazia.** Ela e apresentada ao
  motor como fonte sem conteudo util e o relatorio mostra o erro: retira-la
  mudaria a numeracao das outras, e com isso o `[n]` de todas as citacoes.
"""

from __future__ import annotations

import logging
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime

from geo_analyzer.application.use_cases.simulations import SimulationNotFound
from geo_analyzer.domain.entities.simulation import (
    PAWC_METRIC,
    WORD_COUNT_METRIC,
    Simulation,
    SimulationRun,
    SimulationScore,
    SimulationSource,
    SimulationStatus,
    cache_key,
    sources_fingerprint,
)
from geo_analyzer.domain.metrics.citations import extract_citations
from geo_analyzer.domain.metrics.comparison import VariantLabel
from geo_analyzer.domain.metrics.pawc import (
    position_adjusted_word_count,
    word_count_impression,
)
from geo_analyzer.domain.ports.fetcher import HtmlFetcher
from geo_analyzer.domain.ports.llm import LlmUnavailable, SimulationEngine
from geo_analyzer.domain.ports.repositories import SimulationRepository
from geo_analyzer.observability import tracing
from geo_analyzer.observability.logging_setup import log_context
from geo_analyzer.settings import Settings

logger = logging.getLogger(__name__)

NO_SOURCES = "Simulação sem fontes: nada a medir."
NO_CONTENT = (
    "Nenhuma das fontes pôde ser baixada. Sem conteúdo não há o que o motor generativo possa citar."
)
NO_ANSWERS = (
    "O motor generativo não devolveu nenhuma resposta utilizável. "
    "Verifique OPENROUTER_MODEL e a chave, e tente de novo."
)
ENGINE_DISABLED = (
    "Simulação cancelada: OPENROUTER_API_KEY não está configurada. "
    "Esta métrica não tem fallback heurístico (CA-022.7)."
)


@dataclass(slots=True)
class RunSimulationUseCase:
    """Roda a rodada pendente de uma simulacao ja assumida pelo worker."""

    simulations: SimulationRepository
    engine: SimulationEngine
    fetcher: HtmlFetcher
    settings: Settings

    async def execute(self, simulation_id: str) -> Simulation:
        simulation = await self.simulations.get(simulation_id)
        if simulation is None:
            raise SimulationNotFound(simulation_id)
        with (
            log_context(simulation_id=simulation_id),
            tracing.span("run_simulation", simulation_id=simulation_id),
        ):
            return await self._run(simulation)

    async def _run(self, simulation: Simulation) -> Simulation:
        if not self.engine.enabled:
            return await self._fail(simulation, ENGINE_DISABLED)

        variant = simulation.pending_variant
        sources = list(await self.simulations.list_sources(simulation.id, variant=variant))
        if not sources:
            return await self._fail(simulation, NO_SOURCES)

        sources = await self._ensure_content(sources)
        if not any(source.ok for source in sources):
            return await self._fail(simulation, NO_CONTENT)

        key = cache_key(
            query=simulation.query,
            sources_hash=sources_fingerprint(sources),
            model=simulation.model,
            temperature=simulation.temperature,
            num_answers=simulation.num_answers,
        )
        simulation = await self.simulations.save(simulation.with_cache_key(key))

        reused = await self._reuse_cached(simulation, key, variant=variant)
        if reused is not None:
            return reused

        produced = await self._generate(simulation, sources, variant=variant)
        if produced == 0:
            return await self._fail(simulation, NO_ANSWERS)

        current = await self.simulations.get(simulation.id) or simulation
        return await self.simulations.save(
            current.transition_to(SimulationStatus.COMPLETED, now=datetime.now(UTC))
        )

    # ----------------------------------------------------------------- passos

    async def _ensure_content(self, sources: Sequence[SimulationSource]) -> list[SimulationSource]:
        """Baixa o que ainda nao tem texto e grava o conteudo truncado.

        Fonte que ja tem conteudo **nao** e baixada de novo: e o que faz a
        rodada da variante comparar com os mesmos concorrentes (CA-022.6) e o
        que torna a rodada reassumivel sem repetir o crawl (CA-014.3).
        """
        faltando = [source for source in sources if not source.content.strip()]
        if not faltando:
            return list(sources)

        baixadas = await self.fetcher.fetch_many([source.url for source in faltando])
        por_url = {page.url: page for page in baixadas}
        atualizadas: dict[int, SimulationSource] = {}
        for source in faltando:
            page = por_url.get(source.url)
            if page is None or not page.ok or page.content is None:
                motivo = (page.error if page is not None else None) or "fonte nao pôde ser baixada"
                atualizadas[source.idx] = source.with_error(motivo)
                logger.warning("simulacao: fonte %s nao baixou (%s)", source.url, motivo)
                continue
            atualizadas[source.idx] = source.with_content(
                page.content.text, max_chars=self.settings.SIM_MAX_SOURCE_CHARS
            )

        final = [atualizadas.get(source.idx, source) for source in sources]
        await self.simulations.set_sources([s for s in final if s.idx in atualizadas])
        return final

    async def _generate(
        self,
        simulation: Simulation,
        sources: Sequence[SimulationSource],
        *,
        variant: VariantLabel,
    ) -> int:
        """Gera, mede e grava as `N` respostas; devolve quantas vieram."""
        textos = [source.content for source in sources]
        produced = 0
        judged = False
        for index in range(simulation.num_answers):
            try:
                answer = await self.engine.generate_answer(
                    query=simulation.query,
                    sources=textos,
                    temperature=simulation.temperature,
                )
            except LlmUnavailable as exc:
                logger.warning("simulacao %s: resposta %s falhou (%s)", simulation.id, index, exc)
                continue

            cited = extract_citations(answer, num_sources=len(sources))
            pawc = position_adjusted_word_count(cited)
            counted = word_count_impression(cited)
            scores = [
                SimulationScore(run_id="", source_idx=source.idx, metric=metric, value=value)
                for source in sources
                for metric, value in (
                    (PAWC_METRIC, pawc.for_source(source.idx)),
                    (WORD_COUNT_METRIC, counted.for_source(source.idx)),
                )
            ]
            if not judged:
                # Primeira resposta que veio e a julgada (CA-022.7 orca uma
                # passada de rubricas por rodada). Nao e a resposta `0` por
                # definicao: se ela falhou, a seguinte assume o papel.
                scores += await self._judge(simulation, sources, answer=answer)
                judged = True

            run = SimulationRun(
                id=str(uuid.uuid4()),
                simulation_id=simulation.id,
                variant_label=variant,
                answer_index=index,
                raw_answer=answer,
                hallucinated=cited.hallucinations,
                created_at=datetime.now(UTC),
            )
            await self.simulations.add_run(run, scores)
            if cited.hallucination_count:
                logger.warning(
                    "simulacao %s resposta %s: %s citacao(oes) alucinada(s) descartada(s): %s",
                    simulation.id,
                    index,
                    cited.hallucination_count,
                    list(cited.hallucinations),
                )
            produced += 1
            current = await self.simulations.get(simulation.id)
            if current is not None:
                await self.simulations.save(current.answered())
        return produced

    async def _judge(
        self,
        simulation: Simulation,
        sources: Sequence[SimulationSource],
        *,
        answer: str,
    ) -> list[SimulationScore]:
        """Pontua as rubricas ativas de cada fonte (CA-022.5).

        Rubrica desativada nao gera chamada: e exatamente o que
        `SIM_SUBJECTIVE_METRICS` existe para controlar, ja que cada rubrica
        custa uma chamada por fonte. Falha de uma rubrica nao derruba as outras
        — a tela mostra "—" naquela celula.
        """
        scores: list[SimulationScore] = []
        for metric in simulation.subjective_metrics:
            for source in sources:
                if not source.ok:
                    continue
                try:
                    rubric = await self.engine.judge_rubric(
                        metric=metric.value,
                        query=simulation.query,
                        answer=answer,
                        source_text=source.content,
                        source_marker=source.marker,
                    )
                except LlmUnavailable as exc:
                    logger.warning(
                        "simulacao %s: rubrica %s da fonte %s falhou (%s)",
                        simulation.id,
                        metric.value,
                        source.idx,
                        exc,
                    )
                    continue
                scores.append(
                    SimulationScore(
                        run_id="",
                        source_idx=source.idx,
                        metric=metric.value,
                        value=rubric.value,
                    )
                )
        return scores

    async def _reuse_cached(
        self, simulation: Simulation, key: str, *, variant: VariantLabel
    ) -> Simulation | None:
        """Reaproveita o resultado de uma simulacao identica ja concluida (CA-022.9).

        Identica = mesma chave: pergunta, conteudo das fontes, modelo,
        temperatura e numero de respostas. As respostas e notas sao **copiadas**
        para esta simulacao, em vez de referenciadas: assim cada simulacao
        continua legivel sozinha, e apagar a antiga nao deixa a nova sem
        numeros. O custo e duplicar texto que ja esta no banco, o que e barato
        perto de pagar a rodada de novo.
        """
        twin = await self.simulations.find_cached(key)
        if twin is None or twin.id == simulation.id:
            return None
        runs = await self.simulations.list_runs(twin.id)
        scores = await self.simulations.scores_for(twin.id)
        copiadas = 0
        for run in runs:
            await self.simulations.add_run(
                SimulationRun(
                    id=str(uuid.uuid4()),
                    simulation_id=simulation.id,
                    variant_label=variant,
                    answer_index=run.answer_index,
                    raw_answer=run.raw_answer,
                    hallucinated=run.hallucinated,
                    created_at=datetime.now(UTC),
                ),
                scores.get(run.id, ()),
            )
            copiadas += 1
        if copiadas == 0:
            return None
        logger.info(
            "simulacao %s: resultado reaproveitado do cache da simulacao %s (%s respostas)",
            simulation.id,
            twin.id,
            copiadas,
        )
        current = await self.simulations.get(simulation.id) or simulation
        return await self.simulations.save(
            current.transition_to(SimulationStatus.COMPLETED, now=datetime.now(UTC))
        )

    async def _fail(self, simulation: Simulation, reason: str) -> Simulation:
        logger.warning("simulacao %s falhou: %s", simulation.id, reason)
        current = await self.simulations.get(simulation.id) or simulation
        return await self.simulations.save(
            current.transition_to(
                SimulationStatus.FAILED, now=datetime.now(UTC), error_message=reason
            )
        )
