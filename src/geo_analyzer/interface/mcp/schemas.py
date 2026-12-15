"""Modelos de saida das tools do MCP (CA-023.4: toda tool declara `outputSchema`).

Pydantic, como os schemas da API REST, e pela mesma razao: e o schema publicado
que diz ao agente o que esperar antes de chamar. A diferenca e o publico — aqui
cada `description` e lida por um modelo, entao ela diz o que o campo **significa**,
nao so o que ele contem.

Nenhum numero do paper e redigitado: `paper_delta` e `paper_note` vem do
`CATALOG` (premissa global 9). `score_type` e `score_disclaimer` acompanham todo
payload com score (CA-024.10), como no export JSON e na API.
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from geo_analyzer.domain.criteria.score import PROXY_LABEL, SCORE_TYPE

InputFormat = Literal["markdown", "html", "plain"]
"""Formato do texto recebido pelas tools de analise (CA-024.3)."""

GuideTopic = Literal[
    "visao_geral",
    "criterios",
    "fluxo",
    "limites",
    "ranking",
    "honestidade",
]
"""Topicos de `geo_guide`. Conferido contra `guide.TOPICS` no teste de contrato:
um topico novo so no texto nao apareceria no `inputSchema` publicado ao cliente."""

UseLlm = Literal["auto", "nunca"]
"""`auto` usa o LLM nos criterios subjetivos quando ha chave; `nunca` forca a
heuristica, que e deterministica e nao gasta token."""


class Strict(BaseModel):
    """Base das saidas: campo extra e erro, para o schema nao mentir."""

    model_config = ConfigDict(extra="forbid")


class CriterionView(Strict):
    """Um criterio avaliado."""

    name: str = Field(description="Nome tecnico do criterio, ex.: cite_sources")
    label: str = Field(description="Nome legivel")
    kind: str = Field(description="pontuavel | antipadrao | informativo")
    in_score: bool = Field(description="O criterio compoe o GEO Score?")
    score: float = Field(description="0 a 100")
    passed: bool
    weight: float | None = Field(
        default=None, description="Peso no perfil usado; nulo em criterio fora do score"
    )
    paper_delta: float | None = Field(
        default=None, description="Delta de PAWC medido na Tabela 1 do paper, em %"
    )
    paper_note: str = Field(description="Procedencia do numero e ressalvas do proprio estudo")
    details: str = Field(description="O diagnostico da heuristica (ou do LLM) sobre este texto")
    evidence: list[str] = Field(default_factory=list, description="Ate 5 trechos do texto")
    evidence_total: int = Field(default=0, description="Quantas evidencias existem no total")
    source: str = Field(default="heuristica", description="heuristica | llm")


class NotMeasurable(Strict):
    """Criterio que o formato da entrada nao permite medir (CA-024.3)."""

    name: str
    reason: str = Field(description="Por que nao foi medido neste formato")
    in_score: bool = Field(description="Se true, o peso foi redistribuido entre os demais")


class AnalysisData(Strict):
    """Resultado de uma analise de texto ou de pagina."""

    geo_score: float
    badge: str = Field(description="green | yellow | red")
    score_type: str = Field(default=SCORE_TYPE)
    score_disclaimer: str = Field(default=PROXY_LABEL)
    weight_profile: str
    url: str | None = None
    title: str | None = None
    word_count: int
    criteria: list[CriterionView] = Field(description="Pontuaveis e anti-padrao, por impacto")
    informative: list[CriterionView] = Field(
        default_factory=list,
        description="SEO classico: fora do GEO Score e fora do estudo. Nunca some ao score",
    )
    not_measurable: list[NotMeasurable] = Field(default_factory=list)
    llm_used: list[str] = Field(
        default_factory=list, description="Criterios cujo veredito veio do LLM"
    )
    llm_disabled: bool = False
    truncated: bool = False
    original_chars: int | None = Field(
        default=None, description="Tamanho do texto recebido, quando houve truncamento"
    )


class GuideData(Strict):
    """Texto da tool de instrucao."""

    topic: str
    text: str
    topics: list[str] = Field(description="Outros topicos disponiveis")


class ProfileInfo(Strict):
    """Um perfil de peso e os pesos dele."""

    name: str
    weights: dict[str, float]
    boosted: list[str] = Field(description="Criterios reforcados neste perfil")


class CriteriaData(Strict):
    """Catalogo completo dos criterios."""

    weight_profile: str
    criteria: list[CriterionInfo]
    profiles: list[ProfileInfo]
    score_type: str = Field(default=SCORE_TYPE)
    score_disclaimer: str = Field(default=PROXY_LABEL)


class CriterionInfo(Strict):
    """Metadados de um criterio, sem nenhuma pagina analisada."""

    name: str
    label: str
    kind: str
    in_score: bool
    weight: float | None
    paper_delta: float | None
    paper_note: str
    effort: str
    measures: str = Field(description="O que a heuristica olha no texto")


class RecommendationView(Strict):
    """Uma recomendacao do plano de acao."""

    criterion: str
    label: str
    action: str = Field(description="improve | remove")
    impact_points: float = Field(description="Pontos de GEO Score que a acao devolve")
    score: float
    effort: str
    paper_delta: float | None
    paper_note: str
    low_return: bool = Field(description="Metodo classificado como nao-performante pelo paper")
    how_to: str = Field(description="O diagnostico que gerou a recomendacao")
    evidence: list[str] = Field(default_factory=list)
    evidence_total: int = 0
    alternative: str | None = Field(
        default=None, description="Trade-off do par tensionado, quando houver (CA-008.6)"
    )


class RecommendationsData(Strict):
    """Plano de acao priorizado."""

    analysis: AnalysisData
    recommendations: list[RecommendationView]
    estimated_score: float = Field(description="GEO Score recalculado com os criterios no alvo")
    estimate_notice: str = Field(description="Por que o numero e estimativa, e nao previsao")
    rank_warning: str | None = Field(default=None, description="Aviso de posicao no ranking")
    current_rank: int | None = None
    no_fabrication_notice: str = Field(
        description="A regra que o agente deve seguir ao aplicar as recomendacoes"
    )


class AddedFact(Strict):
    """Dado que aparece so na versao nova e nao foi verificado (CA-024.6)."""

    kind: str = Field(description="percent | year | quote | url")
    value: str


class CriterionDelta(Strict):
    """Variacao de um criterio entre as duas versoes."""

    criterion: str
    label: str
    before: float
    after: float
    delta: float
    regression: bool


class CompareData(Strict):
    """Antes/depois de uma reescrita."""

    verdict: str = Field(description="Uma linha: o que mudou e o que conferir antes de publicar")
    before_score: float
    after_score: float
    delta: float
    weight_profile: str
    score_type: str = Field(default=SCORE_TYPE)
    score_disclaimer: str = Field(default=PROXY_LABEL)
    by_criterion: list[CriterionDelta]
    regressions: list[str] = Field(default_factory=list, description="Criterios que pioraram")
    unverified_additions: list[AddedFact] = Field(
        default_factory=list,
        description="Percentuais, anos, aspas e URLs presentes so na versao nova",
    )
    before_truncated: bool = False
    after_truncated: bool = False


class JobView(Strict):
    """Estado de um job de analise."""

    job_id: str
    url: str
    status: str
    total_pages: int
    processed_pages: int
    created_at: str | None = None
    finished_at: str | None = None
    warning_message: str | None = None
    error_message: str | None = None
    regression_note: str | None = None


class JobCreatedData(Strict):
    """Job recem-enfileirado."""

    job: JobView
    next_tool: str = Field(description="A tool que le o andamento deste job")


class JobData(Strict):
    """Consulta de um job."""

    job: JobView
    next_tool: str | None = Field(
        default=None, description="A tool a chamar em seguida, quando houver uma"
    )


class PageResultView(Strict):
    """Uma pagina analisada dentro de um job."""

    url: str
    geo_score: float | None
    word_count: int
    badge: str | None = None
    llm_summary: str | None = None
    failed_criteria: list[str] = Field(default_factory=list)
    criteria: list[CriterionView] = Field(default_factory=list)


class JobResultsData(Strict):
    """Resultado de um job concluido, em janela."""

    job: JobView
    pages: list[PageResultView]
    total_pages: int = Field(description="Paginas do filtro, nao da janela")
    returned_pages: int
    omitted_pages: int
    offset: int
    score_type: str = Field(default=SCORE_TYPE)
    score_disclaimer: str = Field(default=PROXY_LABEL)


class HistoryRun(Strict):
    """Uma execucao no historico de um dominio."""

    job_id: str
    status: str
    average_score: float | None
    delta: float | None
    weight_profile: str
    created_at: str | None = None
    regression_note: str | None = None


class HistoryData(Strict):
    """Historico por dominio."""

    site: str
    runs: list[HistoryRun]
    total_runs: int
    omitted_runs: int
    latest_score: float | None = None
    best_score: float | None = None
    worst_score: float | None = None
    mixed_profiles: bool = Field(
        default=False,
        description="Ha perfis de peso diferentes na serie: nao compare ponta a ponta",
    )
    score_type: str = Field(default=SCORE_TYPE)
    score_disclaimer: str = Field(default=PROXY_LABEL)


class BenchmarkData(Strict):
    """Benchmark competitivo recem-criado."""

    benchmark_id: str
    name: str
    reference_url: str
    competitors: list[str]
    enqueued_jobs: list[JobView] = Field(
        default_factory=list, description="Analises enfileiradas para medir os sites"
    )
    next_tool: str


class SimulationBudgetData(Strict):
    """Orcamento de uma simulacao, antes de confirmar (CA-024.9)."""

    simulation_id: str | None = Field(
        default=None, description="Preenchido so depois da confirmacao"
    )
    status: str
    query: str
    target_url: str
    competitors: list[str]
    model: str
    judge_model: str
    subjective_metrics: list[str]
    answers: int
    total_calls: int
    max_tokens: int
    engine_label: str = Field(description="Rotulo obrigatorio de engine simulada (CA-022.8)")
    confirm_hint: str | None = Field(
        default=None, description="Como executar, quando ainda nao foi confirmada"
    )


CriteriaData.model_rebuild()
