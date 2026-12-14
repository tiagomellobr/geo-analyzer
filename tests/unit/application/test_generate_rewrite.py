"""T-008.4 e T-008.4b — geracao de sugestoes de reescrita (CA-008.2, CA-008.5)."""

from __future__ import annotations

from collections.abc import Sequence

import pytest

from geo_analyzer.application.use_cases.generate_rewrite import (
    DISCARDED_WARNING,
    NO_LLM_WARNING,
    NO_TARGETS_MESSAGE,
    NOT_ANALYZED_MESSAGE,
    OUT_OF_PLAN_MESSAGE,
    GenerateRewriteUseCase,
    critical_recommendations,
    rewritable,
)
from geo_analyzer.domain.criteria.catalog import informative_names, scored_names
from geo_analyzer.domain.entities.criterion import CriterionName
from geo_analyzer.domain.entities.page import Badge, Page
from geo_analyzer.domain.ports.fetcher import FetchedPage
from geo_analyzer.domain.ports.llm import LlmUnavailable, RewriteDraft
from tests.builders import all_scored_at, page_content, results
from tests.doubles import InMemoryRewriteSuggestionRepository, StubFetcher

TEXTO = (
    "A jardinagem urbana ocupa varandas e lajes das grandes cidades. "
    "Moradores relatam colheitas pequenas, porem constantes. "
    "O cultivo depende de luz direta por algumas horas ao dia."
)
URL = "https://exemplo.com/jardinagem"

PRIMEIRA_FRASE = "A jardinagem urbana ocupa varandas e lajes das grandes cidades."


def _page() -> Page:
    return Page(
        id="p1",
        job_id="j1",
        url=URL,
        title="Jardinagem",
        word_count=len(TEXTO.split()),
        geo_score=30.0,
        badge=Badge.RED,
    )


def _fetcher(*, ok: bool = True) -> StubFetcher:
    if not ok:
        return StubFetcher({URL: FetchedPage(url=URL, content=None, error="timeout")})
    return StubFetcher({URL: FetchedPage(url=URL, content=page_content(url=URL, text=TEXTO))})


class FakeRewriteLlm:
    """`LlmGateway` que devolve drafts combinados pelo teste, na ordem pedida."""

    def __init__(
        self,
        drafts: Sequence[RewriteDraft | Exception],
        *,
        enabled: bool = True,
    ) -> None:
        self._drafts = list(drafts)
        self._enabled = enabled
        self.calls: list[tuple[CriterionName, bool]] = []

    @property
    def enabled(self) -> bool:
        return self._enabled

    async def evaluate_criterion(self, **kwargs: object) -> object:  # pragma: no cover - nao usado
        raise AssertionError("a reescrita nao avalia criterio")

    async def summarize_page(self, **kwargs: object) -> str:  # pragma: no cover - nao usado
        raise AssertionError("a reescrita nao resume pagina")

    async def suggest_rewrite(
        self,
        *,
        criterion: CriterionName,
        page_url: str,
        content_excerpt: str,
        retry: bool = False,
    ) -> RewriteDraft:
        self.calls.append((criterion, retry))
        draft = self._drafts.pop(0) if self._drafts else RewriteDraft(PRIMEIRA_FRASE, "ok")
        if isinstance(draft, Exception):
            raise draft
        return draft


def _use_case(
    llm: FakeRewriteLlm | None,
    *,
    fetcher: StubFetcher | None = None,
    suggestions: InMemoryRewriteSuggestionRepository | None = None,
    max_targets: int = 3,
) -> tuple[GenerateRewriteUseCase, InMemoryRewriteSuggestionRepository]:
    store = suggestions or InMemoryRewriteSuggestionRepository()
    return (
        GenerateRewriteUseCase(
            llm=llm,
            fetcher=fetcher or _fetcher(),
            suggestions=store,
            max_targets=max_targets,
        ),
        store,
    )


