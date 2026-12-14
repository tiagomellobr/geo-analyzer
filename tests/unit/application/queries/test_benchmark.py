"""T-009.4 — gaps, oportunidades e vantagens do benchmark (CA-009.2, CA-009.3).

Criterio da task: a CA-009.3 verificada com dados sinteticos. Tudo aqui e funcao
pura: nenhum teste toca banco, rede ou HTTP.
"""

from __future__ import annotations

import pytest

from geo_analyzer.application.queries.benchmark import (
    ADVANTAGE_MIN_SCORE,
    BAR_GREEN,
    BAR_YELLOW,
    GAP_THRESHOLD,
    Participant,
    bar_class,
    build_gaps_and_opportunities,
    host_label,
)
from geo_analyzer.domain.criteria.catalog import scored_names
from geo_analyzer.domain.entities.criterion import CriterionName
from geo_analyzer.domain.entities.job import JobStatus
from geo_analyzer.domain.entities.page import Badge

C = CriterionName


def _participant(
    label: str,
    url: str,
    *,
    status: JobStatus | None = JobStatus.COMPLETED,
    job_id: str | None = "j",
    profile: str = "geral",
    average: float | None = 60.0,
    **scores: float,
) -> Participant:
    """Um lado da comparacao com as notas por criterio que o teste declarar."""
    return Participant(
        label=label,
        url=url,
        job_id=job_id,
        job_status=status,
        averages={C(name): valor for name, valor in scores.items()},
        average_score=average,
        weight_profile=profile,
    )


class TestTabelaComparativa:
    def test_tem_uma_linha_por_criterio_pontuavel(self) -> None:
        """CA-009.2: os 8 criterios do score, nem mais nem menos."""
        analise = build_gaps_and_opportunities(
            _participant("eu", "https://eu.com/", cite_sources=50.0),
            [_participant("rival", "https://rival.com/", cite_sources=70.0)],
        )

        assert {linha.name for linha in analise.criteria} == set(scored_names())
        assert len(analise.criteria) == 8

    def test_anti_padrao_fica_fora_das_linhas(self) -> None:
        """A leitura invertida nao se mistura as colunas onde maior e melhor."""
        analise = build_gaps_and_opportunities(
            _participant("eu", "https://eu.com/", keyword_stuffing=40.0),
            [_participant("rival", "https://rival.com/", keyword_stuffing=90.0)],
        )

        assert C.KEYWORD_STUFFING not in {linha.name for linha in analise.criteria}

    def test_gap_e_melhor_concorrente_menos_referencia(self) -> None:
        """CA-009.2: o gap olha o **melhor** concorrente, nao a media deles."""
        analise = build_gaps_and_opportunities(
            _participant("eu", "https://eu.com/", cite_sources=40.0),
            [
                _participant("fraco", "https://fraco.com/", cite_sources=45.0),
                _participant("forte", "https://forte.com/", cite_sources=85.0),
            ],
        )
        linha = next(item for item in analise.criteria if item.name is C.CITE_SOURCES)

        assert linha.best is not None
        assert linha.best.participant.label == "forte"
        assert linha.gap == pytest.approx(45.0)
        assert linha.lead == pytest.approx(-45.0)

    def test_ordena_pelo_maior_gap(self) -> None:
        analise = build_gaps_and_opportunities(
            _participant("eu", "https://eu.com/", cite_sources=40.0, unique_words=10.0),
            [_participant("rival", "https://rival.com/", cite_sources=55.0, unique_words=90.0)],
        )

        assert [item.name for item in analise.criteria][:2] == [C.UNIQUE_WORDS, C.CITE_SOURCES]

    def test_criterio_sem_medicao_vai_para_o_fim(self) -> None:
        """`None` tratado como zero levaria o criterio nao medido ao topo da lista."""
        analise = build_gaps_and_opportunities(
            _participant("eu", "https://eu.com/", cite_sources=40.0),
            [_participant("rival", "https://rival.com/", cite_sources=60.0)],
        )

        assert analise.criteria[0].name is C.CITE_SOURCES
        assert all(item.gap is None for item in analise.criteria[1:])

    def test_peso_exibido_vem_do_perfil_da_referencia(self) -> None:
        """O peso e informativo, mas tem de ser o perfil de quem le o relatorio."""
        analise = build_gaps_and_opportunities(
            _participant("eu", "https://eu.com/", profile="factual", cite_sources=40.0),
            [_participant("rival", "https://rival.com/", cite_sources=60.0)],
        )
        reforcado = {item.name: item.weight for item in analise.criteria}

        padrao = build_gaps_and_opportunities(
            _participant("eu", "https://eu.com/", profile="geral", cite_sources=40.0),
            [_participant("rival", "https://rival.com/", cite_sources=60.0)],
        )
        geral = {item.name: item.weight for item in padrao.criteria}

        assert reforcado != geral


