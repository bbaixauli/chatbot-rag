"""Categorías de los documentos (#75): un solo nivel, opcionales.

La categoría de un documento va en el texto de sus vectores («Categoría: …»): renombrar o
borrar una categoría deja desactualizados sus documentos hasta que se reindexen.

Cada categoría puede tener otros nombres (alias, «RRHH» para «Recursos humanos», #94) con
los que se reconoce cuando la pregunta la nombra. No van en los vectores: cambiarlos no
obliga a reindexar. Ni un nombre ni un alias pueden coincidir con los de otra categoría (sin
tener en cuenta mayúsculas, acentos ni signos).
"""

from collections.abc import Iterable, Sequence
from dataclasses import dataclass

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import Category, Document
from app.services.document_names import normalize

MAX_CATEGORY_LENGTH = 100
MAX_ALIASES = 10


class CategoryError(Exception):
    """Nombre vacío o repetido."""


@dataclass(frozen=True, slots=True)
class CategoryInfo:
    id: int
    name: str
    documents: int
    aliases: list[str]


def clean_name(name: str) -> str:
    """Nombre sin espacios de más; error si queda vacío."""
    cleaned = " ".join(name.split())
    if not cleaned:
        raise CategoryError("El nombre de la categoría no puede estar vacío")
    return cleaned[:MAX_CATEGORY_LENGTH]


def clean_aliases(aliases: list[str], name: str) -> list[str]:
    """Alias sin espacios de más, vacíos ni repetidos (tampoco el propio nombre)."""
    cleaned: list[str] = []
    seen = {normalize(name)}
    for alias in aliases:
        alias = " ".join(alias.split())[:MAX_CATEGORY_LENGTH]
        key = normalize(alias)
        if not key or key in seen:
            continue
        seen.add(key)
        cleaned.append(alias)
    if len(cleaned) > MAX_ALIASES:
        raise CategoryError(f"Una categoría puede tener como mucho {MAX_ALIASES} otros nombres")
    return cleaned


async def list_categories(session: AsyncSession, chatbot_id: int) -> list[CategoryInfo]:
    """Categorías del chatbot por nombre, con cuántos documentos tiene cada una."""
    # Se cuenta aparte: PostgreSQL no puede agrupar por una columna JSON (`aliases`).
    counts = (
        select(Document.category_id, func.count(Document.id).label("documents"))
        .where(Document.category_id.is_not(None))
        .group_by(Document.category_id)
        .subquery()
    )
    rows = await session.execute(
        select(Category.id, Category.name, Category.aliases, counts.c.documents)
        .outerjoin(counts, counts.c.category_id == Category.id)
        .where(Category.chatbot_id == chatbot_id)
    )
    categories = [
        CategoryInfo(id, name, int(count or 0), list(aliases or []))
        for id, name, aliases, count in rows.all()
    ]
    return sorted(categories, key=lambda c: c.name.casefold())


async def _check_unique(
    session: AsyncSession, chatbot_id: int, names: list[str], exclude: int | None = None
) -> None:
    """Ni el nombre ni los alias pueden coincidir con los de otra categoría del chatbot. Sin
    distinguir mayúsculas, acentos ni signos (`lower()` de SQLite solo cambia las ASCII, así que se
    compara aquí; son pocas categorías)."""
    name = names[0]

    def key(text: str) -> str:
        # Un nombre solo de signos se queda vacío al normalizarlo: se compara tal cual.
        return normalize(text) or text.casefold()

    wanted = {key(text): text for text in names}
    rows = await session.execute(
        select(Category.id, Category.name, Category.aliases).where(
            Category.chatbot_id == chatbot_id
        )
    )
    for category_id, existing, aliases in rows.all():
        if category_id == exclude:
            continue
        if key(existing) == key(name):
            raise CategoryError(f"Ya existe la categoría «{existing}»")
        for other in [existing, *(aliases or [])]:
            if key(other) in wanted:
                raise CategoryError(
                    f"«{wanted[key(other)]}» ya es un nombre de la categoría «{existing}»"
                )


async def create_category(
    session: AsyncSession, chatbot_id: int, name: str, aliases: list[str] | None = None
) -> Category:
    name = clean_name(name)
    cleaned = clean_aliases(aliases or [], name)
    await _check_unique(session, chatbot_id, [name, *cleaned])
    category = Category(chatbot_id=chatbot_id, name=name, aliases=cleaned or None)
    session.add(category)
    await session.flush()
    return category


async def rename_category(
    session: AsyncSession, category: Category, name: str, aliases: list[str] | None = None
) -> Category:
    """Cambia el nombre y, si se indican (`None`: se mantienen), los otros nombres."""
    name = clean_name(name)
    cleaned = clean_aliases(category.aliases or [] if aliases is None else aliases, name)
    await _check_unique(session, category.chatbot_id, [name, *cleaned], exclude=category.id)
    category.name = name
    category.aliases = cleaned or None
    await session.flush()
    return category


# --- Categorías a partir de las carpetas (#178) ---

# Entre los nombres de las carpetas: «Normativa/Becas» → «Normativa - Becas».
FOLDER_SEPARATOR = " - "


def folder_category_name(folders: Sequence[str]) -> str | None:
    """Nombre de la categoría de unas carpetas, de la más cercana a la raíz a la más
    profunda (`None` sin carpetas)."""
    parts = [" ".join(folder.split()) for folder in folders]
    name = FOLDER_SEPARATOR.join(part for part in parts if part)
    return name[:MAX_CATEGORY_LENGTH].rstrip(" -") or None


def _key(text: str) -> str:
    # Como en `_check_unique`: sin mayúsculas, acentos ni signos.
    return normalize(text) or text.casefold()


async def find_or_create_category(
    session: AsyncSession, chatbot_id: int, name: str
) -> tuple[Category, bool]:
    """La categoría que se llama así (o tiene ese alias) o, si no hay, una nueva; y si se ha
    creado. Hace `flush`, no `commit`."""
    wanted = _key(clean_name(name))
    categories = await session.scalars(select(Category).where(Category.chatbot_id == chatbot_id))
    for category in categories:
        if wanted in {_key(other) for other in [category.name, *(category.aliases or [])]}:
            return category, False
    return await create_category(session, chatbot_id, name), True


async def delete_if_empty(session: AsyncSession, category_ids: Iterable[int]) -> list[int]:
    """Borra las categorías sin documentos; devuelve las borradas."""
    deleted: list[int] = []
    for category_id in category_ids:
        used = await session.scalar(
            select(func.count(Document.id)).where(Document.category_id == category_id)
        )
        category = await session.get(Category, category_id)
        if category is not None and not used:
            await session.delete(category)
            deleted.append(category_id)
    return deleted
