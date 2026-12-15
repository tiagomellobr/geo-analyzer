"""Orcamento de contexto das respostas de tool (CA-023.6).

**Por que isto e spec e nao detalhe.** O JSON de `/api/v1` cai em um `jq`; o de
uma tool cai na janela de contexto do agente. Uma resposta de 200 mil
caracteres nao e "mais completa": ela consome justamente o espaco em que o
modelo escreveria a correcao do texto, e em alguns clientes derruba a sessao.

Todo corte aqui e **declarado** no payload. O pior desfecho de truncar nao e
perder dado: e o agente concluir "o site tem 20 paginas" porque foi isso que
coube na resposta.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

MAX_EVIDENCE_PER_CRITERION = 5
"""Evidencias por criterio em qualquer resposta de tool (CA-023.6).

Fixo, e nao configuravel: a evidencia existe para o agente reconhecer o trecho
no proprio texto, e a sexta ocorrencia do mesmo padrao nao ensina nada que as
cinco primeiras ja nao tenham ensinado.
"""


@dataclass(frozen=True, slots=True)
class ClampedText:
    """Texto ja limitado a `MCP_MAX_TEXT_CHARS`."""

    text: str
    truncated: bool
    original_chars: int

    @property
    def chars(self) -> int:
        return len(self.text)


def clamp_text(raw: str, *, max_chars: int) -> ClampedText:
    """Corta o texto no teto configurado, preservando a contagem original.

    `max_chars <= 0` desliga o corte, como `API_RATE_LIMIT=0` desliga o limite:
    configuracao absurda nao pode transformar a tool em uma que nao analisa
    nada.
    """
    text = raw or ""
    if max_chars <= 0 or len(text) <= max_chars:
        return ClampedText(text=text, truncated=False, original_chars=len(text))
    return ClampedText(text=text[:max_chars], truncated=True, original_chars=len(text))


@dataclass(frozen=True, slots=True)
class Window:
    """Janela de uma listagem paginada, com o que ficou de fora."""

    offset: int
    limit: int
    total: int

    @property
    def omitted(self) -> int:
        """Itens do filtro que nao couberam nesta resposta."""
        return max(0, self.total - (self.offset + self.limit))

    @property
    def truncated(self) -> bool:
        return self.omitted > 0 or self.offset > 0


def page_window(total: int, *, offset: int, limit: int, maximum: int) -> Window:
    """Resolve a janela pedida contra o teto do servidor (CA-023.6).

    `limit` acima do teto e **truncado**, nao recusado, pela mesma razao da
    CA-015.4: quem pede 500 quer "o maximo possivel", e um erro aqui so faria o
    agente adivinhar o teto chamando de novo.
    """
    ceiling = max(1, maximum)
    size = ceiling if limit <= 0 else min(limit, ceiling)
    start = max(0, offset)
    return Window(offset=start, limit=size, total=max(0, total))


def clamp_evidence(items: Sequence[str]) -> tuple[tuple[str, ...], int]:
    """As primeiras evidencias e **quantas existem no total**.

    O total acompanha o corte porque "3 ocorrencias" e "47 ocorrencias" pedem
    acoes diferentes do agente, e as duas listas truncadas seriam identicas.
    """
    return tuple(items[:MAX_EVIDENCE_PER_CRITERION]), len(items)