class TestConcorrenteSemMedicao:
    def test_nao_entra_no_gap_nem_como_zero(self) -> None:
        """Concorrente em andamento e desconhecido, nao ruim."""
        rodando = Participant(
            label="rodando",
            url="https://rodando.com/",
            job_id="j2",
            job_status=JobStatus.CRAWLING,
        )
        analise = build_gaps_and_opportunities(
            _participant("eu", "https://eu.com/", cite_sources=40.0), [rodando]
        )
        linha = next(item for item in analise.criteria if item.name is C.CITE_SOURCES)

        assert linha.gap is None
        assert linha.best is None
        assert analise.comparable is False

    def test_benchmark_sem_concorrente_medido_nao_produz_leitura(self) -> None:
        """CA-009.3: sem o outro lado nao ha oportunidade nem vantagem."""
        analise = build_gaps_and_opportunities(
            _participant("eu", "https://eu.com/", cite_sources=90.0, unique_words=5.0), []
        )

        assert analise.opportunities == ()
        assert analise.advantages == ()

    def test_referencia_sem_medicao_zera_a_comparacao(self) -> None:
        semi = Participant(label="eu", url="https://eu.com/", job_id="j1", job_status=None)
        analise = build_gaps_and_opportunities(
            semi, [_participant("rival", "https://rival.com/", cite_sources=80.0)]
        )

        assert analise.comparable is False
        assert analise.opportunities == ()

    def test_pending_segue_os_jobs_em_andamento(self) -> None:
        """CA-009.2: e o que liga o acompanhamento em tempo real da tela."""
        rodando = Participant(
            label="r", url="https://r.com/", job_id="j2", job_status=JobStatus.ANALYZING
        )
        analise = build_gaps_and_opportunities(
            _participant("eu", "https://eu.com/", cite_sources=40.0), [rodando]
        )

        assert analise.pending is True
        assert analise.running_competitors == (rodando,)

    def test_job_terminal_sem_medicao_e_falha_e_nao_espera(self) -> None:
        falho = Participant(
            label="f", url="https://f.com/", job_id="j3", job_status=JobStatus.FAILED
        )
        analise = build_gaps_and_opportunities(
            _participant("eu", "https://eu.com/", cite_sources=40.0), [falho]
        )

        assert falho.failed is True
        assert falho.running is False
        assert analise.pending is False


class TestOportunidades:
    def test_so_entra_acima_do_limiar(self) -> None:
        """CA-009.3: gap > 10 pontos."""
        analise = build_gaps_and_opportunities(
            _participant(
                "eu",
                "https://eu.com/",
                cite_sources=40.0,
                unique_words=50.0,
                technical_terms=50.0,
            ),
            [
                _participant(
                    "rival",
                    "https://rival.com/",
                    cite_sources=40.0 + GAP_THRESHOLD + 0.1,
                    unique_words=50.0 + GAP_THRESHOLD,
                    technical_terms=50.0,
                )
            ],
        )

        assert [item.name for item in analise.opportunities] == [C.CITE_SOURCES]

    def test_traz_acao_especifica(self) -> None:
        """CA-009.3: cada oportunidade diz o que fazer, nao so que ha um gap."""
        analise = build_gaps_and_opportunities(
            _participant("eu", "https://eu.com/", quotation_addition=10.0),
            [_participant("rival", "https://rival.com/", quotation_addition=90.0)],
        )
        oportunidade = analise.opportunities[0]

        assert oportunidade.name is C.QUOTATION_ADDITION
        assert "citações diretas" in oportunidade.action

    def test_toda_linha_pontuavel_tem_acao(self) -> None:
        analise = build_gaps_and_opportunities(
            _participant("eu", "https://eu.com/"), [_participant("r", "https://r.com/")]
        )

        assert all(item.action for item in analise.criteria)

    def test_ordenadas_pelo_maior_gap(self) -> None:
        analise = build_gaps_and_opportunities(
            _participant("eu", "https://eu.com/", cite_sources=20.0, unique_words=20.0),
            [_participant("rival", "https://rival.com/", cite_sources=50.0, unique_words=90.0)],
        )

        assert [item.name for item in analise.opportunities] == [C.UNIQUE_WORDS, C.CITE_SOURCES]


