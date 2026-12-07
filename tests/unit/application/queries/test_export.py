"""T-001.17 — export CSV e JSON (CA-001.9) com o rotulo de proxy (CA-001.5b)."""

from __future__ import annotations

import csv
import io
import json

from geo_analyzer.application.queries.export import build_csv, build_json
from geo_analyzer.domain.criteria.catalog import scored_names
from geo_analyzer.domain.criteria.score import PROXY_LABEL, SCORE_TYPE
from geo_analyzer.domain.entities.criterion import CriterionName, CriterionResult
from geo_analyzer.domain.entities.job import Job, JobStatus
from geo_analyzer.domain.entities.page import Badge, Page
from geo_analyzer.domain.entities.skipped_url import SkippedUrl, SkipReason

JOB = Job(
    id="j1",
    url="https://site.com/",
    status=JobStatus.COMPLETED,
    weight_profile="factual",
    total_pages=2,
    processed_pages=2,
)

PAGINAS = (
    Page(
        id="p1",
        job_id="j1",
        url="https://site.com/a",
        title="Pagina A",
        word_count=420,
        geo_score=76.5,
        badge=Badge.YELLOW,
    ),
    Page(id="p2", job_id="j1", url="https://site.com/b", fetch_error="HTTP 500"),
)

RESULTADOS = {
    "p1": {
        CriterionName.CITE_SOURCES: CriterionResult(
            name=CriterionName.CITE_SOURCES,
            score=80.0,
            passed=True,
            details="3 fontes externas",
            evidence=("https://a.org",),
        ),
        CriterionName.KEYWORD_STUFFING: CriterionResult(
            name=CriterionName.KEYWORD_STUFFING, score=100.0, passed=True, details="sem stuffing"
        ),
    },
    "p2": {},
}


def _rows(conteudo: str) -> list[list[str]]:
    """Linhas de dados: a primeira linha e o comentario com o rotulo de proxy."""
    return list(csv.reader(io.StringIO(conteudo)))[1:]


def test_csv_tem_cabecalho_e_uma_linha_por_pagina() -> None:
    conteudo = build_csv(JOB, PAGINAS, RESULTADOS)
    linhas = _rows(conteudo)

    assert linhas[0][:6] == ["url", "title", "word_count", "geo_score", "badge", "fetch_error"]
    assert len(linhas) == 1 + len(PAGINAS)
    assert linhas[1][0] == "https://site.com/a"
    assert linhas[1][3] == "76.5"
    assert linhas[2][5] == "HTTP 500"


def test_csv_tem_uma_coluna_por_criterio_pontuavel() -> None:
    conteudo = build_csv(JOB, PAGINAS, RESULTADOS)
    header = _rows(conteudo)[0]

    for name in scored_names():
        assert name.value in header
    assert CriterionName.KEYWORD_STUFFING.value in header


def test_csv_traz_o_rotulo_de_proxy() -> None:
    """CA-001.5b: o export nao pode sair sem o rotulo."""
    conteudo = build_csv(JOB, PAGINAS, RESULTADOS)

    assert PROXY_LABEL in conteudo
    assert conteudo.startswith("#")


def test_json_segue_o_formato_da_ca_001_9() -> None:
    payload = json.loads(build_json(JOB, PAGINAS, RESULTADOS))

    assert set(payload) == {
        "job",
        "pages",
        "score_type",
        "paper_metric",
        "score_disclaimer",
        "skipped_urls",
    }
    assert payload["job"]["id"] == "j1"
    assert payload["job"]["weight_profile"] == "factual"
    assert payload["pages"][0]["url"] == "https://site.com/a"
    assert payload["pages"][0]["geo_score"] == 76.5
    assert payload["pages"][0]["criteria"]["cite_sources"]["score"] == 80.0


def test_json_declara_que_o_score_e_proxy() -> None:
    """CA-001.5b: score_type heuristic_proxy e paper_metric null."""
    payload = json.loads(build_json(JOB, PAGINAS, RESULTADOS))

    assert payload["score_type"] == SCORE_TYPE == "heuristic_proxy"
    assert payload["paper_metric"] is None
    assert payload["score_disclaimer"] == PROXY_LABEL


def test_json_preserva_evidencias_e_erro_de_pagina() -> None:
    payload = json.loads(build_json(JOB, PAGINAS, RESULTADOS))
    primeira, segunda = payload["pages"]

    assert primeira["criteria"]["cite_sources"]["evidence"] == ["https://a.org"]
    assert segunda["geo_score"] is None
    assert segunda["fetch_error"] == "HTTP 500"
    assert segunda["criteria"] == {}


IGNORADAS = (
    SkippedUrl(url="https://site.com/privado", reason=SkipReason.ROBOTS_DISALLOW),
    SkippedUrl(url="https://outro.com/x", reason=SkipReason.OFF_SITE),
)


def test_json_lista_urls_ignoradas_com_motivo() -> None:
    """CA-003.3: a URL ignorada sai no export com o motivo."""
    payload = json.loads(build_json(JOB, PAGINAS, RESULTADOS, IGNORADAS))

    assert payload["skipped_urls"] == [
        {"url": "https://site.com/privado", "reason": "robots_disallow"},
        {"url": "https://outro.com/x", "reason": "off_site"},
    ]


def test_json_sem_ignoradas_traz_lista_vazia() -> None:
    assert json.loads(build_json(JOB, PAGINAS, RESULTADOS))["skipped_urls"] == []


def test_csv_lista_ignoradas_sem_quebrar_a_tabela() -> None:
    """Ignoradas vao como comentario: a tabela continua com uma linha por pagina."""
    conteudo = build_csv(JOB, PAGINAS, RESULTADOS, IGNORADAS)

    assert "# skipped,robots_disallow,https://site.com/privado" in conteudo
    assert "# skipped,off_site,https://outro.com/x" in conteudo
    linhas = [linha for linha in conteudo.splitlines() if not linha.startswith("#")]
    tabela = list(csv.reader(io.StringIO("\n".join(linhas))))
    assert len(tabela) == 1 + len(PAGINAS)


# --------------------------------------------------------- resumo (CA-004.1)

COM_RESUMO = (
    Page(
        id="p1",
        job_id="j1",
        url="https://site.com/a",
        title="Pagina A",
        geo_score=76.5,
        badge=Badge.YELLOW,
        llm_summary="Boa página, com fontes. Faltam estatísticas, ação: incluir dados.",
    ),
    Page(id="p2", job_id="j1", url="https://site.com/b", fetch_error="HTTP 500"),
)


def test_csv_tem_coluna_adicional_de_resumo_no_fim() -> None:
    linhas = _rows(build_csv(JOB, COM_RESUMO, RESULTADOS))
    cabecalho = linhas[0]

    assert cabecalho[-1] == "llm_summary"
    assert cabecalho[:6] == ["url", "title", "word_count", "geo_score", "badge", "fetch_error"]
    # virgula e acento no resumo nao quebram a coluna
    assert linhas[1][-1] == "Boa página, com fontes. Faltam estatísticas, ação: incluir dados."
    assert linhas[2][-1] == ""
    assert all(len(linha) == len(cabecalho) for linha in linhas[1:])


def test_json_traz_o_resumo_e_null_sem_ia() -> None:
    payload = json.loads(build_json(JOB, COM_RESUMO, RESULTADOS))

    assert payload["pages"][0]["llm_summary"].startswith("Boa página")
    assert payload["pages"][1]["llm_summary"] is None
