"""T-001.4, T-001.4b, T-001.4c — os 13 criterios.

Todo criterio e funcao pura sobre PageContent: sem rede, sem banco.
"""

from __future__ import annotations

import pytest

from geo_analyzer.domain.criteria import ALL_CRITERIA, evaluate_all, get_criterion
from geo_analyzer.domain.criteria.catalog import CATALOG, CriterionKind
from geo_analyzer.domain.criteria.keyword_stuffing import stuffing_severity
from geo_analyzer.domain.entities.criterion import CriterionName
from geo_analyzer.domain.entities.page import Heading
from tests.builders import external, internal, page_content

# --------------------------------------------------------------------------- textos

TEXTO_RICO = (
    "A adocao de energia solar cresceu 42% no Brasil em 2024, segundo o Ministerio de "
    "Minas e Energia. Pesquisadores do Instituto Nacional de Pesquisas Espaciais "
    "documentaram ganhos de eficiencia fotovoltaica da ordem de 3 vezes na ultima decada. "
    'Como afirma a professora Helena Duarte, "a curva de aprendizado tecnologico derrubou '
    'o custo nivelado de energia". O relatorio aponta que 7 em cada 10 novas instalacoes '
    "residenciais usam inversores hibridos. A degradacao anual dos modulos de silicio "
    "monocristalino ficou abaixo de 0,5%, um patamar que viabiliza contratos de longo prazo. "
    "De acordo com a Agencia Internacional de Energia, a capacidade instalada global "
    "atingiu 1.600 gigawatts. O despacho centralizado passou a considerar a intermitencia "
    "da geracao distribuida no planejamento da rede."
)

TEXTO_POBRE = (
    "Talvez a energia solar possa ser uma boa opcao para algumas pessoas. "
    "Pode ser que funcione bem, mas nao sabemos direito. "
    "Parece que muita gente gosta. Acreditamos que vale a pena pensar nisso um dia. "
    "Possivelmente existam alternativas. Provavelmente cada caso e diferente."
)

TEXTO_COM_STUFFING = (
    "energia solar barata energia solar barata energia solar barata energia solar barata "
    "energia solar barata energia solar barata energia solar barata energia solar barata "
    "comprar energia solar barata, energia solar barata preco, energia solar barata hoje"
)


def _conteudo_rico() -> object:
    return page_content(
        title="Energia solar no Brasil: dados, custos e eficiencia em 2024",
        meta_description=(
            "Panorama da energia solar no Brasil em 2024: crescimento de 42%, custos por "
            "megawatt-hora, eficiencia dos modulos e o que esperar dos proximos leiloes."
        ),
        text=TEXTO_RICO,
        headings=[Heading(1, "Energia solar no Brasil"), Heading(2, "Custos"), Heading(3, "Rede")],
        links=[
            external("https://www.gov.br/mme/relatorio-2024"),
            external("https://pubmed.ncbi.nlm.nih.gov/12345678/"),
            external("https://doi.org/10.1000/exemplo"),
            external("https://blog-aleatorio.com/post"),
            internal("/sobre"),
        ],
        og_tags={"og:title": "Energia solar", "og:description": "x", "og:image": "y"},
        json_ld_types=["Article"],
        list_items=6,
        paragraphs=[TEXTO_RICO[:400], TEXTO_RICO[400:]],
    )


def _conteudo_vazio() -> object:
    return page_content(title=None, meta_description=None, text="", paragraphs=[])


# --------------------------------------------------------------------------- registro


