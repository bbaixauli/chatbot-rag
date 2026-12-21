"""Historial, exportación e importación de la configuración (#165)."""

import base64
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from httpx import AsyncClient
from pydantic import SecretStr
from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncEngine

from app.core.config import Settings
from app.core.runtime_config import GROUPS
from app.db.base import Base
from app.db.models import AppSetting, ConfigVersion
from app.db.session import build_engine, build_sessionmaker
from app.services import runtime_config
from app.services.runtime_config import ConfigStore

ADMIN = {"username": "admin", "password": "secreto"}
URL = "/api/v1/admin/config"
PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 32


@pytest.fixture
def settings(settings: Settings) -> Settings:
    settings.admin_password = SecretStr("secreto")
    return settings


@pytest.fixture
async def admin(client: AsyncClient) -> AsyncClient:
    assert (await client.post("/api/v1/admin/session", json=ADMIN)).status_code == 200
    return client


async def _exported(admin: AsyncClient, **params: Any) -> dict[str, Any]:
    response = await admin.get(f"{URL}/export", params=params)
    assert response.status_code == 200, response.text
    data: dict[str, Any] = response.json()
    return data


async def _new_store(tmp_path: Path) -> tuple[ConfigStore, AsyncEngine]:
    """Almacén sobre una BD nueva (devuelve también el motor para cerrarlo)."""
    values: dict[str, Any] = {
        "environment": "test",
        "data_dir": tmp_path,
        "llm_provider": "fake",
        "embedding_provider": "fake",
        "session_secret": "clave-de-sesion-de-pruebas",
    }
    settings = Settings(**values)
    engine = build_engine(settings.resolved_database_url)
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    return ConfigStore(build_sessionmaker(engine), settings), engine


# --- Historial ---


async def test_history_requires_admin(client: AsyncClient) -> None:
    assert (await client.get(f"{URL}/llm/history")).status_code == 401
    assert (await client.get(f"{URL}/export")).status_code == 401
    assert (await client.post(f"{URL}/import/preview", json={})).status_code == 401


async def test_each_save_adds_a_version_without_secrets(admin: AsyncClient) -> None:
    await admin.put(f"{URL}/llm", json={"model": "modelo-1", "api_key": "sk-secreta"})
    await admin.put(f"{URL}/llm", json={"model": "modelo-2"})
    # Sin cambios no hay versión nueva.
    await admin.put(f"{URL}/llm", json={"model": "modelo-2"})

    response = await admin.get(f"{URL}/llm/history")

    assert response.status_code == 200
    versions = response.json()
    # La más reciente primero; la última es la copiada de las variables al arrancar.
    assert [v["values"]["model"] for v in versions[:2]] == ["modelo-2", "modelo-1"]
    assert [v["created_by"] for v in versions[:2]] == ["admin", "admin"]
    assert versions[-1]["created_by"] == "env"
    assert len(versions) == 3
    assert "api_key" not in versions[0]["values"]
    # Con zona horaria aunque SQLite la pierda (el navegador la tomaría como hora local).
    assert versions[0]["created_at"].endswith(("Z", "+00:00"))
    assert "sk-secreta" not in response.text


async def test_restore_keeps_current_secrets(app: FastAPI, admin: AsyncClient) -> None:
    await admin.put(f"{URL}/llm", json={"model": "modelo-1", "temperature": 0.5})
    first = (await admin.get(f"{URL}/llm/history")).json()[0]
    await admin.put(f"{URL}/llm", json={"model": "modelo-2", "api_key": "sk-nueva"})

    response = await admin.post(f"{URL}/llm/history/{first['id']}/restore")

    assert response.status_code == 200, response.text
    current = app.state.config.current.llm
    assert (current.model, current.temperature) == ("modelo-1", 0.5)
    assert current.api_key == SecretStr("sk-nueva")
    # Restaurar es un cambio más.
    latest = (await admin.get(f"{URL}/llm/history")).json()[0]
    assert latest["values"]["model"] == "modelo-1"
    assert latest["id"] > first["id"]


async def test_restore_unknown_or_foreign_version(admin: AsyncClient) -> None:
    llm = (await admin.get(f"{URL}/llm/history")).json()[0]
    assert (await admin.post(f"{URL}/rag/history/{llm['id']}/restore")).status_code == 404
    assert (await admin.post(f"{URL}/llm/history/999999/restore")).status_code == 404
    assert (await admin.get(f"{URL}/nada/history")).status_code == 404


