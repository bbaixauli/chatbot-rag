"""Límite del tamaño de las peticiones en el proxy (#162).

nginx rechaza con un 413 las peticiones mayores que `client_max_body_size`
(`CHATBOT_MAX_BODY_SIZE`): si el tamaño máximo de subida de la configuración es mayor, las
subidas grandes fallan antes de llegar al backend, con un error poco claro.
"""

import re

_SIZE = re.compile(r"^\s*(\d+)\s*([kmg]?)\s*$", re.IGNORECASE)
_UNITS = {"": 1, "k": 1024, "m": 1024**2, "g": 1024**3}
# Margen para el resto de la petición multipart (cabeceras, nombre y campos del formulario).
MULTIPART_OVERHEAD = 64 * 1024


def parse_body_size(value: str | None) -> int | None:
    """Bytes de un tamaño de nginx (`60m`, `1g`, `512k`, `1048576`); `None` si no se indica,
    no se entiende o es 0 (sin límite)."""
    match = _SIZE.match(value or "")
    if match is None:
        return None
    size = int(match.group(1)) * _UNITS[match.group(2).lower()]
    return size or None


def exceeds_proxy_limit(upload_max_mb: int, proxy_limit: int | None) -> bool:
    """Si una subida del tamaño máximo no cabría en una petición del proxy."""
    return proxy_limit is not None and upload_max_mb * 1024**2 + MULTIPART_OVERHEAD > proxy_limit


def proxy_limit_warning(upload_max_mb: int, max_body_size: str | None) -> str | None:
    """Aviso si el tamaño máximo de subida supera el límite del proxy."""
    if not exceeds_proxy_limit(upload_max_mb, parse_body_size(max_body_size)):
        return None
    return (
        f"El tamaño máximo de un fichero ({upload_max_mb} MB) supera el límite del proxy "
        f"(CHATBOT_MAX_BODY_SIZE={max_body_size}): las subidas más grandes que ese límite "
        "fallarán con un error 413. Sube CHATBOT_MAX_BODY_SIZE (y reinicia el frontend) o "
        "reduce el tamaño máximo."
    )
