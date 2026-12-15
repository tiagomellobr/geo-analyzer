"""T-022.6 a T-022.8 — montagem, confirmacao e rodadas de uma simulacao.

As regras de borda da SPEC-022 sem rede nem banco: a simulacao nasce rascunho
com as fontes na ordem do prompt (CA-022.1), **nao** executa sem a confirmacao
explicita do custo (CA-022.7) e a rodada da variante troca so a fonte alvo
(CA-022.6).
"""

from __future__ import annotations

import pytest

from geo_analyzer.application.use_cases.simulations import (
    MAX_QUERY_CHARS,
    AddVariantUseCase,
    ConfirmSimulationUseCase,
    CreateSimulationUseCase,
    SimulationNotFound,
)
from geo_analyzer.domain.entities.simulation import (
    SimulationStatus,
    content_fingerprint,
)
from geo_analyzer.domain.errors import (
    InvalidSimulationSources,
    SimulationNotConfirmed,
    SimulationUnavailable,
)
from geo_analyzer.domain.metrics.comparison import VariantLabel
from geo_analyzer.settings import Settings
from tests.builders import settings_with
from tests.doubles import InMemorySimulationRepository, simulation_fixture, source_fixture


def _settings() -> Settings:
    return settings_with(
        Settings(
            DATABASE_URL="postgresql+asyncpg://u:p@localhost:5432/db",
            OPENROUTER_API_KEY="sk-test",
            _env_file=None,  # type: ignore[call-arg]
        )
    )


# ------------------------------------------------------------------ criacao


async def test_criar_monta_rascunho_com_as_fontes_na_ordem_do_prompt() -> None:
    """CA-022.1: alvo primeiro (`[1]`), concorrentes na ordem informada."""
    repo = InMemorySimulationRepository()

    simulacao = await CreateSimulationUseCase(simulations=repo, settings=_settings()).execute(
        query="  qual o melhor plano de saude para MEI?  ",
        target_url="https://meu-site.com/pagina",
        competitor_urls=["https://a.com", "https://b.com"],
    )

    assert simulacao.status is SimulationStatus.DRAFT
    assert simulacao.awaiting_confirmation
    fontes = await repo.list_sources(simulacao.id)
    assert [f.url for f in fontes] == [
        "https://meu-site.com/pagina",
        "https://a.com",
        "https://b.com",
    ]
    assert [f.idx for f in fontes] == [0, 1, 2]
    assert fontes[0].is_target
    assert simulacao.query == "qual o melhor plano de saude para MEI?"


async def test_criar_trunca_a_pergunta_no_limite() -> None:
    repo = InMemorySimulationRepository()

    simulacao = await CreateSimulationUseCase(simulations=repo, settings=_settings()).execute(
        query="x" * (MAX_QUERY_CHARS + 100),
        target_url="https://meu-site.com",
    )

    assert len(simulacao.query) == MAX_QUERY_CHARS


async def test_criar_sem_chave_recusa_com_a_explicacao() -> None:
    """CA-022.7: sem `OPENROUTER_API_KEY` nao existe simulacao — nem rascunho."""
    repo = InMemorySimulationRepository()
    use_case = CreateSimulationUseCase(simulations=repo, settings=_settings(), engine_enabled=False)

    with pytest.raises(SimulationUnavailable):
        await use_case.execute(query="q", target_url="https://meu-site.com")
    assert repo.simulations == {}


@pytest.mark.parametrize(
    ("query", "target", "competitors"),
    [
        ("", "https://meu-site.com", []),  # pergunta vazia
        ("   ", "https://meu-site.com", []),  # pergunta em branco
        ("q", "", []),  # sem alvo
        ("q", "https://meu-site.com", ["https://a.com", "https://a.com"]),  # repetida
        ("q", "https://meu-site.com", [f"https://c{i}.com" for i in range(5)]),  # 6 fontes
    ],
)
async def test_criar_recusa_entradas_invalidas(
    query: str, target: str, competitors: list[str]
) -> None:
    repo = InMemorySimulationRepository()
    use_case = CreateSimulationUseCase(simulations=repo, settings=_settings())

    with pytest.raises(InvalidSimulationSources):
        await use_case.execute(query=query, target_url=target, competitor_urls=competitors)
    assert repo.simulations == {}


async def test_alvo_repetido_entre_os_concorrentes_e_recusado() -> None:
    repo = InMemorySimulationRepository()

    with pytest.raises(InvalidSimulationSources, match="duas vezes"):
        await CreateSimulationUseCase(simulations=repo, settings=_settings()).execute(
            query="q",
            target_url="https://meu-site.com",
            competitor_urls=["https://a.com", "https://meu-site.com"],
        )


# ------------------------------------------------------------------ confirmacao


async def test_confirmar_enfileira_a_rodada() -> None:
    repo = InMemorySimulationRepository()
    await repo.add(simulation_fixture())

    confirmada = await ConfirmSimulationUseCase(simulations=repo).execute("sim1", confirmed=True)

    assert confirmada.status is SimulationStatus.PENDING
    assert confirmada.total_answers == confirmada.num_answers


