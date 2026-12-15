"""T-022.4 e T-022.5 — execucao de uma rodada (CA-022.2, CA-022.3, CA-022.5).

O caso de uso orquestra: baixar as fontes que faltam (truncadas em
`SIM_MAX_SOURCE_CHARS`), gerar `SIM_NUM_ANSWERS` respostas **em serie**,
medir PAWC/Word Count por fonte e julgar as rubricas ativas sobre a primeira
resposta. Falha de uma resposta nao derruba a rodada; rubrica desabilitada nao
gera chamada; resultado de simulacao identica e reaproveitado (CA-022.9).
"""

from __future__ import annotations

from dataclasses import replace

from geo_analyzer.application.use_cases.run_simulation import (
    ENGINE_DISABLED,
    NO_ANSWERS,
    NO_CONTENT,
    RunSimulationUseCase,
)
from geo_analyzer.domain.entities.simulation import (
    PAWC_METRIC,
    WORD_COUNT_METRIC,
    SimulationStatus,
    SubjectiveMetric,
)
from geo_analyzer.domain.metrics.comparison import VariantLabel
from geo_analyzer.domain.ports.fetcher import FetchedPage
from geo_analyzer.domain.ports.llm import LlmUnavailable
from geo_analyzer.settings import Settings
from tests.builders import page_content, settings_with
from tests.doubles import (
    FakeSimulationEngine,
    InMemorySimulationRepository,
    StubFetcher,
    simulation_fixture,
    source_fixture,
)


def _settings(**overrides: object) -> Settings:
    base = Settings(
        DATABASE_URL="postgresql+asyncpg://u:p@localhost:5432/db",
        OPENROUTER_API_KEY="sk-test",
        _env_file=None,  # type: ignore[call-arg]
    )
    return settings_with(base, **overrides)


def _fetcher(*urls: str, fail: tuple[str, ...] = ()) -> StubFetcher:
    return StubFetcher(
        {
            url: FetchedPage(url=url, content=page_content(url=url, text=f"texto da {url}"))
            for url in urls
            if url not in fail
        }
        | {url: FetchedPage(url=url, content=None, error="HTTP 500") for url in fail}
    )


async def _montar(
    repo: InMemorySimulationRepository,
    *,
    num_answers: int = 3,
    status: SimulationStatus = SimulationStatus.RUNNING,
    subjective_metrics: tuple[SubjectiveMetric, ...] = (),
    com_fontes: int = 3,
) -> None:
    await repo.add(
        replace(
            simulation_fixture(num_answers=num_answers, subjective_metrics=subjective_metrics),
            status=status,
            total_answers=num_answers,
        )
    )
    await repo.set_sources(
        [source_fixture("sim1", idx, is_target=idx == 0) for idx in range(com_fontes)]
    )


def _urls(repo: InMemorySimulationRepository) -> list[str]:
    return sorted({source.url for source in repo.sources.values()})


async def test_rodada_completa_gera_medicao_e_conclui() -> None:
    """CA-022.2: N respostas geradas, PAWC e Word Count por fonte em cada uma."""
    repo = InMemorySimulationRepository()
    await _montar(repo, num_answers=5)
    engine = FakeSimulationEngine(["O plano X é bom [1]. O plano Y cobre mais [2]."])

    final = await RunSimulationUseCase(
        simulations=repo,
        engine=engine,
        fetcher=_fetcher(*_urls(repo)),
        settings=_settings(),
    ).execute("sim1")

    assert final.status is SimulationStatus.COMPLETED
    assert len(engine.generate_calls) == 5
    runs = await repo.list_runs("sim1")
    assert len(runs) == 5
    scores = await repo.scores_for("sim1")
    for run in runs:
        metricas = {(s.source_idx, s.metric) for s in scores[run.id]}
        # 3 fontes x 2 metricas calculadas (PAWC + Word Count) por resposta.
        assert metricas == {(idx, m) for idx in range(3) for m in (PAWC_METRIC, WORD_COUNT_METRIC)}
    # O PAWC normalizado soma 1 entre as fontes de cada resposta (CA-022.4).
    for run in runs:
        total = sum(s.value for s in scores[run.id] if s.metric == PAWC_METRIC)
        assert abs(total - 1.0) < 1e-9


async def test_temperatura_da_simulacao_vai_para_a_engine() -> None:
    """0,7 e parte da definicao da medida (CA-022.2), nao default do modelo."""
    repo = InMemorySimulationRepository()
    await _montar(repo, num_answers=2)
    engine = FakeSimulationEngine()

    await RunSimulationUseCase(
        simulations=repo, engine=engine, fetcher=_fetcher(*_urls(repo)), settings=_settings()
    ).execute("sim1")

    assert {chamada["temperature"] for chamada in engine.generate_calls} == {0.7}


