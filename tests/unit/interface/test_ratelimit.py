"""CA-015.9 — janela deslizante do rate limit da API.

Relogio injetado: o teste nao espera 60 segundos para ver a janela deslizar.
"""

from __future__ import annotations

from geo_analyzer.interface.api.ratelimit import WINDOW_SECS, SlidingWindowLimiter

CLIENTE = "127.0.0.1"


def test_passa_ate_o_limite_e_barra_a_seguinte() -> None:
    limiter = SlidingWindowLimiter(limit=3)

    assert [limiter.check(CLIENTE, now=0.0).allowed for _ in range(3)] == [True] * 3
    veredito = limiter.check(CLIENTE, now=0.0)
    assert not veredito.allowed
    assert veredito.retry_after_secs >= 1


def test_requisicao_121_em_60s_e_barrada() -> None:
    """O numero da CA, com o default de `API_RATE_LIMIT`."""
    limiter = SlidingWindowLimiter(limit=120)
    for n in range(120):
        assert limiter.check(CLIENTE, now=n * 0.4).allowed
    assert not limiter.check(CLIENTE, now=48.0).allowed


def test_janela_desliza_em_vez_de_zerar_na_virada() -> None:
    """Um contador com reset deixaria passar 2x o limite na virada do minuto."""
    limiter = SlidingWindowLimiter(limit=2)
    assert limiter.check(CLIENTE, now=0.0).allowed
    assert limiter.check(CLIENTE, now=59.0).allowed
    assert not limiter.check(CLIENTE, now=59.5).allowed

    # A primeira saiu da janela; a vaga dela volta, a da segunda ainda nao.
    assert limiter.check(CLIENTE, now=60.5).allowed
    assert not limiter.check(CLIENTE, now=61.0).allowed


def test_clientes_tem_baldes_separados() -> None:
    limiter = SlidingWindowLimiter(limit=1)
    assert limiter.check("10.0.0.1", now=0.0).allowed
    assert limiter.check("10.0.0.2", now=0.0).allowed
    assert not limiter.check("10.0.0.1", now=0.0).allowed


def test_retry_after_cabe_na_janela() -> None:
    limiter = SlidingWindowLimiter(limit=1)
    limiter.check(CLIENTE, now=0.0)
    veredito = limiter.check(CLIENTE, now=10.0)
    assert 1 <= veredito.retry_after_secs <= int(WINDOW_SECS)


def test_limite_zero_desliga_em_vez_de_barrar_tudo() -> None:
    """Configuracao absurda nao deixa a API inacessivel sem explicacao."""
    limiter = SlidingWindowLimiter(limit=0)
    assert all(limiter.check(CLIENTE, now=float(n)).allowed for n in range(500))


def test_forget_esquece_o_historico_do_cliente() -> None:
    limiter = SlidingWindowLimiter(limit=1)
    limiter.check(CLIENTE, now=0.0)
    limiter.forget(CLIENTE)
    assert limiter.check(CLIENTE, now=0.0).allowed
