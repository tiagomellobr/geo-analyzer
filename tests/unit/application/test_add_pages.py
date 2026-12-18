"""Inclusao manual de paginas na descoberta (CA-006.6).

O que estes testes protegem e que a URL digitada a mao nao tem privilegio: ela
passa pela politica de SSRF, pelo mesmo-site e pelo `robots.txt`, como as do
sitemap. Sem isso, a caixa de texto da tela de selecao seria um caminho para o
crawler baixar qualquer coisa.
"""

from __future__ import annotations

import pytest

from geo_analyzer.application.errors import JobNotAwaitingSelection, JobNotFound
from geo_analyzer.application.use_cases.add_pages import AddPagesUseCase
from geo_analyzer.domain.entities.job import Job, JobStatus
from geo_analyzer.domain.entities.skipped_url import SkipReason
from geo_analyzer.settings import Settings
from tests.doubles import InMemoryJobRepository, StubResolver, StubRobots

SITE = "https://exemplo.com/"

pytestmark = pytest.mark.anyio


def _settings(**kwargs: object) -> Settings:
    return Settings(
        DATABASE_URL="postgresql+asyncpg://geo:geo@127.0.0.1:5433/geo_test",
        _env_file=None,  # type: ignore[call-arg]
        **kwargs,  # type: ignore[arg-type]
    )


async def _job(
    jobs: InMemoryJobRepository,
    *,
    status: JobStatus = JobStatus.SELECTING,
    discovered: list[str] | None = None,
) -> Job:
    job = await jobs.add(Job(id="j1", url=SITE, status=status))
    await jobs.add_discovered("j1", discovered or [f"{SITE}a"])
    return job


def _use_case(
    jobs: InMemoryJobRepository,
    *,
    robots: StubRobots | None = None,
    resolver: StubResolver | None = None,
    settings: Settings | None = None,
) -> AddPagesUseCase:
    return AddPagesUseCase(
        jobs=jobs,
        resolver=resolver or StubResolver(),
        robots=robots if robots is not None else StubRobots(),
        settings=settings or _settings(),
    )


async def test_adiciona_urls_do_mesmo_site_as_descobertas() -> None:
    jobs = InMemoryJobRepository()
    await _job(jobs)

    resultado = await _use_case(jobs).execute("j1", [f"{SITE}nova\n{SITE}outra"])

    assert resultado.added == (f"{SITE}nova", f"{SITE}outra")
    assert resultado.rejected == ()
    assert await jobs.list_discovered("j1") == [f"{SITE}a", f"{SITE}nova", f"{SITE}outra"]


async def test_caminho_solto_vira_url_do_site_do_job() -> None:
    """`/blog/post` e o que o usuario cola olhando a lista; exigir o host inteiro
    so transformaria o envio em erro de digitacao."""
    jobs = InMemoryJobRepository()
    await _job(jobs)

    resultado = await _use_case(jobs).execute("j1", ["/blog/post"])

    assert resultado.added == ("https://exemplo.com/blog/post",)


async def test_url_de_outro_site_e_recusada_com_motivo() -> None:
    jobs = InMemoryJobRepository()
    await _job(jobs)

    resultado = await _use_case(jobs).execute("j1", ["https://outro.com/pagina"])

    assert resultado.added == ()
    assert [item.reason for item in resultado.rejected] == [SkipReason.OFF_SITE]
    assert await jobs.list_discovered("j1") == [f"{SITE}a"]


async def test_subdominio_e_www_contam_como_o_mesmo_site() -> None:
    jobs = InMemoryJobRepository()
    await jobs.add(Job(id="j1", url="https://www.exemplo.com/", status=JobStatus.SELECTING))

    resultado = await _use_case(jobs).execute("j1", ["https://blog.exemplo.com/post"])

    assert resultado.added == ("https://blog.exemplo.com/post",)


