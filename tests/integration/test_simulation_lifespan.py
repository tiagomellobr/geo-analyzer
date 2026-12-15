"""T-022.6 — a fila de simulacoes montada pela subida do app (SPEC-022).

Os testes de rota da simulacao trocam o repositorio por um dublê (`dependency_
overrides`), o que e certo para exercitar as regras das telas — e justamente por
isso **nao** cobre o fio entre `open_runtime`, `app.state` e o worker embutido.
Um `app.state.simulation_repository` esquecido no lifespan passaria por todos
eles e quebraria no primeiro uso real.

Aqui o fio esta sob teste: a subida monta o repositorio SQL, a rota o usa sem
override nenhum e o worker embutido consome a fila de simulacoes do banco de
verdade ate a rodada concluir.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Callable

import httpx
import pytest
import respx
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy import delete
from sqlalchemy.ext.asyncio import AsyncEngine

from geo_analyzer.domain.entities.simulation import SimulationStatus
from geo_analyzer.infrastructure.db.engine import create_session_factory
from geo_analyzer.infrastructure.db.models import SimulationRow, WorkerHeartbeatRow
from geo_analyzer.infrastructure.db.repositories import SqlSimulationRepository
from geo_analyzer.infrastructure.http import resolver as resolver_module
from geo_analyzer.interface.deps import get_host_resolver
from geo_analyzer.main import create_app
from geo_analyzer.settings import Settings
from tests.builders import settings_with as _with
from tests.doubles import StubResolver
from tests.unit.infrastructure.llm.test_openrouter import CHAT_URL, MODEL, MODELS_URL

ALVO = "https://alvo.exemplo/pagina"
CONCORRENTE = "https://rival.exemplo/pagina"
PAGINA = (
    "<!doctype html><html><head><title>Planos</title></head><body><main>"
    "<h1>Planos</h1><p>Segundo a ANS, o plano para MEI cobre consultas e exames.</p>"
    "</main></body></html>"
)
RESPOSTA = "O plano para MEI cobre consultas [1]. O rival cobre exames [2]."
TIMEOUT = 15.0


async def _resolved(self: object, host: str) -> tuple[str, ...]:
    return ("93.184.216.34",)


@pytest.fixture(autouse=True)
def _sem_dns(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(resolver_module.SystemHostResolver, "resolve", _resolved)


@pytest.fixture
async def clean_db(db_engine: AsyncEngine) -> AsyncIterator[SqlSimulationRepository]:
    factory = create_session_factory(db_engine)

    async def limpar() -> None:
        async with factory() as session, session.begin():
            await session.execute(delete(SimulationRow))
            await session.execute(delete(WorkerHeartbeatRow))

    await limpar()
    yield SqlSimulationRepository(factory)
    await limpar()


def _settings(settings: Settings, **overrides: object) -> Settings:
    """Configuracao com IA ligada e a simulacao enxuta para o teste.

    Sem rubricas (`SIM_SUBJECTIVE_METRICS=""`) e com duas respostas: o que esta
    sob teste e o fio da fila, nao a contagem de chamadas ao juiz, que os testes
    do caso de uso ja cobrem.
    """
    base: dict[str, object] = {
        "OPENROUTER_API_KEY": "sk-test-123",
        "OPENROUTER_BASE_URL": CHAT_URL.removesuffix("/chat/completions"),
        "OPENROUTER_MODEL": MODEL,
        "SIM_NUM_ANSWERS": 2,
        "SIM_SUBJECTIVE_METRICS": "",
        "RUN_EMBEDDED_WORKER": False,
    }
    base.update(overrides)
    return _with(settings, **base)


def _app(settings: Settings, **overrides: object) -> FastAPI:
    app = create_app(_settings(settings, **overrides))
    app.dependency_overrides[get_host_resolver] = lambda: StubResolver()
    return app


def _mock_openrouter() -> respx.Route:
    respx.get(MODELS_URL).mock(return_value=httpx.Response(200, json={"data": [{"id": MODEL}]}))
    respx.get(ALVO).mock(return_value=httpx.Response(200, html=PAGINA))
    respx.get(CONCORRENTE).mock(return_value=httpx.Response(200, html=PAGINA))
    return respx.post(CHAT_URL).mock(
        return_value=httpx.Response(
            200,
            json={
                "choices": [{"message": {"content": RESPOSTA}}],
                "usage": {"prompt_tokens": 10, "completion_tokens": 20},
            },
        )
    )


async def _until(check: Callable[[], object]) -> None:
    async def wait() -> None:
        while not await check():  # type: ignore[misc]
            await asyncio.sleep(0.05)

    await asyncio.wait_for(wait(), timeout=TIMEOUT)


@pytest.mark.db
@respx.mock
async def test_lifespan_monta_o_repositorio_de_simulacoes(
    settings: Settings, clean_db: SqlSimulationRepository
) -> None:
    """A rota encontra o repositorio SQL ja montado, sem override nenhum."""
    _mock_openrouter()
    app = _app(settings)

    assert app.state.simulation_repository is None, "antes do lifespan nao ha repositorio"

    async with app.router.lifespan_context(app):
        assert isinstance(app.state.simulation_repository, SqlSimulationRepository)
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            assert (await client.get("/simulations")).status_code == 200
            assert (await client.get("/simulations/new")).status_code == 200


@pytest.mark.db
@respx.mock
async def test_simulacao_criada_pela_ui_fica_na_fila_sem_worker(
    settings: Settings, clean_db: SqlSimulationRepository
) -> None:
    """`RUN_EMBEDDED_WORKER=false`: a rodada espera no banco, como um job."""
    _mock_openrouter()
    app = _app(settings)

    async with app.router.lifespan_context(app):
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            criar = await client.post(
                "/simulations",
                data={
                    "query": "qual o melhor plano para MEI?",
                    "target_url": ALVO,
                    "competitor_urls": [CONCORRENTE],
                    "confirm_cost": "true",
                },
            )
    assert criar.status_code == 303
    simulation_id = criar.headers["location"].split("/")[-1]

    simulacao = await clean_db.get(simulation_id)
    assert simulacao is not None
    assert simulacao.status is SimulationStatus.PENDING
    fontes = await clean_db.list_sources(simulation_id)
    assert [source.url for source in fontes] == [ALVO, CONCORRENTE]
    assert fontes[0].is_target is True


@pytest.mark.db
@respx.mock
async def test_worker_embutido_roda_a_simulacao_da_fila(
    settings: Settings, clean_db: SqlSimulationRepository
) -> None:
    """CA-022.2: com o worker embutido, a rodada sai da fila e conclui sozinha."""
    chat = _mock_openrouter()
    app = _app(settings, RUN_EMBEDDED_WORKER=True)

    async with app.router.lifespan_context(app):
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            criar = await client.post(
                "/simulations",
                data={
                    "query": "qual o melhor plano para MEI?",
                    "target_url": ALVO,
                    "competitor_urls": [CONCORRENTE],
                    "confirm_cost": "true",
                },
            )
            simulation_id = criar.headers["location"].split("/")[-1]

            async def concluida() -> bool:
                atual = await clean_db.get(simulation_id)
                return atual is not None and atual.status.is_terminal

            await _until(concluida)
            resultado = await client.get(f"/simulations/{simulation_id}")

    simulacao = await clean_db.get(simulation_id)
    assert simulacao is not None
    assert simulacao.status is SimulationStatus.COMPLETED
    assert simulacao.attempts == 1
    # Duas respostas pedidas, duas geracoes: sem rubricas, nao ha chamada extra.
    assert chat.call_count == 2
    runs = await clean_db.list_runs(simulation_id)
    assert [run.answer_index for run in runs] == [0, 1]
    assert all(run.raw_answer == RESPOSTA for run in runs)
    # CA-022.4: a fonte citada na primeira sentenca pontua mais que a da ultima.
    scores = await clean_db.scores_for(simulation_id)
    pawc = {
        score.source_idx: score.value
        for notas in scores.values()
        for score in notas
        if score.metric == "pawc"
    }
    assert pawc[0] > pawc[1]
    assert resultado.status_code == 200
    assert "engine simulada" in resultado.text
