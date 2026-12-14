"""SPEC-010 — status operacional das recomendacoes (CA-010.2)."""

from __future__ import annotations

import pytest

from geo_analyzer.domain.entities.annotation import DEFAULT_STATUS, RecStatus, parse_status


def test_os_tres_status_sao_os_rotulos_literais_da_ca() -> None:
    """A CA-010.2 nomeia os valores; eles aparecem na tela e no relatorio."""
    assert [item.value for item in RecStatus] == ["pendente", "em andamento", "concluída"]


def test_default_e_pendente() -> None:
    """Recomendacao sem registro esta pendente, nao em estado desconhecido."""
    assert DEFAULT_STATUS is RecStatus.PENDING


@pytest.mark.parametrize(
    "raw",
    ["pendente", " em andamento ", "concluída"],
)
def test_parse_aceita_os_valores_validos(raw: str) -> None:
    assert parse_status(raw) in set(RecStatus)


@pytest.mark.parametrize("raw", ["", "concluida", "done", "feito"])
def test_parse_recusa_valor_desconhecido(raw: str) -> None:
    """Nao cai no default: isso apagaria uma marca de "concluída" sem avisar."""
    with pytest.raises(ValueError):
        parse_status(raw)


def test_is_done_so_para_concluida() -> None:
    assert RecStatus.DONE.is_done
    assert not RecStatus.IN_PROGRESS.is_done
    assert not RecStatus.PENDING.is_done