def _criticos() -> dict[CriterionName, object]:
    """Tres criterios abaixo do corte, o resto da pagina em 90.

    Impacto no perfil geral: quotation 0,23x80 = 18,4; statistics 0,18x90 =
    16,2; cite_sources 0,15x100 = 15,0 — e essa a ordem dos alvos.
    """
    scores = all_scored_at(90.0)
    scores.update(results(cite_sources=0.0, statistics_addition=10.0, quotation_addition=20.0))
    return scores


@pytest.mark.anyio
class TestGeracao:
    async def test_gera_e_persiste_as_sugestoes(self) -> None:
        """CA-008.2 — sugestao persistida e exibida em modo antes/depois."""
        llm = FakeRewriteLlm(
            [
                RewriteDraft(PRIMEIRA_FRASE, "A jardinagem urbana ganha varandas e lajes."),
                RewriteDraft(PRIMEIRA_FRASE, "Varandas e lajes abrigam hortas urbanas."),
                RewriteDraft(PRIMEIRA_FRASE, "Hortas em varandas sao realidade nas cidades."),
            ]
        )
        use_case, store = _use_case(llm)
        outcome = await use_case.execute(_page(), _criticos(), profile="geral")  # type: ignore[arg-type]
        assert outcome.generated == 3
        assert outcome.warning is None
        assert len(store.by_page["p1"]) == 3
        assert store.replacements == 1
        assert all(item.before == PRIMEIRA_FRASE for item in outcome.suggestions)

    async def test_alvos_sao_os_criterios_criticos_na_ordem_do_plano(self) -> None:
        llm = FakeRewriteLlm([])
        use_case, _ = _use_case(llm, max_targets=2)
        await use_case.execute(_page(), _criticos(), profile="geral")  # type: ignore[arg-type]
        assert [criterion for criterion, _ in llm.calls] == [
            CriterionName.QUOTATION_ADDITION,
            CriterionName.STATISTICS_ADDITION,
        ]

    async def test_pagina_sem_criterio_critico_nao_gasta_token(self) -> None:
        llm = FakeRewriteLlm([])
        use_case, store = _use_case(llm)
        outcome = await use_case.execute(_page(), all_scored_at(90.0), profile="geral")  # type: ignore[arg-type]
        assert outcome.generated == 0
        assert outcome.message == NO_TARGETS_MESSAGE
        assert llm.calls == []
        assert store.replacements == 0

    async def test_geracao_substitui_a_rodada_anterior(self) -> None:
        store = InMemoryRewriteSuggestionRepository()
        llm = FakeRewriteLlm([])
        use_case, _ = _use_case(llm, suggestions=store, max_targets=1)
        await use_case.execute(_page(), _criticos(), profile="geral")  # type: ignore[arg-type]
        await use_case.execute(_page(), _criticos(), profile="geral")  # type: ignore[arg-type]
        assert len(store.by_page["p1"]) == 1


@pytest.mark.anyio
class TestIndisponibilidade:
    async def test_sem_chave_nao_gera_nada(self) -> None:
        """CA-008.2 — sem OPENROUTER_API_KEY o caso de uso nem tenta."""
        llm = FakeRewriteLlm([], enabled=False)
        use_case, store = _use_case(llm)
        outcome = await use_case.execute(_page(), _criticos(), profile="geral")  # type: ignore[arg-type]
        assert outcome.warning == NO_LLM_WARNING
        assert not use_case.enabled
        assert llm.calls == []
        assert store.replacements == 0

    async def test_sem_gateway_nao_gera_nada(self) -> None:
        use_case, _ = _use_case(None)
        outcome = await use_case.execute(_page(), _criticos(), profile="geral")  # type: ignore[arg-type]
        assert outcome.warning == NO_LLM_WARNING

    async def test_pagina_fora_do_ar_vira_aviso(self) -> None:
        llm = FakeRewriteLlm([])
        use_case, store = _use_case(llm, fetcher=_fetcher(ok=False))
        outcome = await use_case.execute(_page(), _criticos(), profile="geral")  # type: ignore[arg-type]
        assert outcome.warning is not None
        assert "timeout" in outcome.warning
        assert store.replacements == 0

    async def test_falha_do_llm_nao_levanta(self) -> None:
        llm = FakeRewriteLlm([LlmUnavailable("500 do provedor")])
        use_case, _ = _use_case(llm, max_targets=1)
        outcome = await use_case.execute(_page(), _criticos(), profile="geral")  # type: ignore[arg-type]
        assert outcome.generated == 0
        assert outcome.discarded[0].reason.startswith("LLM indisponivel")


