"""Invoice-from-offer API tests with injected repositories (no live database)."""

from __future__ import annotations

from datetime import UTC, date, datetime
from decimal import Decimal
from types import SimpleNamespace
from typing import Any
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient

from src.api.deps import (
    get_audit_service,
    get_invoice_repository,
    get_object_storage,
    get_offer_repository,
    get_quotation_sync_repository,
    get_session,
)
from src.api.security import Role, create_access_token
from src.config import Settings
from src.main import create_app
from src.models.enums import CustomerOfferStatus, InvoiceStatus, UnitOfMeasure
from src.models.schemas import CustomerOffer, CustomerOfferLine, q2, q4
from src.repositories.offer_repository import StoredOffer

NOW = datetime(2026, 3, 1, 9, 0, tzinfo=UTC)


def make_settings() -> Settings:
    return Settings(
        _env_file=None,
        database_url=None,
        app_env="test",
        jwt_secret_key="invoice-create-jwt-secret-32-bytes",
        api_admin_password="test-admin-password",
        company_name="OneEuro",
        company_street="Wohltbergstr. 21",
        company_postal_code="38440",
        company_city="Wolfsburg",
        company_vat_id="DE123456789",
        company_iban="DE89370400440532013000",
        company_email="sales@oneeuro.net",
    )


SETTINGS = make_settings()
ADMIN = {"Authorization": f"Bearer {create_access_token(SETTINGS, 'admin', [Role.ADMIN])}"}
SALES_A = {"Authorization": f"Bearer {create_access_token(SETTINGS, 'sales-a', [Role.SALES])}"}
SALES_B = {"Authorization": f"Bearer {create_access_token(SETTINGS, 'sales-b', [Role.SALES])}"}


def make_offer(
    *,
    status: CustomerOfferStatus = CustomerOfferStatus.APPROVED,
    owner: str = "sales-a",
) -> CustomerOffer:
    cost = Decimal("10.0000")
    margin = Decimal("0.15")
    unit_price = q4(cost * (Decimal(1) + margin))
    line = CustomerOfferLine(
        position_number="1.1",
        description="Nitrilhandschuhe blau Gr. M",
        quantity=Decimal("10.0000"),
        unit=UnitOfMeasure.KARTON,
        cost_unit_price_net=cost,
        margin_rate=margin,
        unit_price_net=unit_price,
        total_net=q2(Decimal("10.0000") * unit_price),
    )
    net = line.total_net
    vat = q2(net * Decimal("0.19"))
    offer = CustomerOffer(
        offer_number="AN-2026-5000",
        customer_name="Stadt Muster",
        customer_contact_email="einkauf@example.com",
        status=CustomerOfferStatus.DRAFT,
        lines=[line],
        margin_rate=margin,
        total_net=net,
        total_vat=vat,
        total_gross=q2(net + vat),
        valid_until=date(2026, 12, 31),
        owner=owner,
        approved_at=NOW,
        approved_by="approver-user",
    )
    if status is CustomerOfferStatus.DRAFT:
        return offer
    return offer.model_copy(
        update={
            "status": status,
            "ed25519_approval_signature": "a" * 128,
            "approval_payload_hash": "b" * 64,
        }
    )


class FakeSession:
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


class FakeOfferRepository:
    def __init__(self, offers: list[CustomerOffer]) -> None:
        self.offers = offers

    async def get(self, offer_id: UUID) -> StoredOffer | None:
        for offer in self.offers:
            if offer.id == offer_id:
                return StoredOffer(offer=offer, created=False)
        return None

    async def save(self, offer: CustomerOffer, *, commit: bool = True) -> StoredOffer:
        created = not any(item.id == offer.id for item in self.offers)
        self.offers = [offer if item.id == offer.id else item for item in self.offers]
        if created:
            self.offers.append(offer)
        return StoredOffer(offer=offer, created=created)

    async def list(
        self,
        *,
        limit: int = 50,
        offset: int = 0,
        owner: str | None = None,
        status: CustomerOfferStatus | None = None,
        tender_id: UUID | None = None,
    ) -> list[CustomerOffer]:
        values = [
            offer
            for offer in self.offers
            if (owner is None or offer.owner == owner) and (status is None or offer.status == status)
        ]
        return values[offset : offset + limit]


