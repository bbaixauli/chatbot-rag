"""Revisión de los originales: temporales abandonados y ficheros sin documento (#149).

Una subida se escribe primero en un temporal local (`.subida-…`, `.zip-…`, `.actualizacion-…`
en `Settings.staging_dir`) que se guarda con su clave o se borra al terminar. Si el proceso
muere a mitad, el temporal se queda; y si falla el `commit` después de guardarlo, queda un
original sin fila en la BD. Nada de eso es visible para la aplicación, pero ocupa espacio y
entra en las copias.
"""

import asyncio
import logging
import time
from collections.abc import Iterable
from dataclasses import dataclass, field
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import Settings
from app.db.models import Document
from app.services.documents import TEMP_PREFIXES
from app.services.files import FileStore, FileStoreError, StoredFile, document_key

logger = logging.getLogger(__name__)

# Antigüedad a partir de la cual un temporal o un fichero sin documento se da por abandonado.
# Los más recientes pueden ser una subida en curso, también de otro proceso (workers), entre
# el guardado y el `commit`.
STALE_AFTER_SECONDS = 3600


@dataclass(slots=True)
class UploadsReport:
    """Resultado de revisar los originales."""

    # Temporales de subidas que no terminaron.
    stale_temps: list[Path] = field(default_factory=list)
    # Originales guardados que no son de ningún documento (claves).
    orphans: list[str] = field(default_factory=list)
    # Documentos cuyo original no está (id y nombre del fichero).
    missing: list[tuple[str, str]] = field(default_factory=list)

    @property
    def removable(self) -> int:
        return len(self.stale_temps) + len(self.orphans)

    @property
    def ok(self) -> bool:
        return not (self.stale_temps or self.orphans or self.missing)


def is_temp(path: Path) -> bool:
    return path.name.startswith(TEMP_PREFIXES)


def _stale_temps(staging: Path, now: float) -> list[Path]:
    if not staging.is_dir():
        return []
    stale = []
    for path in staging.iterdir():
        if not (is_temp(path) and path.is_file()):
            continue
        try:
            modified = path.stat().st_mtime
        except FileNotFoundError:  # terminó o se borró mientras se revisaba
            continue
        if now - modified >= STALE_AFTER_SECONDS:
            stale.append(path)
    return sorted(stale)


def _classify(
    stored: Iterable[StoredFile], expected: dict[str, tuple[str, str]], now: float
) -> tuple[list[str], list[tuple[str, str]]]:
    present: set[str] = set()
    orphans = []
    for file in stored:
        if file.key in expected:
            present.add(file.key)
        elif now - file.modified >= STALE_AFTER_SECONDS:
            orphans.append(file.key)
    missing = sorted(info for key, info in expected.items() if key not in present)
    return sorted(orphans), missing


async def scan_uploads(
    sessionmaker: async_sessionmaker[AsyncSession],
    settings: Settings,
    files: FileStore,
    now: float | None = None,
) -> UploadsReport:
    """Temporales abandonados, originales sin documento y documentos sin original. Solo
    cuenta como abandonado lo que tiene más de `STALE_AFTER_SECONDS`."""
    now = time.time() if now is None else now
    async with sessionmaker() as session:
        rows = await session.execute(select(Document.id, Document.kind, Document.filename))
        expected = {
            document_key(Document(id=id, kind=kind, filename=filename)): (id, filename)
            for id, kind, filename in rows.all()
        }
    stored = await files.list()
    orphans, missing = _classify(stored, expected, now)
    stale_temps = await asyncio.to_thread(_stale_temps, settings.staging_dir, now)
    return UploadsReport(stale_temps, orphans, missing)


async def remove_temps(paths: Iterable[Path]) -> int:
    """Borra los temporales indicados; devuelve cuántos se han borrado."""

    def remove() -> int:
        removed = 0
        for path in paths:
            try:
                path.unlink()
            except FileNotFoundError:
                continue
            removed += 1
        return removed

    return await asyncio.to_thread(remove)


async def remove_removable(report: UploadsReport, files: FileStore) -> int:
    """Borra los temporales abandonados y los originales sin documento."""
    removed = await remove_temps(report.stale_temps)
    for key in report.orphans:
        await files.delete(key)
        removed += 1
    return removed


async def clean_on_startup(
    sessionmaker: async_sessionmaker[AsyncSession], settings: Settings, files: FileStore
) -> UploadsReport:
    """Al arrancar: borra los temporales abandonados y avisa de lo demás (sin borrarlo:
    para eso, `python -m app.storage check --fix`)."""
    try:
        report = await scan_uploads(sessionmaker, settings, files)
        removed = await remove_temps(report.stale_temps)
    except (OSError, FileStoreError):
        # Una revisión que no se puede hacer no impide arrancar.
        logger.warning("No se pudieron revisar los originales", exc_info=True)
        return UploadsReport()
    if removed:
        logger.info("Borrados %d temporales de subidas que no terminaron", removed)
    if report.orphans:
        logger.warning(
            "Hay %d originales que no son de ningún documento: revísalos con "
            "`python -m app.storage check` (y bórralos con --fix)",
            len(report.orphans),
        )
    if report.missing:
        logger.warning(
            "Falta el original de %d documentos: `python -m app.storage check` los lista",
            len(report.missing),
        )
    return report
