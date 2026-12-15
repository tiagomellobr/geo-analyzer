"""Tool da simulacao de visibilidade: orcamento primeiro, execucao depois (CA-024.9).

E a unica tool que **gasta dinheiro por chamada**, e por isso a unica que sai de
fabrica fora do catalogo (`MCP_ALLOW_SIMULATION=false`). Na tela ela tem a
confirmacao de custo da CA-022.7 e um humano lendo o orcamento; um agente que a
descobrisse sozinha no meio de uma tarefa nao teria nem uma coisa nem outra.

A confirmacao e em **duas chamadas**, nao um booleano solto no primeiro tiro: o
orcamento precisa ser lido antes de ser aceito. Sem `confirm`, nada e criado,
nada e enfileirado e nenhuma chamada de LLM acontece — a primeira resposta e so
a conta. Com `confirm=true`, a simulacao nasce e entra na fila propria da Fase
15, que o worker consome.
"""

from __future__ import annotations

import uuid
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime

from geo_analyzer.application.use_cases.simulations import (
    ConfirmSimulationUseCase,
    CreateSimulationUseCase,
    active_metrics,
)
from geo_analyzer.domain.entities.simulation import (
    MAX_COMPETITORS,
    Simulation,
    SimulationStatus,
    estimate_cost,
    honesty_notice,
)
from geo_analyzer.domain.errors import (
    InvalidSimulationSources,
    SimulationUnavailable,
)
from geo_analyzer.interface.mcp.context import McpContext
from geo_analyzer.interface.mcp.envelope import (
    INVALID_REQUEST,
    SIMULATION_UNAVAILABLE,
    Envelope,
    McpToolError,
)
from geo_analyzer.interface.mcp.schemas import SimulationBudgetData

SIMULATION_DESCRIPTION = (
    "Mede a metrica do paper de verdade: roda uma engine generativa sobre uma pergunta com cinco "
    "fontes (a sua e ate quatro concorrentes) e calcula Position-Adjusted Word Count e as 7 "
    "rubricas de Subjective Impression. GASTA DINHEIRO: dezenas de chamadas de LLM pagas. Sem "
    "confirm=true devolve apenas o orcamento (chamadas, teto de tokens, modelos) e nao executa "
    "nada. Nao e medicao do Perplexity nem do Google AI Overviews: a engine e o modelo "
    "configurado no servidor."
)

CONFIRM_HINT = (
    "nada foi criado nem cobrado: para executar, chame de novo com confirm=true e os mesmos "
    "parametros, depois de mostrar este orcamento ao usuario"
)


