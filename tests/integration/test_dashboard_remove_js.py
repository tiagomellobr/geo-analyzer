"""T-001.19 — o JavaScript da remocao em lote, executado de verdade (CA-001.11).

O contador do botao, o botao desabilitado com zero marcadas, o "marcar todas"
com estado indeterminado e a confirmacao que cancela o envio sao comportamento
de navegador: ler o `<script>` e achar que ele "parece certo" nao prova nada.

Mesma mecanica do `test_select_pages_js.py`: o teste pede a tela ao proprio app
(com dublês nas portas), recorta do HTML renderizado o `<script>` e os ids das
paginas, e entrega os dois a `tests/js/dashboard_remove_driver.mjs`, que monta
um DOM minimo em Node e devolve um retrato depois de cada passo. O script
exercitado e o de producao — nao existe copia para divergir.

Sem toolchain de JavaScript: so `node`, e estes testes sao pulados onde ele nao
existir.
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

from geo_analyzer.domain.entities.criterion import CriterionName, CriterionResult
from geo_analyzer.domain.entities.job import Job, JobStatus
from geo_analyzer.domain.entities.page import Badge, Page
from geo_analyzer.main import create_app
from geo_analyzer.settings import Settings
from tests.doubles import (
    InMemoryJobRepository,
    InMemoryPageRepository,
    InMemoryRecommendationStatusRepository,
    StubResolver,
)

DRIVER = Path(__file__).resolve().parents[1] / "js" / "dashboard_remove_driver.mjs"
NODE = shutil.which("node")

pytestmark = pytest.mark.skipif(
    NODE is None, reason="node nao encontrado: o JavaScript da tela nao pode ser executado"
)

SITE = "https://site.com/"
PAGINAS = 4


# ----------------------------------------------------------- tela de verdade


async def _html_da_tela() -> str:
    """O HTML que o app serve em `GET /jobs/j1` para um job concluido."""
    jobs = InMemoryJobRepository()
    pages = InMemoryPageRepository()
    await jobs.add(
        Job(
            id="j1",
            url=SITE,
            status=JobStatus.COMPLETED,
            total_pages=PAGINAS,
            processed_pages=PAGINAS,
        )
    )
    for n in range(PAGINAS):
        await pages.add(
            Page(
                id=f"p{n}",
                job_id="j1",
                url=f"{SITE}p{n}",
                title=f"Pagina {n}",
                word_count=400,
                geo_score=50.0 + n,
                badge=Badge.YELLOW,
            ),
            [
                CriterionResult(
                    name=CriterionName.CITE_SOURCES,
                    score=50.0,
                    passed=True,
                    details="3 fontes",
                )
            ],
        )

    app = create_app(
        Settings(
            DATABASE_URL="postgresql+asyncpg://geo:geo@127.0.0.1:5433/geo_test",
            _env_file=None,  # type: ignore[call-arg]
        )
    )
    from geo_analyzer.interface.deps import (
        get_host_resolver,
        get_job_repository,
        get_page_repository,
        get_rec_status_repository,
    )

    app.dependency_overrides[get_job_repository] = lambda: jobs
    app.dependency_overrides[get_page_repository] = lambda: pages
    app.dependency_overrides[get_rec_status_repository] = lambda: (
        InMemoryRecommendationStatusRepository()
    )
    app.dependency_overrides[get_host_resolver] = lambda: StubResolver()

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.get("/jobs/j1")
    assert response.status_code == 200
    return response.text


def _script_da_tela(html: str) -> str:
    """O unico `<script>` da pagina que mexe nas caixas da remocao."""
    blocos = [
        bloco
        for bloco in re.findall(r"<script>(.*?)</script>", html, re.DOTALL)
        if ".remove-page" in bloco
    ]
    assert len(blocos) == 1, f"esperava um script da remocao, achei {len(blocos)}"
    return blocos[0]


def _pages_da_tela(html: str) -> list[dict[str, Any]]:
    """Os ids das paginas listadas, na ordem do HTML."""
    ids = re.findall(r'name="page_ids" value="([^"]+)"', html)
    assert ids, "a tela nao renderizou as caixas da remocao"
    return [{"id": page_id} for page_id in ids]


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


@pytest.fixture
async def html() -> str:
    return await _html_da_tela()


async def test_carga_comeca_sem_nada_marcado_e_com_o_botao_desabilitado(
    tmp_path: Path, html: str
) -> None:
    """Envio vazio só voltaria com erro: o botão nem deixa tentar."""
    (inicial,) = _executar(tmp_path, html, [])

    assert inicial["contador"] == "0"
    assert inicial["botao_desabilitado"] is True
    assert inicial["marcadas"] == [False] * PAGINAS


async def test_marcar_e_desmarcar_acompanha_o_contador_e_o_botao(tmp_path: Path, html: str) -> None:
    passos = [
        {"op": "check", "index": 0},
        {"op": "check", "index": 2},
        {"op": "uncheck", "index": 0},
        {"op": "uncheck", "index": 2},
    ]
    _, uma, duas, voltou_uma, nenhuma = _executar(tmp_path, html, passos)

    assert (uma["contador"], uma["botao_desabilitado"]) == ("1", False)
    assert (duas["contador"], duas["botao_desabilitado"]) == ("2", False)
    assert (voltou_uma["contador"], voltou_uma["botao_desabilitado"]) == ("1", False)
    assert (nenhuma["contador"], nenhuma["botao_desabilitado"]) == ("0", True)


async def test_marcar_todas_marca_a_tela_inteira_e_desmarcar_todas_limpa(
    tmp_path: Path, html: str
) -> None:
    _, todas, nenhuma = _executar(tmp_path, html, [{"op": "check_all"}, {"op": "uncheck_all"}])

    assert todas["marcadas"] == [True] * PAGINAS
    assert todas["contador"] == str(PAGINAS)
    assert nenhuma["marcadas"] == [False] * PAGINAS
    assert nenhuma["botao_desabilitado"] is True


async def test_caixa_do_cabecalho_fica_indeterminada_com_parte_marcada(
    tmp_path: Path, html: str
) -> None:
    """Meio-marcada é o estado honesto: nem "todas", nem "nenhuma"."""
    passos = [{"op": "check", "index": 1}] + [{"op": "check", "index": n} for n in (0, 2, 3)]
    snapshots = _executar(tmp_path, html, passos)
    parcial = snapshots[1]
    cheia = snapshots[-1]

    assert parcial["marcar_todas"] == {"checked": False, "indeterminate": True}
    assert cheia["marcar_todas"] == {"checked": True, "indeterminate": False}


async def test_desmarcar_uma_tira_o_marcar_todas_de_cheio(tmp_path: Path, html: str) -> None:
    _, _todas, depois = _executar(
        tmp_path, html, [{"op": "check_all"}, {"op": "uncheck", "index": 0}]
    )

    assert depois["marcar_todas"] == {"checked": False, "indeterminate": True}
    assert depois["contador"] == str(PAGINAS - 1)


async def test_envio_so_manda_as_marcadas_e_a_confirmacao_pode_cancelar(
    tmp_path: Path, html: str
) -> None:
    """A remoção é definitiva: "cancelar" no diálogo não pode apagar nada."""
    passos = [
        {"op": "check", "index": 0},
        {"op": "check", "index": 3},
        {"op": "submit", "confirm": False},
        {"op": "submit", "confirm": True},
    ]
    snapshots = _executar(tmp_path, html, passos)
    cancelado = snapshots[3]["envios"][-1]
    confirmado = snapshots[4]["envios"][-1]

    assert cancelado["seguiu"] is False
    assert confirmado["seguiu"] is True
    # a tabela vem ordenada por score (p3 primeiro), então a 1ª e a 4ª linhas
    # são p3 e p0: o envio leva exatamente as marcadas, na ordem da tela
    assert confirmado["page_ids"] == ["p3", "p0"]


async def test_envio_sem_nada_marcado_nao_sai_nem_pergunta(tmp_path: Path, html: str) -> None:
    _, enviado = _executar(tmp_path, html, [{"op": "submit", "confirm": True}])

    assert enviado["envios"][-1]["seguiu"] is False
    assert enviado["envios"][-1]["page_ids"] == []
