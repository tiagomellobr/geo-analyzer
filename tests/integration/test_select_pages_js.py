"""T-006.4 — o JavaScript da tela de selecao, executado de verdade (CA-006.3).

A CA-006.3 nao e cumprida pelo HTML sozinho: o contador, as caixas
desabilitadas no teto, "Selecionar tudo"/"Desmarcar tudo" e a busca por
substring sao comportamento de navegador. Ler o `<script>` e conferir que ele
"parece certo" nao prova nada — aqui ele e **executado**.

Como funciona: o teste pede a tela ao proprio app (com dublês nas portas),
recorta do HTML renderizado o `<script>` e a lista de URLs, e entrega os dois a
`tests/js/select_pages_driver.mjs`, que monta um DOM minimo em Node, aplica os
passos pedidos e devolve um retrato do DOM depois de cada um. O script testado e
sempre o de producao, com o `const limite` que o Jinja2 escreveu: nao existe
copia para divergir.

O projeto nao tem toolchain de JavaScript — nem npm, nem jsdom. O driver usa
apenas `node`, e estes testes sao ignorados onde ele nao existir.
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path
from typing import Any

import pytest
from httpx import ASGITransport, AsyncClient

from geo_analyzer.domain.entities.job import Job, JobStatus
from geo_analyzer.main import create_app
from geo_analyzer.settings import Settings
from tests.builders import settings_with
from tests.doubles import InMemoryJobRepository, InMemoryPageRepository, StubResolver

DRIVER = Path(__file__).resolve().parents[1] / "js" / "select_pages_driver.mjs"
NODE = shutil.which("node")

pytestmark = pytest.mark.skipif(
    NODE is None, reason="node nao encontrado: o JavaScript da tela nao pode ser executado"
)

SITE = "https://site.com/"
URLS = [
    f"{SITE}blog/a",
    f"{SITE}blog/b",
    f"{SITE}sobre",
    f"{SITE}precos",
    f"{SITE}blog/c",
]
BLOG = [URLS[0], URLS[1], URLS[4]]


# ----------------------------------------------------------- tela de verdade


async def _html_da_tela(*, limite: int) -> str:
    """O HTML que o app serve em `GET /jobs/j1/select-pages`, com `limite`."""
    jobs = InMemoryJobRepository()
    await jobs.add(Job(id="j1", url=SITE, status=JobStatus.SELECTING))
    await jobs.add_discovered("j1", URLS)

    app = create_app(
        settings_with(
            Settings(
                DATABASE_URL="postgresql+asyncpg://geo:geo@127.0.0.1:5433/geo_test",
                _env_file=None,  # type: ignore[call-arg]
            ),
            MAX_PAGES_PER_JOB=limite,
        )
    )
    from geo_analyzer.interface.deps import (
        get_host_resolver,
        get_job_repository,
        get_page_repository,
    )

    app.dependency_overrides[get_job_repository] = lambda: jobs
    app.dependency_overrides[get_page_repository] = lambda: InMemoryPageRepository()
    app.dependency_overrides[get_host_resolver] = lambda: StubResolver()

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.get("/jobs/j1/select-pages")
    assert response.status_code == 200
    return response.text


def _script_da_tela(html: str) -> str:
    """O unico `<script>` da pagina que mexe nas caixas da selecao."""
    blocos = [
        bloco
        for bloco in re.findall(r"<script>(.*?)</script>", html, re.DOTALL)
        if ".url-checkbox" in bloco
    ]
    assert len(blocos) == 1, f"esperava um script da selecao, achei {len(blocos)}"
    return blocos[0]


def _pages_da_tela(html: str) -> list[dict[str, Any]]:
    """As URLs listadas e quais vieram marcadas, na ordem do HTML."""
    lista = re.search(r'<ul id="url-list".*?</ul>', html, re.DOTALL)
    assert lista is not None, "a tela nao renderizou a lista de URLs"
    pages: list[dict[str, Any]] = []
    for item in re.findall(r"<li data-url=.*?</li>", lista.group(0), re.DOTALL):
        valor = re.search(r'name="urls" value="([^"]+)"', item)
        assert valor is not None, "item da lista sem checkbox"
        pages.append({"url": valor.group(1), "checked": "checked>" in item})
    assert pages, "a lista veio vazia"
    return pages


# -------------------------------------------------------------- driver Node


def _executar(tmp_path: Path, html: str, steps: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Roda o script da tela em Node e devolve um retrato por passo (+ a carga)."""
    payload = tmp_path / "payload.json"
    payload.write_text(
        json.dumps(
            {
                "script": _script_da_tela(html),
                "pages": _pages_da_tela(html),
                "steps": steps,
            }
        ),
        encoding="utf-8",
    )
    assert NODE is not None
    acabou = subprocess.run(  # noqa: S603 - node do PATH, script e payload do proprio teste
        [NODE, str(DRIVER), str(payload)],
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    assert acabou.returncode == 0, f"node falhou:\n{acabou.stderr}"
    snapshots: list[dict[str, Any]] = json.loads(acabou.stdout)["snapshots"]
    return snapshots


# ------------------------------------------------------------------- testes


async def test_recorte_pega_o_script_e_a_lista_de_producao() -> None:
    """Guarda do proprio harness: se a tela mudar de forma, o teste acusa."""
    html = await _html_da_tela(limite=3)

    assert "const limite = 3;" in _script_da_tela(html)
    assert [page["url"] for page in _pages_da_tela(html)] == URLS


async def test_cabendo_no_limite_tudo_vem_marcado_e_nada_desabilitado(
    tmp_path: Path,
) -> None:
    """CA-006.3: com 5 URLs e limite 5, um clique em "Analisar" basta."""
    html = await _html_da_tela(limite=5)

    (carga,) = _executar(tmp_path, html, [])

    assert carga["contador"] == "5"
    assert carga["desabilitadas"] == [False] * 5, "no teto exato, nada sai de jogo"
    assert carga["enviadas"] == URLS


async def test_teto_desabilita_as_vazias_e_desmarcar_libera_a_vaga(
    tmp_path: Path,
) -> None:
    """O limite e um teto, nao uma trava: a escolha continua trocavel."""
    html = await _html_da_tela(limite=2)

    carga, uma, duas, tentativa, soltou = _executar(
        tmp_path,
        html,
        [
            {"op": "check", "index": 0},
            {"op": "check", "index": 1},
            {"op": "check", "index": 2},  # no teto: o navegador nem clica
            {"op": "uncheck", "index": 0},
        ],
    )

    assert carga["contador"] == "0"
    assert carga["desabilitadas"] == [False] * 5, "acima do limite nada vem marcado"
    assert uma["contador"] == "1"
    assert duas["contador"] == "2"
    assert duas["desabilitadas"] == [False, False, True, True, True]
    assert duas["marcadas"] == [True, True, False, False, False]
    assert tentativa == duas, "caixa desabilitada no teto nao entra na selecao"
    assert soltou["contador"] == "1"
    assert soltou["desabilitadas"] == [False] * 5, "a vaga liberada reabilita as outras"
    assert soltou["enviadas"] == [URLS[1]]


async def test_selecionar_tudo_para_no_limite(tmp_path: Path) -> None:
    """CA-006.3: "tudo" e o maximo que cabe, na ordem de descoberta."""
    html = await _html_da_tela(limite=2)

    _, depois = _executar(tmp_path, html, [{"op": "select_all"}])

    assert depois["contador"] == "2"
    assert depois["enviadas"] == URLS[:2]


async def test_busca_filtra_e_selecionar_tudo_fica_nas_visiveis(tmp_path: Path) -> None:
    """CA-006.3: a busca filtra no navegador e "tudo" respeita o filtro.

    O termo vai em maiusculas de proposito: a comparacao e sem caixa.
    """
    html = await _html_da_tela(limite=3)

    _, filtrou, marcou = _executar(
        tmp_path,
        html,
        [{"op": "search", "term": "/BLOG"}, {"op": "select_all"}],
    )

    assert filtrou["ocultas"] == [False, False, True, True, False]
    assert filtrou["aviso"] == {"hidden": False, "text": "· 2 oculta(s) pelo filtro"}
    assert marcou["enviadas"] == BLOG, "so as visiveis foram marcadas"


async def test_filtro_nao_derruba_selecao_escondida_nem_desmarcar_tudo(
    tmp_path: Path,
) -> None:
    """Quem esta escondido pelo filtro continua selecionado e e enviado."""
    html = await _html_da_tela(limite=3)

    _, _, marcou, escondeu, limpou, reexibiu, limpou_tudo = _executar(
        tmp_path,
        html,
        [
            {"op": "search", "term": "/blog"},
            {"op": "select_all"},
            {"op": "search", "term": "sobre"},
            {"op": "clear_all"},
            {"op": "search", "term": "   "},
            {"op": "clear_all"},
        ],
    )

    assert marcou["enviadas"] == BLOG
    assert escondeu["enviadas"] == BLOG, "trocar o filtro nao desmarca nada"
    assert limpou["enviadas"] == BLOG, "desmarcar tudo nao alcanca o que esta oculto"
    assert reexibiu["ocultas"] == [False] * 5, "busca em branco reexibe a lista"
    assert reexibiu["aviso"]["hidden"] is True
    assert limpou_tudo["enviadas"] == []
