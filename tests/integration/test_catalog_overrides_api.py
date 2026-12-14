"""Admin catalogue override API tests with an injected repository."""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime
from decimal import Decimal
from io import BytesIO
from typing import Any
from uuid import uuid4

from fastapi.testclient import TestClient
from openpyxl import Workbook

from src.api.deps import get_audit_service, get_catalog_repository, get_session
from src.api.security import Role, create_access_token
from src.config import Settings
from src.main import create_app
from src.models.enums import GloveSize
from src.repositories.catalog_repository import (
    MERGEABLE_FIELDS,
    CatalogArticleView,
    CatalogOverrideView,
    CatalogSeedItem,
    CatalogSeedResult,
)


class FakeSession:
    async def get(self, model: Any, key: Any) -> None:
        return None


class FakeAudit:
    def __init__(self) -> None:
        self.events: list[dict[str, Any]] = []

    async def append(self, **kwargs: Any) -> None:
        self.events.append(kwargs)


class FakeCatalogRepository:
    def __init__(self) -> None:
        now = datetime(2026, 1, 15, 9, 0, tzinfo=UTC)
        self.view = CatalogOverrideView(
            id=uuid4(),
            supplier_id=uuid4(),
            supplier_name="BayerClean",
            article_number="ART-100",
            description="Nitrilhandschuhe blau Gr. M",
            material=None,
            color=None,
            glove_size=GloveSize.M,
            unit=None,
            unit_price_net=None,
            pack_size=None,
            manual_overrides=("description",),
            updated_at=now,
        )
        self.list_calls: list[dict[str, Any]] = []
        self.list_article_calls: list[dict[str, Any]] = []
        self.set_calls: list[tuple[tuple[str, ...], str]] = []
        self.clear_calls: list[tuple[str, ...] | None] = []
        self.created_items: list[CatalogSeedItem] = []
        self.seed_calls: list[tuple[list[CatalogSeedItem], dict[str, Any]]] = []
        self.article_view = CatalogArticleView(
            id=uuid4(),
            supplier_id=self.view.supplier_id,
            supplier_name="BayerClean",
            article_number="ART-100",
            description="Nitrilhandschuhe blau Gr. M",
            material=None,
            color=None,
            glove_size=GloveSize.M,
            unit=None,
            unit_price_net=Decimal("10.5000"),
            pack_size=100,
            attributes={"country": "DE"},
            manual_overrides=("description",),
            embedding_model="hashing-1024",
            has_embedding=True,
            last_imported_at=now,
            updated_at=now,
        )

    async def list_manual_overrides(self, **kwargs: Any) -> tuple[list[CatalogOverrideView], int]:
        self.list_calls.append(kwargs)
        return [self.view], 1

    async def list_articles(self, **kwargs: Any) -> tuple[list[CatalogArticleView], int]:
        self.list_article_calls.append(kwargs)
        return [self.article_view], 1

    async def create_article(self, item: CatalogSeedItem) -> CatalogArticleView:
        self.created_items.append(item)
        return replace(
            self.article_view,
            supplier_name=item.supplier_name,
            article_number=item.article_number,
            description=item.description,
            unit_price_net=item.unit_price_net,
            pack_size=item.pack_size,
            manual_overrides=(),
            embedding_model=item.embedding_model,
            has_embedding=item.embedding is not None,
        )

    async def seed(
        self,
        items: list[CatalogSeedItem],
        **kwargs: Any,
    ) -> CatalogSeedResult:
        self.seed_calls.append((items, kwargs))
        return CatalogSeedResult(
            suppliers=len({item.supplier_name for item in items}),
            created=len(items),
            updated=0,
        )

    async def get_by_supplier_article(
        self, supplier_name: str, article_number: str
    ) -> CatalogOverrideView | None:
        if supplier_name == self.view.supplier_name and article_number == self.view.article_number:
            return self.view
        return None

    async def set_manual_overrides(
        self,
        article_id: Any,
        fields: list[str],
        *,
        mode: str = "add",
    ) -> tuple[str, ...]:
        unknown = [field for field in fields if field not in MERGEABLE_FIELDS]
        if unknown:
            raise ValueError(f"unknown catalogue field(s): {', '.join(sorted(unknown))}")
        self.set_calls.append((tuple(fields), mode))
        if mode == "replace":
            overrides = tuple(fields)
        else:
            overrides = tuple(dict.fromkeys((*self.view.manual_overrides, *fields)))
        self.view = replace(self.view, manual_overrides=overrides)
        return overrides

    async def clear_manual_overrides(
        self,
        article_id: Any,
        fields: list[str] | None = None,
    ) -> tuple[str, ...]:
        self.clear_calls.append(None if fields is None else tuple(fields))
        overrides: tuple[str, ...] = ()
        if fields is not None:
            overrides = tuple(item for item in self.view.manual_overrides if item not in fields)
        self.view = replace(self.view, manual_overrides=overrides)
        return overrides