class TestRegistro:
    def test_treze_criterios_registrados(self) -> None:
        assert len(ALL_CRITERIA) == 13
        assert {c.name for c in ALL_CRITERIA} == set(CriterionName)

    def test_evaluate_all_devolve_um_resultado_por_criterio(self) -> None:
        resultados = evaluate_all(_conteudo_rico())  # type: ignore[arg-type]
        assert set(resultados) == set(CriterionName)
        for name, resultado in resultados.items():
            assert resultado.name is name
            assert 0.0 <= resultado.score <= 100.0

    def test_todo_criterio_e_deterministico(self) -> None:
        conteudo = _conteudo_rico()
        a = evaluate_all(conteudo)  # type: ignore[arg-type]
        b = evaluate_all(conteudo)  # type: ignore[arg-type]
        assert {k: v.score for k, v in a.items()} == {k: v.score for k, v in b.items()}

    def test_conteudo_vazio_nao_quebra_nenhum_criterio(self) -> None:
        resultados = evaluate_all(_conteudo_vazio())  # type: ignore[arg-type]
        assert len(resultados) == 13

    def test_todo_criterio_preenche_details(self) -> None:
        for resultado in evaluate_all(_conteudo_rico()).values():  # type: ignore[arg-type]
            assert resultado.details.strip()

    def test_get_criterion_por_nome(self) -> None:
        assert get_criterion(CriterionName.CITE_SOURCES).name is CriterionName.CITE_SOURCES


# --------------------------------------------------------------------------- pontuaveis


class TestCiteSources:
    def _score(self, **kw: object) -> float:
        return get_criterion(CriterionName.CITE_SOURCES).evaluate(page_content(**kw)).score  # type: ignore[arg-type]

    def test_sem_links_externos_pontua_zero(self) -> None:
        assert self._score(links=[internal("/a")]) == 0.0

    def test_links_de_autoridade_pontuam_alto(self) -> None:
        score = self._score(
            links=[
                external("https://www.cdc.gov/estudo"),
                external("https://mit.edu/paper"),
                external("https://pubmed.ncbi.nlm.nih.gov/999/"),
                external("https://doi.org/10.1/x"),
            ]
        )
        assert score >= 80

    def test_link_externo_comum_vale_menos_que_autoridade(self) -> None:
        comum = self._score(links=[external("https://blog.com/a")])
        autoridade = self._score(links=[external("https://nih.gov/a")])
        assert autoridade > comum

    def test_dominios_brasileiros_de_autoridade_sao_reconhecidos(self) -> None:
        assert self._score(links=[external("https://www.gov.br/saude/dados")]) > 0
        assert self._score(links=[external("https://www.usp.edu.br/pesquisa")]) > 0

    def test_evidencia_lista_as_urls_encontradas(self) -> None:
        resultado = get_criterion(CriterionName.CITE_SOURCES).evaluate(
            page_content(links=[external("https://nih.gov/a"), internal("/b")])
        )
        assert resultado.evidence == ("https://nih.gov/a",)


class TestQuotationAddition:
    def _score(self, text: str) -> float:
        content = page_content(text=text, paragraphs=[text])
        return get_criterion(CriterionName.QUOTATION_ADDITION).evaluate(content).score

    def test_sem_aspas_pontua_zero(self) -> None:
        assert self._score("Um texto corrido sem nenhuma citacao direta de ninguem.") == 0.0

    def test_aspas_com_atribuicao_pontua(self) -> None:
        texto = 'Segundo a pesquisadora Ana Lima, "o efeito e mensuravel e replicavel".'
        assert self._score(texto) > 0

    def test_atribuicao_sem_aspas_pontua_menos_que_com_aspas(self) -> None:
        sem = self._score("De acordo com a Fiocruz, o indice caiu no ultimo trimestre.")
        com = self._score('De acordo com a Fiocruz, "o indice caiu no ultimo trimestre".')
        assert com > sem >= 0

    def test_mais_citacoes_pontuam_mais(self) -> None:
        uma = 'Segundo Ana, "um ponto". ' + "Enchimento. " * 30
        tres = (
            'Segundo Ana, "um ponto". Conforme Bruno, "outro ponto". '
            'Como disse Carla, "terceiro ponto". ' + "Enchimento. " * 30
        )
        assert self._score(tres) > self._score(uma)

    def test_texto_rico_do_paper_pontua_bem(self) -> None:
        assert self._score(TEXTO_RICO) >= 40


