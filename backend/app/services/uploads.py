"""Revisión de la carpeta de originales: temporales abandonados y ficheros sin documento (#149).

Una subida se escribe primero en un temporal (`.subida-…`, `.zip-…`, `.actualizacion-…`) que
se renombra al original o se borra al terminar. Si el proceso muere a mitad, el temporal se
queda; y si falla el `commit` después de renombrarlo, queda un original sin fila en la BD.
Nada de eso es visible para la aplicación, pero ocupa disco y entra en las copias.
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
from app.services.documents import TEMP_PREFIXES, document_file_path

logger = logging.getLogger(__name__)

# Antigüedad a partir de la cual un temporal o un fichero sin documento se da por abandonado.
# Los más recientes pueden ser una subida en curso, también de otro proceso (workers), entre
# el renombrado y el `commit`.
STALE_AFTER_SECONDS = 3600


@dataclass(slots=True)
class UploadsReport:
    """Resultado de revisar la carpeta de originales."""

    # Temporales de subidas que no terminaron.
    stale_temps: list[Path] = field(default_factory=list)
    # Ficheros que no son el original de ningún documento.
    orphans: list[Path] = field(default_factory=list)
    # Documentos cuyo original no está (id y nombre del fichero).
    missing: list[tuple[str, str]] = field(default_factory=list)

    @property
    def removable(self) -> list[Path]:
        return [*self.stale_temps, *self.orphans]

    @property
    def ok(self) -> bool:
        return not (self.stale_temps or self.orphans or self.missing)


def is_temp(path: Path) -> bool:
    return path.name.startswith(TEMP_PREFIXES)


def _stale(path: Path, now: float) -> bool:
    try:
        return now - path.stat().st_mtime >= STALE_AFTER_SECONDS
    except FileNotFoundError:  # terminó o se borró mientras se revisaba
        return False


def _classify(
    entries: Iterable[Path], expected: dict[Path, tuple[str, str]], now: float
) -> UploadsReport:
    report = UploadsReport()
    present: set[Path] = set()
    for path in entries:
        if not path.is_file():
            continue
        if is_temp(path):
            if _stale(path, now):
                report.stale_temps.append(path)
        elif path in expected:
            present.add(path)
        elif _stale(path, now):
            report.orphans.append(path)
    report.missing = sorted(info for path, info in expected.items() if path not in present)
    report.stale_temps.sort()
    report.orphans.sort()
    return report


async def scan_uploads(
    sessionmaker: async_sessionmaker[AsyncSession], settings: Settings, now: float | None = None
) -> UploadsReport:
    """Temporales abandonados, ficheros sin documento y documentos sin original. Solo
    cuenta como abandonado lo que tiene más de `STALE_AFTER_SECONDS`."""
    async with sessionmaker() as session:
        rows = await session.execute(select(Document.id, Document.kind, Document.filename))
        expected = {
            document_file_path(settings, Document(id=id, kind=kind, filename=filename)): (
                id,
                filename,
            )
            for id, kind, filename in rows.all()
        }
    uploads = settings.uploads_dir
    if not uploads.is_dir():
        return UploadsReport(missing=sorted(expected.values()))
    entries = await asyncio.to_thread(lambda: list(uploads.iterdir()))
    return await asyncio.to_thread(
        _classify, entries, expected, time.time() if now is None else now
    )


async def remove_files(paths: Iterable[Path]) -> int:
    """Borra los ficheros indicados; devuelve cuántos se han borrado."""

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


async def clean_on_startup(
    sessionmaker: async_sessionmaker[AsyncSession], settings: Settings
) -> UploadsReport:
    """Al arrancar: borra los temporales abandonados y avisa de lo demás (sin borrarlo:
    para eso, `python -m app.storage check --fix`)."""
    try:
        report = await scan_uploads(sessionmaker, settings)
        removed = await remove_files(report.stale_temps)
    except OSError:
        # Una revisión que no se puede hacer no impide arrancar.
        logger.warning("No se pudo revisar %s", settings.uploads_dir, exc_info=True)
        return UploadsReport()
    if removed:
        logger.info("Borrados %d temporales de subidas que no terminaron", removed)
    if report.orphans:
        logger.warning(
            "Hay %d ficheros en %s que no son de ningún documento: revísalos con "
            "`python -m app.storage check` (y bórralos con --fix)",
            len(report.orphans),
            settings.uploads_dir,
        )
    if report.missing:
        logger.warning(
            "Falta el original de %d documentos: `python -m app.storage check` los lista",
            len(report.missing),
        )
    return report