def make_settings() -> Settings:
    return Settings(
        _env_file=None,
        database_url=None,
        app_env="test",
        jwt_secret_key="catalog-overrides-jwt-secret-32-bytes",
        api_admin_password="test-admin-password",
    )


def make_client() -> tuple[TestClient, FakeCatalogRepository, Settings]:
    settings = make_settings()
    repository = FakeCatalogRepository()
    audit = FakeAudit()
    app = create_app(settings, run_startup_checks=False)
    app.dependency_overrides[get_session] = lambda: FakeSession()
    app.dependency_overrides[get_catalog_repository] = lambda: repository
    app.dependency_overrides[get_audit_service] = lambda: audit
    app.state.test_audit = audit
    return TestClient(app), repository, settings


def auth(settings: Settings, role: Role) -> dict[str, str]:
    return {"Authorization": f"Bearer {create_access_token(settings, 'admin-user', [role])}"}


def test_admin_lists_overrides_with_filters() -> None:
    client, repository, settings = make_client()
    with client:
        response = client.get(
            "/api/v1/admin/catalog/overrides",
            params={"supplier": "Bayer", "article_number": "ART-", "limit": 10, "offset": 0},
            headers=auth(settings, Role.ADMIN),
        )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["count"] == 1
    assert body["overrides"][0]["manual_overrides"] == ["description"]
    assert repository.list_calls[0]["supplier"] == "Bayer"


def test_non_admin_cannot_read_or_change_overrides() -> None:
    client, _, settings = make_client()
    with client:
        read = client.get(
            "/api/v1/admin/catalog/overrides",
            headers=auth(settings, Role.SALES),
        )
        write = client.post(
            "/api/v1/admin/catalog/overrides",
            json={
                "supplier_name": "BayerClean",
                "article_number": "ART-100",
                "fields": ["description"],
            },
            headers=auth(settings, Role.SALES),
        )
        articles = client.get(
            "/api/v1/admin/catalog/articles",
            headers=auth(settings, Role.SALES),
        )
        create = client.post(
            "/api/v1/admin/catalog/articles",
            json={
                "supplier_name": "BayerClean",
                "article_number": "ART-200",
                "description": "New article",
            },
            headers=auth(settings, Role.SALES),
        )

    assert read.status_code == 403
    assert write.status_code == 403
    assert articles.status_code == 403
    assert create.status_code == 403


def test_admin_pins_and_clears_overrides() -> None:
    client, repository, settings = make_client()
    with client:
        pinned = client.post(
            "/api/v1/admin/catalog/overrides",
            json={
                "supplier_name": "BayerClean",
                "article_number": "ART-100",
                "fields": ["unit_price_net"],
                "mode": "add",
            },
            headers=auth(settings, Role.ADMIN),
        )
        replaced = client.post(
            "/api/v1/admin/catalog/overrides",
            json={
                "supplier_name": "BayerClean",
                "article_number": "ART-100",
                "fields": ["color"],
                "mode": "replace",
            },
            headers=auth(settings, Role.ADMIN),
        )
        cleared = client.post(
            "/api/v1/admin/catalog/overrides",
            json={
                "supplier_name": "BayerClean",
                "article_number": "ART-100",
                "fields": [],
                "mode": "clear",
            },
            headers=auth(settings, Role.ADMIN),
        )

    assert pinned.status_code == 200, pinned.text
    assert pinned.json()["override"]["manual_overrides"] == ["description", "unit_price_net"]
    assert replaced.json()["override"]["manual_overrides"] == ["color"]
    assert cleared.json()["override"]["manual_overrides"] == []
    assert repository.set_calls == [
        (("unit_price_net",), "add"),
        (("color",), "replace"),
    ]
    assert repository.clear_calls == [None]


def test_unknown_article_and_field_are_rejected() -> None:
    client, _, settings = make_client()
    with client:
        missing = client.post(
            "/api/v1/admin/catalog/overrides",
            json={
                "supplier_name": "Missing",
                "article_number": "NOPE",
                "fields": ["description"],
            },
            headers=auth(settings, Role.ADMIN),
        )
        invalid = client.post(
            "/api/v1/admin/catalog/overrides",
            json={
                "supplier_name": "BayerClean",
                "article_number": "ART-100",
                "fields": ["not_a_field"],
            },
            headers=auth(settings, Role.ADMIN),
        )

    assert missing.status_code == 404
    assert invalid.status_code == 422


