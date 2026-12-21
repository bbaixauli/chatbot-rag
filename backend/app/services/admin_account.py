"""Contraseña de la cuenta local de administración (#164).

La cuenta local (`CHATBOT_ADMIN_USERNAME`) es el acceso de rescate si el directorio falla. Su
contraseña inicial es `CHATBOT_ADMIN_PASSWORD`; desde la administración se puede cambiar (con
la actual) y entonces se guarda en la base de datos como hash (scrypt), y la del `.env` deja
de valer. Si se pierde, `python -m app.admin_password` la restablece.
"""

import base64
import hashlib
import hmac
import os

from sqlalchemy import delete
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import EXAMPLE_ADMIN_PASSWORD, Settings
from app.db.models import AppSetting, utcnow

ADMIN_PASSWORD_KEY = "admin_password"  # noqa: S105 (clave de la tabla, no una contraseña)
MIN_PASSWORD_LENGTH = 12
MAX_PASSWORD_LENGTH = 200
# Parámetros de scrypt (los recomendados para contraseñas interactivas).
_SCRYPT = {"n": 2**14, "r": 8, "p": 1}


def hash_password(password: str) -> str:
    """Hash de la contraseña con su sal, en el formato `scrypt$n$r$p$sal$hash` (base64)."""
    salt = os.urandom(16)
    digest = hashlib.scrypt(password.encode(), salt=salt, dklen=32, **_SCRYPT)
    encoded = (base64.b64encode(part).decode() for part in (salt, digest))
    return "$".join(["scrypt", *(str(v) for v in _SCRYPT.values()), *encoded])


def check_password(password: str, stored: str) -> bool:
    """Si `password` es la del hash `stored` (en tiempo constante)."""
    try:
        scheme, n, r, p, salt, digest = stored.split("$")
        if scheme != "scrypt":
            return False
        expected = base64.b64decode(digest)
        actual = hashlib.scrypt(
            password.encode(),
            salt=base64.b64decode(salt),
            n=int(n),
            r=int(r),
            p=int(p),
            dklen=len(expected),
        )
    except (ValueError, TypeError):
        return False
    return hmac.compare_digest(actual, expected)


def password_problem(new: str) -> str | None:
    """Por qué no vale una contraseña nueva, o `None`."""
    if len(new) < MIN_PASSWORD_LENGTH:
        return f"La contraseña debe tener al menos {MIN_PASSWORD_LENGTH} caracteres"
    if len(new) > MAX_PASSWORD_LENGTH:
        return f"La contraseña no puede tener más de {MAX_PASSWORD_LENGTH} caracteres"
    if new == EXAMPLE_ADMIN_PASSWORD or new.strip() != new:
        return "Elige otra contraseña (no la de ejemplo ni con espacios al principio o al final)"
    return None


async def stored_password_hash(session: AsyncSession) -> str | None:
    """El hash guardado en la base de datos, si la contraseña se ha cambiado."""
    row = await session.get(AppSetting, ADMIN_PASSWORD_KEY)
    value = row.value.get("hash") if row is not None else None
    return value if isinstance(value, str) else None


async def save_password(session: AsyncSession, password: str, author: str) -> None:
    """Guarda la nueva contraseña (su hash). No hace `commit`."""
    value = {"hash": hash_password(password)}
    row = await session.get(AppSetting, ADMIN_PASSWORD_KEY)
    if row is None:
        session.add(AppSetting(key=ADMIN_PASSWORD_KEY, value=value, updated_by=author))
    else:
        row.value = value
        row.updated_by = author
        row.updated_at = utcnow()


async def forget_password(session: AsyncSession) -> bool:
    """Vuelve a la contraseña del `.env`. True si había una guardada. No hace `commit`."""
    result = await session.execute(delete(AppSetting).where(AppSetting.key == ADMIN_PASSWORD_KEY))
    return bool(getattr(result, "rowcount", 0))


async def verify_local_admin(
    session: AsyncSession, settings: Settings, username: str, password: str
) -> bool:
    """Credenciales de la cuenta local: la contraseña guardada o, si no se ha cambiado, la del
    `.env`. Sin `CHATBOT_ADMIN_PASSWORD` no hay cuenta local."""
    if settings.admin_password is None:
        return False
    user_ok = hmac.compare_digest(username.encode(), settings.admin_username.encode())
    stored = await stored_password_hash(session)
    if stored is not None:
        password_ok = check_password(password, stored)
    else:
        expected = settings.admin_password.get_secret_value().encode()
        password_ok = hmac.compare_digest(password.encode(), expected)
    return user_ok and password_ok