def build_simulate_visibility(
    ctx: McpContext,
) -> Callable[..., Awaitable[Envelope[SimulationBudgetData]]]:
    """`geo_simulate_visibility` (CA-024.9)."""

    async def geo_simulate_visibility(
        query: str,
        target_url: str,
        competitors: list[str] | None = None,
        confirm: bool = False,
    ) -> Envelope[SimulationBudgetData]:
        if not ctx.llm_enabled:
            # Unica funcionalidade do produto sem fallback heuristico: nao ha
            # como medir a resposta de um motor generativo sem chamar um.
            raise McpToolError(
                SIMULATION_UNAVAILABLE,
                "simulacao indisponivel: o servidor nao tem OPENROUTER_API_KEY configurada",
                next_step="nao adianta repetir; peca ao usuario para configurar a chave no .env",
            )
        pergunta = query.strip()
        if not pergunta:
            raise McpToolError(
                INVALID_REQUEST,
                "escreva a pergunta que o publico faria a um motor generativo",
                next_step="chame de novo com query",
            )
        if not target_url.strip():
            raise McpToolError(
                INVALID_REQUEST,
                "informe a URL da pagina que voce quer medir",
                next_step="chame de novo com target_url",
            )
        concorrentes = [item.strip() for item in (competitors or []) if item.strip()]
        if len(concorrentes) > MAX_COMPETITORS:
            raise McpToolError(
                INVALID_REQUEST,
                f"a simulacao aceita no maximo {MAX_COMPETITORS} concorrentes "
                "(5 fontes, como no paper)",
                next_step="reduza a lista e chame de novo",
            )

        if not confirm:
            return _budget_only(ctx, pergunta, target_url.strip(), concorrentes)

        criar = CreateSimulationUseCase(
            simulations=ctx.simulations, settings=ctx.settings, engine_enabled=True
        )
        try:
            simulation = await criar.execute(
                query=pergunta, target_url=target_url.strip(), competitor_urls=concorrentes
            )
        except InvalidSimulationSources as exc:
            raise McpToolError(INVALID_REQUEST, str(exc), next_step="corrija as fontes") from exc
        except SimulationUnavailable as exc:  # pragma: no cover - ja barrado acima
            raise McpToolError(SIMULATION_UNAVAILABLE, str(exc)) from exc

        confirmada = await ConfirmSimulationUseCase(
            simulations=ctx.simulations, engine_enabled=True
        ).execute(simulation.id, confirmed=True)
        if ctx.queue is not None:
            ctx.queue.notify()

        orcamento = estimate_cost(
            confirmada,
            num_sources=len(concorrentes) + 1,
            max_source_chars=ctx.settings.SIM_MAX_SOURCE_CHARS,
        )
        data = SimulationBudgetData(
            simulation_id=confirmada.id,
            status=confirmada.status.value,
            query=confirmada.query,
            target_url=target_url.strip(),
            competitors=concorrentes,
            model=confirmada.model,
            judge_model=confirmada.judge_model,
            subjective_metrics=[metric.value for metric in confirmada.subjective_metrics],
            answers=confirmada.num_answers,
            total_calls=orcamento.total_calls,
            max_tokens=orcamento.max_tokens,
            engine_label=honesty_notice(confirmada.model),
        )
        aviso = await ctx.worker_warning()
        return Envelope[SimulationBudgetData](
            summary=(
                f"Simulacao {confirmada.id} enfileirada: ate {orcamento.total_calls} chamadas de "
                f"LLM em {confirmada.model}. Acompanhe em /simulations/{confirmada.id}."
            ),
            data=data,
            warnings=[aviso] if aviso else [],
        )

    return geo_simulate_visibility


def _budget_only(
    ctx: McpContext, query: str, target_url: str, competitors: list[str]
) -> Envelope[SimulationBudgetData]:
    """O orcamento sem gravar nada (CA-024.9).

    A simulacao transitoria existe so para `estimate_cost` ler os mesmos campos
    que a execucao usaria — modelo, juiz, rubricas e numero de respostas vem do
    `.env`, nao de escolha da tool. Criar o rascunho no banco so para orcar
    deixaria lixo em `simulations` toda vez que o agente perguntasse "quanto
    custa".
    """
    transitoria = Simulation(
        id=str(uuid.uuid4()),
        query=query,
        model=ctx.settings.OPENROUTER_MODEL,
        judge_model=ctx.settings.judge_model,
        temperature=ctx.settings.SIM_TEMPERATURE,
        num_answers=max(1, ctx.settings.SIM_NUM_ANSWERS),
        weight_profile=ctx.settings.WEIGHT_PROFILE,
        subjective_metrics=active_metrics(ctx.settings),
        status=SimulationStatus.DRAFT,
        total_answers=max(1, ctx.settings.SIM_NUM_ANSWERS),
        created_at=datetime.now(UTC),
    )
    orcamento = estimate_cost(
        transitoria,
        num_sources=len(competitors) + 1,
        max_source_chars=ctx.settings.SIM_MAX_SOURCE_CHARS,
    )
    data = SimulationBudgetData(
        simulation_id=None,
        status="orcamento",
        query=query,
        target_url=target_url,
        competitors=competitors,
        model=transitoria.model,
        judge_model=transitoria.judge_model,
        subjective_metrics=[metric.value for metric in transitoria.subjective_metrics],
        answers=transitoria.num_answers,
        total_calls=orcamento.total_calls,
        max_tokens=orcamento.max_tokens,
        engine_label=honesty_notice(transitoria.model),
        confirm_hint=CONFIRM_HINT,
    )
    return Envelope[SimulationBudgetData](
        summary=(
            f"Orcamento: ate {orcamento.total_calls} chamadas de LLM "
            f"({orcamento.generation_calls} respostas + {orcamento.judge_calls} do juiz) e ate "
            f"{orcamento.max_tokens} tokens, em {transitoria.model}. Nada foi executado."
        ),
        data=data,
    )
