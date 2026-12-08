"""T-006.4 — view model da tela de selecao (CA-006.3). Funcao pura."""

from __future__ import annotations

from geo_analyzer.application.queries.select_pages import build_select_pages
from geo_analyzer.domain.entities.job import Job, JobStatus

SITE = "https://view.exemplo/"


def _job() -> Job:
    return Job(id="j1", url=SITE, status=JobStatus.SELECTING)


def _urls(count: int) -> list[str]:
    return [f"{SITE}p{n}" for n in range(count)]


def test_lista_todas_as_urls_na_ordem_de_descoberta() -> None:
    view = build_select_pages(_job(), _urls(3), limit=100)

    assert [page.url for page in view.pages] == _urls(3)
    assert [page.position for page in view.pages] == [0, 1, 2]
    assert view.discovered_count == 3
    assert view.limit == 100


def test_cabendo_no_limite_tudo_vem_marcado() -> None:
    """Um clique basta no caso comum: site menor que o limite."""
    view = build_select_pages(_job(), _urls(5), limit=5)

    assert view.selected_count == 5
    assert view.over_limit is False
    assert all(page.checked for page in view.pages)


def test_passando_do_limite_nada_vem_marcado() -> None:
    """Marcar as primeiras `limit` deixaria todas as outras caixas desabilitadas
    de saida — a tela pareceria travada justamente quando a escolha importa."""
    view = build_select_pages(_job(), _urls(6), limit=5)

    assert view.selected_count == 0
    assert view.over_limit is True
    assert not any(page.checked for page in view.pages)


def test_selecao_explicita_reexibe_o_que_o_usuario_marcou() -> None:
    """Envio com erro volta com as mesmas caixas marcadas."""
    view = build_select_pages(
        _job(), _urls(4), limit=100, selected=[f"{SITE}p1", f"{SITE}p3"], error="vazia"
    )

    assert [page.url for page in view.pages if page.checked] == [f"{SITE}p1", f"{SITE}p3"]
    assert view.selected_count == 2
    assert view.error == "vazia"


def test_selecao_explicita_vazia_nao_marca_nada() -> None:
    """`selected=[]` e diferente de `selected=None`: o usuario desmarcou tudo."""
    view = build_select_pages(_job(), _urls(2), limit=100, selected=[])

    assert view.selected_count == 0


def test_url_selecionada_que_nao_esta_na_lista_e_ignorada() -> None:
    view = build_select_pages(_job(), _urls(2), limit=100, selected=["https://outro.exemplo/x"])

    assert view.selected_count == 0


def test_descoberta_vazia() -> None:
    view = build_select_pages(_job(), [], limit=100)

    assert view.pages == ()
    assert view.discovered_count == 0
    assert view.selected_count == 0
    assert view.over_limit is False


def test_limite_negativo_vira_zero() -> None:
    """Configuracao absurda nao pode marcar paginas que nao podem ser analisadas."""
    view = build_select_pages(_job(), _urls(3), limit=-5)

    assert view.limit == 0
    assert view.selected_count == 0
    assert view.over_limit is True
