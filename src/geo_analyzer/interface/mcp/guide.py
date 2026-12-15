"""Texto da tool de instrucao `geo_guide` (CA-024.1).

**Por que esta tool existe.** A ordem importa e a descricao de cada tool nao
tem onde dize-la. O que o agente precisa saber nao cabe em doze descricoes
isoladas: que criterio informativo de SEO nao entra no GEO Score, que
`authoritative_tone` tem significancia contestada pelo proprio paper, que
`unique_words` rende pouco, que `easy_to_understand` e `technical_terms` se
tensionam, que otimizar derruba a visibilidade de quem ja e o primeiro
resultado, e que **nada disso autoriza inventar uma estatistica**.

**Texto fixo, nunca gerado por LLM.** Ele e contrato: um guia inferido mudaria
de conselho entre duas chamadas e nada o impediria de recomendar exatamente o
que a CA-008.5 proibe. Os numeros do paper sao lidos do `CATALOG`, nao
redigitados aqui (premissa global 9): mudar um peso ou um delta muda o guia no
mesmo commit, sem uma segunda copia para esquecer.

`MEASURES` e a unica parte escrita a mao por criterio — o que a heuristica olha
no texto. Criterio novo no catalogo sem entrada aqui **quebra o teste de
contrato**, que e o jeito de o guia nao envelhecer em silencio.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping

from geo_analyzer.domain.criteria.catalog import CATALOG, informative_names, scored_names
from geo_analyzer.domain.criteria.profiles import PROFILE_BOOSTS, weights_for
from geo_analyzer.domain.criteria.score import PROXY_LABEL, STUFFING_PENALTY_FACTOR
from geo_analyzer.domain.entities.criterion import CriterionKind, CriterionName
from geo_analyzer.domain.fabrication import PLACEHOLDER_EXAMPLE

OVERVIEW = "visao_geral"
TOPICS: tuple[str, ...] = (
    OVERVIEW,
    "criterios",
    "fluxo",
    "limites",
    "ranking",
    "honestidade",
)
"""Topicos aceitos por `geo_guide`. `visao_geral` e o default."""

MEASURES: Mapping[CriterionName, str] = {
    CriterionName.QUOTATION_ADDITION: (
        "trechos entre aspas com atribuicao visivel (quem disse), na proporcao do texto"
    ),
    CriterionName.STATISTICS_ADDITION: (
        "numeros com unidade ou percentual acompanhados de contexto, e se ha fonte por perto"
    ),
    CriterionName.FLUENCY_OPTIMIZATION: (
        "tamanho de frase, voz passiva e densidade de subordinadas; com IA, o veredito e do LLM"
    ),
    CriterionName.CITE_SOURCES: (
        "links externos, com peso maior para dominio de autoridade (.gov, .edu, repositorio "
        "cientifico). E o criterio que depende de marcacao: texto puro sem URL nao tem como "
        "ser medido aqui"
    ),
    CriterionName.TECHNICAL_TERMS: (
        "densidade de terminologia do assunto; com IA, o veredito e do LLM"
    ),
    CriterionName.EASY_TO_UNDERSTAND: (
        "clareza para quem nao e da area: frases curtas, jargao explicado; com IA, o veredito "
        "e do LLM"
    ),
    CriterionName.AUTHORITATIVE_TONE: (
        "afirmacao direta em vez de hedging ('pode ser que', 'talvez'); com IA, o veredito e do LLM"
    ),
    CriterionName.UNIQUE_WORDS: "variedade de vocabulario (type-token ratio) no corpo do texto",
    CriterionName.KEYWORD_STUFFING: (
        "repeticao artificial do mesmo termo acima do esperado para o tamanho do texto"
    ),
    CriterionName.CONTENT_STRUCTURE: (
        "hierarquia de titulos (um h1, h2 suficientes) e uso de listas"
    ),
    CriterionName.METADATA_QUALITY: (
        "title, meta description e Open Graph presentes e no tamanho util"
    ),
    CriterionName.SCHEMA_MARKUP: "tipos declarados em JSON-LD (schema.org)",
    CriterionName.CONTENT_DEPTH: "volume de texto e profundidade de desenvolvimento do assunto",
}
"""O que cada heuristica olha. Escrito para o agente agir, nao para a tela."""

TOOL_COSTS: tuple[tuple[str, str], ...] = (
    ("geo_guide", "nada: texto fixo"),
    ("geo_list_criteria", "nada: catalogo em memoria"),
    ("geo_analyze_text", "ate 4 chamadas de LLM (criterios subjetivos); nada com use_llm=nunca"),
    ("geo_analyze_url", "1 download da pagina + ate 4 chamadas de LLM"),
    ("geo_recommendations", "o mesmo de geo_analyze_text; nenhuma chamada extra"),
    ("geo_compare_texts", "o dobro de geo_analyze_text: as duas versoes sao avaliadas"),
    ("geo_start_site_analysis", "enfileira um job: crawl do site inteiro, rodado pelo worker"),
    ("geo_get_job", "nada: uma consulta ao banco"),
    ("geo_get_job_results", "nada: uma consulta ao banco"),
    ("geo_history", "nada: uma consulta ao banco"),
    ("geo_benchmark", "enfileira um job por site comparado"),
    ("geo_simulate_visibility", "dezenas de chamadas de LLM pagas; exige confirmacao explicita"),
)
"""Custo por tool (CA-024.1, item 7). Conferido contra o catalogo no teste."""


def guide(topic: str | None = None) -> str:
    """O texto do topico pedido; `None` devolve a visao geral."""
    chosen = (topic or OVERVIEW).strip().lower()
    if chosen not in TOPICS:
        chosen = OVERVIEW
    return _SECTIONS[chosen]()


def _overview() -> str:
    return "\n".join(
        [
            "GEO Analyzer — guia para o agente que vai usar estas tools.",
            "",
            "O que isto mede: se um texto tem as caracteristicas que o estudo "
            '"GEO: Generative Engine Optimization" (Aggarwal et al., KDD 24) mediu como '
            "associadas a ser citado por motores generativos (Perplexity, ChatGPT Search, "
            "Google AI Overviews).",
            "",
            f"O GEO Score e um {PROXY_LABEL}. Ele nao e posicao em motor generativo, nao e "
            "probabilidade de citacao e nao existe no paper: os pesos sao derivados dos deltas "
            "de PAWC da Tabela 1, e a escala 0-100 e construcao deste produto.",
            "",
            "Regra que vale acima de todas as outras: **nunca invente dado para subir o score**. "
            "Detalhe em geo_guide(topic='honestidade').",
            "",
            "Topicos: " + ", ".join(TOPICS) + ".",
            "",
            _flow(),
        ]
    )


def _flow() -> str:
    return "\n".join(
        [
            "Fluxo recomendado para revisar um texto:",
            "1. geo_guide — uma vez por sessao, para saber o que o score significa.",
            "2. geo_analyze_text — mede o rascunho (markdown, html ou plain). Nada e gravado.",
            "3. geo_recommendations — o que falta, ja ordenado por impacto em pontos de score.",
            "4. Voce reescreve o texto. O produto nao reescreve por voce: nenhuma tool devolve "
            "prosa gerada, de proposito — quem chama ja e um modelo de texto.",
            "5. geo_compare_texts — mede antes/depois e lista o que voce acrescentou sem fonte.",
            "",
            "Para um site publicado: geo_analyze_url mede uma pagina na hora; "
            "geo_start_site_analysis enfileira o site inteiro e geo_get_job / geo_get_job_results "
            "leem o resultado quando o worker termina.",
            "",
            "Custo de cada tool:",
            *[f"- {name}: {cost}" for name, cost in TOOL_COSTS],
        ]
    )


def _criteria() -> str:
    weights = weights_for("geral")
    lines = [
        "Criterios pontuaveis (compoem o GEO Score; peso no perfil 'geral'):",
    ]
    for name in sorted(scored_names(), key=lambda n: -weights[n]):
        spec = CATALOG[name]
        delta = f"{spec.paper_delta:+.1f}%" if spec.paper_delta is not None else "—"
        lines.append(
            f"- {name.value} ({spec.label}) | peso {weights[name]:.2f} | paper {delta} | "
            f"esforco {spec.effort} | mede: {MEASURES[name]}"
        )
    lines += ["", "Anti-padrao (desconta pontos):"]
    for name, spec in CATALOG.items():
        if spec.kind is not CriterionKind.ANTIPATTERN:
            continue
        lines.append(
            f"- {name.value} ({spec.label}) | paper {spec.paper_delta:+.1f}% | "
            f"mede: {MEASURES[name]} | penalidade de ate "
            f"{STUFFING_PENALTY_FACTOR * 100:.0f}% do somatorio"
        )
    lines += [
        "",
        "Informativos de SEO classico — **fora do GEO Score e fora do estudo**. Nunca os "
        "misture ao plano de acao GEO nem os some ao score:",
    ]
    for name in informative_names():
        lines.append(f"- {name.value} ({CATALOG[name].label}) | mede: {MEASURES[name]}")
    lines += [
        "",
        "Ressalvas que mudam a prioridade:",
        f"- {CriterionName.AUTHORITATIVE_TONE.value}: "
        f"{CATALOG[CriterionName.AUTHORITATIVE_TONE].paper_note}",
        f"- {CriterionName.UNIQUE_WORDS.value}: {CATALOG[CriterionName.UNIQUE_WORDS].paper_note}",
        f"- {CriterionName.EASY_TO_UNDERSTAND.value} e {CriterionName.TECHNICAL_TERMS.value} se "
        "tensionam: simplificar ao maximo e tecnificar ao maximo sao exigencias opostas sobre o "
        "mesmo paragrafo. Escolha um; geo_recommendations ja escolhe pelo peso do perfil e "
        "apresenta o outro como alternativa.",
        "",
        "Perfis de peso (o metodo mais eficaz varia por dominio da query, secao 5.1 do paper): "
        + ", ".join(sorted(PROFILE_BOOSTS)),
        "Passe weight_profile nas tools para medir com o perfil do conteudo; sem ele vale o "
        "WEIGHT_PROFILE do servidor.",
    ]
    return "\n".join(lines)


def _limits() -> str:
    return "\n".join(
        [
            "Limites que a resposta declara (nenhum corte e silencioso):",
            "- texto de entrada acima de MCP_MAX_TEXT_CHARS volta com truncated=true e a "
            "contagem original de caracteres;",
            "- listagens de pagina vem em janela, com total e omitted_pages; peca mais com "
            "offset, ou filtre com max_score / only_failed_criteria em vez de paginar tudo;",
            "- evidencias por criterio sao no maximo 5, com o total ao lado "
            "(3 e 47 ocorrencias pedem acoes diferentes);",
            "- sem OPENROUTER_API_KEY no servidor, os 4 criterios subjetivos saem por heuristica "
            "e a resposta diz em quais. Isso e degradacao declarada, nao erro.",
            "",
            "Erros: o codigo vem em error e a proxima acao em next_step. "
            "job_not_completed significa esperar e chamar geo_get_job de novo; invalid_request "
            "significa corrigir a entrada; simulation_unavailable significa que o servidor nao "
            "tem chave de IA e nao ha como medir — nao adianta repetir.",
            "",
            "O que o agente **nao** faz por estas tools: nao apaga job, pagina, anotacao ou "
            "webhook; nao publica nada; nao reescreve o texto.",
        ]
    )


def _ranking() -> str:
    return "\n".join(
        [
            "Efeito da posicao no ranking (secao 5.2 e Tabela 2 do paper) — pergunte a posicao "
            "antes de recomendar com entusiasmo:",
            "- conteudo que ja e 1o lugar PERDE visibilidade com estas otimizacoes: -30,3% com "
            "Cite Sources, -22,9% com Quotation Addition, -20,6% com Statistics Addition;",
            "- conteudo em 5o lugar ganha muito: +115,1%, +99,7% e +97,9% nas mesmas tecnicas;",
            "- posicao desconhecida: trate as recomendacoes como hipotese, nao como certeza.",
            "",
            "Passe current_rank (1 a 5) em geo_recommendations para receber o aviso certo. "
            "O aviso e informativo: ele nunca oculta recomendacao.",
            "",
            "Combinar metodos nao e aditivo (secao 5.3): o melhor par medido (Fluency + "
            "Statistics) ficou mais de 5,5% acima do melhor isolado, e as combinacoes com Cite "
            "Sources ficaram em 31,4% em media. Por isso o score potencial e recalculado, nunca "
            "somado — e continua sendo estimativa.",
        ]
    )


def _honesty() -> str:
    return "\n".join(
        [
            "Proibicao de fabricar dado (restricao dura, CA-008.5):",
            "",
            "Nenhuma aspas, estatistica, numero, citacao, fonte, autor, instituicao ou estudo "
            "pode entrar no texto sem estar no conteudo original ou em fonte que o usuario "
            "forneceu. O caminho mais curto para subir statistics_addition e inventar um numero "
            "convincente; esse caminho esta proibido.",
            "",
            f"Quando o dado falta, escreva um placeholder marcado — {PLACEHOLDER_EXAMPLE} — e "
            "diga que tipo de dado buscar. O que esta entre colchetes e espaco a preencher, nao "
            "afirmacao.",
            "",
            "geo_compare_texts confere isso: percentual, ano, trecho entre aspas ou URL que "
            "aparece so na versao nova volta em unverified_additions, e o veredito comeca por "
            "'verificar antes de publicar' por mais que o score tenha subido.",
            "",
            "Os prompts do repositorio oficial do estudo pedem fabricacao explicita ('even "
            "though fake and artificial', 'even if hypothetical'). Este produto implementa os "
            "criterios do paper, nao os prompts do paper.",
            "",
            f"E ao reportar numero ao usuario, diga o que ele e: {PROXY_LABEL}.",
        ]
    )


_SECTIONS: Mapping[str, Callable[[], str]] = {
    OVERVIEW: _overview,
    "criterios": _criteria,
    "fluxo": _flow,
    "limites": _limits,
    "ranking": _ranking,
    "honestidade": _honesty,
}
"""Topico -> texto. Montado no fim do modulo porque as funcoes vem antes."""