async def test_conteudo_das_fontes_truncado_no_limite() -> None:
    """CA-022.1: `SIM_MAX_SOURCE_CHARS` e gravado junto, com o hash (CA-022.8)."""
    repo = InMemorySimulationRepository()
    await _montar(repo, num_answers=1)
    url = _urls(repo)[0]
    texto_longo = "palavra " * 2000
    fetcher = StubFetcher(
        {url: FetchedPage(url=url, content=page_content(url=url, text=texto_longo))}
    )

    await RunSimulationUseCase(
        simulations=repo,
        engine=FakeSimulationEngine(),
        fetcher=fetcher,
        settings=_settings(SIM_MAX_SOURCE_CHARS=100),
    ).execute("sim1")

    fontes = await repo.list_sources("sim1")
    gravada = next(f for f in fontes if f.url == url)
    assert len(gravada.content) == 100
    assert gravada.content_hash


async def test_rubricas_ativas_pontuam_cada_fonte_na_primeira_resposta() -> None:
    """CA-022.5: 7 notas por fonte, so na primeira resposta que veio."""
    repo = InMemorySimulationRepository()
    sete = tuple(SubjectiveMetric)
    await _montar(repo, num_answers=3, subjective_metrics=sete)
    engine = FakeSimulationEngine(rubric_scores={SubjectiveMetric.RELEVANCE.value: 5.0})

    await RunSimulationUseCase(
        simulations=repo, engine=engine, fetcher=_fetcher(*_urls(repo)), settings=_settings()
    ).execute("sim1")

    # 7 rubricas x 3 fontes, uma passada so: e o que a CA-022.7 orca.
    assert len(engine.judge_calls) == 7 * 3
    runs = await repo.list_runs("sim1")
    scores = await repo.scores_for("sim1")
    notas = [s for s in scores[runs[0].id] if s.metric == SubjectiveMetric.RELEVANCE.value]
    assert {s.value for s in notas} == {5.0}
    # As outras respostas nao foram julgadas: so metricas calculadas.
    for run in runs[1:]:
        assert {s.metric for s in scores[run.id]} == {PAWC_METRIC, WORD_COUNT_METRIC}


async def test_rubrica_desabilitada_nao_gera_chamada() -> None:
    """CA-022.5: `SIM_SUBJECTIVE_METRICS` controla exatamente o que se paga."""
    repo = InMemorySimulationRepository()
    await _montar(repo, num_answers=2, subjective_metrics=(SubjectiveMetric.INFLUENCE,))
    engine = FakeSimulationEngine()

    await RunSimulationUseCase(
        simulations=repo, engine=engine, fetcher=_fetcher(*_urls(repo)), settings=_settings()
    ).execute("sim1")

    assert {c["metric"] for c in engine.judge_calls} == {SubjectiveMetric.INFLUENCE.value}


async def test_citacao_alucinada_fica_registrada_na_resposta() -> None:
    """CA-022.3: `[0]` e `[9]` nao creditam ninguem, mas ficam registrados."""
    repo = InMemorySimulationRepository()
    await _montar(repo, num_answers=1)
    engine = FakeSimulationEngine(["Nada [0]. Tudo [2]. Demais [9]."])

    await RunSimulationUseCase(
        simulations=repo, engine=engine, fetcher=_fetcher(*_urls(repo)), settings=_settings()
    ).execute("sim1")

    (run,) = await repo.list_runs("sim1")
    assert run.hallucinated == (0, 9)
    scores = await repo.scores_for("sim1")
    pawc_fonte_1 = next(s for s in scores[run.id] if s.metric == PAWC_METRIC and s.source_idx == 1)
    assert pawc_fonte_1.value == 1.0  # a unica citacao valida ficou com tudo


async def test_falha_de_uma_resposta_nao_derruba_a_rodada() -> None:
    """Em serie de proposito: o que ja veio continua medido."""
    repo = InMemorySimulationRepository()
    await _montar(repo, num_answers=3)
    engine = FakeSimulationEngine(["Resposta boa [1].", LlmUnavailable("429"), "Outra boa [2]."])

    final = await RunSimulationUseCase(
        simulations=repo, engine=engine, fetcher=_fetcher(*_urls(repo)), settings=_settings()
    ).execute("sim1")

    assert final.status is SimulationStatus.COMPLETED
    assert len(await repo.list_runs("sim1")) == 2


async def test_nenhuma_resposta_utilizavel_falha_a_rodada() -> None:
    repo = InMemorySimulationRepository()
    await _montar(repo, num_answers=2)
    engine = FakeSimulationEngine([LlmUnavailable("sem credito")])

    final = await RunSimulationUseCase(
        simulations=repo, engine=engine, fetcher=_fetcher(*_urls(repo)), settings=_settings()
    ).execute("sim1")

    assert final.status is SimulationStatus.FAILED
    assert final.error_message == NO_ANSWERS


