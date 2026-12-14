"""T-016.1 e T-016.4 — webhooks em PostgreSQL.

Requer banco: `make db-up`. O que se verifica aqui e o que nenhum dublê cobre —
o round-trip do JSONB de eventos, o filtro de assinatura feito no banco, o
CASCADE das entregas e o claim atomico da fila de reenvio.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from dataclasses import replace
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import delete
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from geo_analyzer.domain.entities.job import Job, JobStatus
from geo_analyzer.domain.entities.webhook import (
    Webhook,
    WebhookDelivery,
    WebhookEvent,
    WebhookStatus,
    new_secret,
)
from geo_analyzer.infrastructure.db.engine import create_session_factory
from geo_analyzer.infrastructure.db.models import (
    JobRow,
    WebhookDeliveryRow,
    WebhookRow,
)
from geo_analyzer.infrastructure.db.repositories import (
    SqlJobRepository,
    SqlWebhookRepository,
)

pytestmark = pytest.mark.db

DESTINO = "https://hook-test.exemplo/geo"
AGORA = datetime(2026, 3, 1, 9, 0, tzinfo=UTC)


@pytest.fixture
async def session_factory(
    db_engine: AsyncEngine,
) -> AsyncIterator[async_sessionmaker[AsyncSession]]:
    """Garante as tabelas e remove o que o teste criou (CASCADE leva as entregas)."""
    async with db_engine.begin() as conn:
        for table in (JobRow.__table__, WebhookRow.__table__, WebhookDeliveryRow.__table__):
            await conn.run_sync(table.create, checkfirst=True)

    factory = create_session_factory(db_engine)
    yield factory

    async with factory() as session:
        await session.execute(delete(WebhookRow).where(WebhookRow.url.like("https://hook-test%")))
        await session.execute(delete(JobRow).where(JobRow.url.like("https://hook-test%")))
        await session.commit()


@pytest.fixture
def webhooks(session_factory: async_sessionmaker[AsyncSession]) -> SqlWebhookRepository:
    return SqlWebhookRepository(session_factory)


def _webhook(
    webhook_id: str,
    *,
    events: tuple[WebhookEvent, ...] = (WebhookEvent.JOB_COMPLETED,),
    active: bool = True,
    status: WebhookStatus = WebhookStatus.ACTIVE,
) -> Webhook:
    return Webhook(
        id=webhook_id,
        url=f"{DESTINO}/{webhook_id}",
        events=events,
        secret=new_secret(),
        active=active,
        status=status,
        created_at=AGORA,
    )


def _delivery(
    delivery_id: str,
    webhook_id: str,
    *,
    event: WebhookEvent = WebhookEvent.JOB_COMPLETED,
    next_retry_at: datetime | None = None,
) -> WebhookDelivery:
    return WebhookDelivery(
        id=delivery_id,
        webhook_id=webhook_id,
        event=event,
        payload={"event": event.value, "job_id": "j1", "geo_score_avg": 72.4},
        next_retry_at=next_retry_at,
    )


# ------------------------------------------------------------------ round-trip


async def test_round_trip_preserva_eventos_e_segredo(
    webhooks: SqlWebhookRepository,
) -> None:
    original = _webhook("wh-1", events=(WebhookEvent.JOB_FAILED, WebhookEvent.JOB_COMPLETED))

    gravado = await webhooks.add(original)
    lido = await webhooks.get("wh-1")

    assert lido is not None
    assert lido.secret == original.secret
    # `events_to_values` estabiliza a ordem: a leitura nao depende de como foi gravado.
    assert lido.events == (WebhookEvent.JOB_COMPLETED, WebhookEvent.JOB_FAILED)
    assert gravado.url == lido.url
    assert lido.status is WebhookStatus.ACTIVE
    assert lido.failure_count == 0


async def test_save_persiste_estado_e_nao_mexe_na_url_nem_no_segredo(
    webhooks: SqlWebhookRepository,
) -> None:
    original = await webhooks.add(_webhook("wh-2"))

    await webhooks.save(
        replace(
            original,
            url="https://hook-test.exemplo/outro",
            secret="trocado",
            active=False,
            status=WebhookStatus.FAILING,
            failure_count=4,
        )
    )

    lido = await webhooks.get("wh-2")
    assert lido is not None
    assert lido.active is False
    assert lido.status is WebhookStatus.FAILING
    assert lido.failure_count == 4
    assert lido.url == original.url, "trocar a URL seria cadastrar outro endpoint"
    assert lido.secret == original.secret


async def test_lista_do_mais_recente_para_o_mais_antigo(
    webhooks: SqlWebhookRepository,
) -> None:
    await webhooks.add(replace(_webhook("wh-velho"), created_at=AGORA))
    await webhooks.add(replace(_webhook("wh-novo"), created_at=AGORA + timedelta(hours=1)))

    assert [item.id for item in await webhooks.list_all()] == ["wh-novo", "wh-velho"]


# ------------------------------------------------------------------ assinatura


async def test_for_event_filtra_assinatura_ativa_no_banco(
    webhooks: SqlWebhookRepository,
) -> None:
    """CA-016.2: o `@>` do JSONB descarta no banco quem nao assina."""
    await webhooks.add(_webhook("wh-assina"))
    await webhooks.add(_webhook("wh-outro", events=(WebhookEvent.REGRESSION_DETECTED,)))
    await webhooks.add(_webhook("wh-pausado", active=False))
    await webhooks.add(_webhook("wh-suspenso", status=WebhookStatus.FAILING))

    alvos = await webhooks.for_event(WebhookEvent.JOB_COMPLETED)

    assert [item.id for item in alvos] == ["wh-assina"]


async def test_for_event_encontra_quem_assina_varios(
    webhooks: SqlWebhookRepository,
) -> None:
    await webhooks.add(
        _webhook("wh-tudo", events=(WebhookEvent.JOB_COMPLETED, WebhookEvent.JOB_FAILED))
    )

    for event in (WebhookEvent.JOB_COMPLETED, WebhookEvent.JOB_FAILED):
        assert [item.id for item in await webhooks.for_event(event)] == ["wh-tudo"]
    assert await webhooks.for_event(WebhookEvent.REGRESSION_DETECTED) == []


# ------------------------------------------------------------------ entregas


async def test_entrega_guarda_o_payload_em_jsonb(
    webhooks: SqlWebhookRepository,
) -> None:
    await webhooks.add(_webhook("wh-3"))

    gravada = await webhooks.enqueue(_delivery("del-1", "wh-3", next_retry_at=AGORA))

    assert gravada.payload["geo_score_avg"] == 72.4
    assert gravada.created_at is not None
    assert (await webhooks.list_deliveries("wh-3"))[0].payload == gravada.payload


async def test_claim_due_assume_so_o_vencido_e_tira_da_fila(
    webhooks: SqlWebhookRepository,
) -> None:
    """CA-016.4: o claim zera `next_retry_at` no mesmo commit que seleciona."""
    await webhooks.add(_webhook("wh-4"))
    await webhooks.enqueue(
        _delivery("del-vencida", "wh-4", next_retry_at=datetime.now(UTC) - timedelta(seconds=5))
    )
    await webhooks.enqueue(
        _delivery("del-futura", "wh-4", next_retry_at=datetime.now(UTC) + timedelta(minutes=30))
    )
    await webhooks.enqueue(_delivery("del-pronta", "wh-4"))

    assumidas = await webhooks.claim_due()

    assert [item.id for item in assumidas] == ["del-vencida"]
    assert assumidas[0].next_retry_at is None
    assert await webhooks.claim_due() == [], "a mesma entrega nao sai duas vezes"


async def test_reenvio_marcado_para_o_futuro_sobrevive_ao_restart(
    webhooks: SqlWebhookRepository,
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """CA-016.4: o horario esta no banco, nao em um sleep do processo."""
    await webhooks.add(_webhook("wh-5"))
    await webhooks.enqueue(
        _delivery("del-futura", "wh-5", next_retry_at=datetime.now(UTC) + timedelta(minutes=5))
    )

    # "Restart": um repositorio novo sobre a mesma fabrica de sessoes.
    outro = SqlWebhookRepository(session_factory)
    assert await outro.claim_due() == []
    pendente = (await outro.list_deliveries("wh-5"))[0]
    assert pendente.pending
    assert pendente.next_retry_at is not None


async def test_record_attempt_grava_status_tempo_erro_e_proximo_envio(
    webhooks: SqlWebhookRepository,
) -> None:
    await webhooks.add(_webhook("wh-6"))
    entrega = await webhooks.enqueue(_delivery("del-2", "wh-6", next_retry_at=AGORA))

    gravada = await webhooks.record_attempt(
        entrega.after_attempt(
            status_code=500, response_ms=240, error="HTTP 500", now=datetime.now(UTC)
        )
    )

    lida = (await webhooks.list_deliveries("wh-6"))[0]
    assert lida.status_code == 500
    assert lida.response_ms == 240
    assert lida.error == "HTTP 500"
    assert lida.attempt == 1
    assert lida.next_retry_at is not None
    assert gravada.next_retry_at == lida.next_retry_at


async def test_listagem_de_entregas_respeita_o_limite_e_a_ordem(
    webhooks: SqlWebhookRepository,
) -> None:
    """CA-016.6: as ultimas tentativas, da mais recente para a mais antiga."""
    await webhooks.add(_webhook("wh-7"))
    for n in range(25):
        await webhooks.enqueue(_delivery(f"del-{n:02d}", "wh-7"))

    ultimas = await webhooks.list_deliveries("wh-7", limit=20)

    assert len(ultimas) == 20
    momentos = [item.created_at for item in ultimas]
    assert momentos == sorted(momentos, reverse=True)  # type: ignore[type-var]


async def test_excluir_webhook_leva_as_entregas_por_cascade(
    webhooks: SqlWebhookRepository,
) -> None:
    await webhooks.add(_webhook("wh-8"))
    await webhooks.enqueue(_delivery("del-3", "wh-8"))

    assert await webhooks.delete("wh-8") is True
    assert await webhooks.get("wh-8") is None
    assert await webhooks.list_deliveries("wh-8") == []
    assert await webhooks.delete("wh-8") is False


# ------------------------------------------------------------------ busca de jobs


async def test_search_filtra_por_host_e_conta_o_total(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """CA-015.4 no SQL: o filtro compara o host extraido da URL."""
    jobs = SqlJobRepository(session_factory)
    await jobs.add(
        Job(
            id="hook-a",
            url="https://hook-test.exemplo/",
            status=JobStatus.COMPLETED,
            created_at=AGORA,
        )
    )
    await jobs.add(
        Job(
            id="hook-b",
            url="https://hook-test.exemplo/blog",
            status=JobStatus.FAILED,
            created_at=AGORA + timedelta(minutes=1),
        )
    )
    await jobs.add(
        Job(
            id="hook-c",
            url="https://hook-test.exemplo.br/",
            status=JobStatus.COMPLETED,
            created_at=AGORA + timedelta(minutes=2),
        )
    )

    todos = await jobs.search(site="hook-test.exemplo")
    assert todos.total == 2
    assert [job.id for job in todos.items] == ["hook-b", "hook-a"]

    concluidos = await jobs.search(site="hook-test.exemplo", status=JobStatus.COMPLETED)
    assert concluidos.total == 1
    assert [job.id for job in concluidos.items] == ["hook-a"]


async def test_search_pagina_sem_perder_o_total(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    jobs = SqlJobRepository(session_factory)
    for n in range(5):
        await jobs.add(
            Job(
                id=f"hook-p{n}",
                url="https://hook-test.exemplo/",
                created_at=AGORA + timedelta(seconds=n),
            )
        )

    page = await jobs.search(site="hook-test.exemplo", limit=2, offset=1)

    assert page.total == 5
    assert [job.id for job in page.items] == ["hook-p3", "hook-p2"]


async def test_search_aceita_url_com_esquema_e_porta(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    jobs = SqlJobRepository(session_factory)
    await jobs.add(Job(id="hook-u", url="https://hook-test.exemplo/", created_at=AGORA))

    for filtro in (
        "hook-test.exemplo",
        "HOOK-TEST.exemplo",
        "https://hook-test.exemplo/qualquer/coisa",
        "hook-test.exemplo:8080",
    ):
        assert (await jobs.search(site=filtro)).total == 1, filtro
