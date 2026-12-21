"""Historial, exportación e importación de la configuración (#165).

- `GET /admin/config/{grupo}/history`: versiones guardadas del grupo (sin secretos), de la
  más reciente a la más antigua.
- `POST /admin/config/{grupo}/history/{id}/restore`: vuelve a esa versión. Se guarda como un
  cambio más, con las mismas validaciones y avisos; los secretos actuales se conservan.
- `GET /admin/config/export`: fichero JSON con todos los grupos sin secretos y, si se pide, la
  apariencia y el logo.
- `POST /admin/config/import/preview`: diferencias de un fichero con la configuración actual,
  sin aplicar nada.
- `POST /admin/config/import`: aplica los grupos elegidos (y la apariencia y el logo) uno a
  uno; el resultado de cada uno indica si se guardó o por qué no.

Los secretos nunca salen en el fichero, y si alguien los añade a mano se ignoran: al importar
se conservan los actuales.
"""

import base64
import binascii
import logging
from dataclasses import asdict
from datetime import datetime
from typing import Any, Literal

from fastapi import APIRouter, HTTPException, Request, Response, status
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from app.api.config import (
    SaveOut,
    apply_change,
    candidate_for,
    changed_fields,
    group_class,
    store_of,
)
from app.api.deps import DbSession, SettingsDep
from app.core.auth import AdminDep
from app.core.runtime_config import GROUPS
from app.db.models import ConfigVersion, utcnow
from app.services.appearance import (
    AppearanceError,
    AppearanceRepository,
    Logo,
    validate,
    validate_logo,
)
from app.services.runtime_config import as_utc, public_values

router = APIRouter(prefix="/admin/config", tags=["admin"])
logger = logging.getLogger(__name__)

FORMAT = "chatbot-rag-config"
FORMAT_VERSION = 1


# --- Historial ---


class VersionOut(BaseModel):
    id: int
    created_by: str
    created_at: datetime
    values: dict[str, Any]


def _version_out(version: ConfigVersion) -> VersionOut:
    return VersionOut(
        id=version.id,
        created_by=version.created_by,
        created_at=as_utc(version.created_at),
        values=version.value,
    )


@router.get("/{group}/history", response_model=list[VersionOut])
async def list_history(group: str, _: AdminDep, request: Request) -> list[VersionOut]:
    group_class(group)
    return [_version_out(version) for version in await store_of(request).history(group)]


@router.post("/{group}/history/{version_id}/restore", response_model=SaveOut)
async def restore_version(
    group: str, version_id: int, admin: AdminDep, request: Request, settings: SettingsDep
) -> SaveOut:
    group_class(group)
    version = await store_of(request).version(group, version_id)
    if version is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Versión no encontrada")
    values, _ignored = _importable(group, version.value)
    result = await apply_change(group, values, admin.username, request, settings)
    logger.info(
        "Configuración «%s» restaurada a la versión %s",
        group,
        version_id,
        extra={"user_id": admin.username},
    )
    return result


# --- Fichero de configuración ---


class LogoFile(BaseModel):
    content_type: str
    data: str = Field(description="Contenido en base64")


class ConfigFile(BaseModel):
    format: Literal["chatbot-rag-config"]
    format_version: int = Field(ge=1, le=FORMAT_VERSION)
    exported_at: datetime | None = None
    exported_by: str | None = None
    groups: dict[str, dict[str, Any]] = {}
    # Ausente: el fichero no la incluye. En el logo, `null` indica que no había logo.
    appearance: dict[str, Any] | None = None
    logo: LogoFile | None = None


def _importable(group: str, raw: dict[str, Any]) -> tuple[dict[str, Any], list[str]]:
    """Campos de un grupo que se pueden aplicar y los que se ignoran (secretos o
    desconocidos)."""
    cls = group_class(group)
    values: dict[str, Any] = {}
    ignored: list[str] = []
    for field, value in raw.items():
        if field in cls.model_fields and field not in cls.SECRET_FIELDS:
            values[field] = value
        else:
            ignored.append(field)
    return values, sorted(ignored)


