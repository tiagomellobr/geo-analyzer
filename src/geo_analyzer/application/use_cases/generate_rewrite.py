"""Sugestoes de reescrita sob demanda (T-008.4 e T-008.4b, CA-008.2 e CA-008.5).

Fluxo de uma geracao:

1. a pagina e **rebaixada da rede**, porque o conteudo textual nao e
   persistido: `pages` guarda score, badge e resumo, nao o texto. Sem o
   original nao ha como validar a sugestao contra ele, e validar e obrigatorio;
2. os alvos saem do proprio plano de acao (`build_recommendations`): os
   criterios **criticos** da pagina, do maior para o menor impacto. Reescrever
   um criterio que ja vai bem gasta token e nao muda o plano;
3. cada sugestao passa pela guarda anti-fabricacao antes de ser gravada. Uma
   recusa gera **uma** re-solicitacao com o prompt reforcado; a segunda recusa
   descarta a sugestao e o usuario e avisado (CA-008.5).

Nenhuma falha aqui derruba nada: sem chave, sem modelo, com a pagina fora do ar
ou com o LLM inventando dados, a resposta e um resultado vazio com aviso. A
geracao e acionada por clique (CA-008.2), nunca junto da analise, para nao
gastar tokens de quem nao pediu.
"""

from __future__ import annotations

import logging
import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field

from geo_analyzer.domain.criteria.catalog import antipattern_names, scored_names
from geo_analyzer.domain.entities.criterion import CriterionName, CriterionResult
from geo_analyzer.domain.entities.page import Page
from geo_analyzer.domain.entities.rewrite import RewriteSuggestion
from geo_analyzer.domain.fabrication import (
    FabricationCheck,
    is_verbatim,
    validate_no_fabrication,
)
from geo_analyzer.domain.ports.fetcher import HtmlFetcher
from geo_analyzer.domain.ports.llm import LlmGateway, LlmUnavailable, RewriteDraft
from geo_analyzer.domain.ports.repositories import RewriteSuggestionRepository
from geo_analyzer.domain.recommendations import (
    LOW_SCORE_THRESHOLD,
    Recommendation,
    build_recommendations,
)

logger = logging.getLogger(__name__)

MAX_TARGETS = 3
"""Criterios reescritos por clique. Tres cabem na tela e custam pouco token."""

NO_LLM_WARNING = (
    "Sugestões de reescrita exigem OPENROUTER_API_KEY configurada. Nenhuma sugestão foi gerada."
)
FETCH_WARNING = "Não foi possível baixar a página para reescrever: {reason}"
NO_TARGETS_MESSAGE = (
    "Nenhum critério crítico nesta página: não há trecho a reescrever com "
    "prioridade. O plano de ação segue valendo para os ajustes finos."
)
DISCARDED_WARNING = (
    "{count} sugestão(ões) descartada(s): o modelo insistiu em incluir dado que "
    "não existe na página, mesmo após a re-solicitação. Nada inventado foi gravado."
)
"""Aviso da CA-008.5 na segunda recusa."""

NOT_ANALYZED_MESSAGE = (
    "Esta página não foi analisada (falha no download), então não há critério "
    "nem trecho para reescrever."
)
OUT_OF_PLAN_MESSAGE = (
    "O critério {target} está fora do plano de ação GEO: heurísticas de SEO "
    "clássico não foram avaliadas pelo estudo e não têm reescrita."
)


@dataclass(frozen=True, slots=True)
class DiscardedRewrite:
    """Sugestao recusada duas vezes pela guarda anti-fabricacao."""

    target: CriterionName
    reason: str


@dataclass(frozen=True, slots=True)
class RewriteOutcome:
    """O que a geracao produziu, pronto para a tela."""

    suggestions: tuple[RewriteSuggestion, ...] = ()
    discarded: tuple[DiscardedRewrite, ...] = field(default=())
    warning: str | None = None
    message: str | None = None
    """Informacao que nao e problema (nenhum criterio critico, por exemplo)."""

    @property
    def generated(self) -> int:
        return len(self.suggestions)


