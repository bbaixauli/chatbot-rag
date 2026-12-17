"""Copia de los originales de un almacenamiento a otro: del disco a S3 o al revés (#152).

No borra nada del origen. Cada original se comprueba con el SHA-256 guardado en la BD antes de
copiarlo; lo que ya está en el destino con el mismo tamaño se salta, así que se puede repetir
(p. ej. con la aplicación parada, para copiar lo subido durante la primera pasada).
"""

import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.db.models import Document
from app.services.files import DOWNLOAD_TEMP, FileStore, document_key, download


@dataclass(slots=True)
class MigrationReport:
    copied: int = 0
    skipped: int = 0
    # Documentos sin original en el origen y originales que no coinciden con su hash
    # (id y nombre del fichero): no se copian.
    missing: list[tuple[str, str]] = field(default_factory=list)
    corrupt: list[tuple[str, str]] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not (self.missing or self.corrupt)


async def migrate_originals(
    sessionmaker: async_sessionmaker[AsyncSession],
    source: FileStore,
    target: FileStore,
    staging: Path,
    *,
    force: bool = False,
    progress: Callable[[str], None] | None = None,
) -> MigrationReport:
    """Copia a `target` los originales de todos los documentos que están en `source`.
    `staging`: carpeta local de las copias intermedias. Con `force`, también los que ya
    están en el destino."""
    async with sessionmaker() as session:
        rows = (
            await session.execute(
                select(Document.id, Document.kind, Document.filename, Document.sha256).order_by(
                    Document.created_at
                )
            )
        ).all()
    await target.prepare()
    present = {file.key: file.size for file in await target.list()}
    report = MigrationReport()
    for number, (id, kind, filename, sha256) in enumerate(rows, start=1):
        key = document_key(Document(id=id, kind=kind, filename=filename))
        stored = await source.stat(key)
        if stored is None:
            report.missing.append((id, filename))
            continue
        if not force and present.get(key) == stored.size:
            report.skipped += 1
            continue
        temp = staging / f"{DOWNLOAD_TEMP}{uuid.uuid4()}{PurePosixPath(key).suffix}"
        try:
            digest, _ = await download(source, key, temp)
            if digest != sha256:
                report.corrupt.append((id, filename))
                continue
            await target.put(key, temp)
        finally:
            temp.unlink(missing_ok=True)
        report.copied += 1
        if progress is not None:
            progress(f"{number}/{len(rows)} {filename}")
    return report
