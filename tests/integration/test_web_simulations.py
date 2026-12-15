"""T-022.6 a T-022.9 — rotas da simulacao de visibilidade.

Sem banco e sem rede: repositorios dublês em memoria por `dependency_overrides`.
O que se verifica e a borda — a confirmacao explicita do custo (CA-022.7), o
rotulo de honestidade em todo resultado (CA-022.8), a validacao de SSRF da
CA-001.2 valendo tambem para as fontes e o progresso por SSE.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from dataclasses import replace
from pathlib import Path

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from geo_analyzer.domain.entities.activity import ActivityAction
from geo_analyzer.domain.entities.simulation import SimulationStatus
from geo_analyzer.domain.metrics.comparison import VariantLabel
from geo_analyzer.infrastructure.pdf.cache import PdfCache
from geo_analyzer.interface.deps import (
    get_activity_log,
    get_host_resolver,
    get_job_repository,
    get_simulation_queue,
    get_simulation_repository,
)
from geo_analyzer.main import create_app
from geo_analyzer.settings import Settings
from tests.builders import settings_with
from tests.doubles import (
    InMemoryActivityLog,
    InMemoryJobRepository,
    InMemorySimulationRepository,
    StubResolver,
    simulation_fixture,
    source_fixture,
)

ALVO = "https://meu-site.com/pagina"
FORM = {"query": "qual o melhor plano de saude para MEI?", "target_url": ALVO}


def _settings(*, com_chave: bool = True) -> Settings:
    return settings_with(
        Settings(
            DATABASE_URL="postgresql+asyncpg://geo:geo@127.0.0.1:5433/geo_test",
            OPENROUTER_API_KEY="sk-test" if com_chave else "",
            _env_file=None,  # type: ignore[call-arg]
        )
    )


class SpyQueue:
    """Worker embutido de mentira: conta quantas vezes foi acordado."""

    def __init__(self) -> None:
        self.notified = 0

    def notify(self) -> None:
        self.notified += 1


@pytest.fixture
def simulations() -> InMemorySimulationRepository:
    return InMemorySimulationRepository()


@pytest.fixture
def activity() -> InMemoryActivityLog:
    return InMemoryActivityLog()


@pytest.fixture
def queue() -> SpyQueue:
    return SpyQueue()


def _app(
    simulations: InMemorySimulationRepository,
    activity: InMemoryActivityLog,
    queue: SpyQueue,
    tmp_path: Path,
    *,
    com_chave: bool = True,
    resolver: StubResolver | None = None,
) -> FastAPI:
    app = create_app(_settings(com_chave=com_chave))
    app.dependency_overrides[get_simulation_repository] = lambda: simulations
    app.dependency_overrides[get_job_repository] = lambda: InMemoryJobRepository()
    app.dependency_overrides[get_activity_log] = lambda: activity
    app.dependency_overrides[get_simulation_queue] = lambda: queue
    app.dependency_overrides[get_host_resolver] = lambda: resolver or StubResolver()
    app.state.pdf_cache = PdfCache(tmp_path / "pdf-cache")
    return app


@pytest.fixture
async def web(
    simulations: InMemorySimulationRepository,
    activity: InMemoryActivityLog,
    queue: SpyQueue,
    tmp_path: Path,
) -> AsyncIterator[AsyncClient]:
    app = _app(simulations, activity, queue, tmp_path)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        yield client


# ------------------------------------------------------------------ historico (CA-022.9)


async def test_historico_lista_e_filtra(
    web: AsyncClient, simulations: InMemorySimulationRepository
) -> None:
    await simulations.add(simulation_fixture(simulation_id="s1", query="plano de saude MEI"))
    await simulations.add(simulation_fixture(simulation_id="s2", query="melhor academia"))
    await simulations.set_sources([source_fixture("s1", 0, is_target=True)])

    response = await web.get("/simulations")
    assert response.status_code == 200
    assert "plano de saude MEI" in response.text and "melhor academia" in response.text

    filtrada = await web.get("/simulations", params={"query": "academia"})
    assert "melhor academia" in filtrada.text
    assert "plano de saude MEI" not in filtrada.text


async def test_historico_mostra_a_pagina_medida(
    web: AsyncClient, simulations: InMemorySimulationRepository
) -> None:
    """A URL alvo distingue duas execuções da mesma pergunta (CA-022.9)."""
    await simulations.add(simulation_fixture())
    await simulations.set_sources(
        [source_fixture("sim1", 0, is_target=True), source_fixture("sim1", 1)]
    )

    response = await web.get("/simulations")

    alvo = (await simulations.list_sources("sim1"))[0]
    concorrente = (await simulations.list_sources("sim1"))[1]
    assert alvo.url in response.text
    assert concorrente.url not in response.text


async def test_historico_sem_chave_mostra_o_aviso(tmp_path: Path) -> None:
    """CA-022.7: sem `OPENROUTER_API_KEY` a funcionalidade inteira se explica."""
    app = _app(
        InMemorySimulationRepository(), InMemoryActivityLog(), SpyQueue(), tmp_path, com_chave=False
    )
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as web:
        response = await web.get("/simulations")

    assert response.status_code == 200
    assert "OPENROUTER_API_KEY" in response.text
    assert 'id="new-simulation"' not in response.text


# ------------------------------------------------------------------ formulario (CA-022.7)


async def test_formulario_mostra_o_custo_antes_de_executar(web: AsyncClient) -> None:
    response = await web.get("/simulations/new")

    assert response.status_code == 200
    assert "Estimativa de custo" in response.text
    assert "chamadas de LLM" in response.text
    assert 'name="confirm_cost"' in response.text
    # CA-022.8: o rotulo de honestidade ja aparece no orcamento.
    assert "engine simulada" in response.text
    # Teto de tokens legivel: sem separador, 98100 e 981000 sao a mesma mancha.
    import re

    assert re.search(r"\d{1,3}(\.\d{3})+ tokens", response.text), response.text


async def test_criar_sem_confirmar_guarda_rascunho_e_nao_dispara(
    web: AsyncClient, simulations: InMemorySimulationRepository, queue: SpyQueue
) -> None:
    """CA-022.7: `confirm_cost` ausente nao dispara nada — e o ato explicito."""
    response = await web.post("/simulations", data=FORM, follow_redirects=False)

    assert response.status_code == 303
    (simulacao,) = list(simulations.simulations.values())
    assert simulacao.status is SimulationStatus.DRAFT
    assert queue.notified == 0
    assert response.headers["location"] == f"/simulations/{simulacao.id}"


async def test_criar_confirmando_enfileira(
    web: AsyncClient, simulations: InMemorySimulationRepository, queue: SpyQueue
) -> None:
    response = await web.post(
        "/simulations", data=FORM | {"confirm_cost": "true"}, follow_redirects=False
    )

    assert response.status_code == 303
    (simulacao,) = list(simulations.simulations.values())
    assert simulacao.status is SimulationStatus.PENDING
    assert queue.notified == 1


async def test_criar_sem_chave_recusa_com_409(tmp_path: Path) -> None:
    app = _app(
        InMemorySimulationRepository(), InMemoryActivityLog(), SpyQueue(), tmp_path, com_chave=False
    )
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as web:
        response = await web.post("/simulations", data=FORM)

    assert response.status_code == 409
    assert "OPENROUTER_API_KEY" in response.text


async def test_criar_com_host_privado_e_barrado_antes_de_criar(
    tmp_path: Path, simulations: InMemorySimulationRepository
) -> None:
    """CA-001.2 vale para as fontes: a simulacao e um pedido de buscar 5 URLs."""
    resolver = StubResolver(ips={"meu-site.com": ("10.0.0.1",)})
    app = _app(simulations, InMemoryActivityLog(), SpyQueue(), tmp_path, resolver=resolver)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as web:
        response = await web.post("/simulations", data=FORM)

    assert response.status_code == 400
    assert simulations.simulations == {}


async def test_criar_com_url_repetida_reexibe_o_formulario_com_erro(web: AsyncClient) -> None:
    response = await web.post(
        "/simulations",
        data=FORM | {"competitor_urls": [ALVO]},
    )

    assert response.status_code == 400
    assert "duas vezes" in response.text
    # O que foi digitado volta preenchido.
    assert FORM["query"] in response.text


# ------------------------------------------------------------------ confirmar rascunho (CA-022.7)


async def test_run_de_rascunho_sem_confirmar_devolve_400(
    web: AsyncClient, simulations: InMemorySimulationRepository, queue: SpyQueue
) -> None:
    """CA-022.7: execucao nao dispara sem a confirmacao explicita do custo."""
    await simulations.add(simulation_fixture())

    response = await web.post("/simulations/sim1/run", data={}, follow_redirects=False)

    assert response.status_code == 400
    assert (await simulations.get("sim1")).status is SimulationStatus.DRAFT  # type: ignore[union-attr]
    assert queue.notified == 0


async def test_run_de_rascunho_confirmado_enfileira(
    web: AsyncClient, simulations: InMemorySimulationRepository, queue: SpyQueue
) -> None:
    await simulations.add(simulation_fixture())

    response = await web.post(
        "/simulations/sim1/run", data={"confirm_cost": "true"}, follow_redirects=False
    )

    assert response.status_code == 303
    assert (await simulations.get("sim1")).status is SimulationStatus.PENDING  # type: ignore[union-attr]
    assert queue.notified == 1


async def test_run_de_simulacao_inexistente_devolve_404(web: AsyncClient) -> None:
    response = await web.post("/simulations/nada/run", data={"confirm_cost": "true"})

    assert response.status_code == 404


# ------------------------------------------------------------------ resultado (CA-022.8)


async def test_resultado_mostra_o_rotulo_de_honestidade(
    web: AsyncClient, simulations: InMemorySimulationRepository
) -> None:
    """CA-022.8: todo resultado informa que a engine e simulada, com o modelo."""
    await simulations.add(simulation_fixture(status=SimulationStatus.COMPLETED))
    await simulations.set_sources([source_fixture("sim1", 0, is_target=True)])

    response = await web.get("/simulations/sim1")

    assert response.status_code == 200
    assert "engine simulada: engine/teste" in response.text
    assert "Não é medição do Perplexity" in response.text


async def test_rascunho_mostra_o_orcamento_e_o_botao_de_confirmar(
    web: AsyncClient, simulations: InMemorySimulationRepository
) -> None:
    await simulations.add(simulation_fixture())
    await simulations.set_sources([source_fixture("sim1", 0, is_target=True)])

    response = await web.get("/simulations/sim1")

    assert response.status_code == 200
    assert 'id="cost-confirmation"' in response.text
    assert "nada foi gasto ainda" in response.text


async def test_resultado_em_andamento_abre_o_stream_de_progresso(
    web: AsyncClient, simulations: InMemorySimulationRepository
) -> None:
    """T-022.6: a tela de progresso assina o SSE da simulacao."""
    await simulations.add(
        replace(
            simulation_fixture(status=SimulationStatus.RUNNING),
            processed_answers=2,
            total_answers=5,
        )
    )

    response = await web.get("/simulations/sim1")

    assert response.status_code == 200
    assert "/simulations/sim1/status" in response.text
    assert "2/5" in response.text


async def test_resultado_inexistente_devolve_404(web: AsyncClient) -> None:
    assert (await web.get("/simulations/nada")).status_code == 404


async def test_resultado_renderiza_a_tabela_da_rodada_com_as_metricas(
    web: AsyncClient, simulations: InMemorySimulationRepository
) -> None:
    """A tabela so existe com dados: PAWC por fonte, rubricas e a marca do alvo."""
    from geo_analyzer.domain.entities.simulation import (
        PAWC_METRIC,
        SimulationRun,
        SimulationScore,
        SubjectiveMetric,
    )

    await simulations.add(
        replace(
            simulation_fixture(
                status=SimulationStatus.COMPLETED,
                subjective_metrics=(SubjectiveMetric.RELEVANCE,),
            ),
            processed_answers=1,
            total_answers=1,
        )
    )
    await simulations.set_sources(
        [
            source_fixture("sim1", 0, is_target=True, content="alvo"),
            source_fixture("sim1", 1, content="concorrente"),
        ]
    )
    await simulations.add_run(
        SimulationRun(
            id="sim1-r0",
            simulation_id="sim1",
            variant_label=VariantLabel.ORIGINAL,
            answer_index=0,
            raw_answer="A resposta cita [1] e [2].",
            hallucinated=(9,),
        ),
        [
            SimulationScore(run_id="", source_idx=0, metric=PAWC_METRIC, value=0.65),
            SimulationScore(run_id="", source_idx=1, metric=PAWC_METRIC, value=0.35),
            SimulationScore(run_id="", source_idx=0, metric="relevance", value=4.0),
            SimulationScore(run_id="", source_idx=1, metric="relevance", value=3.0),
        ],
    )

    response = await web.get("/simulations/sim1")

    assert response.status_code == 200
    assert "65,0%" in response.text and "35,0%" in response.text
    assert "alvo" in response.text
    # O cabecalho da rubrica e texto de tela, nao o valor do enum.
    assert "relevância" in response.text
    assert ">relevance<" not in response.text
    assert "alucinada" in response.text  # CA-022.3: a citacao descartada aparece
    assert "A resposta cita [1] e [2]." in response.text


async def _rodada_cheia(
    simulations: InMemorySimulationRepository, *, fontes: int, rubricas: tuple
) -> None:
    """Simulacao concluida com `fontes` fontes e todas as `rubricas` pontuadas."""
    from geo_analyzer.domain.entities.simulation import (
        PAWC_METRIC,
        WORD_COUNT_METRIC,
        SimulationRun,
        SimulationScore,
    )

    await simulations.add(
        replace(
            simulation_fixture(status=SimulationStatus.COMPLETED, subjective_metrics=rubricas),
            processed_answers=3,
            total_answers=3,
        )
    )
    await simulations.set_sources(
        [
            source_fixture("sim1", idx, is_target=idx == 0, content=f"fonte {idx}")
            for idx in range(fontes)
        ]
    )
    for resposta in range(3):
        notas: list[SimulationScore] = []
        for idx in range(fontes):
            parte = (fontes - idx) / sum(range(1, fontes + 1))
            notas += [
                SimulationScore(run_id="", source_idx=idx, metric=PAWC_METRIC, value=parte),
                SimulationScore(run_id="", source_idx=idx, metric=WORD_COUNT_METRIC, value=parte),
            ]
            if resposta == 0:
                notas += [
                    SimulationScore(
                        run_id="", source_idx=idx, metric=metric.value, value=5.0 - idx * 0.5
                    )
                    for metric in rubricas
                ]
        await simulations.add_run(
            SimulationRun(
                id=f"sim1-r{resposta}",
                simulation_id="sim1",
                variant_label=VariantLabel.ORIGINAL,
                answer_index=resposta,
                raw_answer="A resposta cita [1].",
            ),
            notas,
        )


def _linhas_da_tabela(html: str) -> list[list[str]]:
    """Celulas por linha do corpo da tabela da rodada, na ordem do HTML."""
    import re

    corpo = html.split("<tbody", 1)[1].split("</tbody>", 1)[0]
    return [re.findall(r"<td[ >]", linha) for linha in corpo.split("<tr")[1:]]


async def test_tabela_da_rodada_tem_uma_celula_por_cabecalho(
    web: AsyncClient, simulations: InMemorySimulationRepository
) -> None:
    """Com as 7 rubricas ligadas, cabeçalho e linhas continuam alinhados.

    E o caso que estoura a largura do cartao: 5 fontes e 12 colunas. Uma coluna
    condicional a mais no `thead` que no `tbody` desalinha a tabela inteira, e o
    navegador nao reclama — a tabela so fica errada.
    """
    import re

    from geo_analyzer.domain.entities.simulation import SubjectiveMetric

    await _rodada_cheia(simulations, fontes=5, rubricas=tuple(SubjectiveMetric))

    response = await web.get("/simulations/sim1")

    assert response.status_code == 200
    cabecalhos = re.findall(r"<th[ >]", response.text.split("<thead", 1)[1].split("</thead>", 1)[0])
    linhas = _linhas_da_tabela(response.text)
    assert len(linhas) == 5
    assert all(len(celulas) == len(cabecalhos) for celulas in linhas)
    # 7 rubricas + fonte + PAWC + word count + media + media calibrada
    assert len(cabecalhos) == 12
    # A tabela larga rola dentro do cartao em vez de vazar para fora dele.
    assert "overflow-x-auto" in response.text


async def test_media_calibrada_some_quando_nao_acrescenta_nada(
    web: AsyncClient, simulations: InMemorySimulationRepository
) -> None:
    """CA-022.5: com 2 fontes a calibração reproduz o PAWC por construção.

    Mostrar a coluna faria o usuário ler como confirmação das rubricas o que é
    só um efeito de ter duas amostras.
    """
    from geo_analyzer.domain.entities.simulation import SubjectiveMetric

    await _rodada_cheia(simulations, fontes=2, rubricas=(SubjectiveMetric.RELEVANCE,))

    response = await web.get("/simulations/sim1")

    cabecalhos = response.text.split("<thead", 1)[1].split("</thead>", 1)[0]
    assert "média calibrada" not in cabecalhos
    assert "média 1–5" in cabecalhos
    # ... e a tela explica a ausência, em vez de apenas omitir a coluna.
    assert "menos de 3 fontes julgadas" in response.text


async def test_resultado_mostra_o_que_reproduz_a_medicao(
    web: AsyncClient, simulations: InMemorySimulationRepository
) -> None:
    """CA-022.8: modelo, juiz, temperatura, N, data e hash das fontes na tela.

    O hash e o que distingue duas medicoes da mesma URL feitas sobre conteudos
    diferentes; sem ele exibido, o relatorio nao e reproduzivel por quem o le.
    """
    from geo_analyzer.domain.entities.simulation import (
        PAWC_METRIC,
        SimulationRun,
        SimulationScore,
        content_fingerprint,
    )

    await simulations.add(simulation_fixture(status=SimulationStatus.COMPLETED))
    await simulations.set_sources([source_fixture("sim1", 0, is_target=True, content="alvo")])
    await simulations.add_run(
        SimulationRun(
            id="sim1-r0",
            simulation_id="sim1",
            variant_label=VariantLabel.ORIGINAL,
            answer_index=0,
            raw_answer="Resposta [1].",
        ),
        [SimulationScore(run_id="", source_idx=0, metric=PAWC_METRIC, value=1.0)],
    )

    response = await web.get("/simulations/sim1")

    assert response.status_code == 200
    assert content_fingerprint("alvo")[:16] in response.text
    assert "Reprodutibilidade desta rodada" in response.text
    assert "juiz/teste" in response.text  # SIM_JUDGE_MODEL efetivo da simulacao


# ------------------------------------------------------------------ variante (CA-022.6)


async def test_controle_identity_enfileira_a_rodada(
    web: AsyncClient, simulations: InMemorySimulationRepository, queue: SpyQueue
) -> None:
    await simulations.add(simulation_fixture(status=SimulationStatus.COMPLETED))
    await simulations.set_sources([source_fixture("sim1", 0, is_target=True, content="original")])

    response = await web.post(
        "/simulations/sim1/variant", data={"control": "true"}, follow_redirects=False
    )

    assert response.status_code == 303
    simulacao = await simulations.get("sim1")
    assert simulacao.pending_variant is VariantLabel.IDENTITY  # type: ignore[union-attr]
    assert queue.notified == 1


async def test_variante_sem_texto_nem_url_devolve_400(
    web: AsyncClient, simulations: InMemorySimulationRepository
) -> None:
    await simulations.add(simulation_fixture(status=SimulationStatus.COMPLETED))
    await simulations.set_sources([source_fixture("sim1", 0, is_target=True, content="original")])

    response = await web.post("/simulations/sim1/variant", data={})

    assert response.status_code == 400


# ------------------------------------------------------------------ excluir


async def test_excluir_remove_e_registra(
    web: AsyncClient, simulations: InMemorySimulationRepository, activity: InMemoryActivityLog
) -> None:
    await simulations.add(simulation_fixture())

    response = await web.post("/simulations/sim1/delete", follow_redirects=False)

    assert response.status_code == 303
    assert await simulations.get("sim1") is None
    assert any(e.action is ActivityAction.SIMULATION_DELETED for e in activity.entries)


# ------------------------------------------------------------------ progresso por SSE


async def test_stream_de_progresso_emite_o_estado_e_encerra_no_terminal(
    web: AsyncClient, simulations: InMemorySimulationRepository
) -> None:
    """T-022.6: o SSE emite o retrato e encerra quando a simulacao termina."""
    await simulations.add(
        replace(
            simulation_fixture(status=SimulationStatus.COMPLETED),
            processed_answers=5,
            total_answers=5,
        )
    )

    async with web.stream("GET", "/simulations/sim1/status") as response:
        assert response.status_code == 200
        assert response.headers["content-type"].startswith("text/event-stream")
        corpo = ""
        async for chunk in response.aiter_text():
            corpo += chunk
            if '"status": "completed"' in corpo:
                break

    assert '"status": "completed"' in corpo
    assert '"processed_answers": 5' in corpo


async def test_stream_de_progresso_de_simulacao_inexistente_devolve_404(web: AsyncClient) -> None:
    assert (await web.get("/simulations/nada/status")).status_code == 404
