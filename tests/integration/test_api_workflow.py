"""Live-mocked FastAPI/API integration tests.

The app runs with startup preflight disabled and an injected fake DB session for
the pgvector matching route. GAEB parsing, the LangGraph workflow and Ed25519
approval use their real implementations.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient

from src.api.deps import (
    get_audit_service,
    get_clamav_scanner,
    get_invoice_repository,
    get_object_storage,
    get_offer_repository,
    get_quotation_sync_repository,
    get_session,
    get_supplier_quote_repository,
    get_tender_repository,
    get_user_repository,
    get_workflow_checkpointer,
)
from src.api.security import Role, create_access_token
from src.config import Settings
from src.integrations.clamav_client import ClamAVResult
from src.main import create_app
from src.models.enums import (
    Currency,
    GloveSize,
    MaterialType,
    ProcurementProcedure,
    StandardizedColor,
    SupplierQuoteStatus,
    TenderSourceFormat,
    TenderStatus,
    UnitOfMeasure,
)
from src.models.schemas import (
    CustomerOffer,
    SupplierQuote,
    SupplierQuoteLine,
    Tender,
    TenderItem,
)
from src.repositories.offer_repository import StoredOffer
from src.repositories.supplier_quote_repository import SupplierQuoteRepositoryError
from src.repositories.tender_repository import StoredTender
from src.services.approval_service import generate_keypair, sign_offer

pygaeb = pytest.importorskip("pygaeb")

from pygaeb import ExchangePhase, GAEBWriter  # noqa: E402
from pygaeb.builder import BoQBuilder  # noqa: E402

PRIVATE_KEY_HEX, PUBLIC_KEY_HEX = generate_keypair()
TEST_JWT_SECRET = "test-jwt-secret-key-with-at-least-32-bytes"
SALES_TOKEN = create_access_token(
    Settings(_env_file=None, database_url=None, jwt_secret_key=TEST_JWT_SECRET),
    "sales-user",
    [Role.SALES],
)
SALES_B_TOKEN = create_access_token(
    Settings(_env_file=None, database_url=None, jwt_secret_key=TEST_JWT_SECRET),
    "sales-b",
    [Role.SALES],
)
APPROVER_TOKEN = create_access_token(
    Settings(_env_file=None, database_url=None, jwt_secret_key=TEST_JWT_SECRET),
    "approver-user",
    [Role.APPROVER],
)
ADMIN_TOKEN = create_access_token(
    Settings(_env_file=None, database_url=None, jwt_secret_key=TEST_JWT_SECRET),
    "admin-user",
    [Role.ADMIN],
)


def build_x83(path: Path) -> Path:
    builder = BoQBuilder(phase="X83")
    builder.project(project_name="Rahmenvertrag", client="Stadt Muster", award_no="T-1", currency="EUR")
    lot = builder.add_lot("1", "Los 1")
    category = lot.add_category("1", "Reinigung")
    category.add_item(
        oz="1.1",
        short_text="Nitrilhandschuhe blau Gr. M",
        qty=Decimal("10"),
        unit="Stk",
    )
    document = builder.build()
    GAEBWriter.write(document, path, phase=ExchangePhase.X83)
    return path


def make_settings(*, export_dir: Path | None = None) -> Settings:
    data: dict[str, Any] = {
        "_env_file": None,
        "database_url": None,
        "jwt_secret_key": TEST_JWT_SECRET,
        "api_admin_password": "test-admin-password",
        "ed25519_approval_public_key": PUBLIC_KEY_HEX,
        "ed25519_approval_private_key": PRIVATE_KEY_HEX,
        "company_name": "Yasmina GmbH",
        "company_street": "Hauptstr. 1",
        "company_city": "Berlin",
        "company_postal_code": "10115",
        "company_vat_id": "DE123456789",
        "company_iban": "DE89370400440532013000",
        "company_email": "rechnung@bayerclean.de",
        "company_phone": "+49 941 123456",
    }
    if export_dir is not None:
        data["gaeb_export_dir"] = export_dir
    return Settings(**data)  # type: ignore[arg-type]


def auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def quote_payload(item_id: str) -> dict[str, Any]:
    quote = SupplierQuote(
        supplier_name="Hygiene Gross GmbH",
        quote_reference="ANG-77",
        lines=[
            SupplierQuoteLine(
                line_number=1,
                description="Nitrilhandschuhe blau Gr. M",
                tender_item_id=UUID(item_id),
                quantity=Decimal("10.0000"),
                unit=UnitOfMeasure.STUECK,
                unit_price_net=Decimal("10.0000"),
            )
        ],
    )
    return quote.model_dump(mode="json")


def offer_request_payload() -> dict[str, Any]:
    return {
        "customer_name": "Stadt Muster",
        "offer_number": "AN-2026-0001",
        "valid_until": "2026-12-31",
        "margin_rate": "0.15",
        "vat_rate": "0.19",
    }


class FakeResult:
    def __init__(self, rows: list[Any]) -> None:
        self._rows = rows

    def scalars(self) -> FakeResult:
        return self

    def all(self) -> list[Any]:
        return self._rows


class FakeSession:
    def __init__(self, rows: list[Any]) -> None:
        self.rows = rows
        self.statement: Any = None

    async def execute(self, statement: Any) -> FakeResult:
        self.statement = statement
        return FakeResult(self.rows)

    async def get(self, model: Any, key: Any) -> None:
        return None

    async def commit(self) -> None:
        return None

    async def rollback(self) -> None:
        return None


class FakeQuotationSyncRepository:
    """Outbox double so document enqueues never touch a live session."""

    def __init__(self) -> None:
        self.documents: list[dict[str, Any]] = []

    async def enqueue(
        self,
        offer_id: UUID,
        *,
        offer_number: str,
        max_attempts: int = 6,
        commit: bool = True,
    ) -> tuple[SimpleNamespace, bool]:
        return await self.enqueue_document(
            "Quotation",
            "customer_offer",
            offer_id,
            reference=offer_number,
            offer_id=offer_id,
            max_attempts=max_attempts,
            commit=commit,
        )

    async def enqueue_document(
        self,
        doctype: str,
        reference_type: str,
        reference_id: UUID,
        *,
        reference: str,
        offer_id: UUID | None = None,
        payload: dict[str, Any] | None = None,
        max_attempts: int = 6,
        commit: bool = True,
    ) -> tuple[SimpleNamespace, bool]:
        self.documents.append(
            {
                "doctype": doctype,
                "reference_type": reference_type,
                "reference_id": reference_id,
                "reference": reference,
                "offer_id": offer_id,
                "payload": payload,
            }
        )
        return (
            SimpleNamespace(
                id=uuid4(),
                doctype=doctype,
                reference_type=reference_type,
                reference_id=reference_id,
                offer_number=reference,
                offer_id=offer_id,
                payload=payload or {},
            ),
            True,
        )


class FakeInvoiceRepository:
    def __init__(self) -> None:
        self.records: dict[Any, Any] = {}

    async def get_by_offer(self, offer_id: Any) -> Any | None:
        return self.records.get(offer_id)

    async def create(
        self,
        invoice: Any,
        *,
        offer_id: Any,
        actor: str | None = None,
        allow_reissue: bool = False,
        commit: bool = True,
    ) -> Any:
        numbered = invoice.model_copy(update={"invoice_number": "INV-2026-0001"})
        record = SimpleNamespace(id=uuid4(), invoice=numbered)
        self.records[offer_id] = record
        return record

    async def attach_artifacts(self, invoice_id: Any, artifacts: dict[str, Any]) -> Any:
        return None


def make_candidate_rows() -> list[SimpleNamespace]:
    return [
        SimpleNamespace(
            id="article-1",
            supplier_id="supplier-1",
            supplier_name="Hygiene Gross GmbH",
            article_number="ART-1",
            description="Nitril Einweghandschuhe blau Größe M",
            material=MaterialType.NITRILE,
            color=StandardizedColor.BLUE,
            glove_size=GloveSize.M,
            unit=UnitOfMeasure.STUECK,
            pack_size=1000,
            unit_price_net=Decimal("10.00"),
            attributes={"moq": "5.0000"},
            embedding=[0.0] * 1024,
            embedding_model="hashing-1024",
        )
    ]


class FakeTenderRepository:
    def __init__(self) -> None:
        self.items: dict[Any, StoredTender] = {}

    async def save(
        self, tender, *, source_filename=None, source_path=None, source_object=None, document=None
    ):  # type: ignore[no-untyped-def]
        stored = StoredTender(
            tender=tender,
            document=document,
            source_filename=source_filename,
            source_path=source_path,
            source_object=source_object,
        )
        self.items[tender.id] = stored
        return stored

    async def get(self, tender_id):  # type: ignore[no-untyped-def]
        return self.items.get(tender_id)

    async def set_owner(self, tender_id, owner):  # type: ignore[no-untyped-def]
        stored = self.items[tender_id]
        updated = StoredTender(
            tender=stored.tender.model_copy(update={"owner": owner}),
            document=stored.document,
            source_filename=stored.source_filename,
            source_path=stored.source_path,
            source_object=stored.source_object,
        )
        self.items[tender_id] = updated
        return updated


class FakeUserRepository:
    async def get_by_username(self, username: str) -> SimpleNamespace:
        return SimpleNamespace(username=username, is_active=True)


class FakeSupplierQuoteRepository:
    def __init__(self) -> None:
        self.quotes: list[Any] = []

    async def save(self, quote):  # type: ignore[no-untyped-def]
        self.quotes.append(quote)
        return SimpleNamespace(quote_id=quote.id, created=True)

    async def get(self, quote_id):  # type: ignore[no-untyped-def]
        return next((quote for quote in self.quotes if quote.id == quote_id), None)

    async def list_for_tender(self, tender_id, *, limit=50, offset=0):  # type: ignore[no-untyped-def]
        rows = [quote for quote in self.quotes if quote.tender_id == tender_id]
        return rows[offset : offset + limit]

    async def count_for_tender(self, tender_id) -> int:  # type: ignore[no-untyped-def]
        return len([quote for quote in self.quotes if quote.tender_id == tender_id])

    async def accept(self, quote_id, *, actor):  # type: ignore[no-untyped-def]
        quote = await self.get(quote_id)
        if quote is None:
            raise SupplierQuoteRepositoryError("supplier quote not found")
        if quote.status in {SupplierQuoteStatus.REJECTED, SupplierQuoteStatus.EXPIRED}:
            raise SupplierQuoteRepositoryError(f"supplier quote cannot be accepted from {quote.status.value}")
        updated = quote.model_copy(
            update={
                "status": SupplierQuoteStatus.ACCEPTED,
                "accepted_by": actor,
                "lines": [line.model_copy(update={"is_accepted": True}) for line in quote.lines],
            }
        )
        self.quotes = [updated if item.id == quote_id else item for item in self.quotes]
        return updated

    async def update(self, quote):  # type: ignore[no-untyped-def]
        current = await self.get(quote.id)
        if current is None:
            raise SupplierQuoteRepositoryError("supplier quote not found")
        self.quotes = [quote if item.id == quote.id else item for item in self.quotes]
        return quote

    async def reject(self, quote_id, *, reason: str | None = None):  # type: ignore[no-untyped-def]
        quote = await self.get(quote_id)
        if quote is None:
            raise SupplierQuoteRepositoryError("supplier quote not found")
        if quote.status is SupplierQuoteStatus.ACCEPTED:
            raise SupplierQuoteRepositoryError("accepted supplier quote cannot be rejected")
        raw_extraction = dict(quote.raw_extraction)
        if reason is not None and reason.strip():
            raw_extraction["rejection_reason"] = reason.strip()
        updated = quote.model_copy(
            update={
                "status": SupplierQuoteStatus.REJECTED,
                "accepted_at": None,
                "accepted_by": None,
                "raw_extraction": raw_extraction,
                "lines": [
                    line.model_copy(update={"is_accepted": False, "accepted_at": None})
                    for line in quote.lines
                ],
            }
        )
        self.quotes = [updated if item.id == quote_id else item for item in self.quotes]
        return updated

    async def delete(self, quote_id):  # type: ignore[no-untyped-def]
        quote = await self.get(quote_id)
        if quote is None:
            raise SupplierQuoteRepositoryError("supplier quote not found")
        if quote.status is SupplierQuoteStatus.ACCEPTED:
            raise SupplierQuoteRepositoryError("accepted supplier quote cannot be deleted")
        self.quotes = [item for item in self.quotes if item.id != quote_id]


class CleanScanner:
    async def scan_bytes(self, data: bytes) -> ClamAVResult:
        return ClamAVResult(clean=True, signature=None, raw="stream: OK")


class InfectedScanner:
    async def scan_bytes(self, data: bytes) -> ClamAVResult:
        return ClamAVResult(clean=False, signature="Eicar-Test-Signature", raw="stream: Eicar FOUND")


class FakeStorage:
    def __init__(self) -> None:
        self.objects: dict[str, bytes] = {}

    async def put_bytes(self, object_name: str, data: bytes, content_type: str) -> str:
        self.objects[object_name] = data
        return object_name

    async def get_bytes(self, object_name: str) -> bytes:
        return self.objects[object_name]

    async def delete(self, object_name: str) -> None:
        self.objects.pop(object_name, None)

    async def exists(self, object_name: str) -> bool:
        return object_name in self.objects


class FakeAudit:
    def __init__(self) -> None:
        self.entries: list[dict[str, Any]] = []
        self.events: list[dict[str, Any]] = []

    async def record_clamav(self, **kwargs: Any) -> None:
        self.entries.append(kwargs)

    async def append(self, **kwargs: Any) -> None:
        self.events.append(kwargs)


class FakeOfferRepository:
    def __init__(self) -> None:
        self.offers: dict[str, CustomerOffer] = {}

    async def get_by_number(self, offer_number: str) -> StoredOffer | None:
        offer = self.offers.get(offer_number)
        return StoredOffer(offer=offer, created=False) if offer is not None else None

    async def get(self, offer_id):  # type: ignore[no-untyped-def]
        for offer in self.offers.values():
            if offer.id == offer_id:
                return StoredOffer(offer=offer, created=False)
        return None

    async def save(self, offer: CustomerOffer, *, commit: bool = True) -> StoredOffer:
        created = offer.offer_number not in self.offers
        self.offers[offer.offer_number] = offer
        return StoredOffer(offer=offer, created=created)

    async def list(self, **kwargs):  # type: ignore[no-untyped-def]
        return list(self.offers.values())

    async def count(self, **kwargs) -> int:  # type: ignore[no-untyped-def]
        return len(self.offers)


@pytest.fixture()
def api(workspace_tmp):  # type: ignore[no-untyped-def]
    app = create_app(
        make_settings(export_dir=workspace_tmp / "gaeb-exports"),
        run_startup_checks=False,
    )
    fake_session = FakeSession(make_candidate_rows())
    repository = FakeTenderRepository()
    storage = FakeStorage()
    audit = FakeAudit()
    offers = FakeOfferRepository()
    quotes = FakeSupplierQuoteRepository()

    async def fake_get_session():
        yield fake_session

    app.dependency_overrides[get_session] = fake_get_session
    app.dependency_overrides[get_tender_repository] = lambda: repository
    app.dependency_overrides[get_clamav_scanner] = lambda: CleanScanner()
    app.dependency_overrides[get_object_storage] = lambda: storage
    app.dependency_overrides[get_audit_service] = lambda: audit
    app.dependency_overrides[get_offer_repository] = lambda: offers
    app.dependency_overrides[get_supplier_quote_repository] = lambda: quotes
    app.dependency_overrides[get_invoice_repository] = lambda: FakeInvoiceRepository()
    app.dependency_overrides[get_quotation_sync_repository] = FakeQuotationSyncRepository
    app.dependency_overrides[get_workflow_checkpointer] = lambda: None
    app.state.test_audit = audit
    app.state.test_offers = offers
    app.state.test_supplier_quotes = quotes
    with TestClient(app) as client:
        yield client, app, fake_session


def upload_gaeb(client: TestClient, workspace_tmp: Path) -> dict[str, Any]:
    path = build_x83(workspace_tmp / "tender.X83")
    response = client.post(
        "/api/v1/tenders/upload",
        files={"file": ("tender.X83", path.read_bytes(), "application/xml")},
        headers=auth(SALES_TOKEN),
    )
    assert response.status_code == 201, response.text
    return response.json()


def test_auth_token_issue(api) -> None:  # type: ignore[no-untyped-def]
    client, _, _ = api
    response = client.post(
        "/api/v1/auth/token",
        json={"username": "admin", "password": "test-admin-password"},
    )
    assert response.status_code == 200, response.text
    assert response.json()["token_type"] == "bearer"
    assert response.json()["access_token"]


def test_end_to_end_langgraph_transition(api, workspace_tmp) -> None:  # type: ignore[no-untyped-def]
    client, app, _ = api
    uploaded = upload_gaeb(client, workspace_tmp)
    tender_id = uploaded["tender_id"]
    item_id = uploaded["tender"]["items"][0]["id"]
    assert app.state.test_audit.entries[0]["clean"] is True

    body = {
        "supplier_quotes": [quote_payload(item_id)],
        "offer_request": offer_request_payload(),
    }
    pending = client.post(f"/api/v1/tenders/{tender_id}/workflow", json=body, headers=auth(SALES_TOKEN))
    assert pending.status_code == 200, pending.text
    pending_payload = pending.json()
    assert pending_payload["status"] == "pending_approval"
    assert pending_payload["offer"]["status"] == "DRAFT"
    assert len(app.state.test_supplier_quotes.quotes) == 1

    offer = CustomerOffer.model_validate_json(json.dumps(pending_payload["offer"]))
    signed = sign_offer(
        offer,
        PRIVATE_KEY_HEX,
        approver="C. Mueller",
        approved_at=datetime(2026, 1, 15, 9, 0, tzinfo=UTC),
    )

    approved_payload = {
        **body,
        "offer": signed.model_dump(mode="json"),
    }
    approved = client.post(
        f"/api/v1/tenders/{tender_id}/workflow",
        json=approved_payload,
        headers=auth(SALES_TOKEN),
    )
    assert approved.status_code == 200, approved.text
    assert approved.json()["status"] == "approved"
    assert approved.json()["offer"]["status"] == "APPROVED"


def test_admin_can_assign_tender_owner(api, workspace_tmp) -> None:  # type: ignore[no-untyped-def]
    client, app, _ = api
    app.dependency_overrides[get_user_repository] = lambda: FakeUserRepository()
    uploaded = upload_gaeb(client, workspace_tmp)

    response = client.patch(
        f"/api/v1/tenders/{uploaded['tender_id']}/owner",
        json={"owner": "sales-b"},
        headers=auth(ADMIN_TOKEN),
    )

    assert response.status_code == 200, response.text
    assert response.json()["tender"]["owner"] == "sales-b"
    assert app.state.test_audit.events[-1]["event_type"] == "TENDER_OWNER_ASSIGNED"
    assert app.state.test_audit.events[-1]["payload"]["owner"] == "sales-b"


def test_manual_supplier_quote_is_listed_and_scoped(api, workspace_tmp) -> None:  # type: ignore[no-untyped-def]
    client, _, _ = api
    uploaded = upload_gaeb(client, workspace_tmp)
    item = uploaded["tender"]["items"][0]
    payload = {
        "tender_id": uploaded["tender_id"],
        "supplier_name": "Hygiene Gross GmbH",
        "quote_reference": "ANG-MANUAL-1",
        "valid_until": "2026-12-31",
        "delivery_days": 3,
        "incoterms": "DAP",
        "lines": [
            {
                "line_number": 1,
                "description": item["short_text"],
                "tender_item_id": item["id"],
                "quantity": item["quantity"],
                "unit": item["unit"],
                "unit_price_net": "10.0000",
                "attributes": {"units_per_pack": 10, "packs_per_carton": 5},
            }
        ],
    }

    created = client.post(
        "/api/v1/supplier-quotes",
        json=payload,
        headers=auth(SALES_TOKEN),
    )
    assert created.status_code == 201, created.text
    quote = created.json()["quote"]
    assert quote["source"] == "DASHBOARD"
    assert quote["line_count"] == 1
    assert quote["total_net"] == "100.00"
    assert quote["lines"][0]["attributes"] == {"units_per_pack": 10, "packs_per_carton": 5}

    listed = client.get(
        f"/api/v1/supplier-quotes?tender_id={uploaded['tender_id']}",
        headers=auth(SALES_TOKEN),
    )
    assert listed.status_code == 200, listed.text
    assert listed.json()["count"] == 1
    assert listed.json()["quotes"][0]["quote_reference"] == "ANG-MANUAL-1"

    detail = client.get(f"/api/v1/supplier-quotes/{quote['id']}", headers=auth(APPROVER_TOKEN))
    assert detail.status_code == 200
    assert detail.json()["quote"]["supplier_name"] == "Hygiene Gross GmbH"

    forbidden = client.get(
        f"/api/v1/supplier-quotes?tender_id={uploaded['tender_id']}",
        headers=auth(SALES_B_TOKEN),
    )
    assert forbidden.status_code == 403


def test_supplier_quote_packaging_conversion_attributes_can_be_edited_and_cleared(api, workspace_tmp) -> None:  # type: ignore[no-untyped-def]
    client, _, _ = api
    uploaded = upload_gaeb(client, workspace_tmp)
    item = uploaded["tender"]["items"][0]
    created = client.post(
        "/api/v1/supplier-quotes",
        json={
            "tender_id": uploaded["tender_id"],
            "supplier_name": "Hygiene Gross GmbH",
            "quote_reference": "ANG-PACK-1",
            "lines": [
                {
                    "line_number": 1,
                    "description": item["short_text"],
                    "tender_item_id": item["id"],
                    "quantity": "12.0000",
                    "unit": "PACK",
                    "unit_price_net": "2.5000",
                    "attributes": {
                        "units_per_pack": 10,
                        "packs_per_carton": 5,
                        "units_per_palette": 500,
                        "meters_per_roll": 250,
                        "units_per_carton": 50,
                        "cartons_per_palette": 20,
                    },
                }
            ],
        },
        headers=auth(SALES_TOKEN),
    )
    assert created.status_code == 201, created.text
    quote = created.json()["quote"]
    assert quote["total_net"] == "30.00"
    assert quote["lines"][0]["quantity"] == "12.0000"
    assert quote["lines"][0]["attributes"] == {
        "units_per_pack": 10,
        "packs_per_carton": 5,
        "units_per_palette": 500,
        "meters_per_roll": 250,
        "units_per_carton": 50,
        "cartons_per_palette": 20,
    }

    def patch_line(attributes: dict[str, object] | None, quote_reference: str = "ANG-PACK-1"):
        line: dict[str, object] = {
            "line_number": 1,
            "description": item["short_text"],
            "tender_item_id": item["id"],
            "quantity": "12.0000",
            "unit": "PACK",
            "unit_price_net": "2.5000",
        }
        if attributes is not None:
            line["attributes"] = attributes
        return client.patch(
            f"/api/v1/supplier-quotes/{quote['id']}",
            json={"quote_reference": quote_reference, "lines": [line]},
            headers=auth(SALES_TOKEN),
        )

    edited = patch_line({"units_per_pack": 12, "meters_per_roll": 300})
    assert edited.status_code == 200, edited.text
    assert edited.json()["quote"]["lines"][0]["attributes"] == {
        "units_per_pack": 12,
        "meters_per_roll": 300,
    }

    preserved = patch_line(None)
    assert preserved.status_code == 200, preserved.text
    assert preserved.json()["quote"]["lines"][0]["attributes"] == {
        "units_per_pack": 12,
        "meters_per_roll": 300,
    }

    cleared = patch_line({})
    assert cleared.status_code == 200, cleared.text
    assert cleared.json()["quote"]["lines"][0]["attributes"] == {}

    invalid = patch_line({"units_per_pack": 2.5})
    assert invalid.status_code == 422
    assert "whole number" in invalid.text


def test_supplier_quote_volume_tier_validation_returns_422(api, workspace_tmp) -> None:  # type: ignore[no-untyped-def]
    client, _, _ = api
    uploaded = upload_gaeb(client, workspace_tmp)
    item = uploaded["tender"]["items"][0]
    base_line: dict[str, object] = {
        "line_number": 1,
        "description": item["short_text"],
        "tender_item_id": item["id"],
        "quantity": item["quantity"],
        "unit": item["unit"],
        "unit_price_net": "10.0000",
    }
    invalid_tiers = [
        [
            {"min_quantity": "20.0000", "unit_price_net": "9.0000"},
            {"min_quantity": "10.0000", "unit_price_net": "8.0000"},
        ],
        [
            {"min_quantity": "10.0000", "unit_price_net": "9.0000"},
            {"min_quantity": "10.0000", "unit_price_net": "8.0000"},
        ],
        [{"min_quantity": "10.0000", "unit_price_net": "0.0000"}],
    ]
    for tiers in invalid_tiers:
        response = client.post(
            "/api/v1/supplier-quotes",
            json={
                "tender_id": uploaded["tender_id"],
                "supplier_name": "Hygiene Gross GmbH",
                "quote_reference": f"ANG-BAD-TIER-{uuid4().hex[:6]}",
                "lines": [{**base_line, "volume_tiers": tiers}],
            },
            headers=auth(SALES_TOKEN),
        )
        assert response.status_code == 422, response.text

    created = client.post(
        "/api/v1/supplier-quotes",
        json={
            "tender_id": uploaded["tender_id"],
            "supplier_name": "Hygiene Gross GmbH",
            "quote_reference": "ANG-GOOD-TIER",
            "lines": [
                {
                    **base_line,
                    "volume_tiers": [
                        {"min_quantity": "10.0000", "unit_price_net": "9.0000"},
                        {"min_quantity": "50.0000", "unit_price_net": "8.0000"},
                    ],
                }
            ],
        },
        headers=auth(SALES_TOKEN),
    )
    assert created.status_code == 201, created.text
    quote_id = created.json()["quote"]["id"]
    patched = client.patch(
        f"/api/v1/supplier-quotes/{quote_id}",
        json={
            "lines": [
                {
                    **base_line,
                    "volume_tiers": [
                        {"min_quantity": "50.0000", "unit_price_net": "8.0000"},
                        {"min_quantity": "10.0000", "unit_price_net": "9.0000"},
                    ],
                }
            ]
        },
        headers=auth(SALES_TOKEN),
    )
    assert patched.status_code == 422, patched.text


def test_supplier_quote_can_be_edited_rejected_and_deleted(api, workspace_tmp) -> None:  # type: ignore[no-untyped-def]
    client, app, _ = api
    uploaded = upload_gaeb(client, workspace_tmp)
    item = uploaded["tender"]["items"][0]
    created = client.post(
        "/api/v1/supplier-quotes",
        json={
            "tender_id": uploaded["tender_id"],
            "supplier_name": "Hygiene Gross GmbH",
            "quote_reference": "ANG-EDIT-1",
            "lines": [
                {
                    "line_number": 1,
                    "description": item["short_text"],
                    "tender_item_id": item["id"],
                    "quantity": item["quantity"],
                    "unit": item["unit"],
                    "unit_price_net": "10.0000",
                }
            ],
        },
        headers=auth(SALES_TOKEN),
    )
    assert created.status_code == 201, created.text
    quote_id = created.json()["quote"]["id"]

    patched = client.patch(
        f"/api/v1/supplier-quotes/{quote_id}",
        json={
            "supplier_contact_email": "quotes@hygiene-gross.de",
            "quote_reference": "ANG-EDIT-1-REV",
            "delivery_days": 5,
            "incoterms": "DDP",
            "payment_terms": "Net 14",
            "currency": "USD",
            "notes": "Call-off notes for purchasing",
            "lines": [
                {
                    "line_number": 1,
                    "description": "Corrected nitrile gloves",
                    "tender_item_id": item["id"],
                    "quantity": "20.0000",
                    "unit": item["unit"],
                    "unit_price_net": "12.5000",
                    "pack_size": 10,
                    "notes": "Corrected line",
                }
            ],
        },
        headers=auth(SALES_TOKEN),
    )
    assert patched.status_code == 200, patched.text
    quote = patched.json()["quote"]
    assert quote["quote_reference"] == "ANG-EDIT-1-REV"
    assert quote["supplier_contact_email"] == "quotes@hygiene-gross.de"
    assert quote["delivery_days"] == 5
    assert quote["incoterms"] == "DDP"
    assert quote["currency"] == "USD"
    assert quote["notes"] == "Call-off notes for purchasing"
    assert quote["total_net"] == "250.00"
    assert quote["lines"][0]["description"] == "Corrected nitrile gloves"
    assert quote["lines"][0]["unit_price_net"] == "12.5000"
    assert app.state.test_audit.events[-1]["event_type"].value == "SUPPLIER_QUOTE_UPDATED"
    assert "lines" in app.state.test_audit.events[-1]["payload"]["changed_fields"]

    rejected = client.post(
        f"/api/v1/supplier-quotes/{quote_id}/reject",
        json={"reason": "Price too high"},
        headers=auth(SALES_TOKEN),
    )
    assert rejected.status_code == 200, rejected.text
    assert rejected.json()["quote"]["status"] == "REJECTED"
    assert rejected.json()["quote"]["raw_extraction"]["rejection_reason"] == "Price too high"
    assert app.state.test_audit.events[-1]["event_type"].value == "SUPPLIER_QUOTE_REJECTED"
    assert app.state.test_audit.events[-1]["payload"]["reason"] == "Price too high"

    deleted = client.delete(
        f"/api/v1/supplier-quotes/{quote_id}",
        headers=auth(SALES_TOKEN),
    )
    assert deleted.status_code == 204
    assert app.state.test_audit.events[-1]["event_type"].value == "SUPPLIER_QUOTE_DELETED"
    listed = client.get(
        f"/api/v1/supplier-quotes?tender_id={uploaded['tender_id']}",
        headers=auth(SALES_TOKEN),
    )
    assert listed.json()["count"] == 0


def test_accepted_supplier_quote_is_immutable(api, workspace_tmp) -> None:  # type: ignore[no-untyped-def]
    client, _, _ = api
    uploaded = upload_gaeb(client, workspace_tmp)
    item = uploaded["tender"]["items"][0]
    created = client.post(
        "/api/v1/supplier-quotes",
        json={
            "tender_id": uploaded["tender_id"],
            "supplier_name": "Hygiene Gross GmbH",
            "quote_reference": "ANG-LOCKED-1",
            "lines": [
                {
                    "line_number": 1,
                    "description": item["short_text"],
                    "tender_item_id": item["id"],
                    "quantity": item["quantity"],
                    "unit": item["unit"],
                    "unit_price_net": "10.0000",
                }
            ],
        },
        headers=auth(SALES_TOKEN),
    )
    assert created.status_code == 201, created.text
    quote_id = created.json()["quote"]["id"]

    accepted = client.post(f"/api/v1/supplier-quotes/{quote_id}/accept", headers=auth(SALES_TOKEN))
    assert accepted.status_code == 200, accepted.text
    assert accepted.json()["quote"]["status"] == "ACCEPTED"

    patched = client.patch(
        f"/api/v1/supplier-quotes/{quote_id}",
        json={"delivery_days": 1},
        headers=auth(SALES_TOKEN),
    )
    assert patched.status_code == 409
    rejected = client.post(f"/api/v1/supplier-quotes/{quote_id}/reject", headers=auth(SALES_TOKEN))
    assert rejected.status_code == 409
    deleted = client.delete(f"/api/v1/supplier-quotes/{quote_id}", headers=auth(SALES_TOKEN))
    assert deleted.status_code == 409


def test_sales_can_access_supplier_quotes_for_unassigned_tenders(api, workspace_tmp) -> None:  # type: ignore[no-untyped-def]
    client, app, _ = api
    uploaded = upload_gaeb(client, workspace_tmp)
    repository = app.dependency_overrides[get_tender_repository]()
    tender_id = UUID(uploaded["tender_id"])
    stored = repository.items[tender_id]
    repository.items[tender_id] = StoredTender(
        tender=stored.tender.model_copy(update={"owner": None}),
        document=stored.document,
        source_filename=stored.source_filename,
        source_path=stored.source_path,
        source_object=stored.source_object,
    )
    item = uploaded["tender"]["items"][0]
    created = client.post(
        "/api/v1/supplier-quotes",
        json={
            "tender_id": uploaded["tender_id"],
            "supplier_name": "Hygiene Gross GmbH",
            "quote_reference": "ANG-UNASSIGNED-1",
            "lines": [
                {
                    "line_number": 1,
                    "description": item["short_text"],
                    "tender_item_id": item["id"],
                    "quantity": item["quantity"],
                    "unit": item["unit"],
                    "unit_price_net": "10.0000",
                }
            ],
        },
        headers=auth(SALES_B_TOKEN),
    )
    assert created.status_code == 201, created.text
    listed = client.get(
        f"/api/v1/supplier-quotes?tender_id={uploaded['tender_id']}",
        headers=auth(SALES_B_TOKEN),
    )
    assert listed.status_code == 200, listed.text
    assert listed.json()["count"] == 1


def test_sales_cannot_modify_another_sales_supplier_quote(api, workspace_tmp) -> None:  # type: ignore[no-untyped-def]
    client, _, _ = api
    uploaded = upload_gaeb(client, workspace_tmp)
    item = uploaded["tender"]["items"][0]
    created = client.post(
        "/api/v1/supplier-quotes",
        json={
            "tender_id": uploaded["tender_id"],
            "supplier_name": "Hygiene Gross GmbH",
            "quote_reference": "ANG-SCOPED-1",
            "lines": [
                {
                    "line_number": 1,
                    "description": item["short_text"],
                    "tender_item_id": item["id"],
                    "quantity": item["quantity"],
                    "unit": item["unit"],
                    "unit_price_net": "10.0000",
                }
            ],
        },
        headers=auth(SALES_TOKEN),
    )
    assert created.status_code == 201, created.text
    quote_id = created.json()["quote"]["id"]

    patched = client.patch(
        f"/api/v1/supplier-quotes/{quote_id}",
        json={"delivery_days": 2},
        headers=auth(SALES_B_TOKEN),
    )
    assert patched.status_code == 403
    rejected = client.post(f"/api/v1/supplier-quotes/{quote_id}/reject", headers=auth(SALES_B_TOKEN))
    assert rejected.status_code == 403
    deleted = client.delete(f"/api/v1/supplier-quotes/{quote_id}", headers=auth(SALES_B_TOKEN))
    assert deleted.status_code == 403


def test_sales_cannot_assign_tender_owner(api, workspace_tmp) -> None:  # type: ignore[no-untyped-def]
    client, _, _ = api
    uploaded = upload_gaeb(client, workspace_tmp)

    response = client.patch(
        f"/api/v1/tenders/{uploaded['tender_id']}/owner",
        json={"owner": "sales-b"},
        headers=auth(SALES_TOKEN),
    )

    assert response.status_code == 403


def test_sales_cannot_access_another_sales_tender(api, workspace_tmp) -> None:  # type: ignore[no-untyped-def]
    client, _, _ = api
    uploaded = upload_gaeb(client, workspace_tmp)

    response = client.post(
        f"/api/v1/tenders/{uploaded['tender_id']}/match",
        json={"query_embedding": [0.0] * 1024, "limit": 1},
        headers=auth(SALES_B_TOKEN),
    )

    assert response.status_code == 403
    assert "own" in response.json()["detail"]


def test_match_uses_pgvector_route(api, workspace_tmp) -> None:  # type: ignore[no-untyped-def]
    client, _, fake_session = api
    uploaded = upload_gaeb(client, workspace_tmp)
    tender_id = uploaded["tender_id"]
    query = [0.0] * 1024

    response = client.post(
        f"/api/v1/tenders/{tender_id}/match",
        json={"query_embedding": query, "limit": 3},
        headers=auth(SALES_TOKEN),
    )

    assert response.status_code == 200, response.text
    assert response.json()["matches"]
    assert fake_session.statement is not None
    assert "<=>" in str(fake_session.statement)


def test_match_computes_position_embeddings_and_returns_commercial_fields(api, workspace_tmp) -> None:  # type: ignore[no-untyped-def]
    client, _, fake_session = api
    uploaded = upload_gaeb(client, workspace_tmp)
    tender_id = uploaded["tender_id"]

    response = client.post(
        f"/api/v1/tenders/{tender_id}/match",
        json={"limit": 3},
        headers=auth(SALES_TOKEN),
    )

    assert response.status_code == 200, response.text
    matches = response.json()["matches"]
    assert matches
    candidate = next(iter(matches.values()))[0]
    assert candidate["catalog_article_id"] == "article-1"
    assert candidate["supplier_id"] == "supplier-1"
    assert candidate["supplier_name"] == "Hygiene Gross GmbH"
    assert candidate["unit_price_net"] == "10.00"
    assert candidate["pack_size"] == 1000
    assert candidate["moq"] == "5.0000"
    assert candidate["unit"] == "STUECK"
    assert candidate["semantic_score"] is not None
    assert fake_session.statement is not None
    assert "<=>" in str(fake_session.statement)


def test_match_multi_lot_groups_do_not_overwrite_duplicate_positions(api, workspace_tmp) -> None:  # type: ignore[no-untyped-def]
    client, app, _ = api
    tender_id = uuid4()
    items = [
        TenderItem(
            position_number="1.1",
            lot="Los 1",
            short_text="Nitrilhandschuhe blau Gr. M",
            quantity=Decimal("10"),
            unit=UnitOfMeasure.STUECK,
            material=MaterialType.NITRILE,
            color=StandardizedColor.BLUE,
            glove_size=GloveSize.M,
        ),
        TenderItem(
            position_number="1.1",
            lot="Los 2",
            short_text="Nitrilhandschuhe blau Gr. M",
            quantity=Decimal("5"),
            unit=UnitOfMeasure.STUECK,
            material=MaterialType.NITRILE,
            color=StandardizedColor.BLUE,
            glove_size=GloveSize.M,
        ),
    ]
    tender = Tender(
        id=tender_id,
        tender_number=f"MULTI-LOT-{uuid4().hex[:6]}",
        title="Multi lot hygiene",
        client_name="Stadt Muster",
        procedure=ProcurementProcedure.OPEN_PROCEDURE,
        source_format=TenderSourceFormat.MANUAL,
        submission_deadline=datetime.now(UTC) + timedelta(days=10),
        currency=Currency.EUR,
        status=TenderStatus.PUBLISHED,
        vat_rate=Decimal("0.1900"),
        items=items,
    )
    app.dependency_overrides[get_tender_repository]().items[tender_id] = StoredTender(tender=tender)
    response = client.post(
        f"/api/v1/tenders/{tender_id}/match",
        json={"query_embedding": [0.0] * 1024, "limit": 2},
        headers=auth(SALES_TOKEN),
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert len(body["match_groups"]) == 2
    assert {group["lot_number"] for group in body["match_groups"]} == {"Los 1", "Los 2"}
    assert {group["tender_item_id"] for group in body["match_groups"]} == {str(item.id) for item in items}
    assert len(body["matches"]) == 2
    for group in body["match_groups"]:
        assert group["matches"][0]["tender_item_id"] == group["tender_item_id"]
        assert group["matches"][0]["lot_number"] == group["lot_number"]


def test_match_mismatched_embedding_model_is_lexical_only(api, workspace_tmp) -> None:  # type: ignore[no-untyped-def]
    client, _, fake_session = api
    row = SimpleNamespace(**vars(make_candidate_rows()[0]))
    row.embedding_model = "other-model"
    fake_session.rows = [row]
    uploaded = upload_gaeb(client, workspace_tmp)
    response = client.post(
        f"/api/v1/tenders/{uploaded['tender_id']}/match",
        json={"query_embedding": [0.0] * 1024, "limit": 3},
        headers=auth(SALES_TOKEN),
    )
    assert response.status_code == 200, response.text
    candidate = next(iter(response.json()["matches"].values()))[0]
    assert candidate["semantic_score"] is None
    assert "semantic" not in candidate["reasons"]


def test_pricing_route(api, workspace_tmp) -> None:  # type: ignore[no-untyped-def]
    client, _, _ = api
    uploaded = upload_gaeb(client, workspace_tmp)
    item_id = uploaded["tender"]["items"][0]["id"]

    response = client.post(
        f"/api/v1/tenders/{uploaded['tender_id']}/price",
        json={"supplier_quotes": [quote_payload(item_id)], "offer_request": offer_request_payload()},
        headers=auth(SALES_TOKEN),
    )

    assert response.status_code == 200, response.text
    assert response.json()["offer"]["total_net"] == "115.00"
    preview = response.json()["line_previews"][0]
    assert preview["position_number"] == uploaded["tender"]["items"][0]["position_number"]
    assert preview["billed_quantity"] == "10.0000"
    assert preview["applied_tier_quantity"] is None


def test_pricing_route_gross_margin_discount_and_moq_tier_preview(api, workspace_tmp) -> None:  # type: ignore[no-untyped-def]
    client, _, _ = api
    uploaded = upload_gaeb(client, workspace_tmp)
    item_id = uploaded["tender"]["items"][0]["id"]
    quote = {
        "supplier_name": "Hygiene Gross GmbH",
        "quote_reference": "ANG-GROSS-1",
        "lines": [
            {
                "line_number": 1,
                "description": "Nitrilhandschuhe blau Gr. M",
                "tender_item_id": item_id,
                "quantity": "10.0000",
                "unit": "STUECK",
                "unit_price_net": "10.0000",
                "moq": "50.0000",
                "tiers": [
                    {"min_quantity": "50.0000", "unit_price_net": "9.0000"},
                    {"min_quantity": "100.0000", "unit_price_net": "8.0000"},
                ],
            }
        ],
    }
    request_body = {
        **offer_request_payload(),
        "margin_rate": "0.20",
        "margin_mode": "gross",
        "discount_rate": "0.10",
        "round_to_moq": True,
        "line_overrides": [
            {
                "tender_item_id": item_id,
                "discount_rate": "0.10",
            }
        ],
    }

    response = client.post(
        f"/api/v1/tenders/{uploaded['tender_id']}/price",
        json={"supplier_quotes": [quote], "offer_request": request_body},
        headers=auth(SALES_TOKEN),
    )

    assert response.status_code == 200, response.text
    body = response.json()
    offer = body["offer"]
    assert offer["lines"][0]["margin_mode"] == "gross"
    assert offer["lines"][0]["discount_rate"] == "0.1900"
    assert offer["lines"][0]["quantity"] == "50.0000"
    assert offer["lines"][0]["unit_price_net"] == "9.1125"
    assert offer["total_net"] == "455.63"
    preview = body["line_previews"][0]
    assert preview["requested_quantity"] == "10.0000"
    assert preview["billed_quantity"] == "50.0000"
    assert preview["applied_tier_quantity"] == "50.0000"
    assert preview["cost_unit_price_net"] == "9.0000"
    assert preview["unit_price_net"] == "9.1125"
    assert preview["margin_mode"] == "gross"
    assert preview["discount_rate"] == "0.1900"
    assert preview["moq"] == "50.0000"


def test_gross_margin_at_or_above_one_hundred_percent_returns_422(api, workspace_tmp) -> None:  # type: ignore[no-untyped-def]
    client, _, _ = api
    uploaded = upload_gaeb(client, workspace_tmp)
    item_id = uploaded["tender"]["items"][0]["id"]
    body = {
        "supplier_quotes": [quote_payload(item_id)],
        "offer_request": {
            **offer_request_payload(),
            "margin_mode": "gross",
            "margin_rate": "1.0000",
        },
    }

    priced = client.post(
        f"/api/v1/tenders/{uploaded['tender_id']}/price",
        json=body,
        headers=auth(SALES_TOKEN),
    )
    workflow = client.post(
        f"/api/v1/tenders/{uploaded['tender_id']}/workflow",
        json=body,
        headers=auth(SALES_TOKEN),
    )

    assert priced.status_code == 422, priced.text
    assert "gross margin_rate" in priced.text
    assert workflow.status_code == 422, workflow.text
    assert "gross margin_rate" in workflow.text


def test_workflow_four_eyes_blocks_export_before_writing(api, workspace_tmp) -> None:  # type: ignore[no-untyped-def]
    client, _, _ = api
    uploaded = upload_gaeb(client, workspace_tmp)
    item_id = uploaded["tender"]["items"][0]["id"]
    body = {
        "supplier_quotes": [quote_payload(item_id)],
        "offer_request": offer_request_payload(),
    }
    pending = client.post(
        f"/api/v1/tenders/{uploaded['tender_id']}/workflow",
        json=body,
        headers=auth(SALES_TOKEN),
    )
    assert pending.status_code == 200, pending.text
    offer = CustomerOffer.model_validate_json(json.dumps(pending.json()["offer"])).model_copy(
        update={"self_approved": True}
    )
    self_approved = sign_offer(
        offer,
        PRIVATE_KEY_HEX,
        approver=offer.owner or "sales-user",
        approved_at=datetime(2026, 1, 15, 9, 0, tzinfo=UTC),
    )
    export_name = "blocked-four-eyes.x84"

    blocked = client.post(
        f"/api/v1/tenders/{uploaded['tender_id']}/workflow",
        json={
            **body,
            "offer": self_approved.model_dump(mode="json"),
            "export_path": export_name,
        },
        headers=auth(SALES_TOKEN),
    )

    assert blocked.status_code == 403, blocked.text
    assert "four-eyes" in blocked.text
    assert not (workspace_tmp / "gaeb-exports" / export_name).exists()


def test_workflow_export_allows_approver_on_another_users_offer(api, workspace_tmp) -> None:  # type: ignore[no-untyped-def]
    client, _, _ = api
    uploaded = upload_gaeb(client, workspace_tmp)
    item_id = uploaded["tender"]["items"][0]["id"]
    body = {
        "supplier_quotes": [quote_payload(item_id)],
        "offer_request": offer_request_payload(),
    }
    pending = client.post(
        f"/api/v1/tenders/{uploaded['tender_id']}/workflow",
        json=body,
        headers=auth(SALES_TOKEN),
    )
    assert pending.status_code == 200, pending.text
    pending_offer = pending.json()["offer"]
    assert pending_offer["owner"] == "sales-user"

    approved = client.post(
        "/api/v1/approvals/approve",
        json={"offer": pending_offer},
        headers=auth(ADMIN_TOKEN),
    )
    assert approved.status_code == 200, approved.text
    approved_offer = approved.json()["offer"]
    assert approved_offer["approved_by"] == "admin-user"

    export_name = "approver-export.x84"
    exported = client.post(
        f"/api/v1/tenders/{uploaded['tender_id']}/workflow",
        json={
            **body,
            "offer": approved_offer,
            "export_path": export_name,
        },
        headers=auth(ADMIN_TOKEN),
    )

    assert exported.status_code == 200, exported.text
    assert exported.json()["status"] == "exported"
    assert (workspace_tmp / "gaeb-exports" / export_name).is_file()


def test_workflow_preserves_the_tender_owner_on_the_draft(api, workspace_tmp) -> None:  # type: ignore[no-untyped-def]
    client, app, _ = api
    app.dependency_overrides[get_user_repository] = lambda: FakeUserRepository()
    uploaded = upload_gaeb(client, workspace_tmp)
    item_id = uploaded["tender"]["items"][0]["id"]
    owner_response = client.patch(
        f"/api/v1/tenders/{uploaded['tender_id']}/owner",
        json={"owner": "sales-b"},
        headers=auth(ADMIN_TOKEN),
    )
    assert owner_response.status_code == 200, owner_response.text

    pending = client.post(
        f"/api/v1/tenders/{uploaded['tender_id']}/workflow",
        json={
            "supplier_quotes": [quote_payload(item_id)],
            "offer_request": offer_request_payload(),
        },
        headers=auth(ADMIN_TOKEN),
    )

    assert pending.status_code == 200, pending.text
    assert pending.json()["offer"]["owner"] == "sales-b"


def test_approval_rbac_and_verification(api, workspace_tmp) -> None:  # type: ignore[no-untyped-def]
    client, _, _ = api
    uploaded = upload_gaeb(client, workspace_tmp)
    item_id = uploaded["tender"]["items"][0]["id"]
    body = {
        "supplier_quotes": [quote_payload(item_id)],
        "offer_request": offer_request_payload(),
    }
    pending = client.post(
        f"/api/v1/tenders/{uploaded['tender_id']}/workflow",
        json=body,
        headers=auth(SALES_TOKEN),
    ).json()
    offer = CustomerOffer.model_validate_json(json.dumps(pending["offer"]))
    signed = sign_offer(
        offer,
        PRIVATE_KEY_HEX,
        approver="C. Mueller",
        approved_at=datetime(2026, 1, 15, 9, 0, tzinfo=UTC),
    )

    # Sales role cannot approve.
    forbidden = client.post(
        "/api/v1/approvals/approve",
        json={
            "offer": signed.model_dump(mode="json"),
            "approved_at": "2026-01-15T09:00:00Z",
        },
        headers=auth(SALES_TOKEN),
    )
    assert forbidden.status_code == 403

    approved = client.post(
        "/api/v1/approvals/approve",
        json={
            "offer": signed.model_dump(mode="json"),
            "approved_at": "2026-01-15T09:00:00Z",
            "invoice": {
                "buyer": {
                    "street": "Rathausstr. 2",
                    "city": "Musterstadt",
                    "postal_code": "12345",
                    "email": "einkauf@musterstadt.de",
                },
                "buyer_reference": "991-03730-19",
                "due_date": "2026-02-14",
                "iban": "DE89370400440532013000",
            },
        },
        headers=auth(APPROVER_TOKEN),
    )
    assert approved.status_code == 200, approved.text
    assert approved.json()["artifacts"]["xrechnung"]["object_name"].endswith("invoice.xml")

    verify = client.post(
        "/api/v1/approvals/verify",
        json={"offer": approved.json()["offer"]},
        headers=auth(APPROVER_TOKEN),
    )
    assert verify.status_code == 200
    assert verify.json()["valid"] is True

    xml = client.get(
        f"/api/v1/approvals/{offer.offer_number}/documents/xrechnung",
        headers=auth(APPROVER_TOKEN),
    )
    assert xml.status_code == 200
    assert b"CrossIndustryInvoice" not in xml.content  # XRechnung is UBL
    assert b"<Invoice" in xml.content

    pdf = client.get(
        f"/api/v1/approvals/{offer.offer_number}/documents/zugferd",
        headers=auth(APPROVER_TOKEN),
    )
    assert pdf.status_code == 200
    assert pdf.content.startswith(b"%PDF-")


def test_approved_offer_exports_and_downloads_x84(api, workspace_tmp) -> None:  # type: ignore[no-untyped-def]
    client, app, _ = api
    uploaded = upload_gaeb(client, workspace_tmp)
    item_id = uploaded["tender"]["items"][0]["id"]
    body = {
        "supplier_quotes": [quote_payload(item_id)],
        "offer_request": offer_request_payload(),
    }
    pending = client.post(
        f"/api/v1/tenders/{uploaded['tender_id']}/workflow",
        json=body,
        headers=auth(SALES_TOKEN),
    )
    assert pending.status_code == 200, pending.text
    offer = CustomerOffer.model_validate_json(json.dumps(pending.json()["offer"]))
    signed = sign_offer(
        offer,
        PRIVATE_KEY_HEX,
        approver="C. Mueller",
        approved_at=datetime(2026, 1, 15, 9, 0, tzinfo=UTC),
    )

    approved = client.post(
        "/api/v1/approvals/approve",
        json={"offer": signed.model_dump(mode="json")},
        headers=auth(APPROVER_TOKEN),
    )
    assert approved.status_code == 200, approved.text
    approved_offer = approved.json()["offer"]
    offer_id = approved_offer["id"]

    exported = client.post(f"/api/v1/offers/{offer_id}/x84", headers=auth(APPROVER_TOKEN))
    assert exported.status_code == 200, exported.text
    assert b"<GAEB" in exported.content
    assert "attachment" in exported.headers["content-disposition"]

    download = client.get(f"/api/v1/offers/{offer_id}/x84", headers=auth(APPROVER_TOKEN))
    assert download.status_code == 200
    assert download.content == exported.content

    stored = app.state.test_offers.offers[offer.offer_number]
    assert stored.gaeb_export_path is not None
    assert Path(stored.gaeb_export_path).is_file()


def test_unapproved_offer_cannot_export_x84(api, workspace_tmp) -> None:  # type: ignore[no-untyped-def]
    client, _, _ = api
    uploaded = upload_gaeb(client, workspace_tmp)
    item_id = uploaded["tender"]["items"][0]["id"]
    body = {
        "supplier_quotes": [quote_payload(item_id)],
        "offer_request": offer_request_payload(),
    }
    pending = client.post(
        f"/api/v1/tenders/{uploaded['tender_id']}/workflow",
        json=body,
        headers=auth(SALES_TOKEN),
    )
    assert pending.status_code == 200, pending.text
    offer_id = pending.json()["offer"]["id"]

    exported = client.post(f"/api/v1/offers/{offer_id}/x84", headers=auth(APPROVER_TOKEN))

    assert exported.status_code == 409
    assert "approved" in exported.json()["detail"]


def test_infected_upload_is_rejected(api, workspace_tmp) -> None:  # type: ignore[no-untyped-def]
    client, app, _ = api
    app.dependency_overrides[get_clamav_scanner] = lambda: InfectedScanner()
    path = build_x83(workspace_tmp / "infected.X83")

    response = client.post(
        "/api/v1/tenders/upload",
        files={"file": ("infected.X83", path.read_bytes(), "application/xml")},
        headers=auth(SALES_TOKEN),
    )

    assert response.status_code == 422
    assert "malware detected" in response.text
    assert app.state.test_audit.entries[-1]["clean"] is False
    assert app.state.test_audit.entries[-1]["signature"] == "Eicar-Test-Signature"


def test_missing_bearer_is_401(api) -> None:  # type: ignore[no-untyped-def]
    client, _, _ = api
    response = client.post(
        "/api/v1/tenders/upload",
        files={"file": ("x.x83", b"not xml", "application/xml")},
    )
    assert response.status_code == 401
