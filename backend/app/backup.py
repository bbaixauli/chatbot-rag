"""Copias de seguridad de los datos de la aplicación.

Una copia contiene la base de datos y los ficheros originales subidos (también si están en S3,
#152; con `--sin-ficheros`, solo la BD), y se puede crear con la aplicación en marcha:

- **SQLite**: el fichero de la BD (`app.db`), copiado con la API de backup de SQLite.
- **PostgreSQL**: un volcado portable de las tablas (`portable/`, ver `app.db.portable`).

El índice vectorial no se incluye: se reconstruye a partir de los documentos. Al restaurar,
los documentos quedan pendientes y la aplicación los reindexa automáticamente al arrancar.

Uso (desde `backend/`, o con `docker compose exec backend` en Docker):

    python -m app.backup create [--output DIR] [--keep N] [--sin-ficheros]
    python -m app.backup restore FICHERO.tar.gz [--force]

Al restaurar se sustituyen los originales (en disco o en el bucket de S3) por los de la copia;
si la copia no los incluye, se conservan los actuales.
"""

import argparse
import asyncio
import logging
import shutil
import sqlite3
import sys
import tarfile
import tempfile
from collections.abc import Coroutine, Sequence
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from pathlib import Path, PurePosixPath
from typing import Any

from sqlalchemy import update
from sqlalchemy.engine import URL, make_url
from sqlalchemy.exc import SQLAlchemyError

from app.core.config import Settings, get_settings
from app.db import portable
from app.db.models import Document, DocumentStatus
from app.db.portable import PortableBackupError
from app.db.session import build_engine
from app.services.backends import build_file_store
from app.services.files import FileStoreError, download

logger = logging.getLogger(__name__)

PREFIX = "chatbot-backup-"
DB_NAME = "app.db"
PORTABLE_NAME = "portable"
UPLOADS_NAME = "uploads"


class BackupError(Exception):
    """No se puede crear o restaurar la copia."""


def _is_postgres(settings: Settings) -> bool:
    return settings.resolved_database_url.get_backend_name() == "postgresql"


def sqlite_path(settings: Settings) -> Path:
    """Ruta del fichero SQLite de la configuración."""
    url = make_url(settings.resolved_database_url)
    if not url.drivername.startswith("sqlite") or not url.database:
        raise BackupError("Las copias de seguridad solo admiten SQLite y PostgreSQL")
    return Path(url.database)


def create_backup(
    settings: Settings, output_dir: Path, keep: int | None = None, with_files: bool = True
) -> Path:
    """Crea `chatbot-backup-<fecha>.tar.gz` en `output_dir` y devuelve su ruta. Sin
    `with_files`, solo con la BD (los originales tienen su propia copia, p. ej. el versionado
    del bucket).

    Con PostgreSQL o con los originales en S3 ejecuta su propio bucle de asyncio: desde código
    asíncrono, usa `create_portable_backup`.
    """
    if _is_postgres(settings):
        return asyncio.run(create_portable_backup(settings, output_dir, keep, with_files))
    db_path = sqlite_path(settings)
    if not db_path.exists():
        raise BackupError(f"No existe la base de datos {db_path}")
    with tempfile.TemporaryDirectory() as tmp:
        db_copy = Path(tmp) / DB_NAME
        source = sqlite3.connect(db_path)
        destination = sqlite3.connect(db_copy)
        try:
            source.backup(destination)
        finally:
            destination.close()
            source.close()
        if not with_files or settings.file_store == "local":
            originals = settings.uploads_dir if with_files else None
            return _write_archive(output_dir, keep, db_copy, DB_NAME, originals)
        with _originals_folder(settings) as folder:
            _run(_download_originals(settings, folder))
            return _write_archive(output_dir, keep, db_copy, DB_NAME, folder)


async def create_portable_backup(
    settings: Settings, output_dir: Path, keep: int | None = None, with_files: bool = True
) -> Path:
    """Copia con la BD en formato portable (PostgreSQL)."""
    with tempfile.TemporaryDirectory() as tmp:
        dump = Path(tmp) / PORTABLE_NAME
        try:
            await portable.dump_database(settings.resolved_database_url, dump)
        except PortableBackupError as exc:
            raise BackupError(str(exc)) from exc
        if not with_files or settings.file_store == "local":
            originals = settings.uploads_dir if with_files else None
            return _write_archive(output_dir, keep, dump, PORTABLE_NAME, originals)
        with _originals_folder(settings) as folder:
            await _download_originals(settings, folder)
            return _write_archive(output_dir, keep, dump, PORTABLE_NAME, folder)


def _originals_folder(settings: Settings) -> tempfile.TemporaryDirectory[str]:
    """Carpeta temporal para los originales de S3: en el volumen de datos (pueden ser varios
    GB, más de lo que suele caber en /tmp)."""
    settings.data_dir.mkdir(parents=True, exist_ok=True)
    return tempfile.TemporaryDirectory(dir=settings.data_dir, prefix=".copia-")