def _logo_json(logo: Logo | None) -> dict[str, str] | None:
    if logo is None:
        return None
    return {"content_type": logo.content_type, "data": base64.b64encode(logo.data).decode()}


def _logo_of(file: ConfigFile) -> Logo | None:
    if file.logo is None:
        return None
    try:
        data = base64.b64decode(file.logo.data, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise AppearanceError("El logo del fichero no está en base64") from exc
    return validate_logo(file.logo.content_type, data)


@router.get("/export")
async def export_config(
    admin: AdminDep, request: Request, db: DbSession, appearance: bool = True, logo: bool = True
) -> Response:
    """Fichero con la configuración, para importarlo en otra instalación."""
    store = store_of(request)
    now = utcnow()
    content: dict[str, Any] = {
        "format": FORMAT,
        "format_version": FORMAT_VERSION,
        "exported_at": now.isoformat(),
        "exported_by": admin.username,
        "groups": {name: public_values(store.current.group(name)) for name in GROUPS},
    }
    repo = AppearanceRepository(db)
    if appearance:
        content["appearance"] = asdict(await repo.get())
    if logo:
        content["logo"] = _logo_json(await repo.get_logo())
    filename = f"configuracion-{now:%Y%m%d-%H%M}.json"
    logger.info("Configuración exportada", extra={"user_id": admin.username})
    return JSONResponse(
        content, headers={"Content-Disposition": f'attachment; filename="{filename}"'}
    )


# --- Importación ---


class FieldChange(BaseModel):
    field: str
    current: Any
    new: Any


class GroupPreview(BaseModel):
    changes: list[FieldChange] = []
    # Campos del fichero que no se aplican (secretos o que esta versión no conoce).
    ignored: list[str] = []
    requires_reindex: bool = False
    # Valores no válidos: el grupo no se puede importar.
    error: str | None = None


class PreviewOut(BaseModel):
    groups: dict[str, GroupPreview]
    unknown_groups: list[str]
    # None: el fichero no incluye la apariencia (o el logo).
    appearance: GroupPreview | None
    logo: Literal["unchanged", "changed", "removed", "added"] | None
    logo_error: str | None = None


class ImportIn(BaseModel):
    file: ConfigFile
    groups: list[str] = []
    appearance: bool = False
    logo: bool = False


class ItemResult(BaseModel):
    ok: bool
    detail: str = ""
    warnings: list[str] = []
    requires_reindex: bool = False


class ImportOut(BaseModel):
    groups: dict[str, ItemResult]
    appearance: ItemResult | None = None
    logo: ItemResult | None = None


def _flatten(values: dict[str, Any], prefix: str = "") -> dict[str, Any]:
    """Un nivel de anidamiento (colores, pie): una línea por valor en las diferencias."""
    flat: dict[str, Any] = {}
    for key, value in values.items():
        if isinstance(value, dict) and not prefix:
            flat.update(_flatten(value, f"{key}."))
        else:
            flat[f"{prefix}{key}"] = value
    return flat


def _diff(current: dict[str, Any], new: dict[str, Any]) -> list[FieldChange]:
    old, updated = _flatten(current), _flatten(new)
    return [
        FieldChange(field=key, current=old.get(key), new=updated.get(key))
        for key in dict.fromkeys([*old, *updated])
        if old.get(key) != updated.get(key)
    ]


def _group_preview(
    name: str, raw: dict[str, Any], request: Request, settings: SettingsDep
) -> GroupPreview:
    store = store_of(request)
    values, ignored = _importable(name, raw)
    try:
        candidate = candidate_for(name, store, settings, values)
    except HTTPException as exc:
        return GroupPreview(ignored=ignored, error=str(exc.detail))
    current = store.current.group(name)
    changed = changed_fields(current, candidate)
    old, new = public_values(current), public_values(candidate)
    return GroupPreview(
        changes=[FieldChange(field=f, current=old[f], new=new[f]) for f in changed],
        ignored=ignored,
        requires_reindex=any(field in candidate.REINDEX_FIELDS for field in changed),
    )


@router.post("/import/preview", response_model=PreviewOut)
async def preview_import(
    file: ConfigFile, _: AdminDep, request: Request, settings: SettingsDep, db: DbSession
) -> PreviewOut:
    groups = {
        name: _group_preview(name, file.groups[name], request, settings)
        for name in GROUPS
        if name in file.groups
    }
    repo = AppearanceRepository(db)
    appearance = None
    if file.appearance is not None:
        try:
            new = asdict(validate(file.appearance))
            appearance = GroupPreview(changes=_diff(asdict(await repo.get()), new))
        except AppearanceError as exc:
            appearance = GroupPreview(error=str(exc))
    logo: Literal["unchanged", "changed", "removed", "added"] | None = None
    logo_error = None
    if "logo" in file.model_fields_set:
        current_logo = await repo.get_logo()
        try:
            new_logo = _logo_of(file)
        except AppearanceError as exc:
            new_logo, logo_error = None, str(exc)
        if logo_error is None:
            if new_logo is None:
                logo = "unchanged" if current_logo is None else "removed"
            elif current_logo is None:
                logo = "added"
            else:
                logo = "unchanged" if current_logo == new_logo else "changed"
    return PreviewOut(
        groups=groups,
        unknown_groups=sorted(set(file.groups) - set(GROUPS)),
        appearance=appearance,
        logo=logo,
        logo_error=logo_error,
    )


@router.post("/import", response_model=ImportOut)
async def import_config(
    body: ImportIn, admin: AdminDep, request: Request, settings: SettingsDep, db: DbSession
) -> ImportOut:
    """Aplica los grupos elegidos del fichero, cada uno como si se guardara a mano."""
    file = body.file
    missing = sorted(name for name in body.groups if name not in file.groups or name not in GROUPS)
    if missing:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            f"El fichero no incluye estos grupos: {', '.join(missing)}",
        )
    if body.appearance and file.appearance is None:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT, "El fichero no incluye la apariencia"
        )
    if body.logo and "logo" not in file.model_fields_set:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "El fichero no incluye el logo")
    results: dict[str, ItemResult] = {}
    for name in GROUPS:
        if name not in body.groups:
            continue
        values, _ignored = _importable(name, file.groups[name])
        try:
            saved = await apply_change(name, values, admin.username, request, settings)
        except HTTPException as exc:
            results[name] = ItemResult(ok=False, detail=str(exc.detail))
            continue
        results[name] = ItemResult(
            ok=True, warnings=saved.warnings, requires_reindex=saved.requires_reindex
        )
    out = ImportOut(groups=results)
    repo = AppearanceRepository(db)
    if body.appearance and file.appearance is not None:
        try:
            await repo.save(validate(file.appearance), admin.username)
            await db.commit()
            out.appearance = ItemResult(ok=True)
        except AppearanceError as exc:
            out.appearance = ItemResult(ok=False, detail=str(exc))
    if body.logo:
        try:
            logo = _logo_of(file)
            if logo is None:
                await repo.delete_logo()
            else:
                await repo.save_logo(logo, admin.username)
            await db.commit()
            out.logo = ItemResult(ok=True)
        except AppearanceError as exc:
            out.logo = ItemResult(ok=False, detail=str(exc))
    logger.info(
        "Configuración importada: %s",
        ", ".join(
            [name for name, result in results.items() if result.ok]
            + (["apariencia"] if out.appearance and out.appearance.ok else [])
            + (["logo"] if out.logo and out.logo.ok else [])
        )
        or "nada",
        extra={"user_id": admin.username},
    )
    return out
