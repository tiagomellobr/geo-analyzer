"""View model da tela de selecao de paginas (T-006.4, CA-006.3).

Funcao pura: recebe o job, as URLs descobertas e o limite, devolve o que a tela
precisa. O que ela resolve aqui, e nao no template, e a regra de pre-marcacao:
o limite e por job, e decidir no Jinja2 espalharia essa conta pela UI.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from geo_analyzer.application.use_cases.add_pages import RejectedUrl
from geo_analyzer.domain.entities.job import Job


@dataclass(frozen=True, slots=True)
class DiscoveredPage:
    """Uma URL descoberta, na ordem de descoberta."""

    url: str
    position: int
    checked: bool
    """Vem marcada ao abrir a tela."""


@dataclass(frozen=True, slots=True)
class SelectPagesView:
    """Tudo que a tela de selecao mostra, ja resolvido."""

    job: Job
    pages: tuple[DiscoveredPage, ...]
    limit: int
    """`MAX_PAGES_PER_JOB`: o badge da CA-006.3 e o teto do contador."""
    error: str | None = None
    """Mensagem inline de selecao vazia (CA-006.3)."""
    added: tuple[str, ...] = ()
    """URLs que o envio manual acabou de acrescentar (CA-006.6)."""
    rejected: tuple[RejectedUrl, ...] = ()
    """URLs manuais recusadas, com o motivo, para a tela explicar cada uma."""

    @property
    def discovered_count(self) -> int:
        return len(self.pages)

    @property
    def selected_count(self) -> int:
        return sum(1 for page in self.pages if page.checked)

    @property
    def over_limit(self) -> bool:
        """Ha mais paginas descobertas do que o limite permite analisar."""
        return self.discovered_count > self.limit


def build_select_pages(
    job: Job,
    discovered: Sequence[str],
    *,
    limit: int,
    selected: Sequence[str] | None = None,
    error: str | None = None,
    added: Sequence[str] = (),
    rejected: Sequence[RejectedUrl] = (),
) -> SelectPagesView:
    """Monta a view.

    Pre-marcacao: cabendo tudo no limite, tudo vem marcado e um clique basta.
    Passando do limite, nada vem marcado — marcar as primeiras `limit` deixaria
    todas as outras caixas desabilitadas de saida (o teto ja estaria atingido),
    o que faria a tela parecer travada justamente no caso em que a escolha
    importa. `selected` reexibe o que o usuario havia marcado quando o envio
    volta com erro.
    """
    limit = max(0, limit)
    # Pagina recem-adicionada a mao vem marcada: foi o usuario que a digitou,
    # desmarcada ela pareceria ter sido ignorada pelo envio.
    if selected is None and added and len(discovered) > limit:
        selected = list(added)[:limit]
    if selected is not None:
        checked = set(selected)
    elif len(discovered) <= limit:
        checked = set(discovered)
    else:
        checked = set()

    return SelectPagesView(
        job=job,
        pages=tuple(
            DiscoveredPage(url=url, position=position, checked=url in checked)
            for position, url in enumerate(discovered)
        ),
        limit=limit,
        error=error,
        added=tuple(added),
        rejected=tuple(rejected),
    )