async def _download_originals(settings: Settings, folder: str) -> None:
    files = build_file_store(settings)
    for stored in await files.list():
        await download(files, stored.key, Path(folder) / stored.key)


def _skip_temps(info: tarfile.TarInfo) -> tarfile.TarInfo | None:
    """Los temporales de las subidas (empiezan por punto) no entran en la copia."""
    return None if PurePosixPath(info.name).name.startswith(".") else info


def _write_archive(
    output_dir: Path,
    keep: int | None,
    database: Path,
    arcname: str,
    originals: Path | str | None,
) -> Path:
    """Empaqueta la BD y los originales (sin ellos si `originals` es `None`) y conserva las
    `keep` copias más recientes. Con originales, la copia siempre tiene `uploads/` (aunque
    esté vacía): al restaurarla, sustituye a los actuales."""
    output_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(UTC).strftime("%Y%m%d-%H%M%S")
    target = output_dir / f"{PREFIX}{stamp}.tar.gz"
    partial = target.with_suffix(".partial")
    with tarfile.open(partial, "w:gz") as tar:
        tar.add(database, arcname=arcname)
        if originals is not None:
            folder = Path(originals)
            if folder.is_dir():
                tar.add(folder, arcname=UPLOADS_NAME, filter=_skip_temps)
            else:
                empty = tarfile.TarInfo(UPLOADS_NAME)
                empty.type = tarfile.DIRTYPE
                empty.mode = 0o755
                tar.addfile(empty)
    partial.replace(target)

    if keep:
        for old in sorted(output_dir.glob(f"{PREFIX}*.tar.gz"), reverse=True)[keep:]:
            old.unlink()
    return target


def _safe_members(tar: tarfile.TarFile, postgres: bool) -> list[tarfile.TarInfo]:
    """Solo la BD y los ficheros subidos; rechaza rutas absolutas, `..` y enlaces.

    Comprueba también que la copia es del mismo tipo de BD que la configurada.
    """
    members = []
    for member in tar.getmembers():
        # Las rutas de un tar usan siempre «/», sea cual sea el sistema.
        path = PurePosixPath(member.name)
        unsafe = path.is_absolute() or ".." in path.parts or any(c in member.name for c in ":\\")
        if unsafe or not (member.isfile() or member.isdir()):
            raise BackupError(f"Entrada no válida en la copia: {member.name}")
        if member.name == DB_NAME or path.parts[0] in (PORTABLE_NAME, UPLOADS_NAME):
            members.append(member)
    names = {m.name for m in members}
    has_sqlite = DB_NAME in names
    has_portable = f"{PORTABLE_NAME}/{portable.MANIFEST_NAME}" in names
    if postgres and has_sqlite and not has_portable:
        raise BackupError(
            "La copia es de una instalación con SQLite: no se puede restaurar en PostgreSQL"
        )
    if not postgres and has_portable and not has_sqlite:
        raise BackupError(
            "La copia es de una instalación con PostgreSQL: restáurala con PostgreSQL "
            "configurado (CHATBOT_DATABASE_URL)"
        )
    if not (has_portable if postgres else has_sqlite):
        raise BackupError("La copia no contiene la base de datos")
    return members


def _extract(archive: Path, destination: Path, postgres: bool) -> None:
    with tarfile.open(archive, "r:gz") as tar:
        tar.extractall(destination, members=_safe_members(tar, postgres), filter="data")


def _run[T](coroutine: Coroutine[Any, Any, T]) -> T:
    """Ejecuta `coroutine` con su propio bucle de asyncio, también si se llama desde código
    asíncrono (en ese caso, en otro hilo)."""
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(coroutine)
    with ThreadPoolExecutor(max_workers=1) as executor:
        return executor.submit(asyncio.run, coroutine).result()


async def _upload_originals(settings: Settings, originals: Path) -> None:
    """Sustituye el contenido del almacenamiento (S3) por los originales de la copia."""
    files = build_file_store(settings)
    await files.prepare()
    for stored in await files.list():
        await files.delete(stored.key)
    paths = await asyncio.to_thread(lambda: sorted(originals.iterdir()))
    for path in paths:
        if path.is_file() and not path.name.startswith("."):
            await files.put(path.name, path)


def _replace_files(settings: Settings, extracted: Path) -> None:
    """Sustituye los originales por los de la copia (si los incluye) y borra el índice local
    (se reconstruye al arrancar)."""
    originals = extracted / UPLOADS_NAME
    if originals.is_dir():
        if settings.file_store == "local":
            shutil.rmtree(settings.uploads_dir, ignore_errors=True)
            shutil.move(originals, settings.uploads_dir)
        else:
            _run(_upload_originals(settings, originals))
    else:
        logger.warning("La copia no incluye los originales: se conservan los actuales")
    shutil.rmtree(settings.vector_dir, ignore_errors=True)


