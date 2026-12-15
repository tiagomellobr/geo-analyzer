"""T-023.6 — orcamento de contexto: cortar e sempre declarar (CA-023.6)."""

from __future__ import annotations

from geo_analyzer.interface.mcp.budget import (
    MAX_EVIDENCE_PER_CRITERION,
    clamp_evidence,
    clamp_text,
    page_window,
)


def test_texto_dentro_do_teto_passa_inteiro() -> None:
    resultado = clamp_text("abc", max_chars=10)
    assert resultado.text == "abc"
    assert resultado.truncated is False
    assert resultado.original_chars == 3


def test_texto_acima_do_teto_corta_e_guarda_o_tamanho_original() -> None:
    resultado = clamp_text("a" * 50, max_chars=10)
    assert resultado.chars == 10
    assert resultado.truncated is True
    assert resultado.original_chars == 50


def test_teto_zero_desliga_o_corte() -> None:
    """Configuracao absurda nao pode virar uma tool que analisa string vazia."""
    resultado = clamp_text("a" * 50, max_chars=0)
    assert resultado.chars == 50
    assert resultado.truncated is False


def test_limite_acima_do_teto_e_truncado_e_nao_recusado() -> None:
    janela = page_window(100, offset=0, limit=500, maximum=20)
    assert janela.limit == 20
    assert janela.omitted == 80


def test_limite_ausente_usa_o_teto_do_servidor() -> None:
    assert page_window(5, offset=0, limit=0, maximum=20).limit == 20


def test_offset_negativo_vira_zero() -> None:
    assert page_window(5, offset=-3, limit=2, maximum=20).offset == 0


def test_ultima_pagina_nao_declara_omissao() -> None:
    janela = page_window(10, offset=8, limit=20, maximum=20)
    assert janela.omitted == 0
    assert janela.truncated is True  # ha coisa antes do offset


def test_evidencia_cortada_informa_o_total() -> None:
    """Tres ocorrencias e 47 pedem acoes diferentes; as listas seriam iguais."""
    recorte, total = clamp_evidence([f"trecho {i}" for i in range(47)])
    assert len(recorte) == MAX_EVIDENCE_PER_CRITERION
    assert total == 47


def test_evidencia_curta_passa_inteira() -> None:
    recorte, total = clamp_evidence(["um", "dois"])
    assert recorte == ("um", "dois")
    assert total == 2