@pytest.mark.anyio
class TestGuardaAntiFabricacao:
    async def test_uma_re_solicitacao_e_depois_descarte(self) -> None:
        """CA-008.5 — uma re-solicitacao; na segunda falha, descarte com aviso."""
        inventada = RewriteDraft(PRIMEIRA_FRASE, "Cresceu 73% desde 2010, diz o instituto.")
        llm = FakeRewriteLlm([inventada, inventada])
        use_case, store = _use_case(llm, max_targets=1)
        outcome = await use_case.execute(_page(), _criticos(), profile="geral")  # type: ignore[arg-type]
        assert llm.calls == [
            (CriterionName.QUOTATION_ADDITION, False),
            (CriterionName.QUOTATION_ADDITION, True),
        ]
        assert outcome.generated == 0
        assert outcome.warning == DISCARDED_WARNING.format(count=1)
        assert "73%" in outcome.discarded[0].reason
        assert store.by_page["p1"] == []

    async def test_segunda_tentativa_aceita_grava_a_sugestao(self) -> None:
        llm = FakeRewriteLlm(
            [
                RewriteDraft(PRIMEIRA_FRASE, "Cresceu 73% desde 2010."),
                RewriteDraft(PRIMEIRA_FRASE, "Cresceu [INSERIR ESTATISTICA COM FONTE]."),
            ]
        )
        use_case, _ = _use_case(llm, max_targets=1)
        outcome = await use_case.execute(_page(), _criticos(), profile="geral")  # type: ignore[arg-type]
        assert outcome.generated == 1
        assert outcome.suggestions[0].has_placeholder
        assert outcome.warning is None

    async def test_trecho_antes_parafraseado_e_recusado(self) -> None:
        """Inventar o ponto de partida e pior que inventar o resto."""
        forjado = RewriteDraft("Hortas urbanas sao tendencia mundial.", "Texto novo.")
        llm = FakeRewriteLlm([forjado, forjado])
        use_case, _ = _use_case(llm, max_targets=1)
        outcome = await use_case.execute(_page(), _criticos(), profile="geral")  # type: ignore[arg-type]
        assert outcome.generated == 0
        assert "nao aparece na pagina" in outcome.discarded[0].reason

    async def test_placeholder_marcado_passa_na_primeira(self) -> None:
        llm = FakeRewriteLlm(
            [RewriteDraft(PRIMEIRA_FRASE, "Cresceu [INSERIR ESTATISTICA COM FONTE].")]
        )
        use_case, _ = _use_case(llm, max_targets=1)
        outcome = await use_case.execute(_page(), _criticos(), profile="geral")  # type: ignore[arg-type]
        assert llm.calls == [(CriterionName.QUOTATION_ADDITION, False)]
        assert outcome.suggestions[0].has_placeholder


class TestAlvos:
    def test_criticos_saem_na_ordem_do_plano(self) -> None:
        alvos = critical_recommendations(_criticos(), profile="geral", max_targets=2)  # type: ignore[arg-type]
        assert [item.name for item in alvos] == [
            CriterionName.QUOTATION_ADDITION,
            CriterionName.STATISTICS_ADDITION,
        ]

    def test_pagina_boa_nao_tem_alvo(self) -> None:
        assert critical_recommendations(all_scored_at(90.0), profile="geral") == ()  # type: ignore[arg-type]

    def test_criterios_do_plano_geo_sao_reescrevveis(self) -> None:
        """CA-008.2 — cada critério GEO, mais o anti-padrão, tem reescrita."""
        for name in (*scored_names(), CriterionName.KEYWORD_STUFFING):
            assert rewritable(name), name

    def test_informativos_de_seo_nao_sao(self) -> None:
        for name in informative_names():
            assert not rewritable(name), name


