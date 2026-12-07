"""T-004.5 — cache de PDF em disco (CA-004.2): 10 min por `job_id + detail`."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from geo_analyzer.infrastructure.pdf import cache as cache_module
from geo_analyzer.infrastructure.pdf.cache import PDF_CACHE_TTL_SECONDS, PdfCache
from geo_analyzer.settings import Settings


class Clock:
    def __init__(self, now: float) -> None:
        self.now = now

    def __call__(self) -> float:
        return self.now


def _settings(**kwargs: object) -> Settings:
    return Settings(
        DATABASE_URL="postgresql+asyncpg://geo:geo@127.0.0.1:5433/geo_test",
        _env_file=None,  # type: ignore[call-arg]
        **kwargs,  # type: ignore[arg-type]
    )


def test_ttl_e_de_10_minutos() -> None:
    assert PDF_CACHE_TTL_SECONDS == 600


def test_grava_e_le_dentro_do_ttl(tmp_path: Path) -> None:
    cache = PdfCache(tmp_path / "pdf")

    cache.put("j1", detail=False, data=b"%PDF-1")

    assert cache.get("j1", detail=False) == b"%PDF-1"


def test_detail_e_chave_separada(tmp_path: Path) -> None:
    cache = PdfCache(tmp_path)
    cache.put("j1", detail=False, data=b"resumo")
    cache.put("j1", detail=True, data=b"detalhado")

    assert cache.get("j1", detail=False) == b"resumo"
    assert cache.get("j1", detail=True) == b"detalhado"
    assert cache.get("j2", detail=False) is None


def test_vencido_nao_e_servido(tmp_path: Path) -> None:
    cache = PdfCache(tmp_path)
    cache.put("j1", detail=False, data=b"velho")
    mtime = cache.path_for("j1", detail=False).stat().st_mtime

    assert PdfCache(tmp_path, clock=Clock(mtime + 599)).get("j1", detail=False) == b"velho"
    assert PdfCache(tmp_path, clock=Clock(mtime + 600)).get("j1", detail=False) is None


def test_gravacao_remove_vencidos_e_preserva_o_resto(tmp_path: Path) -> None:
    PdfCache(tmp_path).put("velho", detail=False, data=b"x")
    alheio = tmp_path / "outro-arquivo.pdf"
    alheio.write_bytes(b"nao e meu")
    mtime = PdfCache(tmp_path).path_for("velho", detail=False).stat().st_mtime

    PdfCache(tmp_path, clock=Clock(mtime + 601)).put("novo", detail=False, data=b"y")

    assert not PdfCache(tmp_path).path_for("velho", detail=False).exists()
    assert PdfCache(tmp_path).path_for("novo", detail=False).exists()
    assert alheio.exists()
    assert not list(tmp_path.glob(".tmp-*"))


def test_invalidate_remove_os_dois_pdfs_do_job_e_so_eles(tmp_path: Path) -> None:
    cache = PdfCache(tmp_path)
    cache.put("j1", detail=False, data=b"a")
    cache.put("j1", detail=True, data=b"b")
    cache.put("j2", detail=False, data=b"c")

    cache.invalidate("j1")
    cache.invalidate("nunca-existiu")  # nao levanta

    assert cache.get("j1", detail=False) is None
    assert cache.get("j1", detail=True) is None
    assert cache.get("j2", detail=False) == b"c"


def test_id_fora_do_formato_nao_escapa_do_diretorio(tmp_path: Path) -> None:
    cache = PdfCache(tmp_path / "pdf")

    path = cache.path_for("../../etc/passwd", detail=True)

    assert path.parent == tmp_path / "pdf"
    assert ".." not in path.name
    assert cache.path_for("2b1f-uuid_ok", detail=False).name == "job-2b1f-uuid_ok-summary.pdf"


def test_default_e_subdiretorio_do_temporario_do_sistema(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(cache_module.tempfile, "gettempdir", lambda: str(tmp_path))

    assert PdfCache.from_settings(_settings()).directory == tmp_path / "geo-analyzer-pdf"
    assert PdfCache.from_settings(_settings(PDF_CACHE_DIR=str(tmp_path / "meu"))).directory == (
        tmp_path / "meu"
    )


@pytest.mark.skipif(not hasattr(os, "getuid"), reason="dono de diretorio so em POSIX")
def test_diretorio_de_outro_usuario_e_ignorado(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    cache = PdfCache(tmp_path)
    cache.put("j1", detail=False, data=b"x")
    outro_uid = os.getuid() + 1
    monkeypatch.setattr(cache_module.os, "getuid", lambda: outro_uid)

    assert cache.get("j1", detail=False) is None
    cache.put("j2", detail=False, data=b"y")  # nao levanta, so nao grava
    assert not cache.path_for("j2", detail=False).exists()


def test_erro_de_disco_nao_derruba_o_export(tmp_path: Path) -> None:
    arquivo = tmp_path / "nao-e-diretorio"
    arquivo.write_bytes(b"")
    cache = PdfCache(arquivo / "pdf")

    cache.put("j1", detail=False, data=b"x")  # nao levanta

    assert cache.get("j1", detail=False) is None