async def test_restore_applies_the_same_validations(app: FastAPI, admin: AsyncClient) -> None:
    async with app.state.config._sessionmaker() as session:
        version = ConfigVersion(group="rag", value={"top_k": 500}, created_by="admin")
        session.add(version)
        await session.commit()
        version_id = version.id

    response = await admin.post(f"{URL}/rag/history/{version_id}/restore")

    assert response.status_code == 422
    assert "top_k" in response.json()["detail"]


async def test_history_keeps_the_latest_versions(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(runtime_config, "CONFIG_HISTORY_MAX", 3)
    store, engine = await _new_store(tmp_path)
    try:
        await store.load(seed=True)
        for temperature in (0.1, 0.2, 0.3, 0.4):
            group = store.current.llm.model_copy(update={"temperature": temperature})
            await store.save("llm", group, "admin")

        versions = await store.history("llm")

        assert [v.value["temperature"] for v in versions] == [0.4, 0.3, 0.2]
        async with store._sessionmaker() as session:
            # Los demás grupos conservan su versión inicial.
            count = await session.scalar(select(func.count()).select_from(ConfigVersion))
            assert count == 3 + len(GROUPS) - 1
    finally:
        await engine.dispose()


async def test_groups_saved_before_the_history_get_a_first_version(tmp_path: Path) -> None:
    store, engine = await _new_store(tmp_path)
    try:
        await store.load(seed=True)
        # Como una instalación anterior al historial: grupos guardados y sin versiones.
        async with store._sessionmaker() as session:
            row = await session.get(AppSetting, "config.llm")
            assert row is not None
            row.value = {**row.value, "model": "guardado"}
            row.updated_by = "ana"
            await session.execute(delete(ConfigVersion))
            await session.commit()

        await store.load(seed=True)
        await store.load(seed=True)  # no se repite

        [version] = await store.history("llm")
        assert (version.value["model"], version.created_by) == ("guardado", "ana")
    finally:
        await engine.dispose()


# --- Exportar ---


async def test_export_without_secrets(admin: AsyncClient) -> None:
    await admin.put(f"{URL}/llm", json={"model": "modelo-exportado", "api_key": "sk-secreta"})
    await admin.put("/api/v1/admin/appearance", json={"app_name": "Asistente"})
    await admin.put("/api/v1/admin/appearance/logo", files={"file": ("logo.png", PNG, "image/png")})

    response = await admin.get(f"{URL}/export")

    assert response.status_code == 200
    assert "attachment" in response.headers["content-disposition"]
    assert "sk-secreta" not in response.text
    data = response.json()
    assert data["format"] == "chatbot-rag-config"
    assert data["exported_by"] == "admin"
    assert set(data["groups"]) == set(GROUPS)
    assert data["groups"]["llm"]["model"] == "modelo-exportado"
    assert "api_key" not in data["groups"]["llm"]
    assert data["appearance"]["app_name"] == "Asistente"
    assert base64.b64decode(data["logo"]["data"]) == PNG

    bare = await _exported(admin, appearance=False, logo=False)
    assert "appearance" not in bare
    assert "logo" not in bare


# --- Importar ---


async def test_preview_shows_differences(admin: AsyncClient) -> None:
    file = await _exported(admin)
    file["groups"]["llm"]["model"] = "otro-modelo"
    file["groups"]["llm"]["api_key"] = "sk-a-mano"
    file["groups"]["llm"]["retirado"] = 1
    file["groups"]["embeddings"]["model"] = "otros-embeddings"
    file["groups"]["rag"]["top_k"] = 500
    file["groups"]["futuro"] = {}
    file["appearance"]["app_name"] = "Importada"
    file["appearance"]["colors"]["marca"] = "#112233"
    file["logo"] = {"content_type": "image/png", "data": base64.b64encode(PNG).decode()}

    response = await admin.post(f"{URL}/import/preview", json=file)

    assert response.status_code == 200, response.text
    preview = response.json()
    llm = preview["groups"]["llm"]
    assert [c["field"] for c in llm["changes"]] == ["model"]
    assert llm["changes"][0]["new"] == "otro-modelo"
    assert llm["ignored"] == ["api_key", "retirado"]
    assert llm["requires_reindex"] is False
    assert preview["groups"]["embeddings"]["requires_reindex"] is True
    assert "top_k" in preview["groups"]["rag"]["error"]
    assert preview["groups"]["chat"]["changes"] == []
    assert preview["unknown_groups"] == ["futuro"]
    assert {c["field"] for c in preview["appearance"]["changes"]} == {"app_name", "colors.marca"}
    assert preview["logo"] == "added"


async def test_preview_rejects_other_files(admin: AsyncClient) -> None:
    assert (await admin.post(f"{URL}/import/preview", json={"groups": {}})).status_code == 422
    other = {"format": "chatbot-rag-config", "format_version": 99}
    assert (await admin.post(f"{URL}/import/preview", json=other)).status_code == 422


async def test_import_applies_chosen_groups(app: FastAPI, admin: AsyncClient) -> None:
    await admin.put(f"{URL}/llm", json={"api_key": "sk-actual"})
    file = await _exported(admin)
    file["groups"]["llm"]["model"] = "importado"
    file["groups"]["llm"]["api_key"] = "sk-del-fichero"
    file["groups"]["chat"]["max_message_length"] = 1234
    file["groups"]["rag"]["top_k"] = 500
    file["appearance"]["app_name"] = "Importada"
    file["logo"] = {"content_type": "image/png", "data": base64.b64encode(PNG).decode()}

    response = await admin.post(
        f"{URL}/import",
        json={"file": file, "groups": ["llm", "rag"], "appearance": True, "logo": True},
    )

    assert response.status_code == 200, response.text
    result = response.json()
    assert result["groups"]["llm"]["ok"] is True
    assert result["groups"]["rag"]["ok"] is False
    assert "top_k" in result["groups"]["rag"]["detail"]
    assert set(result["groups"]) == {"llm", "rag"}
    current = app.state.config.current
    assert current.llm.model == "importado"
    # Los secretos del fichero se ignoran: se conserva el actual.
    assert current.llm.api_key == SecretStr("sk-actual")
    # No elegido: no cambia.
    assert current.chat.max_message_length != 1234
    assert result["appearance"]["ok"] is True
    assert result["logo"]["ok"] is True
    assert (await admin.get("/api/v1/appearance")).json()["app_name"] == "Importada"
    assert (await admin.get("/api/v1/appearance/logo")).content == PNG
    # Cada grupo importado queda en el historial.
    latest = (await admin.get(f"{URL}/llm/history")).json()[0]
    assert latest["values"]["model"] == "importado"


async def test_import_removes_the_logo_when_the_file_has_none(admin: AsyncClient) -> None:
    await admin.put("/api/v1/admin/appearance/logo", files={"file": ("logo.png", PNG, "image/png")})
    file = await _exported(admin)
    file["logo"] = None

    preview = (await admin.post(f"{URL}/import/preview", json=file)).json()
    response = await admin.post(f"{URL}/import", json={"file": file, "logo": True})

    assert preview["logo"] == "removed"
    assert response.json()["logo"]["ok"] is True
    assert (await admin.get("/api/v1/appearance/logo")).status_code == 404


async def test_import_reports_invalid_logo_and_missing_parts(admin: AsyncClient) -> None:
    file = await _exported(admin, appearance=False, logo=False)
    missing = await admin.post(f"{URL}/import", json={"file": file, "groups": ["nada"]})
    assert missing.status_code == 422
    no_appearance = await admin.post(f"{URL}/import", json={"file": file, "appearance": True})
    assert no_appearance.status_code == 422
    no_logo = await admin.post(f"{URL}/import", json={"file": file, "logo": True})
    assert no_logo.status_code == 422

    file["logo"] = {"content_type": "image/png", "data": "no es base64!"}
    preview = (await admin.post(f"{URL}/import/preview", json=file)).json()
    assert "base64" in preview["logo_error"]
    result = (await admin.post(f"{URL}/import", json={"file": file, "logo": True})).json()
    assert result["logo"]["ok"] is False


async def test_import_keeps_the_users_safeguards(admin: AsyncClient, settings: Settings) -> None:
    file = await _exported(admin)
    file["groups"]["users"]["auth_mode"] = "ldap"
    file["groups"]["users"]["ldap_url"] = "ldap://127.0.0.1:1"

    result = (await admin.post(f"{URL}/import", json={"file": file, "groups": ["users"]})).json()

    assert result["groups"]["users"]["ok"] is False