@pytest.mark.anyio
class TestAlvoUnico:
    """CA-008.2 — "trechos criticos de cada criterio GEO", um de cada vez."""

    async def test_gera_so_o_criterio_pedido(self) -> None:
        llm = FakeRewriteLlm([])
        use_case, store = _use_case(llm)

        outcome = await use_case.execute(
            _page(),
            _criticos(),  # type: ignore[arg-type]
            profile="geral",
            target=CriterionName.CITE_SOURCES,
        )

        assert [criterion for criterion, _ in llm.calls] == [CriterionName.CITE_SOURCES]
        assert [item.target for item in outcome.suggestions] == [CriterionName.CITE_SOURCES]
        assert len(store.by_page["p1"]) == 1

    async def test_alcanca_criterio_fora_dos_tres_criticos(self) -> None:
        """Sem isto, `unique_words` seria inalcançavel: o lote cobre so o topo."""
        llm = FakeRewriteLlm([])
        use_case, _ = _use_case(llm, max_targets=3)

        outcome = await use_case.execute(
            _page(),
            _criticos(),  # type: ignore[arg-type]
            profile="geral",
            target=CriterionName.UNIQUE_WORDS,
        )

        assert [item.target for item in outcome.suggestions] == [CriterionName.UNIQUE_WORDS]

    async def test_preserva_as_sugestoes_dos_outros_criterios(self) -> None:
        llm = FakeRewriteLlm([])
        use_case, store = _use_case(llm, max_targets=2)
        await use_case.execute(_page(), _criticos(), profile="geral")  # type: ignore[arg-type]
        antes = {item.target for item in store.by_page["p1"]}

        await use_case.execute(
            _page(),
            _criticos(),  # type: ignore[arg-type]
            profile="geral",
            target=CriterionName.CITE_SOURCES,
        )

        depois = {item.target for item in store.by_page["p1"]}
        assert antes <= depois
        assert CriterionName.CITE_SOURCES in depois
        assert len(store.by_page["p1"]) == len(antes) + 1

    async def test_regerar_o_mesmo_criterio_nao_duplica(self) -> None:
        llm = FakeRewriteLlm([])
        use_case, store = _use_case(llm)
        for _ in range(2):
            await use_case.execute(
                _page(),
                _criticos(),  # type: ignore[arg-type]
                profile="geral",
                target=CriterionName.CITE_SOURCES,
            )

        assert len(store.by_page["p1"]) == 1

    async def test_criterio_informativo_e_recusado_sem_chamar_o_llm(self) -> None:
        llm = FakeRewriteLlm([])
        use_case, store = _use_case(llm)

        outcome = await use_case.execute(
            _page(),
            _criticos(),  # type: ignore[arg-type]
            profile="geral",
            target=CriterionName.SCHEMA_MARKUP,
        )

        assert outcome.message == OUT_OF_PLAN_MESSAGE.format(target="schema_markup")
        assert llm.calls == []
        assert store.replacements == 0


@pytest.mark.anyio
class TestPaginaNaoAnalisada:
    async def test_pagina_com_erro_de_download_nao_gera_nada(self) -> None:
        """Sem analise nao ha criterio: o plano dessa pagina seria inventado."""
        llm = FakeRewriteLlm([])
        use_case, store = _use_case(llm)
        quebrada = Page(id="p1", job_id="j1", url=URL, fetch_error="HTTP 500")

        outcome = await use_case.execute(quebrada, {}, profile="geral")

        assert outcome.message == NOT_ANALYZED_MESSAGE
        assert llm.calls == []
        assert store.replacements == 0