class FakeInvoiceRepository:
    def __init__(self) -> None:
        self.existing: SimpleNamespace | None = None
        self.created: list[SimpleNamespace] = []
        self.attached: list[dict[str, Any]] = []

    async def get_by_offer(self, offer_id: UUID) -> SimpleNamespace | None:
        if self.existing is not None and self.existing.offer_id == offer_id:
            return self.existing
        return None

    async def create(
        self,
        invoice: Any,
        *,
        offer_id: UUID,
        actor: str | None = None,
        allow_reissue: bool = False,
        commit: bool = True,
    ) -> SimpleNamespace:
        number = f"INV-2026-{len(self.created) + 1:04d}"
        numbered = invoice.model_copy(update={"invoice_number": number})
        record = SimpleNamespace(
            id=uuid4(),
            offer_id=offer_id,
            invoice=numbered,
            status=InvoiceStatus.ISSUED,
            artifacts={},
            as_dict=lambda: {
                "id": str(record.id),
                "offer_id": str(offer_id),
                "invoice_number": number,
                "status": "ISSUED",
                "total_gross": str(numbered.total_gross),
            },
        )
        self.created.append(record)
        self.existing = record
        return record

    async def attach_artifacts(self, invoice_id: UUID, artifacts: dict[str, Any]) -> SimpleNamespace:
        assert self.existing is not None
        self.existing.artifacts = dict(artifacts)
        self.attached.append(dict(artifacts))
        return self.existing

    async def events(self, invoice_id: UUID) -> list[dict[str, Any]]:
        return [{"event_type": "ISSUED", "sequence": 1}]


class FakeStorage:
    def __init__(self) -> None:
        self.objects: dict[str, bytes] = {}

    async def put_bytes(self, object_name: str, data: bytes, content_type: str) -> str:
        self.objects[object_name] = data
        return object_name


class FakeAudit:
    def __init__(self) -> None:
        self.events: list[dict[str, Any]] = []

    async def append(self, **kwargs: Any) -> None:
        self.events.append(kwargs)


@pytest.fixture()
def api() -> Any:
    offer = make_offer()
    app = create_app(SETTINGS, run_startup_checks=False)
    invoices = FakeInvoiceRepository()
    offers = FakeOfferRepository([offer])
    storage = FakeStorage()
    audit = FakeAudit()

    async def fake_session() -> Any:
        yield FakeSession()

    app.dependency_overrides[get_session] = fake_session
    app.dependency_overrides[get_invoice_repository] = lambda: invoices
    app.dependency_overrides[get_offer_repository] = lambda: offers
    app.dependency_overrides[get_object_storage] = lambda: storage
    app.dependency_overrides[get_audit_service] = lambda: audit
    app.dependency_overrides[get_quotation_sync_repository] = FakeQuotationSyncRepository

    with TestClient(app) as client:
        yield SimpleNamespace(
            client=client,
            invoices=invoices,
            offers=offers,
            storage=storage,
            audit=audit,
            offer=offer,
        )


def invoice_body(*, offer_id: UUID, due_date: str = "2026-04-15") -> dict[str, Any]:
    return {
        "offer_id": str(offer_id),
        "buyer": {
            "street": "Rathausstr. 2",
            "city": "Musterstadt",
            "postal_code": "12345",
            "country_code": "DE",
            "vat_id": "DE999999999",
            "email": "einkauf@example.com",
        },
        "buyer_reference": "991-03730-19",
        "due_date": due_date,
        "payment_terms": "14 Tage netto",
    }


def test_create_invoice_from_an_approved_offer(api: Any) -> None:
    response = api.client.post(
        "/api/v1/invoices",
        json=invoice_body(offer_id=api.offer.id),
        headers=SALES_A,
    )

    assert response.status_code == 201, response.text
    body = response.json()
    assert body["invoice"]["invoice_number"] == "INV-2026-0001"
    assert set(body["artifacts"]) == {"xrechnung", "zugferd"}
    assert body["events"][0]["event_type"] == "ISSUED"
    assert any(name.endswith(".xml") for name in api.storage.objects)
    assert any(name.endswith(".pdf") for name in api.storage.objects)
    invoice_id = body["invoice"]["id"]
    for document_format in ("xrechnung", "zugferd"):
        assert body["artifacts"][document_format]["download_url"] == (
            f"/api/v1/invoices/{invoice_id}/documents/{document_format}"
        )
    persisted_offer = api.offers.offers[0]
    assert set(persisted_offer.invoice_artifacts) == {"xrechnung", "zugferd"}
    assert persisted_offer.invoice_artifacts["xrechnung"]["download_url"].endswith(
        f"/api/v1/invoices/{invoice_id}/documents/xrechnung"
    )
    assert api.audit.events[-1]["event_type"] is not None
    assert api.audit.events[-1]["event_type"].value == "INVOICE_ISSUED"


