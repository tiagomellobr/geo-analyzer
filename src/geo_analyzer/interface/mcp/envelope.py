"""Formato unico de resposta das tools do MCP (CA-023.5, CA-024.10).

Toda tool devolve o mesmo envelope: um resumo em uma linha, os dados tipados e,
quando o uso esta errado, um codigo de erro com a proxima acao escrita.

**Por que um envelope e nao o payload solto.** A resposta de uma tool entra no
contexto do modelo que a chamou, e ele precisa de duas coisas que o payload nao
carrega: uma frase que resuma o resultado sem ler o JSON inteiro, e — quando
deu errado — o que fazer em seguida. O `summary` vira o primeiro bloco de texto
da resposta e o `error` vira o `isError` do protocolo, os dois pela ponte em
`middleware.py`.

Os codigos de erro sao **os mesmos da API REST** (CA-015.7): `invalid_request`,
`not_found`, `job_not_completed`, `unauthorized`. Inventar um segundo
vocabulario para a mesma falha faria o usuario que lesse o log de um script e o
log do agente achar que sao dois produtos.
"""

from __future__ import annotations

from typing import Generic, TypeVar

from pydantic import BaseModel, ConfigDict, Field

from geo_analyzer.interface.api.errors import (
    INVALID_REQUEST,
    JOB_NOT_COMPLETED,
    NOT_FOUND,
)

__all__ = [
    "INVALID_REQUEST",
    "JOB_NOT_COMPLETED",
    "NOT_FOUND",
    "SIMULATION_UNAVAILABLE",
    "Envelope",
    "McpToolError",
]

SIMULATION_UNAVAILABLE = "simulation_unavailable"
"""Unica funcionalidade sem fallback heuristico (CA-022.7, CA-024.9).

Nao e `invalid_request`: o pedido esta correto, o servidor e que nao tem como
atende-lo sem `OPENROUTER_API_KEY`. O agente nao deve reescrever a chamada.
"""

T = TypeVar("T", bound=BaseModel)


class Envelope(BaseModel, Generic[T]):
    """Resposta de uma tool: resumo, dados e (talvez) erro de uso."""

    model_config = ConfigDict(extra="forbid")

    summary: str = Field(description="Uma linha com o resultado, para o agente ler antes do JSON")
    data: T | None = Field(default=None, description="O resultado tipado da tool")
    error: str | None = Field(
        default=None,
        description="Codigo de erro de uso, no vocabulario da API REST (CA-015.7)",
    )
    message: str | None = Field(default=None, description="O que deu errado, em texto legivel")
    next_step: str | None = Field(
        default=None,
        description="A proxima acao concreta: qual tool chamar ou o que corrigir na entrada",
    )
    warnings: list[str] = Field(
        default_factory=list,
        description=(
            "Degradacoes que nao invalidam o resultado: IA indisponivel, corte de contexto"
        ),
    )

    @property
    def failed(self) -> bool:
        return self.error is not None

    @classmethod
    def refuse(
        cls,
        *,
        code: str,
        message: str,
        summary: str | None = None,
        next_step: str | None = None,
    ) -> Envelope[T]:
        """Erro de uso, no formato que o agente consegue corrigir sozinho.

        `summary` ausente repete a mensagem: o resumo e o primeiro texto que o
        modelo le, e deixa-lo vazio esconderia a falha de quem so mostra texto.
        """
        return cls(summary=summary or message, error=code, message=message, next_step=next_step)


class McpToolError(Exception):
    """Erro de uso levantado no meio de uma tool, convertido em `Envelope.refuse`.

    Existe para o caminho que ja esta fundo na montagem do payload — validar a
    URL, achar o job, conferir o perfil — onde devolver o envelope exigiria
    propagar `None` por tres niveis. Quem registra a tool captura e converte
    (`tools/registry.py`), de modo que o erro nunca chega como excecao ao SDK:
    excecao vira texto generico ("Error executing tool X") e o agente perde o
    codigo e a proxima acao.
    """

    def __init__(self, code: str, message: str, *, next_step: str | None = None) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.next_step = next_step


def refusal_payload(
    code: str, message: str, *, next_step: str | None = None, summary: str | None = None
) -> dict[str, object]:
    """A recusa como dicionario, para quem nao conhece o tipo de `data`.

    O adaptador que registra as tools no SDK (`tools/registry.py`) captura
    `McpToolError` sem saber qual `Envelope[...]` aquela tool declara. Um
    dicionario valida contra qualquer parametrizacao do envelope (`data` nulo),
    enquanto um `Envelope` nao parametrizado seria de outra classe e seria
    recusado na validacao do schema de saida.
    """
    return {
        "summary": summary or message,
        "data": None,
        "error": code,
        "message": message,
        "next_step": next_step,
        "warnings": [],
    }
