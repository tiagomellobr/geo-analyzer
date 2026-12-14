"""Exibicao unica do segredo de um webhook (CA-016.1).

O segredo e gerado no `POST` e mostrado **uma vez** na tela que vem depois.
Guarda-lo na sessao ou na query string nao serve: na query ele reaparece a cada
recarga (e fica no historico do navegador), e nao ha sessao neste app.

Entao ele passa por aqui: a criacao deposita, a tela seguinte consome, e a
segunda carga da mesma tela nao encontra mais nada. Memoria do processo basta —
se o servidor reiniciar entre o POST e o GET, o usuario nao vera o segredo, que
e exatamente o comportamento seguro.
"""

from __future__ import annotations


class OneShotSecrets:
    """Deposito de leitura unica, chaveado pelo id do webhook."""

    def __init__(self) -> None:
        self._values: dict[str, str] = {}

    def deposit(self, key: str, secret: str) -> None:
        self._values[key] = secret

    def take(self, key: str) -> str | None:
        """Devolve e esquece. Segunda chamada para a mesma chave devolve None."""
        return self._values.pop(key, None)

    def take_all(self) -> dict[str, str]:
        """Devolve e esquece tudo. Usado pela tela que lista os webhooks."""
        pending = dict(self._values)
        self._values.clear()
        return pending