class TestStatisticsAddition:
    def _resultado(self, text: str) -> object:
        content = page_content(text=text, paragraphs=[text])
        return get_criterion(CriterionName.STATISTICS_ADDITION).evaluate(content)

    def test_sem_numeros_pontua_zero(self) -> None:
        assert self._resultado("Texto sem qualquer dado numerico relevante aqui.").score == 0.0  # type: ignore[attr-defined]

    @pytest.mark.parametrize(
        "trecho",
        [
            "O crescimento foi de 42% no periodo.",
            "Sao 7 em cada 10 casos observados.",
            "A eficiencia aumentou 3 vezes.",
            "Chegou a 1.600 gigawatts instalados.",
            "A taxa caiu 0,5 ponto percentual.",
        ],
    )
    def test_padroes_estatisticos_reconhecidos(self, trecho: str) -> None:
        assert self._resultado(trecho + " " + "Enchimento. " * 20).score > 0  # type: ignore[attr-defined]

    def test_ano_sozinho_nao_conta_como_estatistica(self) -> None:
        assert self._resultado("Isso aconteceu em 2024 e tambem em 2023.").score == 0.0  # type: ignore[attr-defined]

    def test_evidencia_traz_os_trechos(self) -> None:
        resultado = self._resultado("A adocao cresceu 42% no ano.")
        assert any("42%" in e for e in resultado.evidence)  # type: ignore[attr-defined]


class TestFluencyOptimization:
    def _score(self, text: str) -> float:
        content = page_content(text=text, paragraphs=[text])
        return get_criterion(CriterionName.FLUENCY_OPTIMIZATION).evaluate(content).score

    def test_frases_de_tamanho_ideal_pontuam_mais_que_frases_quilometricas(self) -> None:
        ideal = (
            "A rede eletrica precisa de previsibilidade. "
            "Por isso o planejamento considera a intermitencia. "
            "Assim, o despacho fica mais eficiente e seguro."
        )
        quilometrica = (
            "A rede eletrica precisa de previsibilidade e por isso o planejamento considera "
            "a intermitencia da geracao distribuida que cresce ano a ano em todas as regioes "
            "do pais e exige novos estudos de fluxo de potencia alem de reforcos em "
            "subestacoes e linhas de transmissao que levam anos para ficar prontas."
        )
        assert ideal and quilometrica
        assert self._score(ideal) > self._score(quilometrica)

    def test_conectivos_elevam_a_fluidez(self) -> None:
        com = (
            "O custo caiu. Portanto, a adocao cresceu. "
            "Alem disso, a eficiencia melhorou. Entretanto, a rede precisa de reforco."
        )
        sem = "O custo caiu. A adocao cresceu. A eficiencia melhorou. A rede precisa reforco."
        assert self._score(com) > self._score(sem)

    def test_texto_vazio_pontua_zero(self) -> None:
        assert self._score("") == 0.0


class TestAuthoritativeTone:
    def _score(self, text: str) -> float:
        content = page_content(text=text, paragraphs=[text])
        return get_criterion(CriterionName.AUTHORITATIVE_TONE).evaluate(content).score

    def test_hedging_derruba_o_score(self) -> None:
        assert self._score(TEXTO_RICO) > self._score(TEXTO_POBRE)

    def test_texto_assertivo_pontua_alto(self) -> None:
        assert self._score(TEXTO_RICO) >= 60

    def test_evidencia_lista_o_hedging_encontrado(self) -> None:
        content = page_content(text=TEXTO_POBRE, paragraphs=[TEXTO_POBRE])
        resultado = get_criterion(CriterionName.AUTHORITATIVE_TONE).evaluate(content)
        assert resultado.evidence
        assert any("talvez" in e.lower() for e in resultado.evidence)


class TestTechnicalTerms:
    def _score(self, text: str) -> float:
        content = page_content(text=text, paragraphs=[text])
        return get_criterion(CriterionName.TECHNICAL_TERMS).evaluate(content).score

    def test_vocabulario_tecnico_pontua_mais_que_generico(self) -> None:
        tecnico = (
            "O inversor fotovoltaico realiza o rastreamento do ponto de maxima potencia "
            "e sincroniza a forma de onda com a frequencia nominal da rede eletrica."
        )
        generico = "A coisa funciona bem e todo mundo gosta muito dela porque e boa."
        assert self._score(tecnico) > self._score(generico)

    def test_texto_vazio_pontua_zero(self) -> None:
        assert self._score("") == 0.0


