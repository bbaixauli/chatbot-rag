"""Revisa la carpeta de los originales de los documentos (#149).

Uso (desde `backend/`, o con `docker compose exec backend` en Docker):

    python -m app.storage check [--fix]

`check` lista los temporales de subidas que no terminaron, los ficheros que no son el
original de ningún documento y los documentos cuyo original falta. Solo cuenta lo que tiene
más de una hora, para no tocar subidas en curso. Con `--fix` borra los dos primeros; los
documentos sin original hay que volver a subirlos (o borrarlos).

Código de salida: 0 si todo está en orden (o se ha corregido), 1 por error y 2 si queda
algo por resolver.
"""

import argparse
import asyncio
import sys
from collections.abc import Sequence
from typing import TextIO

from sqlalchemy.exc import SQLAlchemyError

from app.core.config import Settings, get_settings
from app.db.session import build_engine, build_sessionmaker
from app.services.backends import build_file_store
from app.services.files import FileStoreError
from app.services.uploads import UploadsReport, remove_removable, scan_uploads


def print_report(report: UploadsReport, out: TextIO) -> None:
    if report.ok:
        print("La carpeta de los originales está en orden.", file=out)
        return
    if report.stale_temps:
        print(f"Temporales de subidas que no terminaron ({len(report.stale_temps)}):", file=out)
        for path in report.stale_temps:
            print(f"  {path.name}", file=out)
    if report.orphans:
        print(f"Ficheros que no son de ningún documento ({len(report.orphans)}):", file=out)
        for key in report.orphans:
            print(f"  {key}", file=out)
    if report.missing:
        print(f"Documentos sin su original ({len(report.missing)}):", file=out)
        for document_id, filename in report.missing:
            print(f"  {document_id}  {filename}", file=out)


async def run(args: argparse.Namespace, settings: Settings, out: TextIO) -> int:
    engine = build_engine(settings.resolved_database_url)
    files = build_file_store(settings)
    try:
        report = await scan_uploads(build_sessionmaker(engine), settings, files)
    finally:
        await engine.dispose()
    print_report(report, out)
    if args.fix and report.removable:
        removed = await remove_removable(report, files)
        print(f"\nBorrados {removed} ficheros.", file=out)
        return 2 if report.missing else 0
    return 0 if report.ok else 2


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m app.storage", description=(__doc__ or "").split("\n")[0]
    )
    commands = parser.add_subparsers(dest="command", required=True)
    check = commands.add_parser("check", help="Revisa la carpeta de los originales")
    check.add_argument(
        "--fix",
        action="store_true",
        help="Borra los temporales abandonados y los ficheros sin documento",
    )
    return parser


def main(
    argv: Sequence[str] | None = None, settings: Settings | None = None, out: TextIO | None = None
) -> int:
    args = build_parser().parse_args(argv)
    try:
        return asyncio.run(run(args, settings or get_settings(), out or sys.stdout))
    except (OSError, SQLAlchemyError, FileStoreError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