class GenerateRewriteUseCase:
    """Gera, valida e persiste as sugestoes de reescrita de uma pagina."""

    def __init__(
        self,
        *,
        llm: LlmGateway | None,
        fetcher: HtmlFetcher,
        suggestions: RewriteSuggestionRepository,
        max_targets: int = MAX_TARGETS,
    ) -> None:
        self._llm = llm
        self._fetcher = fetcher
        self._suggestions = suggestions
        self._max_targets = max_targets

    @property
    def enabled(self) -> bool:
        """False sem gateway ou sem chave: o botao aparece desabilitado (CA-008.2)."""
        return self._llm is not None and self._llm.enabled

    async def execute(
        self,
        page: Page,
        results: Mapping[CriterionName, CriterionResult],
        *,
        profile: str,
        target: CriterionName | None = None,
    ) -> RewriteOutcome:
        """Gera as sugestoes da pagina. Nunca levanta por falha de IA ou de rede.

        Sem `target`, reescreve os criterios criticos de maior impacto (ate
        `max_targets`) e **substitui** a rodada anterior inteira. Com `target`,
        reescreve aquele criterio e preserva as sugestoes dos outros: e assim
        que a CA-008.2 ("trechos criticos de cada criterio GEO") fica alcancavel
        sem gerar o plano inteiro de uma vez, que custaria tokens que ninguem
        pediu.
        """
        if not self.enabled or self._llm is None:
            return RewriteOutcome(warning=NO_LLM_WARNING)

        if not page.analyzed:
            # Pagina que nao foi analisada nao tem criterio nem trecho critico;
            # o que ela tem e um erro de download para resolver antes.
            return RewriteOutcome(message=NOT_ANALYZED_MESSAGE)

        if target is not None and not rewritable(target):
            return RewriteOutcome(message=OUT_OF_PLAN_MESSAGE.format(target=target.value))

        fetched = await self._fetcher.fetch(page.url)
        if not fetched.ok or fetched.content is None:
            detail = fetched.error or "sem conteudo"
            return RewriteOutcome(warning=FETCH_WARNING.format(reason=detail))

        targets = (
            (target,)
            if target is not None
            else tuple(item.name for item in self._targets(results, profile=profile))
        )
        if not targets:
            return RewriteOutcome(message=NO_TARGETS_MESSAGE)

        original = fetched.content.text
        accepted: list[RewriteSuggestion] = []
        discarded: list[DiscardedRewrite] = []

        for criterion in targets:
            suggestion, reason = await self._one(
                page=page,
                original=original,
                criterion=criterion,
            )
            if suggestion is not None:
                accepted.append(suggestion)
            elif reason is not None:
                discarded.append(DiscardedRewrite(target=criterion, reason=reason))

        stored = await self._store(page.id, accepted, replaced=targets)
        return RewriteOutcome(
            suggestions=tuple(stored),
            discarded=tuple(discarded),
            warning=DISCARDED_WARNING.format(count=len(discarded)) if discarded else None,
        )

    # ------------------------------------------------------------- internals

    async def _store(
        self,
        page_id: str,
        accepted: Sequence[RewriteSuggestion],
        *,
        replaced: Sequence[CriterionName],
    ) -> Sequence[RewriteSuggestion]:
        """Grava a rodada, trocando **apenas** os criterios que ela cobriu.

        Na geracao de um criterio so, as sugestoes dos outros continuam valendo:
        apaga-las puniria quem pediu uma reescrita pontual. Nos criterios
        cobertos a troca e total, inclusive quando nada foi aceito — a sugestao
        velha descrevia um texto que o usuario ja pode ter mudado.
        """
        cobertos = set(replaced)
        preservadas = [
            item
            for item in await self._suggestions.list_for_page(page_id)
            if item.target not in cobertos
        ]
        return await self._suggestions.replace_for_page(page_id, [*accepted, *preservadas])

    def _targets(
        self,
        results: Mapping[CriterionName, CriterionResult],
        *,
        profile: str,
    ) -> tuple[Recommendation, ...]:
        return critical_recommendations(results, profile=profile, max_targets=self._max_targets)

    async def _one(
        self,
        *,
        page: Page,
        original: str,
        criterion: CriterionName,
    ) -> tuple[RewriteSuggestion | None, str | None]:
        """Uma sugestao validada, ou o motivo do descarte.

        Duas tentativas no maximo, como manda a CA-008.5: a primeira normal, a
        segunda com o prompt reforcado. Erro de LLM nao e descarte por
        fabricacao, mas tambem nao gera sugestao — vira aviso do mesmo jeito.
        """
        reason = ""
        for attempt in (False, True):
            try:
                draft = await self._ask(
                    criterion=criterion, page_url=page.url, original=original, retry=attempt
                )
            except LlmUnavailable as exc:
                logger.warning("reescrita de %s indisponivel (%s)", criterion.value, exc)
                return None, f"LLM indisponivel: {exc}"

            check = validate_no_fabrication(original, draft.after)
            reason = _rejection(original, draft, check)
            if not reason:
                return (
                    RewriteSuggestion(
                        id=str(uuid.uuid4()),
                        page_id=page.id,
                        target=criterion,
                        before=draft.before,
                        after=draft.after,
                        has_placeholder=check.has_placeholder,
                    ),
                    None,
                )
            logger.warning(
                "sugestao de %s recusada pela guarda anti-fabricacao (%s)", criterion.value, reason
            )
        return None, reason

    async def _ask(
        self,
        *,
        criterion: CriterionName,
        page_url: str,
        original: str,
        retry: bool,
    ) -> RewriteDraft:
        assert self._llm is not None  # noqa: S101 - garantido por `enabled`
        return await self._llm.suggest_rewrite(
            criterion=criterion,
            page_url=page_url,
            content_excerpt=original,
            retry=retry,
        )


def _rejection(original: str, draft: RewriteDraft, check: FabricationCheck) -> str:
    """Motivo para recusar a sugestao, ou string vazia quando ela passa.

    Recebe o `check` ja calculado: validar duas vezes o mesmo texto so gastaria
    CPU e abriria espaco para as duas chamadas divergirem.
    """
    if not is_verbatim(original, draft.before):
        return "o trecho 'antes' nao aparece na pagina"
    return check.reason


def critical_recommendations(
    results: Mapping[CriterionName, CriterionResult],
    *,
    profile: str,
    max_targets: int = MAX_TARGETS,
) -> tuple[Recommendation, ...]:
    """Os criterios criticos da pagina, do maior impacto para o menor.

    Critico = abaixo do corte de `passed`, ou anti-padrao detectado (que so
    entra no plano quando ha stuffing). A ordem e a **do plano de acao**: a
    tela recomendaria uma coisa e reescreveria outra se as duas listas fossem
    calculadas de formas diferentes.
    """
    plan = build_recommendations(results, profile=profile)
    critical = [item for item in plan if item.removal or item.score < LOW_SCORE_THRESHOLD]
    return tuple(critical[:max_targets])


def rewritable(criterion: CriterionName) -> bool:
    """O criterio pertence ao plano GEO e pode ser reescrito?

    Os informativos de SEO (CA-001.4) ficam de fora: eles nao entram no score,
    nao aparecem no plano de acao e nao tem objetivo de reescrita.
    """
    return criterion in scored_names() or criterion in antipattern_names()
