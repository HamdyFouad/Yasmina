"""Branding API tests: public read, admin-only upload/reset and validation."""

from __future__ import annotations

import base64
from typing import Any

from fastapi.testclient import TestClient

from src.api.deps import get_audit_service, get_object_storage, get_session
from src.api.security import Role, create_access_token
from src.config import Settings
from src.main import create_app

PNG_BYTES = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII="
)
SVG_BYTES = (
    b'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 10 10">'
    b'<rect width="10" height="10" fill="#0f766e"/></svg>'
)


def make_settings(**overrides: Any) -> Settings:
    values: dict[str, Any] = {
        "_env_file": None,
        "database_url": None,
        "app_env": "test",
        "jwt_secret_key": "branding-api-jwt-secret-with-at-least-32-bytes",
        "api_admin_password": "test-admin-password",
    }
    values.update(overrides)
    return Settings(**values)


class FakeSession:
    async def get(self, *args: Any, **kwargs: Any) -> None:
        return None

    async def execute(self, *args: Any, **kwargs: Any) -> Any:
        raise RuntimeError("database unavailable in unit test")


class FakeStorage:
    def __init__(self) -> None:
        self.objects: dict[str, bytes] = {}
        self.content_types: dict[str, str] = {}

    async def put_bytes(self, object_name: str, data: bytes, content_type: str) -> str:
        self.objects[object_name] = data
        self.content_types[object_name] = content_type
        return object_name

    async def get_bytes(self, object_name: str) -> bytes:
        return self.objects[object_name]

    async def delete(self, object_name: str) -> None:
        self.objects.pop(object_name, None)


class FakeAudit:
    def __init__(self) -> None:
        self.events: list[dict[str, Any]] = []

    async def append(self, **kwargs: Any) -> None:
        self.events.append(kwargs)


def auth(settings: Settings, subject: str, roles: list[Role]) -> dict[str, str]:
    return {"Authorization": f"Bearer {create_access_token(settings, subject, roles)}"}


def make_client() -> tuple[TestClient, FakeStorage, FakeAudit, Settings]:
    settings = make_settings()
    storage = FakeStorage()
    audit = FakeAudit()
    app = create_app(settings, run_startup_checks=False)
    app.dependency_overrides[get_object_storage] = lambda: storage
    app.dependency_overrides[get_audit_service] = lambda: audit
    app.dependency_overrides[get_session] = lambda: FakeSession()
    return TestClient(app), storage, audit, settings


def test_public_branding_metadata_and_default_fallback() -> None:
    client, _, _, _ = make_client()
    with client:
        metadata = client.get("/api/v1/branding")
        logo = client.get("/api/v1/branding/logo")
    assert metadata.status_code == 200
    assert metadata.json() == {
        "brand_name": "Yasmina",
        "tagline": "By H & A",
        "has_custom_logo": False,
        "logo_url": None,
        "version": None,
        "filename": None,
        "content_type": None,
        "size": None,
        "updated_at": None,
    }
    assert logo.status_code == 404


def test_admin_uploads_replaces_and_resets_logo_with_audit() -> None:
    client, storage, audit, settings = make_client()
    admin = auth(settings, "admin-user", [Role.ADMIN])
    with client:
        uploaded = client.put(
            "/api/v1/branding/logo",
            headers=admin,
            files={"file": ("brand.png", PNG_BYTES, "image/png")},
        )
        assert uploaded.status_code == 200, uploaded.text
        payload = uploaded.json()
        assert payload["has_custom_logo"] is True
        assert payload["filename"] == "brand.png"
        assert payload["content_type"] == "image/png"
        assert payload["size"] == len(PNG_BYTES)
        assert payload["version"] is not None
        assert "branding/logo" not in str(payload).replace("/api/v1/branding/logo", "")

        metadata = client.get("/api/v1/branding")
        assert metadata.status_code == 200
        assert metadata.json()["has_custom_logo"] is True
        assert metadata.json()["version"] == payload["version"]

        logo = client.get("/api/v1/branding/logo")
        assert logo.status_code == 200
        assert logo.content == PNG_BYTES
        assert logo.headers["content-type"] == "image/png"
        assert logo.headers["x-content-type-options"] == "nosniff"
        assert logo.headers["etag"] == f'"{payload["version"]}"'

        replaced = client.put(
            "/api/v1/branding/logo",
            headers=admin,
            files={"file": ("brand.svg", SVG_BYTES, "image/svg+xml")},
        )
        assert replaced.status_code == 200, replaced.text
        assert replaced.json()["content_type"] == "image/svg+xml"
        assert replaced.json()["version"] != payload["version"]

        rejected = client.put(
            "/api/v1/branding/logo",
            headers=admin,
            files={
                "file": (
                    "evil.svg",
                    b'<svg xmlns="http://www.w3.org/2000/svg"><script>alert(1)</script></svg>',
                    "image/svg+xml",
                )
            },
        )
        assert rejected.status_code == 422
        assert "script" in rejected.json()["detail"].lower()
        assert client.get("/api/v1/branding/logo").content == SVG_BYTES

        reset = client.delete("/api/v1/branding/logo", headers=admin)
        assert reset.status_code == 200
        assert reset.json()["has_custom_logo"] is False
        assert client.get("/api/v1/branding/logo").status_code == 404
        assert client.get("/api/v1/branding").json()["has_custom_logo"] is False

    event_types = [event["event_type"].value for event in audit.events]
    assert event_types == [
        "SYSTEM_BRANDING_LOGO_UPDATED",
        "SYSTEM_BRANDING_LOGO_UPDATED",
        "SYSTEM_BRANDING_LOGO_RESET",
    ]
    assert audit.events[0]["payload"]["filename"] == "brand.png"
    assert "sha256_prefix" in audit.events[0]["payload"]
    assert "data" not in audit.events[0]["payload"]


