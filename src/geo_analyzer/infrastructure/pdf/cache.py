"""Cache em disco dos PDFs gerados (T-004.5, CA-004.2).

Gerar o PDF de um job grande custa segundos de CPU; baixar o mesmo relatorio
duas vezes seguidas nao deveria. O arquivo fica em `PDF_CACHE_DIR` por 10
minutos, chaveado por `job_id + detail`. A idade e a do `mtime` do arquivo: nao
ha indice nem banco, e apagar o diretorio a qualquer momento e seguro.

Regras de seguranca, porque o default e o diretorio temporario do sistema:

- o nome do arquivo nunca usa o `job_id` cru: so `[A-Za-z0-9_-]`, senao hash;
- o subdiretorio e criado com permissao 0700 e, em POSIX, recusado se
  pertencer a outro usuario (outro usuario da maquina nao injeta PDF);
- a gravacao e atomica (arquivo temporario + `os.replace`), entao quem le
  nunca ve um PDF pela metade.

O cache nunca derruba o export: qualquer erro de disco vira log e o PDF e
servido sem cache. Metodos sincronos: a rota os chama via `asyncio.to_thread`.
"""

from __future__ import annotations

import hashlib
import logging
import os
import re
import tempfile
import time
from collections.abc import Callable
from pathlib import Path
from typing import Final

from geo_analyzer.settings import Settings

logger = logging.getLogger(__name__)

PDF_CACHE_TTL_SECONDS: Final = 10 * 60
DEFAULT_SUBDIR: Final = "geo-analyzer-pdf"
_SAFE_ID: Final = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
_PREFIX: Final = "job-"


class PdfCache:
    """PDFs por `(job_id, detail)`, validos por `ttl_seconds` a partir do mtime."""

    def __init__(
        self,
        directory: Path,
        *,
        ttl_seconds: float = PDF_CACHE_TTL_SECONDS,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self._dir = directory
        self._ttl = ttl_seconds
        self._clock = clock

    @classmethod
    def from_settings(cls, settings: Settings) -> PdfCache:
        """`PDF_CACHE_DIR`, ou um subdiretorio do temporario do sistema."""
        raw = settings.PDF_CACHE_DIR.strip()
        directory = Path(raw).expanduser() if raw else Path(tempfile.gettempdir()) / DEFAULT_SUBDIR
        return cls(directory)

    @property
    def directory(self) -> Path:
        return self._dir

    def path_for(self, job_id: str, *, detail: bool) -> Path:
        """Arquivo do PDF. Id fora do formato seguro vira hash: nada de `../`."""
        safe = job_id if _SAFE_ID.match(job_id) else hashlib.sha256(job_id.encode()).hexdigest()
        return self._dir / f"{_PREFIX}{safe}-{'detail' if detail else 'summary'}.pdf"

    def get(self, job_id: str, *, detail: bool) -> bytes | None:
        """O PDF em cache, se existir e tiver menos de `ttl_seconds`."""
        path = self.path_for(job_id, detail=detail)
        try:
            if not self._usable_dir():
                return None
            age = self._clock() - path.stat().st_mtime
            if age >= self._ttl:
                return None
            return path.read_bytes()
        except FileNotFoundError:
            return None
        except OSError as exc:
            logger.warning("leitura do cache de PDF falhou (%s): gerando de novo", exc)
            return None

    def put(self, job_id: str, *, detail: bool, data: bytes) -> None:
        """Grava atomicamente e aproveita para remover PDFs vencidos."""
        try:
            self._dir.mkdir(mode=0o700, parents=True, exist_ok=True)
            if not self._usable_dir():
                return
            target = self.path_for(job_id, detail=detail)
            fd, tmp = tempfile.mkstemp(dir=self._dir, prefix=".tmp-", suffix=".pdf")
            try:
                with os.fdopen(fd, "wb") as handle:
                    handle.write(data)
                os.replace(tmp, target)
            except BaseException:
                Path(tmp).unlink(missing_ok=True)
                raise
            self._prune(keep=target)
        except OSError as exc:
            logger.warning("gravacao no cache de PDF falhou (%s): PDF servido sem cache", exc)

    def invalidate(self, job_id: str) -> None:
        """Remove os PDFs do job (com e sem detalhe). Chamado ao excluir o job."""
        for detail in (False, True):
            try:
                self.path_for(job_id, detail=detail).unlink(missing_ok=True)
            except OSError as exc:
                logger.warning("remocao do PDF em cache de %s falhou (%s)", job_id, exc)

    # ------------------------------------------------------------- internals

    def _usable_dir(self) -> bool:
        """Diretorio existe e, em POSIX, e do usuario do processo."""
        try:
            info = self._dir.stat()
        except FileNotFoundError:
            return False
        getuid = getattr(os, "getuid", None)
        if getuid is not None and info.st_uid != getuid():
            logger.warning(
                "cache de PDF ignorado: %s pertence a outro usuario (uid %s)",
                self._dir,
                info.st_uid,
            )
            return False
        return True

    def prune_expired(self) -> int:
        """Remove os PDFs vencidos agora (`make cleanup`). Devolve quantos saíram."""
        try:
            if not self._usable_dir():
                return 0
            return self._prune(keep=None)
        except OSError as exc:
            logger.warning("limpeza do cache de PDF falhou (%s)", exc)
            return 0

    def _prune(self, *, keep: Path | None) -> int:
        """Remove PDFs deste cache que ja venceram, nunca o recem-gravado."""
        now = self._clock()
        removed = 0
        for path in self._dir.glob(f"{_PREFIX}*.pdf"):
            if path == keep:
                continue
            try:
                if now - path.stat().st_mtime >= self._ttl:
                    path.unlink(missing_ok=True)
                    removed += 1
            except OSError:
                continue
        return removed