async def test_executar_sem_confirmar_nao_dispara_nada() -> None:
    """CA-022.7: a execucao nao dispara sem a confirmacao explicita do custo."""
    repo = InMemorySimulationRepository()
    await repo.add(simulation_fixture())

    with pytest.raises(SimulationNotConfirmed):
        await ConfirmSimulationUseCase(simulations=repo).execute("sim1", confirmed=False)

    assert (await repo.get("sim1")).status is SimulationStatus.DRAFT  # type: ignore[union-attr]


async def test_segundo_clique_na_confirmacao_e_idempotente() -> None:
    repo = InMemorySimulationRepository()
    await repo.add(simulation_fixture(status=SimulationStatus.PENDING))

    devolvida = await ConfirmSimulationUseCase(simulations=repo).execute("sim1", confirmed=True)

    assert devolvida.status is SimulationStatus.PENDING


async def test_confirmar_simulacao_inexistente() -> None:
    with pytest.raises(SimulationNotFound):
        await ConfirmSimulationUseCase(simulations=InMemorySimulationRepository()).execute(
            "nada", confirmed=True
        )


async def test_confirmar_sem_chave_recusa() -> None:
    repo = InMemorySimulationRepository()
    await repo.add(simulation_fixture())

    with pytest.raises(SimulationUnavailable):
        await ConfirmSimulationUseCase(simulations=repo, engine_enabled=False).execute(
            "sim1", confirmed=True
        )


# ------------------------------------------------------------------ variante


async def _simulacao_concluida(repo: InMemorySimulationRepository) -> None:
    await repo.add(simulation_fixture(status=SimulationStatus.COMPLETED))
    await repo.set_sources(
        [
            source_fixture("sim1", 0, is_target=True, content="conteudo original do alvo"),
            source_fixture("sim1", 1, content="conteudo do concorrente A"),
            source_fixture("sim1", 2, content="conteudo do concorrente B"),
        ]
    )


async def test_variante_troca_so_a_fonte_alvo() -> None:
    """CA-022.6: as outras quatro fontes sao copiadas identicas — e o desenho."""
    repo = InMemorySimulationRepository()
    await _simulacao_concluida(repo)

    simulacao = await AddVariantUseCase(simulations=repo, settings=_settings()).execute(
        "sim1", content="conteudo otimizado do alvo"
    )

    assert simulacao.status is SimulationStatus.PENDING
    assert simulacao.pending_variant is VariantLabel.VARIANT
    novas = await repo.list_sources("sim1", variant=VariantLabel.VARIANT)
    assert [f.content for f in novas] == [
        "conteudo otimizado do alvo",
        "conteudo do concorrente A",
        "conteudo do concorrente B",
    ]
    assert novas[0].content_hash == content_fingerprint("conteudo otimizado do alvo")
    assert novas[0].is_target


async def test_controle_identity_copia_tudo_sem_trocar_nada() -> None:
    """CA-022.6: o `identity` roda o mesmo conteudo — o ganho dele e o ruido."""
    repo = InMemorySimulationRepository()
    await _simulacao_concluida(repo)

    await AddVariantUseCase(simulations=repo, settings=_settings()).execute(
        "sim1", variant=VariantLabel.IDENTITY
    )

    controle = await repo.list_sources("sim1", variant=VariantLabel.IDENTITY)
    assert [f.content for f in controle] == [
        "conteudo original do alvo",
        "conteudo do concorrente A",
        "conteudo do concorrente B",
    ]


async def test_variante_por_url_esvazia_o_conteudo_para_o_worker_baixar() -> None:
    """So a URL mudou: manter o texto antigo compararia a pagina com ela mesma."""
    repo = InMemorySimulationRepository()
    await _simulacao_concluida(repo)

    await AddVariantUseCase(simulations=repo, settings=_settings()).execute(
        "sim1", url="https://meu-site.com/pagina-v2"
    )

    novas = await repo.list_sources("sim1", variant=VariantLabel.VARIANT)
    assert novas[0].url == "https://meu-site.com/pagina-v2"
    assert novas[0].content == ""
    assert novas[1].content == "conteudo do concorrente A"


async def test_variante_sem_texto_nem_url_e_recusada() -> None:
    repo = InMemorySimulationRepository()
    await _simulacao_concluida(repo)

    with pytest.raises(InvalidSimulationSources):
        await AddVariantUseCase(simulations=repo, settings=_settings()).execute("sim1")

    assert (await repo.get("sim1")).status is SimulationStatus.COMPLETED  # type: ignore[union-attr]


async def test_variante_de_simulacao_inexistente() -> None:
    with pytest.raises(SimulationNotFound):
        await AddVariantUseCase(
            simulations=InMemorySimulationRepository(), settings=_settings()
        ).execute("nada", content="x")


async def test_variante_sem_chave_recusa() -> None:
    repo = InMemorySimulationRepository()
    await _simulacao_concluida(repo)

    with pytest.raises(SimulationUnavailable):
        await AddVariantUseCase(
            simulations=repo, settings=_settings(), engine_enabled=False
        ).execute("sim1", content="x")
