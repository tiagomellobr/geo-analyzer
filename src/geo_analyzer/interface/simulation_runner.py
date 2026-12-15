"""Execucao de uma simulacao, montada a partir da configuracao (SPEC-022).

Mesmo papel do `AnalysisRunner`, para a outra fila: isola *como* a simulacao
roda de *quem* pede que ela rode. O worker so conhece `run(simulation_id)`.

O fetcher e criado e fechado por simulacao, como no runner de analise: ele abre
um pool HTTP, e um pool vivo entre simulacoes seguraria conexoes ociosas
enquanto a fila espera.
"""

from __future__ import annotations

import logging

from geo_analyzer.application.use_cases.run_simulation import RunSimulationUseCase
from geo_analyzer.domain.ports.llm import SimulationEngine
from geo_analyzer.domain.ports.repositories import SimulationRepository
from geo_analyzer.infrastructure.http.fetcher import HttpxHtmlFetcher
from geo_analyzer.settings import Settings

logger = logging.getLogger(__name__)


class SimulationRunner:
    """Monta e executa o `RunSimulationUseCase` de uma simulacao."""

    def __init__(
        self,
        *,
        settings: Settings,
        simulations: SimulationRepository,
        engine: SimulationEngine,
    ) -> None:
        self._settings = settings
        self._simulations = simulations
        self._engine = engine

    async def run(self, simulation_id: str) -> None:
        """Executa a rodada pendente. Nao levanta: o estado final fica na simulacao.

        Falha inesperada e logada e deixa a simulacao como esta, para que o lease
        vencido a devolva a fila — o contrario (marcar `failed` aqui) esconderia
        uma falha de infraestrutura como se fosse resultado da medicao.
        """
        fetcher = HttpxHtmlFetcher(self._settings)
        try:
            use_case = RunSimulationUseCase(
                simulations=self._simulations,
                engine=self._engine,
                fetcher=fetcher,
                settings=self._settings,
            )
            await use_case.execute(simulation_id)
        except Exception:
            logger.exception("simulacao %s terminou em erro nao tratado", simulation_id)
        finally:
            await fetcher.aclose()
