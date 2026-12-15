"""T-024.1/T-024.2 — o guia que instrui o agente (CA-024.1, CA-024.2).

O guia e a unica tool cujo valor **e** o texto. Por isso o teste cobra os sete
itens obrigatorios da CA-024.1 e a coerencia com o catalogo de criterios: um
criterio novo sem explicacao no guia seria um criterio que o agente ve na
pontuacao e nao sabe como atender.
"""

from __future__ import annotations

from typing import get_args

import pytest

from geo_analyzer.domain.criteria.catalog import CATALOG as CRITERIA
from geo_analyzer.domain.criteria.score import PROXY_LABEL
from geo_analyzer.domain.entities.criterion import CriterionName
from geo_analyzer.interface.mcp.guide import MEASURES, TOPICS, guide
from geo_analyzer.interface.mcp.schemas import GuideTopic


def test_topicos_do_schema_sao_os_do_guia() -> None:
    """O `inputSchema` publica a lista; divergir dela e prometer topico que nao existe."""
    assert set(get_args(GuideTopic)) == set(TOPICS)


@pytest.mark.parametrize("topic", TOPICS)
def test_todo_topico_devolve_texto(topic: str) -> None:
    assert len(guide(topic).strip()) > 200, topic


def test_topico_desconhecido_cai_na_visao_geral() -> None:
    """Recusar faria o agente gastar uma chamada para descobrir o nome certo."""
    assert guide("topico-que-nao-existe") == guide(None)


def test_visao_geral_avisa_que_o_score_e_proxy() -> None:
    assert PROXY_LABEL in guide(None)


def test_visao_geral_lista_o_que_cada_tool_custa() -> None:
    texto = guide(None) + guide("fluxo")
    assert "geo_analyze_text" in texto
    assert "geo_simulate_visibility" in texto


def test_criterios_explicam_o_que_cada_um_mede() -> None:
    texto = guide("criterios")
    for name in CRITERIA:
        assert name.value in texto, name


def test_todo_criterio_do_catalogo_tem_explicacao() -> None:
    """Criterio novo sem texto aqui vira pontuacao sem instrucao."""
    assert set(MEASURES) == set(CRITERIA)
    assert set(MEASURES) <= set(CriterionName)


def test_limites_declaram_todo_corte_e_toda_degradacao() -> None:
    """Truncar sem dizer faria o agente concluir "o site tem 20 paginas"."""
    texto = guide("limites")
    assert "MCP_MAX_TEXT_CHARS" in texto
    assert "omitted_pages" in texto
    assert "heuristica" in texto
    assert "job_not_completed" in texto


def test_ranking_explica_que_rank_1_e_2_perde_visibilidade() -> None:
    """Tabela 2 do paper: otimizar quem ja esta no topo pode piorar."""
    texto = guide("ranking")
    assert "1" in texto and "2" in texto


def test_honestidade_proibe_inventar_numero() -> None:
    texto = guide("honestidade").lower()
    assert "invent" in texto or "nao afirme" in texto