class TestEasyToUnderstand:
    def _score(self, **kw: object) -> float:
        return get_criterion(CriterionName.EASY_TO_UNDERSTAND).evaluate(page_content(**kw)).score  # type: ignore[arg-type]

    def test_texto_simples_pontua_mais_que_texto_rebuscado(self) -> None:
        simples = "O sol gera luz. A placa capta a luz. A casa usa a energia."
        rebuscado = (
            "A conversao fotoeletrica consubstancia-se na interacao quantica entre "
            "fotons incidentes e portadores majoritarios no substrato semicondutor."
        )
        assert self._score(text=simples, paragraphs=[simples]) > self._score(
            text=rebuscado, paragraphs=[rebuscado]
        )

    def test_listas_e_subtitulos_dao_bonus(self) -> None:
        texto = "O sol gera luz. A placa capta a luz. A casa usa a energia."
        sem = self._score(text=texto, paragraphs=[texto])
        com = self._score(
            text=texto,
            paragraphs=[texto],
            list_items=5,
            headings=[Heading(2, "Como funciona"), Heading(2, "Custos")],
        )
        assert com > sem

    def test_tensiona_com_technical_terms(self) -> None:
        """CA-008.6 — sao estrategias opostas; o teste documenta a tensao."""
        tecnico = (
            "O inversor fotovoltaico realiza o rastreamento do ponto de maxima potencia "
            "e sincroniza a forma de onda com a frequencia nominal da rede eletrica."
        )
        content = page_content(text=tecnico, paragraphs=[tecnico])
        facil = get_criterion(CriterionName.EASY_TO_UNDERSTAND).evaluate(content).score
        tecnico_score = get_criterion(CriterionName.TECHNICAL_TERMS).evaluate(content).score
        assert tecnico_score > facil


class TestUniqueWords:
    def _score(self, text: str) -> float:
        content = page_content(text=text, paragraphs=[text])
        return get_criterion(CriterionName.UNIQUE_WORDS).evaluate(content).score

    def test_vocabulario_variado_pontua_mais_que_repetitivo(self) -> None:
        variado = TEXTO_RICO
        repetitivo = "energia energia energia solar solar solar placa placa placa " * 6
        assert self._score(variado) > self._score(repetitivo)

    def test_texto_vazio_pontua_zero(self) -> None:
        assert self._score("") == 0.0


# --------------------------------------------------------------------------- anti-padrao


class TestKeywordStuffing:
    def test_texto_natural_tem_severidade_zero(self) -> None:
        """T-001.4b — texto natural nao e acusado."""
        content = page_content(text=TEXTO_RICO, paragraphs=[TEXTO_RICO])
        assert stuffing_severity(content) == pytest.approx(0.0, abs=0.05)

    def test_keyword_repetida_tem_severidade_alta(self) -> None:
        content = page_content(text=TEXTO_COM_STUFFING, paragraphs=[TEXTO_COM_STUFFING])
        assert stuffing_severity(content) > 0.7

    def test_severidade_fica_na_faixa_zero_um(self) -> None:
        for texto in (TEXTO_RICO, TEXTO_POBRE, TEXTO_COM_STUFFING, ""):
            severidade = stuffing_severity(page_content(text=texto, paragraphs=[texto]))
            assert 0.0 <= severidade <= 1.0

    def test_score_e_o_complemento_da_severidade(self) -> None:
        content = page_content(text=TEXTO_COM_STUFFING, paragraphs=[TEXTO_COM_STUFFING])
        resultado = get_criterion(CriterionName.KEYWORD_STUFFING).evaluate(content)
        assert resultado.severity == pytest.approx(stuffing_severity(content))

    def test_stuffing_reprova_o_criterio(self) -> None:
        content = page_content(text=TEXTO_COM_STUFFING, paragraphs=[TEXTO_COM_STUFFING])
        assert get_criterion(CriterionName.KEYWORD_STUFFING).evaluate(content).passed is False

    def test_texto_limpo_aprova_o_criterio(self) -> None:
        content = page_content(text=TEXTO_RICO, paragraphs=[TEXTO_RICO])
        assert get_criterion(CriterionName.KEYWORD_STUFFING).evaluate(content).passed is True

    def test_e_classificado_como_anti_padrao_no_catalogo(self) -> None:
        assert CATALOG[CriterionName.KEYWORD_STUFFING].kind is CriterionKind.ANTIPATTERN


