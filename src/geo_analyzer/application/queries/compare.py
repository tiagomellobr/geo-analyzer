"""View model da comparacao entre duas execucoes (T-007.4, CA-007.2).

Funcao pura: recebe os dois jobs e as paginas de cada um, devolve as tres
leituras que a tela mostra — as 5 que mais melhoraram, as 5 que mais
regrediram e a tabela completa por URL.

A regra que mais se quebra, e por isso mora aqui e nao no template: **os dois
jobs raramente analisam o mesmo conjunto de URLs**. Entre uma execucao e a
seguinte o site publica, remove e o usuario muda a selecao de paginas
(CA-006.3). Entao cada URL recebe uma classificacao explicita:

- `changed` — esta nos dois jobs e tem score nos dois; e a unica com delta;
- `new` — so no job atual;
- `removed` — so no job anterior;
- `unmeasured` — esta nos dois, mas falta score em pelo menos um (falha de
  download). Nao e melhora nem regressao, e separa-la evita contar um erro de
  rede como queda de qualidade.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from enum import StrEnum

from geo_analyzer.domain.entities.job import Job
from geo_analyzer.domain.entities.page import Page

TOP_CHANGES = 5
"""As 5 maiores melhoras e as 5 maiores regressoes da CA-007.2."""


class ChangeKind(StrEnum):
    """O que aconteceu com uma URL entre as duas execucoes."""

    CHANGED = "changed"
    NEW = "new"
    REMOVED = "removed"
    UNMEASURED = "unmeasured"

    @property
    def label(self) -> str:
        return _KIND_LABELS[self]


_KIND_LABELS = {
    ChangeKind.CHANGED: "alterada",
    ChangeKind.NEW: "nova",
    ChangeKind.REMOVED: "removida",
    ChangeKind.UNMEASURED: "sem medida",
}


@dataclass(frozen=True, slots=True)
class PageChange:
    """Uma URL na tabela de comparacao."""

    url: str
    kind: ChangeKind
    current_score: float | None
    previous_score: float | None
    current_page_id: str | None = None
    """Alvo do link para o detalhe, quando a URL existe no job atual."""

    @property
    def delta(self) -> float | None:
        if self.current_score is None or self.previous_score is None:
            return None
        return self.current_score - self.previous_score

    @property
    def improved(self) -> bool:
        return self.delta is not None and self.delta > 0

    @property
    def regressed(self) -> bool:
        return self.delta is not None and self.delta < 0


@dataclass(frozen=True, slots=True)
class ComparisonView:
    """Tudo que a tela de comparacao mostra, ja resolvido."""

    current: Job
    previous: Job
    changes: tuple[PageChange, ...]
    """Tabela completa: alteradas (maior delta primeiro), novas, removidas, sem medida."""
    improved: tuple[PageChange, ...]
    regressed: tuple[PageChange, ...]
    current_average: float | None
    previous_average: float | None

    @property
    def average_delta(self) -> float | None:
        if self.current_average is None or self.previous_average is None:
            return None
        return self.current_average - self.previous_average

    @property
    def new_count(self) -> int:
        return sum(1 for change in self.changes if change.kind is ChangeKind.NEW)

    @property
    def removed_count(self) -> int:
        return sum(1 for change in self.changes if change.kind is ChangeKind.REMOVED)

    @property
    def changed_count(self) -> int:
        return sum(1 for change in self.changes if change.kind is ChangeKind.CHANGED)

    @property
    def comparable(self) -> bool:
        """As duas execucoes rodaram no mesmo perfil de peso?

        Quando nao, os deltas desta tela misturam mudanca de conteudo com
        mudanca de regua, e a tela diz isso em vez de deixar o numero passar
        por melhora ou queda (ver `same_profile`).
        """
        return same_profile(self.current, self.previous)


def same_profile(job: Job, other: Job) -> bool:
    """Os dois jobs pontuaram com o mesmo perfil de peso?

    Score de perfis diferentes nao se compara: os pesos dos criterios mudam, e
    o mesmo conteudo pontua diferente em `geral` e em `factual` — a amplitude
    medida entre os perfis passa de 6 pontos no pior caso, acima do
    `REGRESSION_THRESHOLD` default. Sem esta checagem, trocar o perfil no
    formulario produziria "regressao" sem o site ter mudado nada.
    """
    return job.weight_profile == other.weight_profile


def build_comparison(
    current: Job,
    previous: Job,
    current_pages: Sequence[Page],
    previous_pages: Sequence[Page],
) -> ComparisonView:
    """Monta a view a partir das paginas dos dois jobs, em qualquer ordem."""
    atual = {page.url: page for page in current_pages}
    anterior = {page.url: page for page in previous_pages}

    changes: list[PageChange] = []
    for url in sorted(atual.keys() | anterior.keys()):
        here = atual.get(url)
        there = anterior.get(url)
        changes.append(
            PageChange(
                url=url,
                kind=_kind(here, there),
                current_score=_score(here),
                previous_score=_score(there),
                current_page_id=here.id if here else None,
            )
        )

    measured = [change for change in changes if change.delta is not None]
    improved = sorted(
        (change for change in measured if change.improved),
        key=lambda change: (-(change.delta or 0.0), change.url),
    )
    regressed = sorted(
        (change for change in measured if change.regressed),
        key=lambda change: (change.delta or 0.0, change.url),
    )

    return ComparisonView(
        current=current,
        previous=previous,
        changes=tuple(sorted(changes, key=_table_key)),
        improved=tuple(improved[:TOP_CHANGES]),
        regressed=tuple(regressed[:TOP_CHANGES]),
        current_average=average_score(current_pages),
        previous_average=average_score(previous_pages),
    )


def average_score(pages: Sequence[Page]) -> float | None:
    """Media das paginas analisadas, o mesmo criterio do dashboard (CA-001.7)."""
    scores = [page.geo_score for page in pages if page.analyzed and page.geo_score is not None]
    return sum(scores) / len(scores) if scores else None


_TABLE_ORDER = {
    ChangeKind.CHANGED: 0,
    ChangeKind.NEW: 1,
    ChangeKind.REMOVED: 2,
    ChangeKind.UNMEASURED: 3,
}


def _table_key(change: PageChange) -> tuple[int, float, str]:
    """Alteradas primeiro, pela maior variacao em modulo; depois novas e removidas.

    Ordenar por modulo, e nao pelo delta assinado, poe lado a lado o que mais
    mudou nos dois sentidos — e isso que o usuario veio ver.
    """
    return (_TABLE_ORDER[change.kind], -abs(change.delta or 0.0), change.url)


def _kind(here: Page | None, there: Page | None) -> ChangeKind:
    if here is not None and there is None:
        return ChangeKind.NEW
    if here is None and there is not None:
        return ChangeKind.REMOVED
    if _score(here) is None or _score(there) is None:
        return ChangeKind.UNMEASURED
    return ChangeKind.CHANGED


def _score(page: Page | None) -> float | None:
    """Score so de pagina analisada: `fetch_error` invalida o numero."""
    if page is None or not page.analyzed:
        return None
    return page.geo_score
