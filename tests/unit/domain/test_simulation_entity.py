"""T-022.6 a T-022.9 (parte de dominio) — ciclo de vida e orcamento.

O ciclo de vida e o que sustenta as CAs: a simulacao nasce `draft` e **nao**
roda sem a confirmacao explicita (CA-022.7); concluida, aceita a rodada da
comparacao (CA-022.6); a chave de cache tem exatamente os cinco componentes
que mudam o resultado (CA-022.9).
"""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime

import pytest

from geo_analyzer.domain.entities.simulation import (
    HONESTY_NOTICE,
    MAX_COMPETITORS,
    MAX_SOURCES,
    Simulation,
    SimulationStatus,
    SubjectiveMetric,
    cache_key,
    content_fingerprint,
    estimate_cost,
    honesty_notice,
    sources_fingerprint,
)
from geo_analyzer.domain.errors import InvalidStatusTransition
from geo_analyzer.domain.metrics.comparison import VariantLabel


def _simulacao(status: SimulationStatus = SimulationStatus.DRAFT) -> Simulation:
    return Simulation(
        id="sim1",
        query="qual o melhor plano de saude para MEI?",
        model="engine/teste",
        judge_model="juiz/teste",
        temperature=0.7,
        num_answers=5,
        subjective_metrics=(SubjectiveMetric.RELEVANCE, SubjectiveMetric.INFLUENCE),
        status=status,
    )


def test_nasce_rascunho_esperando_confirmacao() -> None:
    """CA-022.7: montada e orcada, parada ate o usuario confirmar o custo."""
    simulacao = _simulacao()

    assert simulacao.status is SimulationStatus.DRAFT
    assert simulacao.awaiting_confirmation
    with pytest.raises(InvalidStatusTransition):
        simulacao.transition_to(SimulationStatus.RUNNING)


def test_confirmada_entra_na_fila_com_progresso_zerado() -> None:
    simulacao = _simulacao().confirmed(now=datetime.now(UTC))

    assert simulacao.status is SimulationStatus.PENDING
    assert simulacao.total_answers == simulacao.num_answers
    assert simulacao.processed_answers == 0


def test_ciclo_completo_ate_o_fim() -> None:
    agora = datetime.now(UTC)
    simulacao = _simulacao().confirmed(now=agora)
    assumida = simulacao.claimed(now=agora)

    assert assumida.status is SimulationStatus.RUNNING
    assert assumida.attempts == 1
    assert assumida.started_at == agora

    respondida = assumida.answered().answered()
    assert respondida.processed_answers == 2
    assert respondida.progress_percent == 40

    concluida = respondida.transition_to(SimulationStatus.COMPLETED, now=agora)
    assert concluida.status.is_terminal
    assert concluida.finished_at == agora
    assert concluida.lock_token is None


def test_progresso_nunca_passa_de_100() -> None:
    simulacao = replace(_simulacao(SimulationStatus.RUNNING), total_answers=5, processed_answers=0)
    estourada = simulacao
    for _ in range(7):
        estourada = estourada.answered()

    assert estourada.processed_answers == 5
    assert estourada.progress_percent == 100


def test_concluida_aceita_a_rodada_da_comparacao() -> None:
    """CA-022.6: a variante e pedida depois que a original terminou."""
    agora = datetime.now(UTC)
    concluida = _simulacao(SimulationStatus.COMPLETED)

    nova = concluida.with_round(VariantLabel.VARIANT, now=agora)

    assert nova.status is SimulationStatus.PENDING
    assert nova.pending_variant is VariantLabel.VARIANT
    assert nova.finished_at is None


def test_transicao_invalida_levanta() -> None:
    with pytest.raises(InvalidStatusTransition):
        _simulacao(SimulationStatus.COMPLETED).transition_to(SimulationStatus.RUNNING)


def test_limite_do_paper_e_o_alvo_mais_quatro() -> None:
    """CA-022.1: 5 fontes no total, como no desenho experimental do estudo."""
    assert MAX_SOURCES == 5
    assert MAX_COMPETITORS == 4


def test_orcamento_conta_geracao_mais_rubricas_por_fonte() -> None:
    """CA-022.7: `SIM_NUM_ANSWERS` + (rubricas ativas × fontes)."""
    estimativa = estimate_cost(_simulacao(), num_sources=5, max_source_chars=4000)

    assert estimativa.generation_calls == 5
    assert estimativa.judge_calls == 2 * 5
    assert estimativa.total_calls == 5 + 10
    assert estimativa.max_tokens > 0
    # Sem rubrica ativa, o orcamento encolhe de verdade: e por fonte.
    sem_rubrica = estimate_cost(
        replace(_simulacao(), subjective_metrics=()),
        num_sources=5,
        max_source_chars=4000,
    )
    assert sem_rubrica.judge_calls == 0
    assert sem_rubrica.max_tokens < estimativa.max_tokens


def test_estimativa_de_tokens_cresce_com_fontes_e_truncamento() -> None:
    """Teto, nao previsao: mais fonte e mais caracteres so podem custar mais."""
    base = estimate_cost(_simulacao(), num_sources=5, max_source_chars=4000)
    maior = estimate_cost(_simulacao(), num_sources=5, max_source_chars=8000)

    assert maior.max_tokens > base.max_tokens


def test_chamadas_por_rodada() -> None:
    simulacao = _simulacao()

    assert simulacao.calls_per_round(num_sources=5) == 5 + 2 * 5


def test_rotulo_de_honestidade_leva_o_modelo() -> None:
    """CA-022.8: todo resultado informa que a engine e simulada, com o nome."""
    texto = honesty_notice("openai/gpt-4o")

    assert "openai/gpt-4o" in texto
    assert "Não é medição do Perplexity" in texto
    assert HONESTY_NOTICE.format(model="x").startswith("engine simulada: x")
    assert _simulacao().notice == honesty_notice("engine/teste")


def test_chave_de_cache_tem_os_cinco_componentes() -> None:
    """CA-022.9: query, fontes, modelo, temperatura e N — nenhum a menos."""
    base = cache_key(query="q", sources_hash="h", model="m", temperature=0.7, num_answers=5)

    assert base == cache_key(query="q", sources_hash="h", model="m", temperature=0.7, num_answers=5)
    for diferente in (
        cache_key(query="q2", sources_hash="h", model="m", temperature=0.7, num_answers=5),
        cache_key(query="q", sources_hash="h2", model="m", temperature=0.7, num_answers=5),
        cache_key(query="q", sources_hash="h", model="m2", temperature=0.7, num_answers=5),
        cache_key(query="q", sources_hash="h", model="m", temperature=0.8, num_answers=5),
        cache_key(query="q", sources_hash="h", model="m", temperature=0.7, num_answers=6),
    ):
        assert base != diferente


def test_fingerprint_das_fontes_entra_na_ordem() -> None:
    """Trocar a ordem das fontes muda o decaimento posicional: e outra simulacao."""
    from tests.doubles import source_fixture

    a = source_fixture("s", 0, content="conteudo A")
    b = source_fixture("s", 1, content="conteudo B")

    assert sources_fingerprint([a, b]) != sources_fingerprint(
        [source_fixture("s", 0, content="conteudo B"), source_fixture("s", 1, content="conteudo A")]
    )
    assert content_fingerprint("mesmo texto") == content_fingerprint("mesmo texto")
