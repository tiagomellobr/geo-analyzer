"""Remocao de paginas do resultado de uma analise (CA-001.11).

O que estes testes protegem: a remocao e definitiva e so vale com o job
terminado, vale para um lote inteiro de uma vez, os contadores do job
acompanham, o alerta de regressao e refeito sobre o que sobrou, e um `page_id`
de outro job nao apaga a pagina errada.
"""

from __future__ import annotations

import dataclasses
from datetime import UTC, datetime

import pytest

from geo_analyzer.application.errors import JobNotFinished, JobNotFound, PageNotFound
from geo_analyzer.application.use_cases.detect_regression import DetectRegressionUseCase
from geo_analyzer.application.use_cases.remove_page import RemovePagesUseCase
from geo_analyzer.domain.entities.activity import ActivityAction, ActivityEntity
from geo_analyzer.domain.entities.criterion import CriterionName, CriterionResult
from geo_analyzer.domain.entities.job import Job, JobStatus
from geo_analyzer.domain.entities.page import Badge, Page
from geo_analyzer.domain.entities.regression import RegressionNote
from tests.doubles import InMemoryActivityLog, InMemoryJobRepository, InMemoryPageRepository

SITE = "https://exemplo.com/"

pytestmark = pytest.mark.anyio


async def _cenario(
    *,
    status: JobStatus = JobStatus.COMPLETED,
    quantas: int = 3,
) -> tuple[InMemoryJobRepository, InMemoryPageRepository, InMemoryActivityLog]:
    jobs = InMemoryJobRepository()
    pages = InMemoryPageRepository()
    await jobs.add(
        Job(
            id="j1",
            url=SITE,
            status=status,
            total_pages=quantas,
            processed_pages=quantas,
        )
    )
    for n in range(quantas):
        await pages.add(
            Page(
                id=f"p{n}",
                job_id="j1",
                url=f"{SITE}p{n}",
                geo_score=50.0 + n * 10,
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
    return jobs, pages, InMemoryActivityLog()


def _use_case(
    jobs: InMemoryJobRepository,
    pages: InMemoryPageRepository,
    activity: InMemoryActivityLog | None = None,
    *,
    detector: DetectRegressionUseCase | None = None,
) -> RemovePagesUseCase:
    return RemovePagesUseCase(jobs=jobs, pages=pages, activity=activity, detect_regression=detector)


async def test_remove_a_pagina_e_os_resultados_dela() -> None:
    jobs, pages, _ = await _cenario()

    resultado = await _use_case(jobs, pages).execute("j1", ["p1"])

    assert resultado.urls == (f"{SITE}p1",)
    assert resultado.remaining == 2
    assert await pages.get("p1") is None
    assert await pages.results_for_page("p1") == {}
    assert [page.id for page in await pages.list_for_job("j1")] == ["p0", "p2"]


async def test_contadores_do_job_acompanham_a_remocao() -> None:
    """`total_pages` é o tamanho da seleção: mantê-lo faria o job dizer 3 com 2."""
    jobs, pages, _ = await _cenario(quantas=3)

    resultado = await _use_case(jobs, pages).execute("j1", ["p0"])

    assert (resultado.job.total_pages, resultado.job.processed_pages) == (2, 2)
    assert jobs.jobs["j1"].total_pages == 2


async def test_media_do_job_cai_para_as_paginas_restantes() -> None:
    """A média não tem filtro novo: ela é recalculada do que sobrou no banco."""
    jobs, pages, _ = await _cenario(quantas=3)  # scores 50, 60, 70

    await _use_case(jobs, pages).execute("j1", ["p0"])

    assert await pages.average_scores(["j1"]) == {"j1": pytest.approx(65.0)}


async def test_remocao_registra_no_log_de_atividade() -> None:
    """CA-010.4: a URL vai gravada, porque depois ela não existe mais."""
    jobs, pages, activity = await _cenario()

    await _use_case(jobs, pages, activity).execute("j1", ["p2"])

    (entrada,) = activity.entries
    assert entrada.action is ActivityAction.PAGE_DELETED
    assert entrada.entity is ActivityEntity.PAGE
    assert entrada.entity_id == "p2"
    assert entrada.details["url"] == f"{SITE}p2"
    assert entrada.details["job_id"] == "j1"


async def test_job_em_andamento_nao_aceita_remocao() -> None:
    """Em job vivo os contadores são do worker, e o laço ainda grava páginas."""
    jobs, pages, _ = await _cenario(status=JobStatus.ANALYZING)

    with pytest.raises(JobNotFinished):
        await _use_case(jobs, pages).execute("j1", ["p0"])

    assert await pages.get("p0") is not None


async def test_job_cancelado_aceita_remocao() -> None:
    """Cancelado é terminal: o que deu tempo de analisar está lá e é editável."""
    jobs, pages, _ = await _cenario(status=JobStatus.CANCELLED)

    resultado = await _use_case(jobs, pages).execute("j1", ["p0"])

    assert resultado.remaining == 2


async def test_pagina_de_outro_job_nao_e_apagada() -> None:
    """O `job_id` faz parte da condição: sem ele, a página errada sairia."""
    jobs, pages, _ = await _cenario()
    await jobs.add(Job(id="j2", url="https://outro.com/", status=JobStatus.COMPLETED))
    await pages.add(Page(id="alheia", job_id="j2", url="https://outro.com/x"), [])

    with pytest.raises(PageNotFound):
        await _use_case(jobs, pages).execute("j1", ["alheia"])

    assert await pages.get("alheia") is not None


async def test_pagina_inexistente() -> None:
    jobs, pages, _ = await _cenario()

    with pytest.raises(PageNotFound):
        await _use_case(jobs, pages).execute("j1", ["nao-existe"])


async def test_job_inexistente() -> None:
    jobs, pages, _ = await _cenario()

    with pytest.raises(JobNotFound):
        await _use_case(jobs, pages).execute("j9", ["p0"])


async def test_remover_a_ultima_pagina_zera_os_contadores() -> None:
    jobs, pages, _ = await _cenario(quantas=1)

    resultado = await _use_case(jobs, pages).execute("j1", ["p0"])

    assert resultado.remaining == 0
    assert (resultado.job.total_pages, resultado.job.processed_pages) == (0, 0)
    assert await pages.average_scores(["j1"]) == {}


# ------------------------------------------------- lote e alerta de regressao


async def test_remove_varias_paginas_em_um_envio() -> None:
    """A curadoria é feita olhando a tabela: remover uma a uma custaria N
    confirmações e N recálculos para chegar no mesmo lugar."""
    jobs, pages, activity = await _cenario(quantas=4)

    resultado = await _use_case(jobs, pages, activity).execute("j1", ["p0", "p2", "p3"])

    assert resultado.count == 3
    assert resultado.urls == (f"{SITE}p0", f"{SITE}p2", f"{SITE}p3")
    assert resultado.remaining == 1
    assert [page.id for page in await pages.list_for_job("j1")] == ["p1"]
    assert jobs.jobs["j1"].total_pages == 1
    # uma linha de log por página, como se tivessem saído uma a uma
    assert len(activity.entries) == 3


async def test_id_repetido_no_lote_conta_uma_vez() -> None:
    jobs, pages, _ = await _cenario()

    resultado = await _use_case(jobs, pages).execute("j1", ["p0", "p0"])

    assert resultado.count == 1
    assert resultado.remaining == 2


async def test_id_que_sumiu_no_meio_do_lote_nao_impede_os_outros() -> None:
    """Entre abrir a tela e enviar, outra aba pode ter removido uma delas."""
    jobs, pages, _ = await _cenario()

    resultado = await _use_case(jobs, pages).execute("j1", ["p0", "sumiu", "p1"])

    assert resultado.count == 2
    assert resultado.missing == ("sumiu",)
    assert resultado.remaining == 1


async def test_lote_inteiro_inexistente_nao_apaga_nada() -> None:
    jobs, pages, _ = await _cenario()

    with pytest.raises(PageNotFound):
        await _use_case(jobs, pages).execute("j1", ["sumiu", "tambem-sumiu"])

    assert len(await pages.list_for_job("j1")) == 3


async def test_alerta_de_regressao_e_refeito_sobre_o_que_sobrou() -> None:
    """CA-007.3 foi gravada no fim da análise: removida a página que puxava a
    média para baixo, a queda antiga não pode continuar no job."""
    jobs, pages, _ = await _cenario(quantas=3)  # scores 50, 60, 70 -> média 60
    anterior = await jobs.add(
        Job(
            id="j0",
            url=SITE,
            status=JobStatus.COMPLETED,
            created_at=datetime(2026, 1, 1, tzinfo=UTC),
            finished_at=datetime(2026, 1, 1, tzinfo=UTC),
        )
    )
    await pages.add(Page(id="ant", job_id=anterior.id, url=f"{SITE}p0", geo_score=70.0), [])
    atual = jobs.jobs["j1"]
    await jobs.save(
        dataclasses.replace(
            atual.with_regression(
                RegressionNote(previous_job_id="j0", previous_score=70.0, current_score=60.0)
            ),
            created_at=datetime(2026, 2, 1, tzinfo=UTC),
        )
    )
    detector = DetectRegressionUseCase(jobs=jobs, pages=pages, threshold=5.0)

    # sai a pior (50): a média sobe de 60 para 65, a queda cai de 10 para 5
    resultado = await _use_case(jobs, pages, detector=detector).execute("j1", ["p0"])

    nota = resultado.job.regression_note
    assert nota is not None
    assert nota.current_score == pytest.approx(65.0)
    assert nota.drop == pytest.approx(5.0)


async def test_alerta_de_regressao_some_quando_a_queda_deixa_de_alcancar_o_limite() -> None:
    jobs, pages, _ = await _cenario(quantas=3)
    anterior = await jobs.add(
        Job(
            id="j0",
            url=SITE,
            status=JobStatus.COMPLETED,
            created_at=datetime(2026, 1, 1, tzinfo=UTC),
            finished_at=datetime(2026, 1, 1, tzinfo=UTC),
        )
    )
    await pages.add(Page(id="ant", job_id=anterior.id, url=f"{SITE}p0", geo_score=70.0), [])
    atual = jobs.jobs["j1"]
    await jobs.save(
        dataclasses.replace(
            atual.with_regression(
                RegressionNote(previous_job_id="j0", previous_score=70.0, current_score=60.0)
            ),
            created_at=datetime(2026, 2, 1, tzinfo=UTC),
        )
    )
    detector = DetectRegressionUseCase(jobs=jobs, pages=pages, threshold=5.0)

    # saem as duas piores (50 e 60): a média vai a 70 e empata com a anterior
    resultado = await _use_case(jobs, pages, detector=detector).execute("j1", ["p0", "p1"])

    assert resultado.job.regression_note is None
    assert jobs.jobs["j1"].regression_note is None


async def test_sem_detector_o_alerta_antigo_e_apagado() -> None:
    """Média velha ao lado de média nova é pior do que alerta nenhum."""
    jobs, pages, _ = await _cenario()
    await jobs.save(
        jobs.jobs["j1"].with_regression(
            RegressionNote(previous_job_id="j0", previous_score=70.0, current_score=60.0)
        )
    )

    resultado = await _use_case(jobs, pages).execute("j1", ["p0"])

    assert resultado.job.regression_note is None