def test_admin_lists_and_creates_catalogue_articles() -> None:
    client, repository, settings = make_client()
    with client:
        listed = client.get(
            "/api/v1/admin/catalog/articles",
            params={"supplier": "Bayer", "q": "ART", "limit": 10, "offset": 0},
            headers=auth(settings, Role.ADMIN),
        )
        created = client.post(
            "/api/v1/admin/catalog/articles",
            json={
                "supplier_name": "BayerClean",
                "article_number": "ART-200",
                "description": "Nitrilhandschuhe blau Gr. L",
                "unit_price_net": "12.5000",
                "pack_size": 50,
                "moq": "5.0000",
                "unit": "KARTON",
            },
            headers=auth(settings, Role.ADMIN),
        )

    assert listed.status_code == 200, listed.text
    body = listed.json()
    assert body["count"] == 1
    assert body["articles"][0]["article_number"] == "ART-100"
    assert body["articles"][0]["supplier_name"] == "BayerClean"
    assert body["articles"][0]["has_embedding"] is True
    assert repository.list_article_calls[0] == {
        "supplier": "Bayer",
        "q": "ART",
        "limit": 10,
        "offset": 0,
    }

    assert created.status_code == 201, created.text
    article = created.json()["article"]
    assert article["article_number"] == "ART-200"
    assert article["has_embedding"] is True
    item = repository.created_items[0]
    assert item.article_number == "ART-200"
    assert item.attributes["moq"] == "5.0000"
    assert item.embedding is not None
    assert len(item.embedding) == 1024
    assert item.embedding_model == "hashing-1024"
    event = client.app.state.test_audit.events[-1]  # type: ignore[attr-defined]
    assert event["event_type"].value == "SYSTEM_CATALOG_ARTICLE_CREATED"
    assert event["payload"]["article_number"] == "ART-200"


def test_admin_imports_catalogue_csv_with_embeddings() -> None:
    client, repository, settings = make_client()
    csv_text = (
        "supplier,article_number,description,unit_price_net,pack_size\n"
        "Acme Hygiene,ACME-1,Nitrilhandschuhe blau Gr. M,10.50,100\n"
    )
    with client:
        response = client.post(
            "/api/v1/admin/catalog/import",
            files={"file": ("catalog.csv", csv_text, "text/csv")},
            headers=auth(settings, Role.ADMIN),
        )

    assert response.status_code == 201, response.text
    imported = response.json()["imported"]
    assert imported["articles"] == 1
    assert imported["created"] == 1
    assert imported["suppliers"] == 1
    assert imported["duplicates"] == 0
    assert imported["embedding_model"] == "hashing-1024"
    items, kwargs = repository.seed_calls[0]
    assert items[0].supplier_name == "Acme Hygiene"
    assert items[0].article_number == "ACME-1"
    assert items[0].unit_price_net == Decimal("10.50")
    assert items[0].pack_size == 100
    assert items[0].embedding is not None
    assert len(items[0].embedding) == 1024
    assert kwargs["ignore_manual_overrides"] is False
    event = client.app.state.test_audit.events[-1]  # type: ignore[attr-defined]
    assert event["event_type"].value == "SYSTEM_CATALOG_IMPORTED"
    assert event["payload"]["articles"] == 1


def test_catalogue_import_rejects_unknown_file_extension() -> None:
    client, _, settings = make_client()
    with client:
        response = client.post(
            "/api/v1/admin/catalog/import",
            files={"file": ("catalog.xml", b"not a catalogue", "application/xml")},
            headers=auth(settings, Role.ADMIN),
        )

    assert response.status_code == 422


def test_admin_imports_catalogue_xlsx_with_embeddings() -> None:
    client, repository, settings = make_client()
    workbook = Workbook()
    sheet = workbook.active
    sheet.append(["supplier", "article_number", "description", "unit_price_net", "pack_size", "moq"])
    sheet.append(["Acme Hygiene", "XLSX-1", "Papierhandtücher weiß", 8.25, 20, 5])
    stream = BytesIO()
    workbook.save(stream)
    with client:
        response = client.post(
            "/api/v1/admin/catalog/import",
            files={
                "file": (
                    "catalog.xlsx",
                    stream.getvalue(),
                    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                )
            },
            headers=auth(settings, Role.ADMIN),
        )

    assert response.status_code == 201, response.text
    imported = response.json()["imported"]
    assert imported["articles"] == 1
    assert imported["created"] == 1
    items, _ = repository.seed_calls[0]
    assert items[0].supplier_name == "Acme Hygiene"
    assert items[0].article_number == "XLSX-1"
    assert items[0].unit_price_net == Decimal("8.25")
    assert items[0].pack_size == 20
    assert str(items[0].attributes["moq"]) == "5"
    assert items[0].embedding is not None


def test_catalogue_import_rejects_corrupt_xlsx() -> None:
    client, _, settings = make_client()
    with client:
        response = client.post(
            "/api/v1/admin/catalog/import",
            files={
                "file": (
                    "catalog.xlsx",
                    b"not a workbook",
                    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                )
            },
            headers=auth(settings, Role.ADMIN),
        )

    assert response.status_code == 422
    assert "XLSX" in response.json()["detail"]