def test_delayed_invoice_uses_the_issuance_date_not_the_approval_date(api: Any) -> None:
    response = api.client.post(
        "/api/v1/invoices",
        json=invoice_body(offer_id=api.offer.id, due_date="2099-04-15"),
        headers=SALES_A,
    )

    assert response.status_code == 201, response.text
    assert len(api.invoices.created) == 1
    issued = api.invoices.created[0].invoice.issue_date
    assert issued == datetime.now(UTC).date()
    assert issued != NOW.date()


def test_explicit_invoice_issue_date_is_respected(api: Any) -> None:
    request = invoice_body(offer_id=api.offer.id, due_date="2099-04-15")
    request["issue_date"] = "2099-02-15"
    response = api.client.post(
        "/api/v1/invoices",
        json=request,
        headers=SALES_A,
    )

    assert response.status_code == 201, response.text
    assert api.invoices.created[0].invoice.issue_date == date(2099, 2, 15)


def test_create_invoice_rejects_drafts_and_duplicate_active_invoices(api: Any) -> None:
    draft = make_offer(status=CustomerOfferStatus.DRAFT)
    api.offers.offers.append(draft)

    draft_response = api.client.post(
        "/api/v1/invoices",
        json=invoice_body(offer_id=draft.id),
        headers=SALES_A,
    )
    assert draft_response.status_code == 409, draft_response.text

    first = api.client.post(
        "/api/v1/invoices",
        json=invoice_body(offer_id=api.offer.id),
        headers=SALES_A,
    )
    second = api.client.post(
        "/api/v1/invoices",
        json=invoice_body(offer_id=api.offer.id),
        headers=SALES_A,
    )
    assert first.status_code == 201, first.text
    assert second.status_code == 422
    assert "already has active invoice" in second.text


def test_create_invoice_allows_reissue_after_cancellation(api: Any) -> None:
    first = api.client.post(
        "/api/v1/invoices",
        json=invoice_body(offer_id=api.offer.id),
        headers=SALES_A,
    )
    assert first.status_code == 201, first.text

    api.invoices.existing.status = InvoiceStatus.CANCELLED
    reissued = api.client.post(
        "/api/v1/invoices",
        json=invoice_body(offer_id=api.offer.id),
        headers=SALES_A,
    )

    assert reissued.status_code == 201, reissued.text
    assert reissued.json()["invoice"]["invoice_number"] == "INV-2026-0002"
    assert any(name.startswith("invoices/") for name in api.storage.objects)
    reissued_id = reissued.json()["invoice"]["id"]
    reissued_artifacts = reissued.json()["artifacts"]
    for document_format in ("xrechnung", "zugferd"):
        artifact = reissued_artifacts[document_format]
        assert artifact["download_url"] == (f"/api/v1/invoices/{reissued_id}/documents/{document_format}")
        assert "INV-2026-0002" in artifact["object_name"]
    assert set(api.offers.offers[0].invoice_artifacts) == {"xrechnung", "zugferd"}


def test_create_invoice_enforces_offer_ownership(api: Any) -> None:
    response = api.client.post(
        "/api/v1/invoices",
        json=invoice_body(offer_id=api.offer.id),
        headers=SALES_B,
    )

    assert response.status_code == 403
    assert api.invoices.created == []


def test_eligible_offers_hide_active_invoices_and_include_terminal_ones(api: Any) -> None:
    api.offers.offers.append(make_offer(status=CustomerOfferStatus.DRAFT))
    candidates = api.client.get("/api/v1/invoices/eligible-offers", headers=ADMIN)
    assert candidates.status_code == 200, candidates.text
    assert [offer["offer_number"] for offer in candidates.json()["offers"]] == ["AN-2026-5000"]

    api.invoices.existing = SimpleNamespace(
        offer_id=api.offer.id,
        status=InvoiceStatus.ISSUED,
        invoice=SimpleNamespace(invoice_number="INV-2026-0001"),
    )
    hidden = api.client.get("/api/v1/invoices/eligible-offers", headers=ADMIN)
    assert hidden.json()["offers"] == []

    api.invoices.existing.status = InvoiceStatus.CREDITED
    credited = api.client.get("/api/v1/invoices/eligible-offers", headers=ADMIN)
    assert [offer["offer_number"] for offer in credited.json()["offers"]] == ["AN-2026-5000"]