async def test_sem_chave_a_rodada_falha_com_a_explicacao() -> None:
    """CA-022.7: a simulacao e a unica funcionalidade sem fallback heuristico."""
    repo = InMemorySimulationRepository()
    await _montar(repo)
    engine = FakeSimulationEngine(enabled=False)

    final = await RunSimulationUseCase(
        simulations=repo, engine=engine, fetcher=_fetcher(*_urls(repo)), settings=_settings()
    ).execute("sim1")

    assert final.status is SimulationStatus.FAILED
    assert final.error_message == ENGINE_DISABLED
    assert engine.generate_calls == []


async def test_nenhuma_fonte_baixada_falha_a_rodada() -> None:
    repo = InMemorySimulationRepository()
    await _montar(repo)

    final = await RunSimulationUseCase(
        simulations=repo,
        engine=FakeSimulationEngine(),
        fetcher=_fetcher(*_urls(repo), fail=tuple(_urls(repo))),
        settings=_settings(),
    ).execute("sim1")

    assert final.status is SimulationStatus.FAILED
    assert final.error_message == NO_CONTENT


async def test_fonte_que_nao_baixou_continua_na_lista_com_o_erro() -> None:
    """Retira-la mudaria a numeracao — e com ela o `[n]` de toda citacao."""
    repo = InMemorySimulationRepository()
    await _montar(repo, num_answers=1)
    urls = _urls(repo)
    falha = urls[1]

    final = await RunSimulationUseCase(
        simulations=repo,
        engine=FakeSimulationEngine(),
        fetcher=_fetcher(*urls, fail=(falha,)),
        settings=_settings(),
    ).execute("sim1")

    assert final.status is SimulationStatus.COMPLETED
    fontes = await repo.list_sources("sim1")
    quebrada = next(f for f in fontes if f.url == falha)
    assert quebrada.fetch_error == "HTTP 500"
    assert quebrada.content == ""


async def test_fonte_que_ja_tem_conteudo_nao_e_baixada_de_novo() -> None:
    """CA-022.6: a rodada da variante compara com os mesmos concorrentes."""
    repo = InMemorySimulationRepository()
    await _montar(repo, num_answers=1)
    await repo.set_sources(
        [source_fixture("sim1", 0, is_target=True, content="ja baixado")]
        + [source_fixture("sim1", idx) for idx in (1, 2)]
    )
    fetcher = _fetcher(*_urls(repo))

    await RunSimulationUseCase(
        simulations=repo, engine=FakeSimulationEngine(), fetcher=fetcher, settings=_settings()
    ).execute("sim1")

    assert "https://fonte0.exemplo.com/pagina" not in fetcher.requested
    assert sorted(fetcher.requested) == [
        "https://fonte1.exemplo.com/pagina",
        "https://fonte2.exemplo.com/pagina",
    ]


async def test_resultado_identico_e_reaproveitado_do_cache() -> None:
    """CA-022.9: mesma query, fontes, modelo, temperatura e N — sem nova chamada."""
    repo = InMemorySimulationRepository()
    await _montar(repo, num_answers=2)
    settings = _settings()
    engine = FakeSimulationEngine(["Resposta [1]."])

    await RunSimulationUseCase(
        simulations=repo, engine=engine, fetcher=_fetcher(*_urls(repo)), settings=settings
    ).execute("sim1")
    assert len(engine.generate_calls) == 2

    # Segunda simulacao identica (mesma query e fontes com o mesmo conteudo).
    gemea = replace(
        simulation_fixture(simulation_id="sim2", num_answers=2),
        status=SimulationStatus.RUNNING,
        total_answers=2,
    )
    await repo.add(gemea)
    original = await repo.list_sources("sim1")
    await repo.set_sources(
        [source_fixture("sim2", f.idx, is_target=f.is_target, content=f.content) for f in original]
    )

    final = await RunSimulationUseCase(
        simulations=repo, engine=engine, fetcher=_fetcher(*_urls(repo)), settings=settings
    ).execute("sim2")

    assert final.status is SimulationStatus.COMPLETED
    assert len(engine.generate_calls) == 2  # nenhuma chamada nova
    assert len(await repo.list_runs("sim2")) == 2
    assert final.cache_key == (await repo.get("sim1")).cache_key  # type: ignore[union-attr]


async def test_rodada_da_variante_e_registrada_com_o_rotulo_certo() -> None:
    """CA-022.6: cada rodada e uma passada completa, com o rotulo dela."""
    repo = InMemorySimulationRepository()
    await _montar(repo, num_answers=1)
    await repo.set_sources(
        [
            source_fixture(
                "sim1", idx, is_target=idx == 0, variant=VariantLabel.VARIANT, content="texto"
            )
            for idx in range(3)
        ]
    )
    atual = await repo.get("sim1")
    await repo.save(replace(atual, pending_variant=VariantLabel.VARIANT))  # type: ignore[arg-type]

    await RunSimulationUseCase(
        simulations=repo,
        engine=FakeSimulationEngine(),
        fetcher=_fetcher(*_urls(repo)),
        settings=_settings(),
    ).execute("sim1")

    runs = await repo.list_runs("sim1", variant=VariantLabel.VARIANT)
    assert len(runs) == 1