def test_logo_upload_requires_admin_and_validates_type_size() -> None:
    client, storage, audit, settings = make_client()
    sales = auth(settings, "sales-user", [Role.SALES])
    viewer = auth(settings, "viewer-user", [Role.VIEWER])
    admin = auth(settings, "admin-user", [Role.ADMIN])
    with client:
        assert client.get("/api/v1/branding").status_code == 200
        assert client.get("/api/v1/branding/logo").status_code == 404
        for headers in (sales, viewer):
            forbidden = client.put(
                "/api/v1/branding/logo",
                headers=headers,
                files={"file": ("brand.png", PNG_BYTES, "image/png")},
            )
            assert forbidden.status_code == 403
            assert client.delete("/api/v1/branding/logo", headers=headers).status_code == 403

        unsupported = client.put(
            "/api/v1/branding/logo",
            headers=admin,
            files={"file": ("script.exe", b"MZ", "application/octet-stream")},
        )
        assert unsupported.status_code == 422
        assert "PNG, JPG, WebP or SVG" in unsupported.json()["detail"]

        oversized = client.put(
            "/api/v1/branding/logo",
            headers=admin,
            files={"file": ("huge.png", b"\x89PNG\r\n\x1a\n" + b"x" * (2 * 1024 * 1024), "image/png")},
        )
        assert oversized.status_code == 413
        assert "2 MB" in oversized.json()["detail"]

        mismatch = client.put(
            "/api/v1/branding/logo",
            headers=admin,
            files={"file": ("brand.jpg", PNG_BYTES, "image/jpeg")},
        )
        assert mismatch.status_code == 422
        assert "does not match" in mismatch.json()["detail"]
    assert storage.objects == {}
    assert audit.events == []


def test_persisted_logo_survives_a_new_app_instance() -> None:
    storage = FakeStorage()
    audit = FakeAudit()
    settings = make_settings()
    admin = auth(settings, "admin-user", [Role.ADMIN])

    first_app = create_app(settings, run_startup_checks=False)
    first_app.dependency_overrides[get_object_storage] = lambda: storage
    first_app.dependency_overrides[get_audit_service] = lambda: audit
    with TestClient(first_app) as client:
        response = client.put(
            "/api/v1/branding/logo",
            headers=admin,
            files={"file": ("brand.png", PNG_BYTES, "image/png")},
        )
        assert response.status_code == 200
        version = response.json()["version"]

    second_app = create_app(settings, run_startup_checks=False)
    second_app.dependency_overrides[get_object_storage] = lambda: storage
    second_app.dependency_overrides[get_audit_service] = lambda: audit
    with TestClient(second_app) as client:
        metadata = client.get("/api/v1/branding")
        logo = client.get("/api/v1/branding/logo")
    assert metadata.status_code == 200
    assert metadata.json()["has_custom_logo"] is True
    assert metadata.json()["version"] == version
    assert logo.status_code == 200
    assert logo.content == PNG_BYTES


def test_system_info_does_not_expose_branding_or_storage_secrets() -> None:
    settings = make_settings(
        minio_access_key="branding-minio-key-secret",
        minio_secret_key="branding-minio-secret-value",
    )
    storage = FakeStorage()
    audit = FakeAudit()
    admin = auth(settings, "admin-user", [Role.ADMIN])
    app = create_app(settings, run_startup_checks=False)
    app.dependency_overrides[get_object_storage] = lambda: storage
    app.dependency_overrides[get_audit_service] = lambda: audit
    app.dependency_overrides[get_session] = lambda: FakeSession()
    with TestClient(app) as client:
        client.put(
            "/api/v1/branding/logo",
            headers=admin,
            files={"file": ("brand.png", PNG_BYTES, "image/png")},
        )
        branding_response = client.get("/api/v1/branding")
        info_response = client.get("/api/v1/ops/system-info", headers=admin)
    assert branding_response.status_code == 200
    assert "branding-minio" not in branding_response.text
    assert "branding-minio" not in info_response.text