class TestVantagens:
    def test_exige_lideranca_e_nota_alta(self) -> None:
        """CA-009.3: liderar com 20 contra 15 nao e vantagem."""
        analise = build_gaps_and_opportunities(
            _participant(
                "eu",
                "https://eu.com/",
                cite_sources=ADVANTAGE_MIN_SCORE,
                unique_words=ADVANTAGE_MIN_SCORE - 1,
            ),
            [
                _participant(
                    "rival",
                    "https://rival.com/",
                    cite_sources=ADVANTAGE_MIN_SCORE - 5,
                    unique_words=ADVANTAGE_MIN_SCORE - 10,
                )
            ],
        )

        assert [item.name for item in analise.advantages] == [C.CITE_SOURCES]

    def test_empate_nao_e_vantagem(self) -> None:
        analise = build_gaps_and_opportunities(
            _participant("eu", "https://eu.com/", cite_sources=80.0),
            [_participant("rival", "https://rival.com/", cite_sources=80.0)],
        )

        assert analise.advantages == ()

    def test_ordenadas_pela_maior_nota(self) -> None:
        analise = build_gaps_and_opportunities(
            _participant("eu", "https://eu.com/", cite_sources=70.0, unique_words=95.0),
            [_participant("rival", "https://rival.com/", cite_sources=10.0, unique_words=10.0)],
        )

        assert [item.name for item in analise.advantages] == [C.UNIQUE_WORDS, C.CITE_SOURCES]


class TestAntiPadrao:
    def test_severidade_e_a_leitura_invertida_do_score(self) -> None:
        """CA-009.2: exibido separadamente, em severidade media."""
        eu = _participant("eu", "https://eu.com/", keyword_stuffing=60.0)

        assert eu.stuffing_severity == pytest.approx(0.4)
        assert eu.stuffing_detected is True

    def test_sem_stuffing_nao_tem_severidade(self) -> None:
        eu = _participant("eu", "https://eu.com/", cite_sources=50.0)

        assert eu.stuffing_severity is None
        assert eu.stuffing_detected is False

    def test_bloco_lista_so_quem_tem_medicao(self) -> None:
        rodando = Participant(
            label="r", url="https://r.com/", job_id="j2", job_status=JobStatus.CRAWLING
        )
        analise = build_gaps_and_opportunities(
            _participant("eu", "https://eu.com/", keyword_stuffing=90.0), [rodando]
        )

        assert [item.label for item in analise.stuffing_participants] == ["eu"]


class TestPerfisDePeso:
    def test_perfis_distintos_viram_aviso(self) -> None:
        """Regra da Fase 7: GEO Score de perfis diferentes nao se compara."""
        analise = build_gaps_and_opportunities(
            _participant("eu", "https://eu.com/", profile="geral", cite_sources=50.0),
            [_participant("rival", "https://rival.com/", profile="factual", cite_sources=60.0)],
        )

        assert analise.mixed_profiles is True
        assert analise.profiles == ("geral", "factual")

    def test_mesmo_perfil_nao_avisa(self) -> None:
        analise = build_gaps_and_opportunities(
            _participant("eu", "https://eu.com/", cite_sources=50.0),
            [_participant("rival", "https://rival.com/", cite_sources=60.0)],
        )

        assert analise.mixed_profiles is False

    def test_participante_sem_medicao_nao_conta_perfil(self) -> None:
        rodando = Participant(
            label="r",
            url="https://r.com/",
            job_id="j2",
            job_status=JobStatus.CRAWLING,
            weight_profile="factual",
        )
        analise = build_gaps_and_opportunities(
            _participant("eu", "https://eu.com/", cite_sources=50.0), [rodando]
        )

        assert analise.mixed_profiles is False


class TestBadgeEBarra:
    def test_badge_segue_as_faixas_do_score(self) -> None:
        assert _participant("eu", "https://eu.com/", average=85.0).badge is Badge.GREEN
        assert _participant("eu", "https://eu.com/", average=None).badge is None

    @pytest.mark.parametrize(
        ("score", "esperado"),
        [
            (BAR_GREEN, "bg-emerald-500"),
            (BAR_GREEN - 0.1, "bg-amber-500"),
            (BAR_YELLOW, "bg-amber-500"),
            (BAR_YELLOW - 0.1, "bg-rose-500"),
            (None, "bg-slate-300"),
        ],
    )
    def test_cor_da_barra_por_faixa(self, score: float | None, esperado: str) -> None:
        """CA-009.2: verde >= 65, amarelo >= 40, vermelho abaixo."""
        assert bar_class(score) == esperado


class TestRotulo:
    @pytest.mark.parametrize(
        ("url", "esperado"),
        [
            ("https://www.exemplo.com/blog", "exemplo.com"),
            ("https://exemplo.com.br/", "exemplo.com.br"),
            ("nao-e-url", "nao-e-url"),
            ("https://exemplo.com:443/", "exemplo.com"),
            ("http://exemplo.com:80/", "exemplo.com"),
        ],
    )
    def test_host_sem_www(self, url: str, esperado: str) -> None:
        assert host_label(url) == esperado

    def test_porta_nao_padrao_entra_no_rotulo(self) -> None:
        """Dois sites no mesmo host e portas diferentes precisam de rotulos distintos."""
        assert host_label("http://127.0.0.1:8311/") == "127.0.0.1:8311"
        assert host_label("http://127.0.0.1:8312/") == "127.0.0.1:8312"
