"""Configuración y errores del almacenamiento S3 (#151), sin servidor: las respuestas de S3
se simulan con el `Stubber` de botocore. El contrato contra un servidor real está en
`test_files.py`."""

from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from botocore.exceptions import EndpointConnectionError, NoCredentialsError
from botocore.stub import Stubber
from pydantic import SecretStr, ValidationError

from app.core.config import Settings
from app.services.backends import build_file_store
from app.services.files import FileStoreError
from app.services.s3_store import S3FileStore

KEYS = {"s3_access_key": SecretStr("clave"), "s3_secret_key": SecretStr("secreto-largo")}


def s3_settings(tmp_path: Path, **changes: Any) -> Settings:
    values: dict[str, Any] = {
        "environment": "test",
        "data_dir": tmp_path,
        "file_store": "s3",
        "s3_endpoint_url": "http://s3.invalid:9000",
        **KEYS,
        **changes,
    }
    return Settings(**values)


@pytest.fixture
def store(tmp_path: Path) -> S3FileStore:
    built = build_file_store(s3_settings(tmp_path))
    assert isinstance(built, S3FileStore)
    return built


@pytest.fixture
def stub(store: S3FileStore) -> Iterator[Stubber]:
    with Stubber(store._client) as stubber:
        yield stubber
        stubber.assert_no_pending_responses()


def test_settings_of_the_s3_store(tmp_path: Path) -> None:
    store = build_file_store(s3_settings(tmp_path, s3_bucket="docs", s3_prefix="chatbot/"))

    assert isinstance(store, S3FileStore)
    assert (store.bucket, store.prefix) == ("docs", "chatbot/")
    assert store._client.meta.endpoint_url == "http://s3.invalid:9000"


@pytest.mark.parametrize(
    ("changes", "message"),
    [
        ({"s3_bucket": ""}, "CHATBOT_S3_BUCKET"),
        ({"s3_prefix": "/docs/"}, "CHATBOT_S3_PREFIX"),
        ({"s3_secret_key": None}, "CHATBOT_S3_ACCESS_KEY y CHATBOT_S3_SECRET_KEY"),
    ],
)
def test_invalid_s3_settings(tmp_path: Path, changes: dict[str, Any], message: str) -> None:
    with pytest.raises(ValidationError, match=message):
        s3_settings(tmp_path, **changes)


def test_example_keys_are_rejected_in_production(tmp_path: Path) -> None:
    with pytest.raises(ValidationError, match="CHATBOT_S3_SECRET_KEY"):
        s3_settings(
            tmp_path,
            environment="production",
            session_secret=SecretStr("x" * 32),
            s3_secret_key=SecretStr("rustfsadmin"),
        )


async def test_prepare_creates_the_missing_bucket(store: S3FileStore, stub: Stubber) -> None:
    stub.add_client_error("head_bucket", "404", http_status_code=404)
    stub.add_response("create_bucket", {}, {"Bucket": "chatbot-rag"})

    await store.prepare()


async def test_prepare_reports_bad_credentials(store: S3FileStore, stub: Stubber) -> None:
    stub.add_client_error("head_bucket", "AccessDenied", http_status_code=403)

    with pytest.raises(FileStoreError, match="credenciales o permisos no válidos"):
        await store.prepare()


async def test_missing_objects(store: S3FileStore, stub: Stubber) -> None:
    stub.add_client_error("head_object", "404", http_status_code=404)
    stub.add_client_error("get_object", "NoSuchKey", http_status_code=404)

    assert await store.stat("doc.md") is None
    with pytest.raises(FileNotFoundError):
        async for _ in store.iter_bytes("doc.md"):
            pass  # pragma: no cover


async def test_other_errors_are_store_errors(store: S3FileStore, stub: Stubber) -> None:
    stub.add_client_error("head_object", "InternalError", http_status_code=500)
    stub.add_client_error("delete_object", "NoSuchBucket", http_status_code=404)
    stub.add_client_error("list_objects_v2", "SlowDown", http_status_code=503)

    with pytest.raises(FileStoreError, match="consultar el original: InternalError"):
        await store.stat("doc.md")
    with pytest.raises(FileStoreError, match="no existe el bucket «chatbot-rag»"):
        await store.delete("doc.md")
    with pytest.raises(FileStoreError, match="listar los originales: SlowDown"):
        await store.list()


async def test_listing_skips_other_objects(store: S3FileStore, stub: Stubber) -> None:
    moment = datetime(2026, 12, 17, tzinfo=UTC)
    stub.add_response(
        "list_objects_v2",
        {
            "Contents": [
                {"Key": "documentos/b.pdf", "Size": 5, "LastModified": moment},
                {"Key": "documentos/otra/c.txt", "Size": 1, "LastModified": moment},
                {"Key": "documentos/a.md", "Size": 1, "LastModified": moment},
            ],
            "IsTruncated": False,
        },
        {"Bucket": "chatbot-rag", "Prefix": "documentos/"},
    )

    assert [file.key for file in await store.list()] == ["a.md", "b.pdf"]


def test_error_messages(store: S3FileStore) -> None:
    unreachable = store._error("leer", EndpointConnectionError(endpoint_url="http://s3"))
    no_keys = store._error("leer", NoCredentialsError())

    assert str(unreachable) == (
        "Almacenamiento S3: no se pudo leer: no se pudo conectar con http://s3.invalid:9000"
    )
    assert "CHATBOT_S3_ACCESS_KEY" in str(no_keys)