# --------------------------------------------------------------------------- informativos


class TestContentStructure:
    def _score(self, **kw: object) -> float:
        return get_criterion(CriterionName.CONTENT_STRUCTURE).evaluate(page_content(**kw)).score  # type: ignore[arg-type]

    def test_sem_hierarquia_nem_listas_pontua_zero(self) -> None:
        assert self._score() == 0.0

    def test_h1_unico_com_subtitulos_e_listas_pontua_alto(self) -> None:
        score = self._score(
            headings=[Heading(1, "Titulo"), Heading(2, "A"), Heading(2, "B"), Heading(3, "C")],
            list_items=4,
        )
        assert score >= 80

    def test_h1_duplicado_perde_ponto(self) -> None:
        um = self._score(headings=[Heading(1, "A"), Heading(2, "B")], list_items=2)
        dois = self._score(
            headings=[Heading(1, "A"), Heading(1, "Outro"), Heading(2, "B")], list_items=2
        )
        assert um > dois


class TestMetadataQuality:
    def _score(self, **kw: object) -> float:
        return get_criterion(CriterionName.METADATA_QUALITY).evaluate(page_content(**kw)).score  # type: ignore[arg-type]

    def test_sem_metadados_pontua_zero(self) -> None:
        assert self._score(title=None, meta_description=None, og_tags={}) == 0.0

    def test_titulo_e_descricao_na_faixa_ideal_pontuam_alto(self) -> None:
        score = self._score(
            title="Energia solar no Brasil: custos e eficiencia em 2024 hoje",  # 55 chars
            meta_description=(
                "Panorama completo da energia solar no Brasil em 2024: crescimento, custos "
                "por megawatt-hora e eficiencia dos modulos fotovoltaicos atuais."
            ),
            og_tags={"og:title": "x", "og:description": "y", "og:image": "z"},
        )
        assert score >= 80

    def test_titulo_curto_pontua_menos_que_titulo_ideal(self) -> None:
        curto = self._score(title="Solar", meta_description=None, og_tags={})
        ideal = self._score(
            title="Energia solar no Brasil: custos e eficiencia em 2024 hoje",
            meta_description=None,
            og_tags={},
        )
        assert ideal > curto


class TestSchemaMarkup:
    def test_sem_json_ld_pontua_zero(self) -> None:
        content = page_content(json_ld_types=[])
        assert get_criterion(CriterionName.SCHEMA_MARKUP).evaluate(content).score == 0.0

    def test_com_json_ld_pontua_cem(self) -> None:
        content = page_content(json_ld_types=["Article"])
        resultado = get_criterion(CriterionName.SCHEMA_MARKUP).evaluate(content)
        assert resultado.score == 100.0
        assert resultado.evidence == ("Article",)


class TestContentDepth:
    def _score(self, palavras: int) -> float:
        texto = "palavra " * palavras
        content = page_content(text=texto, paragraphs=[texto])
        return get_criterion(CriterionName.CONTENT_DEPTH).evaluate(content).score

    def test_abaixo_de_600_palavras_nao_atinge_o_maximo(self) -> None:
        assert self._score(300) < 100.0

    def test_600_palavras_ou_mais_pontua_cem(self) -> None:
        assert self._score(600) == 100.0
        assert self._score(1200) == 100.0

    def test_sem_texto_pontua_zero(self) -> None:
        assert self._score(0) == 0.0
