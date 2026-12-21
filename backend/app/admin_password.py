"""Restablece la contraseña de la cuenta local de administración (#164).

Para cuando se ha perdido la que se cambió en la administración:

    docker compose exec backend python -m app.admin_password            # pide una nueva
    docker compose exec backend python -m app.admin_password --env      # vuelve a la del .env

Con `--entrada` lee la contraseña nueva de la entrada estándar (una línea), para scripts. Las
sesiones abiertas siguen siendo válidas hasta que caduquen.
"""

import argparse
import asyncio
import getpass
import sys
from collections.abc import Sequence
from typing import TextIO

from app.core.config import Settings, get_settings
from app.db.session import build_engine, build_sessionmaker
from app.services.admin_account import forget_password, password_problem, save_password

AUTHOR = "app.admin_password"


def _read_password(args: argparse.Namespace, stdin: TextIO) -> str | None:
    if args.entrada:
        return stdin.readline().rstrip("\n")
    first = getpass.getpass("Contraseña nueva: ")
    second = getpass.getpass("Repítela: ")
    if first != second:
        print("Las contraseñas no coinciden.", file=sys.stderr)
        return None
    return first


async def run(args: argparse.Namespace, settings: Settings, stdin: TextIO, out: TextIO) -> int:
    if settings.admin_password is None:
        print(
            "No hay cuenta local de administración: define CHATBOT_ADMIN_PASSWORD en el .env.",
            file=sys.stderr,
        )
        return 2
    password = None if args.env else _read_password(args, stdin)
    if not args.env:
        if password is None:
            return 1
        if problem := password_problem(password):
            print(f"{problem}.", file=sys.stderr)
            return 1
    engine = build_engine(settings.resolved_database_url)
    try:
        async with build_sessionmaker(engine)() as session:
            if args.env:
                forgotten = await forget_password(session)
                await session.commit()
                print(
                    "Se vuelve a usar la contraseña de CHATBOT_ADMIN_PASSWORD."
                    if forgotten
                    else "Ya se usaba la contraseña de CHATBOT_ADMIN_PASSWORD.",
                    file=out,
                )
                return 0
            assert password is not None  # noqa: S101 (comprobado arriba)
            await save_password(session, password, AUTHOR)
            await session.commit()
    finally:
        await engine.dispose()
    print(f"Contraseña de «{settings.admin_username}» cambiada.", file=out)
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m app.admin_password",
        description="Restablece la contraseña de la cuenta local de administración.",
    )
    choice = parser.add_mutually_exclusive_group()
    choice.add_argument(
        "--env",
        action="store_true",
        help="olvida la cambiada en la administración: vuelve a valer CHATBOT_ADMIN_PASSWORD",
    )
    choice.add_argument(
        "--entrada",
        action="store_true",
        help="lee la contraseña nueva de la entrada estándar (una línea)",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    return asyncio.run(run(args, get_settings(), sys.stdin, sys.stdout))


if __name__ == "__main__":
    sys.exit(main())