async def test_url_bloqueada_pelo_robots_nao_entra() -> None:
    """CA-003.4: a borda manual aplica o mesmo `robots.txt` da descoberta."""
    jobs = InMemoryJobRepository()
    await _job(jobs)
    robots = StubRobots(blocked=[f"{SITE}privado"])

    resultado = await _use_case(jobs, robots=robots).execute("j1", [f"{SITE}privado"])

    assert resultado.added == ()
    assert [item.reason for item in resultado.rejected] == [SkipReason.ROBOTS_DISALLOW]


async def test_robots_desligado_dispensa_a_consulta() -> None:
    jobs = InMemoryJobRepository()
    await _job(jobs)
    robots = StubRobots(blocked=[f"{SITE}privado"])
    settings = _settings(RESPECT_ROBOTS_TXT=False)

    resultado = await _use_case(jobs, robots=robots, settings=settings).execute(
        "j1", [f"{SITE}privado"]
    )

    assert resultado.added == (f"{SITE}privado",)
    assert robots.calls == []


async def test_sem_porta_de_robots_a_url_nao_entra() -> None:
    """Sem como consultar o site, respeitar o `robots.txt` e recusar."""
    jobs = InMemoryJobRepository()
    await _job(jobs)

    use_case = AddPagesUseCase(
        jobs=jobs, resolver=StubResolver(), robots=None, settings=_settings()
    )
    resultado = await use_case.execute("j1", [f"{SITE}nova"])

    assert resultado.added == ()
    assert [item.reason for item in resultado.rejected] == [SkipReason.ROBOTS_DISALLOW]


async def test_host_privado_e_barrado_pela_politica_de_ssrf() -> None:
    """CA-001.2: o DNS do host digitado e resolvido antes de aceitar a URL."""
    jobs = InMemoryJobRepository()
    await _job(jobs)
    resolver = StubResolver({"exemplo.com": ("127.0.0.1",)})

    resultado = await _use_case(jobs, resolver=resolver).execute("j1", [f"{SITE}nova"])

    assert resultado.added == ()
    assert [item.reason for item in resultado.rejected] == [None]


async def test_url_repetida_nao_duplica_a_descoberta() -> None:
    jobs = InMemoryJobRepository()
    await _job(jobs, discovered=[f"{SITE}a"])

    resultado = await _use_case(jobs).execute("j1", [f"{SITE}a\n{SITE}b\n{SITE}b"])

    assert resultado.added == (f"{SITE}b",)
    assert len(resultado.rejected) == 2
    assert await jobs.list_discovered("j1") == [f"{SITE}a", f"{SITE}b"]


async def test_url_invalida_volta_com_mensagem_sem_derrubar_as_outras() -> None:
    jobs = InMemoryJobRepository()
    await _job(jobs)

    resultado = await _use_case(jobs).execute("j1", [f"ftp://exemplo.com/x\n{SITE}boa"])

    assert resultado.added == (f"{SITE}boa",)
    assert len(resultado.rejected) == 1
    assert "ftp" in resultado.rejected[0].message


async def test_envio_vazio_nao_grava_nada() -> None:
    jobs = InMemoryJobRepository()
    await _job(jobs)

    resultado = await _use_case(jobs).execute("j1", ["   \n\n"])

    assert resultado.nothing_submitted


async def test_job_inexistente() -> None:
    jobs = InMemoryJobRepository()

    with pytest.raises(JobNotFound):
        await _use_case(jobs).execute("j1", [f"{SITE}x"])


async def test_job_que_nao_espera_selecao_recusa_a_inclusao() -> None:
    """Depois do crawl comecar, `pages_list` ja esta gravada: adicionar uma URL
    descoberta daria a impressao de incluir uma pagina que o job ignora."""
    jobs = InMemoryJobRepository()
    await _job(jobs, status=JobStatus.CRAWLING)

    with pytest.raises(JobNotAwaitingSelection):
        await _use_case(jobs).execute("j1", [f"{SITE}x"])
