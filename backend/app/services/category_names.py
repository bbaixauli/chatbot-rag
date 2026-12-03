"""Detección de las categorías que se nombran en una pregunta (#94).

«¿Qué dice la normativa de Recursos humanos sobre las vacaciones?» se refiere a los documentos
de una categoría: si la pregunta la nombra (y no se ha elegido nada en «Buscar en»), la
búsqueda se limita a sus documentos indexados, como con los documentos nombrados (#58).

La coincidencia es por palabras completas, sin tener en cuenta mayúsculas, acentos ni signos
(`document_names.normalize`), y estricta para no limitar la búsqueda por error:

- **Nombres de varias palabras** («Recursos humanos»): en cualquier parte de la pregunta.
- **Nombres de una palabra o genéricos** («Calidad», «Personal», «General»): son palabras
  corrientes, así que solo si van tras una palabra introductoria: «categoría Calidad»,
  «la normativa de calidad», «los documentos del área de Personal».
- **Otros nombres** (alias, «RRHH»): los elige el administrador para reconocer la
  categoría, así que se reconocen en cualquier parte, como los de varias palabras.

Si coinciden más de `MAX_DETECTED_CATEGORIES` categorías, la pregunta es ambigua y no se
limita.
"""

import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import Category
from app.services.document_names import normalize

MAX_DETECTED_CATEGORIES = 3

# Nombres demasiado genéricos para reconocerlos sin palabra introductoria aunque tengan
# varias palabras (ya normalizados).
GENERIC_NAMES = frozenset(
    {
        "general",
        "generales",
        "otros",
        "otras",
        "otros documentos",
        "varios",
        "varias",
        "miscelanea",
        "comun",
        "comunes",
        "sin categoria",
        "documentos",
        "documentacion",
        "normativa",
        "normas",
    }
)

# Palabra introductoria (normalizada) que permite reconocer un nombre genérico detrás:
# «categoría X», «categoría de X», «área de X», «normativa de la X», «documentos del área
# de X». «Categoría», «área», «ámbito» y «sección» pueden ir directamente delante del nombre;
# «normativa», «normas», «documentos» y «documentación», solo con «de».
_OF = r"(?:de|del|de la|de los|de las)"
_INTRO = re.compile(
    rf"(?:^| )(?:"
    rf"(?:categoria|categorias|area|ambito|seccion)(?: {_OF})?"
    rf"|(?:normativa|normativas|normas|documentos|documentacion) {_OF}"
    rf"(?: (?:categoria|area|ambito|seccion)(?: {_OF})?)?"
    rf")$"
)


@dataclass(frozen=True, slots=True)
class NamedCategory:
    """Categoría que se puede nombrar en una pregunta, con sus otros nombres."""

    id: int
    name: str
    aliases: list[str] = field(default_factory=list)


async def named_categories(session: AsyncSession, chatbot_id: int) -> list[NamedCategory]:
    """Categorías del chatbot con sus otros nombres (las que se pueden nombrar en una pregunta)."""
    rows = await session.execute(
        select(Category.id, Category.name, Category.aliases).where(
            Category.chatbot_id == chatbot_id
        )
    )
    return [NamedCategory(id, name, list(aliases or [])) for id, name, aliases in rows.all()]


def _needs_intro(name: str) -> bool:
    return len(name.split()) < 2 or name in GENERIC_NAMES


def _forms(category: NamedCategory) -> list[tuple[str, bool]]:
    """Formas normalizadas con que se reconoce y si exigen palabra introductoria."""
    name = normalize(category.name)
    forms = [(name, _needs_intro(name))] if name else []
    forms += [(alias, False) for alias in map(normalize, category.aliases) if alias]
    return forms


def _names(text: str, form: str, needs_intro: bool) -> bool:
    """Si el texto (normalizado) contiene la forma como palabras completas y, si se exige,
    tras una palabra introductoria."""
    padded = f" {text} "
    start = padded.find(f" {form} ")
    while start != -1:
        if not needs_intro or _INTRO.search(padded[:start].strip()):
            return True
        start = padded.find(f" {form} ", start + 1)
    return False


def detect_categories(
    texts: Iterable[str], categories: Sequence[NamedCategory]
) -> list[NamedCategory]:
    """Categorías que se nombran en alguno de los textos (la pregunta y su reformulación).

    Devuelve una lista vacía si no se nombra ninguna o si la pregunta es ambigua (más de
    `MAX_DETECTED_CATEGORIES`).
    """
    found: list[NamedCategory] = []
    for text in {normalize(t) for t in texts if t and t.strip()}:
        for category in categories:
            if category in found:
                continue
            if any(_names(text, form, intro) for form, intro in _forms(category)):
                found.append(category)
    if len(found) > MAX_DETECTED_CATEGORIES:
        return []
    return sorted(found, key=lambda c: c.name.casefold())
