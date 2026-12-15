"""T-022.1/T-022.6 (SQL) — repositorio de simulacoes em PostgreSQL.

Requer banco: `make db-up`. O que se verifica aqui e o que nenhum dublê cobre:
o round-trip real, o `FOR UPDATE SKIP LOCKED` do claim, o lease, o cache por
chave (CA-022.9) e o CASCADE em cadeia da exclusao.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from dataclasses import replace
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import delete
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from geo_analyzer.domain.entities.simulation import (
    PAWC_METRIC,
    SimulationRun,
    SimulationScore,
    SimulationStatus,
)
from geo_analyzer.domain.metrics.comparison import VariantLabel
from geo_analyzer.infrastructure.db.engine import create_session_factory
from geo_analyzer.infrastructure.db.models import (
    SimulationRow,
    SimulationRunRow,
    SimulationScoreRow,
    SimulationSourceRow,
)
from geo_analyzer.infrastructure.db.repositories import SqlSimulationRepository
from tests.doubles import simulation_fixture, source_fixture

pytestmark = pytest.mark.db

AGORA = datetime(2026, 2, 1, 10, 0, tzinfo=UTC)


@pytest.fixture
async def session_factory(
    db_engine: AsyncEngine,
) -> AsyncIterator[async_sessionmaker[AsyncSession]]:
    """Garante as tabelas e limpa as simulacoes do teste no fim."""
    async with db_engine.begin() as conn:
        for table in (
            SimulationRow.__table__,
            SimulationSourceRow.__table__,
            SimulationRunRow.__table__,
            SimulationScoreRow.__table__,
        ):
            await conn.run_sync(table.create, checkfirst=True)

    factory = create_session_factory(db_engine)
    yield factory

    async with factory() as session:
        await session.execute(delete(SimulationRow).where(SimulationRow.id.like("sql-sim%")))
        await session.commit()


def _repo(session_factory: async_sessionmaker[AsyncSession]) -> SqlSimulationRepository:
    return SqlSimulationRepository(session_factory)


async def _montar(
    repo: SqlSimulationRepository,
    simulation_id: str,
    *,
    status: SimulationStatus = SimulationStatus.DRAFT,
) -> None:
    await repo.add(replace(simulation_fixture(simulation_id=simulation_id), status=status))
    await repo.set_sources(
        [
            source_fixture(simulation_id, 0, is_target=True, content="conteudo alvo"),
            source_fixture(simulation_id, 1, content="conteudo concorrente"),
        ]
    )


async def test_round_trip_completo(session_factory: async_sessionmaker[AsyncSession]) -> None:
    repo = _repo(session_factory)
    await _montar(repo, "sql-sim-1")

    encontrada = await repo.get("sql-sim-1")

    assert encontrada is not None
    assert encontrada.query == "qual o melhor plano de saude para MEI?"
    assert encontrada.status is SimulationStatus.DRAFT
    fontes = await repo.list_sources("sql-sim-1")
    assert [f.idx for f in fontes] == [0, 1]
    assert fontes[0].is_target and fontes[0].content == "conteudo alvo"
    assert fontes[0].content_hash


async def test_get_inexistente_devolve_none(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    assert await _repo(session_factory).get("sql-sim-nada") is None


async def test_save_persiste_transicao_e_progresso(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    repo = _repo(session_factory)
    await _montar(repo, "sql-sim-2")

    atual = await repo.get("sql-sim-2")
    confirmada = atual.confirmed(now=AGORA)  # type: ignore[union-attr]
    await repo.save(confirmada)
    salva = await repo.get("sql-sim-2")

    assert salva is not None
    assert salva.status is SimulationStatus.PENDING
    assert salva.total_answers == salva.num_answers


async def test_fontes_se_atualizam_por_indice_e_variante(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """`set_sources` e idempotente: a rodada reassumida nao duplica fonte."""
    repo = _repo(session_factory)
    await _montar(repo, "sql-sim-3")

    await repo.set_sources([source_fixture("sql-sim-3", 0, is_target=True, content="rebaixado")])
    fontes = await repo.list_sources("sql-sim-3")

    assert len(fontes) == 2
    assert fontes[0].content == "rebaixado"


async def test_fontes_da_variante_convivem_com_as_da_original(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    repo = _repo(session_factory)
    await _montar(repo, "sql-sim-4")
    await repo.set_sources(
        [
            source_fixture("sql-sim-4", 0, is_target=True, variant=VariantLabel.VARIANT),
            source_fixture("sql-sim-4", 1, variant=VariantLabel.VARIANT),
        ]
    )

    assert len(await repo.list_sources("sql-sim-4")) == 2
    assert len(await repo.list_sources("sql-sim-4", variant=VariantLabel.VARIANT)) == 2
    assert len(await repo.list_sources("sql-sim-4", variant=VariantLabel.IDENTITY)) == 0


async def test_run_com_scores_e_leitura_agrupada(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    repo = _repo(session_factory)
    await _montar(repo, "sql-sim-5", status=SimulationStatus.COMPLETED)

    run = SimulationRun(
        id="sql-sim-5-r0",
        simulation_id="sql-sim-5",
        variant_label=VariantLabel.ORIGINAL,
        answer_index=0,
        raw_answer="A resposta [1].",
        hallucinated=(0, 9),
        created_at=AGORA,
    )
    await repo.add_run(
        run,
        [
            SimulationScore(run_id="", source_idx=0, metric=PAWC_METRIC, value=0.7),
            SimulationScore(run_id="", source_idx=1, metric=PAWC_METRIC, value=0.3),
        ],
    )

    runs = await repo.list_runs("sql-sim-5")
    assert len(runs) == 1
    assert runs[0].hallucinated == (0, 9)
    scores = await repo.scores_for("sql-sim-5")
    # O repositorio amarra o `run_id` no mesmo commit: nota sem resposta nao existe.
    assert {s.value for s in scores["sql-sim-5-r0"]} == {0.7, 0.3}
    assert all(s.run_id == "sql-sim-5-r0" for s in scores["sql-sim-5-r0"])


async def test_excluir_leva_fontes_runs_e_scores_em_cascata(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """Nota sem a resposta que a gerou nao tem leitura possivel: CASCADE em cadeia."""
    repo = _repo(session_factory)
    await _montar(repo, "sql-sim-6", status=SimulationStatus.COMPLETED)
    await repo.add_run(
        SimulationRun(
            id="sql-sim-6-r0",
            simulation_id="sql-sim-6",
            variant_label=VariantLabel.ORIGINAL,
            answer_index=0,
            raw_answer="resposta",
        ),
        [SimulationScore(run_id="", source_idx=0, metric=PAWC_METRIC, value=1.0)],
    )

    assert await repo.delete("sql-sim-6") is True
    assert await repo.delete("sql-sim-6") is False

    async with session_factory() as session:
        from sqlalchemy import func, select

        for tabela in (SimulationSourceRow, SimulationRunRow, SimulationScoreRow):
            total = (await session.execute(select(func.count()).select_from(tabela))).scalar_one()
        assert total == 0


async def test_claim_assume_a_mais_antiga_com_lease(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    repo = _repo(session_factory)
    await _montar(repo, "sql-sim-7", status=SimulationStatus.PENDING)

    assumida = await repo.claim_next_pending(max_attempts=3)

    assert assumida is not None
    assert assumida.id == "sql-sim-7"
    assert assumida.status is SimulationStatus.RUNNING
    assert assumida.lock_token is not None
    assert assumida.locked_until is not None
    # Enquanto o lease vale, nenhum outro worker a ve.
    assert await repo.claim_next_pending(max_attempts=3) is None


async def test_claim_reprova_quem_esgotou_as_tentativas(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """Mesma regra da fila de jobs (CA-011.5): reprovada com a razao escrita."""
    repo = _repo(session_factory)
    await _montar(repo, "sql-sim-8", status=SimulationStatus.PENDING)
    await repo.save(replace(await repo.get("sql-sim-8"), attempts=3))  # type: ignore[arg-type]

    assert await repo.claim_next_pending(max_attempts=3) is None
    reprovada = await repo.get("sql-sim-8")
    assert reprovada is not None
    assert reprovada.status is SimulationStatus.FAILED
    assert reprovada.error_message


async def test_lease_renovado_e_recusado_com_token_errado(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    repo = _repo(session_factory)
    await _montar(repo, "sql-sim-9", status=SimulationStatus.PENDING)
    assumida = await repo.claim_next_pending(max_attempts=3)
    assert assumida is not None and assumida.lock_token is not None
    outro_token = "00000000-0000-0000-0000-000000000000"

    assert await repo.renew_lease("sql-sim-9", token=outro_token) is False
    assert await repo.renew_lease("sql-sim-9", token=assumida.lock_token) is True
    assert await repo.release_lease("sql-sim-9", token=outro_token) is False
    assert await repo.release_lease("sql-sim-9", token=assumida.lock_token) is True


async def test_requeue_expired_devolve_a_simulacao_para_a_fila(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """Worker morto nao segura a simulacao para sempre."""
    repo = _repo(session_factory)
    await _montar(repo, "sql-sim-10", status=SimulationStatus.PENDING)
    assumida = await repo.claim_next_pending(max_attempts=3)
    assert assumida is not None
    # Forca o vencimento: a fronteira e o relogio do banco, nao o do teste.
    vencida = replace(assumida, locked_until=datetime.now(UTC) - timedelta(seconds=1))
    async with session_factory() as session, session.begin():
        await session.execute(
            SimulationRow.__table__.update()
            .where(SimulationRow.id == "sql-sim-10")
            .values(locked_until=vencida.locked_until)
        )

    assert await repo.requeue_expired() == 1
    de_volta = await repo.get("sql-sim-10")
    assert de_volta is not None
    assert de_volta.status is SimulationStatus.PENDING
    assert de_volta.lock_token is None
    # E pode ser assumida de novo.
    assert (await repo.claim_next_pending(max_attempts=3)).id == "sql-sim-10"  # type: ignore[union-attr]


async def test_return_to_queue_so_vale_para_nao_terminal(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    repo = _repo(session_factory)
    await _montar(repo, "sql-sim-11", status=SimulationStatus.PENDING)
    await repo.claim_next_pending(max_attempts=3)

    assert await repo.return_to_queue("sql-sim-11") is True
    assert (await repo.get("sql-sim-11")).status is SimulationStatus.PENDING  # type: ignore[union-attr]

    await repo.save(
        replace(await repo.get("sql-sim-11"), status=SimulationStatus.COMPLETED)  # type: ignore[arg-type]
    )
    assert await repo.return_to_queue("sql-sim-11") is False


async def test_find_cached_so_devolve_concluida_com_a_mesma_chave(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """CA-022.9: cache por `(query, hash das fontes, modelo, temperatura, N)`."""
    repo = _repo(session_factory)
    await _montar(repo, "sql-sim-12", status=SimulationStatus.COMPLETED)
    await repo.save(replace(await repo.get("sql-sim-12"), cache_key="chave-abc"))  # type: ignore[arg-type]
    await _montar(repo, "sql-sim-13", status=SimulationStatus.RUNNING)
    await repo.save(replace(await repo.get("sql-sim-13"), cache_key="chave-abc"))  # type: ignore[arg-type]

    achada = await repo.find_cached("chave-abc")

    assert achada is not None and achada.id == "sql-sim-12"
    assert await repo.find_cached("outra-chave") is None


async def test_targets_for_devolve_o_alvo_da_rodada_original(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """A lista mostra a URL medida; a variante pode apontar para outra.

    Quem descreve a simulacao e a rodada original: a variante e uma medicao
    *dela*, e deixar a lista trocar de URL quando alguem compara uma reescrita
    faria a mesma simulacao mudar de identidade na tela.
    """
    repo = _repo(session_factory)
    await _montar(repo, "sql-sim-20")
    await repo.set_sources(
        [
            source_fixture(
                "sql-sim-20",
                0,
                is_target=True,
                content="reescrita",
                variant=VariantLabel.VARIANT,
            )
        ]
    )
    await _montar(repo, "sql-sim-21")

    alvos = await repo.targets_for(["sql-sim-20", "sql-sim-21", "nao-existe"])

    original = (await repo.list_sources("sql-sim-20"))[0]
    assert alvos == {"sql-sim-20": original.url, "sql-sim-21": original.url}
    assert await repo.targets_for([]) == {}


async def test_historico_filtra_por_pergunta_e_por_url_alvo(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """CA-022.9: historico por query e por URL alvo."""
    repo = _repo(session_factory)
    await _montar(repo, "sql-sim-14")
    # `query` define a medicao e nao muda via `save`: nasce com o texto certo.
    await repo.add(simulation_fixture(simulation_id="sql-sim-15", query="melhor academia"))
    await repo.set_sources([source_fixture("sql-sim-15", 0, is_target=True, content="alvo")])

    por_query = await repo.list_recent(query="academia")
    assert [s.id for s in por_query] == ["sql-sim-15"]

    por_alvo = await repo.list_recent(target_url="fonte0.exemplo.com")
    assert {s.id for s in por_alvo} == {"sql-sim-14", "sql-sim-15"}