def restore_backup(settings: Settings, archive: Path, force: bool = False) -> int:
    """Restaura una copia en `data_dir`. Devuelve el nº de documentos a reindexar.

    Debe ejecutarse con la aplicación parada. Con PostgreSQL ejecuta su propio bucle de
    asyncio: desde código asíncrono, usa `restore_portable_backup`.
    """
    if _is_postgres(settings):
        return asyncio.run(restore_portable_backup(settings, archive, force))
    db_path = sqlite_path(settings)
    if db_path.exists() and not force:
        raise BackupError(f"Ya existe {db_path}; usa --force para sustituir los datos actuales")
    settings.data_dir.mkdir(parents=True, exist_ok=True)

    with tempfile.TemporaryDirectory(dir=settings.data_dir) as tmp:
        _extract(archive, Path(tmp), postgres=False)
        extracted = Path(tmp)
        # La BD restaurada se prepara antes de tocar los datos actuales.
        connection = sqlite3.connect(extracted / DB_NAME)
        try:
            with connection:
                pending = connection.execute(
                    "UPDATE documents SET status = ?, chunk_count = 0, error = NULL",
                    (DocumentStatus.PENDING.value,),
                ).rowcount
        finally:
            connection.close()

        for leftover in (Path(f"{db_path}-wal"), Path(f"{db_path}-shm")):
            leftover.unlink(missing_ok=True)
        shutil.move(extracted / DB_NAME, db_path)
        _replace_files(settings, extracted)
    return pending


async def restore_portable_backup(settings: Settings, archive: Path, force: bool = False) -> int:
    """Restaura una copia portable en PostgreSQL. Devuelve el nº de documentos a reindexar.

    Debe ejecutarse con la aplicación (API y workers) parada. Si falla a mitad, vuelve a
    ejecutarla con `--force`.
    """
    url = settings.resolved_database_url
    settings.data_dir.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=settings.data_dir) as tmp:
        extracted = Path(tmp)
        _extract(archive, extracted, postgres=True)
        try:
            manifest = portable.read_manifest(extracted / PORTABLE_NAME)
            if await portable.database_has_data(url) and not force:
                raise BackupError(
                    "La base de datos ya tiene datos; usa --force para sustituir los datos actuales"
                )
            await portable.drop_app_tables(url)
            # A la versión de la copia, se cargan los datos y se migran a la actual.
            await portable.migrate(url, manifest["alembic_revision"])
            await portable.load_database(url, extracted / PORTABLE_NAME, manifest)
            await portable.migrate(url, "head")
        except PortableBackupError as exc:
            raise BackupError(str(exc)) from exc
        pending = await _mark_documents_pending(url)
        await asyncio.to_thread(_replace_files, settings, extracted)
    return pending


async def _mark_documents_pending(url: URL) -> int:
    engine = build_engine(url)
    try:
        async with engine.begin() as connection:
            result = await connection.execute(
                update(Document).values(
                    status=DocumentStatus.PENDING.value, chunk_count=0, error=None
                )
            )
            return result.rowcount
    finally:
        await engine.dispose()


async def reset_external_index(settings: Settings) -> None:
    """Vacía el índice de Qdrant: sin esto quedarían fragmentos de documentos que no
    están en la copia. (El índice de ChromaDB ya se borra con los datos locales.)"""
    if settings.vector_store != "qdrant":
        return
    from app.services.qdrant_store import QdrantVectorStore

    api_key = settings.qdrant_api_key.get_secret_value() if settings.qdrant_api_key else None
    store = QdrantVectorStore.from_url(settings.qdrant_url, api_key, settings.qdrant_collection)
    try:
        await store.reset_all()
    finally:
        await store.close()


def main(argv: Sequence[str] | None = None, settings: Settings | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m app.backup", description=__doc__.split("\n")[0]
    )
    commands = parser.add_subparsers(dest="command", required=True)
    create = commands.add_parser("create", help="Crea una copia de seguridad")
    create.add_argument(
        "--output", type=Path, help="Carpeta destino (por defecto DATA_DIR/backups)"
    )
    create.add_argument("--keep", type=int, help="Conserva solo las N copias más recientes")
    create.add_argument(
        "--sin-ficheros",
        action="store_true",
        help="Solo la BD, sin los originales (p. ej. si el bucket de S3 tiene su propia copia)",
    )
    restore = commands.add_parser("restore", help="Restaura una copia (con la aplicación parada)")
    restore.add_argument("archive", type=Path)
    restore.add_argument("--force", action="store_true", help="Sustituye los datos actuales")
    args = parser.parse_args(argv)

    settings = settings or get_settings()
    try:
        if args.command == "create":
            path = create_backup(
                settings,
                args.output or settings.data_dir / "backups",
                args.keep,
                with_files=not args.sin_ficheros,
            )
            print(f"Copia creada: {path}")
        else:
            pending = restore_backup(settings, args.archive, args.force)
            if settings.vector_store == "qdrant":
                asyncio.run(reset_external_index(settings))
            print(
                f"Copia restaurada. {pending} documentos se reindexarán al arrancar la aplicación."
            )
    except (
        BackupError,
        FileStoreError,
        OSError,
        tarfile.TarError,
        sqlite3.Error,
        SQLAlchemyError,
    ) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
