"""T-009.6 — PDF do benchmark competitivo (CA-009.4).

Criterio da task: o PDF sai com as tres secoes (capa, tabela comparativa e
analise de gaps). O texto e lido de volta com `pypdf`, que decodifica pelo mapa
Unicode da fonte embutida: acento que volte errado significa fonte nao
registrada.
"""

from __future__ import annotations

import io
from dataclasses import replace
from datetime import UTC, datetime

from pypdf import PdfReader

from geo_analyzer.application.queries.benchmark import (
    Participant,
    build_gaps_and_opportunities,
)
from geo_analyzer.domain.criteria.score import PROXY_LABEL
from geo_analyzer.domain.entities.benchmark import Benchmark
from geo_analyzer.domain.entities.criterion import CriterionName
from geo_analyzer.domain.entities.job import JobStatus
from geo_analyzer.infrastructure.pdf.benchmark import render_benchmark_report

AGORA = datetime(2026, 12, 14, 12, 0, tzinfo=UTC)
BENCHMARK = Benchmark(
    id="b1",
    name="Padarias artesanais",
    reference_url="https://pão-de-queijo.com.br/",
    reference_job_id="j1",
    created_at=datetime(2026, 12, 14, 9, 0, tzinfo=UTC),
)

REFERENCIA = Participant(
    label="pão-de-queijo.com.br",
    url="https://pão-de-queijo.com.br/",
    job_id="j1",
    job_status=JobStatus.COMPLETED,
    averages={
        CriterionName.CITE_SOURCES: 30.0,
        CriterionName.QUOTATION_ADDITION: 82.0,
        CriterionName.KEYWORD_STUFFING: 55.0,
    },
    average_score=61.0,
    weight_profile="geral",
)
RIVAL = Participant(
    label="rival.com",
    url="https://rival.com/",
    job_id="j2",
    job_status=JobStatus.COMPLETED,
    averages={
        CriterionName.CITE_SOURCES: 90.0,
        CriterionName.QUOTATION_ADDITION: 40.0,
        CriterionName.KEYWORD_STUFFING: 95.0,
    },
    average_score=58.0,
    weight_profile="geral",
    competitor_id="c1",
)
RODANDO = Participant(
    label="lento.com",
    url="https://lento.com/",
    job_id="j3",
    job_status=JobStatus.CRAWLING,
    competitor_id="c2",
)


def _texto(data: bytes) -> str:
    leitor = PdfReader(io.BytesIO(data))
    return "\n".join(pagina.extract_text() for pagina in leitor.pages)


class TestRelatorioDeBenchmark:
    def test_tem_as_tres_secoes(self) -> None:
        """CA-009.4: capa, tabela comparativa e analise de gaps."""
        analise = build_gaps_and_opportunities(REFERENCIA, [RIVAL])

        texto = _texto(render_benchmark_report(BENCHMARK, analise, AGORA))

        assert "Benchmark competitivo" in texto
        assert "Comparação por critério" in texto
        assert "Análise de gaps" in texto

    def test_capa_traz_o_rotulo_de_proxy(self) -> None:
        """CA-001.5b: nenhum export sai sem o rotulo."""
        analise = build_gaps_and_opportunities(REFERENCIA, [RIVAL])

        assert PROXY_LABEL in _texto(render_benchmark_report(BENCHMARK, analise, AGORA))

    def test_acentos_voltam_corretos(self) -> None:
        analise = build_gaps_and_opportunities(REFERENCIA, [RIVAL])

        texto = _texto(render_benchmark_report(BENCHMARK, analise, AGORA))

        assert "pão-de-queijo.com.br" in texto
        assert "Padarias artesanais" in texto

    def test_oportunidade_traz_gap_e_acao(self) -> None:
        """CA-009.3 no PDF: o gap e o que fazer com ele."""
        analise = build_gaps_and_opportunities(REFERENCIA, [RIVAL])

        texto = _texto(render_benchmark_report(BENCHMARK, analise, AGORA))

        assert "Oportunidades de melhoria (1)" in texto
        assert "+60.0" in texto
        assert "Referencie fontes externas" in texto

    def test_vantagem_aparece_com_a_lideranca(self) -> None:
        analise = build_gaps_and_opportunities(REFERENCIA, [RIVAL])

        texto = _texto(render_benchmark_report(BENCHMARK, analise, AGORA))

        assert "Suas vantagens (1)" in texto
        assert "+42.0" in texto

    def test_anti_padrao_em_bloco_separado(self) -> None:
        """CA-009.2: severidade media, exibida fora da tabela."""
        analise = build_gaps_and_opportunities(REFERENCIA, [RIVAL])

        texto = _texto(render_benchmark_report(BENCHMARK, analise, AGORA))

        assert "Anti-padrão: keyword stuffing" in texto
        assert "45%" in texto

    def test_concorrente_em_andamento_aparece_na_capa(self) -> None:
        analise = build_gaps_and_opportunities(REFERENCIA, [RIVAL, RODANDO])

        texto = _texto(render_benchmark_report(BENCHMARK, analise, AGORA))

        assert "lento.com" in texto
        assert "análise em andamento" in texto

    def test_sem_concorrente_medido_avisa_em_vez_de_tabelar(self) -> None:
        """Benchmark recem-criado tambem exporta: o PDF diz que falta um lado."""
        analise = build_gaps_and_opportunities(REFERENCIA, [RODANDO])

        texto = _texto(render_benchmark_report(BENCHMARK, analise, AGORA))

        assert "ainda não há os dois lados" in texto.lower()
        assert "Análise de gaps" not in texto

    def test_perfis_diferentes_viram_aviso_na_capa(self) -> None:
        """Regra da Fase 7 aplicada ao PDF: o score medio nao se compara."""
        analise = build_gaps_and_opportunities(
            REFERENCIA, [replace(RIVAL, weight_profile="factual")]
        )

        texto = _texto(render_benchmark_report(BENCHMARK, analise, AGORA))

        assert "perfis de peso diferentes" in texto

    def test_abre_com_mais_de_uma_pagina(self) -> None:
        analise = build_gaps_and_opportunities(REFERENCIA, [RIVAL])

        leitor = PdfReader(io.BytesIO(render_benchmark_report(BENCHMARK, analise, AGORA)))

        assert len(leitor.pages) >= 2
