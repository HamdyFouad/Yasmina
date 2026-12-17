"""Offer persistence, idempotent approval and ownership API tests."""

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
    get_email_account_service,
    get_erpnext_client,
    get_invoice_repository,
    get_object_storage,
    get_offer_repository,
    get_quotation_sync_repository,
    get_session,
    get_smtp_notifier,
    get_tender_repository,
    get_workflow_checkpointer,
)
from src.api.security import Role, create_access_token
from src.config import Settings
from src.integrations.erpnext_client import ERPQuotation
from src.integrations.minio_client import ObjectStorageError
from src.main import create_app
from src.models.enums import (
    AuditEventType,
    CustomerOfferStatus,
    InvoiceStatus,
    TenderStatus,
    UnitOfMeasure,
)
from src.models.schemas import CustomerOffer, CustomerOfferLine, q2, q4
from src.repositories.offer_repository import StoredOffer
from src.services.approval_service import (
    approval_payload,
    generate_keypair,
    sign_offer,
    verify_offer_signature,
)
from src.services.email_accounts import EmailNotFoundError

PRIVATE_KEY, PUBLIC_KEY = generate_keypair()
JWT_SECRET = "test-offer-jwt-secret-with-at-least-32-bytes"
NOW = datetime(2026, 1, 15, 9, 0, tzinfo=UTC)


def make_settings() -> Settings:
    return Settings(
        _env_file=None,
        database_url=None,
        jwt_secret_key=JWT_SECRET,
        api_admin_password="test-admin-password",
        ed25519_approval_public_key=PUBLIC_KEY,
        ed25519_approval_private_key=PRIVATE_KEY,
        company_name="Yasmina GmbH",
        company_street="Hauptstr. 1",
        company_city="Berlin",
        company_postal_code="10115",
        company_vat_id="DE123456789",
        company_iban="DE89370400440532013000",
        company_email="rechnung@bayerclean.de",
        company_phone="+49 941 123456",
    )


SETTINGS = make_settings()


def token(subject: str, role: Role) -> str:
    return create_access_token(SETTINGS, subject, [role])


SALES_A = token("sales-a", Role.SALES)
SALES_B = token("sales-b", Role.SALES)
VIEWER = token("viewer-user", Role.VIEWER)
ADMIN = token("admin-user", Role.ADMIN)
APPROVER = token("approver-user", Role.APPROVER)


def auth(value: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {value}"}


def make_offer(
    *,
    offer_number: str = "AN-2026-0100",
    customer: str = "Stadt Muster",
    tender_id: UUID | None = None,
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
    return CustomerOffer(
        offer_number=offer_number,
        customer_name=customer,
        customer_contact_email="einkauf@example.com",
        tender_id=tender_id,
        status=CustomerOfferStatus.DRAFT,
        lines=[line],
        margin_rate=margin,
        total_net=net,
        total_vat=vat,
        total_gross=q2(net + vat),
        valid_until=date(2026, 12, 31),
    )


class FakeSession:
    async def commit(self) -> None:
        return None

    async def rollback(self) -> None:
        return None

    async def get(self, model: Any, key: Any) -> None:
        return None


class FakeInvoiceRepository:
    def __init__(self) -> None:
        self.records: dict[UUID, Any] = {}

    async def get_by_offer(self, offer_id: UUID) -> Any | None:
        return self.records.get(offer_id)

    async def create(
        self,
        invoice: Any,
        *,
        offer_id: UUID,
        actor: str | None = None,
        allow_reissue: bool = False,
        commit: bool = True,
    ) -> Any:
        numbered = invoice.model_copy(update={"invoice_number": "INV-2026-0001"})
        record = SimpleNamespace(id=uuid4(), invoice=numbered)
        self.records[offer_id] = record
        return record

    async def attach_artifacts(self, invoice_id: UUID, artifacts: dict[str, Any]) -> Any:
        return None


class FakeOfferRepository:
    def __init__(self) -> None:
        self.offers: dict[str, CustomerOffer] = {}
        self.linked_invoices: set[UUID] = set()

    async def get_by_number(self, offer_number: str) -> StoredOffer | None:
        offer = self.offers.get(offer_number)
        return StoredOffer(offer=offer, created=False) if offer is not None else None

    async def get(self, offer_id: UUID) -> StoredOffer | None:
        for offer in self.offers.values():
            if offer.id == offer_id:
                return StoredOffer(offer=offer, created=False)
        return None

    async def has_linked_invoices(self, offer_id: UUID) -> bool:
        return offer_id in self.linked_invoices

    async def delete(self, offer_id: UUID) -> None:
        for number, offer in list(self.offers.items()):
            if offer.id == offer_id:
                del self.offers[number]
                return

    async def save(self, offer: CustomerOffer, *, commit: bool = True) -> StoredOffer:
        created = offer.offer_number not in self.offers
        self.offers[offer.offer_number] = offer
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
        values = list(self.offers.values())
        if owner is not None:
            values = [offer for offer in values if offer.owner == owner]
        if status is not None:
            values = [offer for offer in values if offer.status == status]
        if tender_id is not None:
            values = [offer for offer in values if offer.tender_id == tender_id]
        return values[offset : offset + limit]

    async def count(
        self,
        *,
        owner: str | None = None,
        status: CustomerOfferStatus | None = None,
        tender_id: UUID | None = None,
    ) -> int:
        values = list(self.offers.values())
        if owner is not None:
            values = [offer for offer in values if offer.owner == owner]
        if status is not None:
            values = [offer for offer in values if offer.status == status]
        if tender_id is not None:
            values = [offer for offer in values if offer.tender_id == tender_id]
        return len(values)


class FakeStorage:
    def __init__(self) -> None:
        self.objects: dict[str, bytes] = {}

    async def put_bytes(self, object_name: str, data: bytes, content_type: str) -> str:
        self.objects[object_name] = data
        return object_name

    async def exists(self, object_name: str) -> bool:
        return object_name in self.objects

    async def get_bytes(self, object_name: str) -> bytes:
        return self.objects[object_name]


class FailingStorage(FakeStorage):
    """Storage double that fails the artifact upload after the approval persisted."""

    async def put_bytes(self, object_name: str, data: bytes, content_type: str) -> str:
        raise ObjectStorageError("MinIO is unavailable")


class FakeERPNext:
    configured = True

    def __init__(self) -> None:
        self.calls: list[CustomerOffer] = []

    async def create_quotation(self, offer: CustomerOffer) -> ERPQuotation:
        self.calls.append(offer)
        return ERPQuotation(
            name="QTN-2026-0001",
            title=f"Yasmina {offer.offer_number}",
            created=True,
            payload={},
        )


class FakeAudit:
    def __init__(self) -> None:
        self.events: list[dict[str, Any]] = []

    async def append(self, **kwargs: Any) -> None:
        self.events.append(kwargs)

    def event_types(self) -> list[AuditEventType]:
        return [event["event_type"] for event in self.events]


class FakeQuotationSyncRepository:
    def __init__(self) -> None:
        self.jobs: dict[UUID, Any] = {}
        self.documents: dict[tuple[str, str, UUID], Any] = {}

    async def enqueue(
        self,
        offer_id: UUID,
        *,
        offer_number: str,
        max_attempts: int = 6,
        commit: bool = True,
    ) -> tuple[Any, bool]:
        existing = self.jobs.get(offer_id)
        if existing is not None:
            return existing, False
        job = SimpleNamespace(
            id=uuid4(),
            offer_id=offer_id,
            offer_number=offer_number,
            status="pending",
            attempts=0,
            max_attempts=max_attempts,
        )
        self.jobs[offer_id] = job
        return job, True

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
    ) -> tuple[Any, bool]:
        key = (doctype, reference_type, reference_id)
        existing = self.documents.get(key)
        if existing is not None:
            return existing, False
        job = SimpleNamespace(
            id=uuid4(),
            doctype=doctype,
            reference_type=reference_type,
            reference_id=reference_id,
            offer_number=reference,
            offer_id=offer_id,
            payload=payload or {},
            status="pending",
            attempts=0,
            max_attempts=max_attempts,
        )
        self.documents[key] = job
        return job, True


class FakeTender:
    """Minimal tender row so the status route can read and mutate it."""

    def __init__(self, id: UUID, status: TenderStatus) -> None:
        self.id = id
        self.status = status


class FakeTenderRepository:
    def __init__(self) -> None:
        self.tenders: dict[UUID, FakeTender] = {}

    async def get(self, tender_id: UUID) -> SimpleNamespace | None:
        tender = self.tenders.get(tender_id)
        return SimpleNamespace(tender=tender, created=False) if tender is not None else None

    async def set_status(self, tender_id: UUID, status: TenderStatus) -> bool:
        tender = self.tenders.get(tender_id)
        if tender is None:
            return False
        tender.status = status
        return True


class FakeEmailAccountService:
    def __init__(self) -> None:
        self.account_id = uuid4()
        self.available = False
        self.sent: list[SimpleNamespace] = []

    async def default_account(self) -> SimpleNamespace:
        if not self.available:
            raise EmailNotFoundError("no active default Zoho Mail account is connected")
        return SimpleNamespace(id=self.account_id)

    async def send_message(self, account_id: UUID, **kwargs: Any) -> SimpleNamespace:
        self.sent.append(SimpleNamespace(account_id=account_id, **kwargs))
        return SimpleNamespace(id=uuid4())


class FakeSmtpNotifier:
    def __init__(self) -> None:
        self.configured = True
        self.offers: list[SimpleNamespace] = []

    async def send_offer(self, recipient: str, **kwargs: Any) -> bool:
        self.offers.append(SimpleNamespace(recipient=recipient, **kwargs))
        return True


@pytest.fixture()
def api() -> Any:
    app = create_app(SETTINGS, run_startup_checks=False)
    repository = FakeOfferRepository()
    storage = FakeStorage()
    erpnext = FakeERPNext()
    session = FakeSession()
    sync_jobs = FakeQuotationSyncRepository()
    audit = FakeAudit()
    tenders = FakeTenderRepository()
    email_service = FakeEmailAccountService()
    smtp = FakeSmtpNotifier()
    invoices = FakeInvoiceRepository()

    async def fake_session() -> Any:
        yield session

    app.dependency_overrides[get_session] = fake_session
    app.dependency_overrides[get_offer_repository] = lambda: repository
    app.dependency_overrides[get_invoice_repository] = lambda: invoices
    app.dependency_overrides[get_object_storage] = lambda: storage
    app.dependency_overrides[get_erpnext_client] = lambda: erpnext
    app.dependency_overrides[get_audit_service] = lambda: audit
    app.dependency_overrides[get_quotation_sync_repository] = lambda: sync_jobs
    app.dependency_overrides[get_tender_repository] = lambda: tenders
    app.dependency_overrides[get_email_account_service] = lambda: email_service
    app.dependency_overrides[get_smtp_notifier] = lambda: smtp
    app.dependency_overrides[get_workflow_checkpointer] = lambda: None

    with TestClient(app) as client:
        yield SimpleNamespace(
            client=client,
            app=app,
            repository=repository,
            storage=storage,
            erpnext=erpnext,
            sync_jobs=sync_jobs,
            audit=audit,
            tenders=tenders,
            email_service=email_service,
            smtp=smtp,
            invoices=invoices,
        )


def seed_draft(api: Any, offer: CustomerOffer, *, owner: str | None = "sales-a") -> CustomerOffer:
    draft = offer.model_copy(update={"owner": offer.owner or owner})
    api.repository.offers[draft.offer_number] = draft
    return draft


def approval_body(offer: CustomerOffer, *, owner: str = "sales-a") -> dict[str, Any]:
    return {
        "offer": offer.model_dump(mode="json"),
        "approved_at": "2026-01-15T09:00:00Z",
        "owner": owner,
        "invoice": {
            "buyer": {
                "street": "Rathausstr. 2",
                "city": "Musterstadt",
                "postal_code": "12345",
            },
            "buyer_reference": "991-03730-19",
            "due_date": "2026-02-14",
        },
    }


def test_four_eyes_rejects_sales_owner_as_approver(api: Any) -> None:
    offer = make_offer()
    seed_draft(api, offer, owner="sales-a")
    owner_approver = create_access_token(
        SETTINGS,
        "sales-a",
        [Role.SALES, Role.APPROVER],
    )

    response = api.client.post(
        "/api/v1/approvals/approve",
        json=approval_body(offer, owner="sales-a"),
        headers=auth(owner_approver),
    )

    assert response.status_code == 403
    assert "four-eyes" in response.text
    stored = api.repository.offers[offer.offer_number]
    assert stored.status is CustomerOfferStatus.DRAFT
    assert stored.ed25519_approval_signature is None


def test_self_approval_opt_in_marks_the_signed_payload_and_audit(
    api: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(SETTINGS, "allow_self_approval", True)
    offer = make_offer(offer_number="AN-2026-0050")
    seed_draft(api, offer, owner="sales-a")
    owner_approver = create_access_token(
        SETTINGS,
        "sales-a",
        [Role.SALES, Role.APPROVER],
    )

    response = api.client.post(
        "/api/v1/approvals/approve",
        json=approval_body(offer, owner="sales-a"),
        headers=auth(owner_approver),
    )

    assert response.status_code == 200, response.text
    persisted = api.repository.offers[offer.offer_number]
    assert persisted.owner == "sales-a"
    assert persisted.approved_by == "sales-a"
    assert verify_offer_signature(persisted, PUBLIC_KEY) is True
    payload = approval_payload(
        persisted,
        approver=persisted.approved_by,
        approved_at=persisted.approved_at,
    )
    assert payload["self_approved"] is True
    approval_event = api.audit.events[-1]
    assert approval_event["event_type"] is AuditEventType.OFFER_APPROVED
    assert approval_event["payload"]["self_approved"] is True
    assert approval_event["payload"]["owner"] == "sales-a"


def test_approval_policy_exposes_the_self_approval_flag(api: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    enabled = api.client.get("/api/v1/approvals/policy", headers=auth(APPROVER))
    assert enabled.status_code == 200, enabled.text
    assert enabled.json()["allow_self_approval"] is False

    monkeypatch.setattr(SETTINGS, "allow_self_approval", True)
    allowed = api.client.get("/api/v1/approvals/policy", headers=auth(APPROVER))
    assert allowed.status_code == 200, allowed.text
    assert allowed.json()["allow_self_approval"] is True


def test_server_signs_for_the_authenticated_approver(api: Any) -> None:
    offer = make_offer()
    seed_draft(api, offer)
    spoofed = offer.model_copy(update={"approved_by": "Someone Else"})

    response = api.client.post(
        "/api/v1/approvals/approve",
        json=approval_body(spoofed),
        headers=auth(APPROVER),
    )

    assert response.status_code == 200, response.text
    persisted = api.repository.offers[offer.offer_number]
    assert persisted.approved_by == "approver-user"
    assert persisted.approved_by != spoofed.approved_by
    assert persisted.ed25519_approval_signature is not None
    assert persisted.approval_payload_hash is not None
    assert verify_offer_signature(persisted, PUBLIC_KEY) is True


def test_replay_cannot_overwrite_an_approved_offer(api: Any) -> None:
    first = make_offer()
    seed_draft(api, first)
    second = make_offer(customer="Evil GmbH").model_copy(update={"id": first.id})

    accepted = api.client.post(
        "/api/v1/approvals/approve",
        json=approval_body(first),
        headers=auth(APPROVER),
    )
    rejected = api.client.post(
        "/api/v1/approvals/approve",
        json=approval_body(second),
        headers=auth(APPROVER),
    )

    assert accepted.status_code == 200, accepted.text
    assert rejected.status_code == 409
    assert "different payload" in rejected.text
    assert api.repository.offers[first.offer_number].customer_name == first.customer_name


def test_approval_persists_and_replays_idempotently(api: Any) -> None:
    offer = make_offer()
    seed_draft(api, offer)
    first = api.client.post(
        "/api/v1/approvals/approve",
        json=approval_body(offer),
        headers=auth(APPROVER),
    )
    second = api.client.post(
        "/api/v1/approvals/approve",
        json=approval_body(offer),
        headers=auth(APPROVER),
    )

    assert first.status_code == 200, first.text
    assert second.status_code == 200, second.text
    assert first.json()["created"] is True
    assert second.json()["created"] is False
    assert first.json()["offer"]["owner"] == "sales-a"
    assert first.json()["erpnext"]["status"] == "queued"
    assert first.json()["erpnext"]["created"] is True
    assert second.json()["erpnext"]["status"] == "queued"
    assert second.json()["erpnext"]["created"] is False
    assert first.json()["erpnext"]["job_id"] == second.json()["erpnext"]["job_id"]
    assert len(api.erpnext.calls) == 0
    assert len(api.sync_jobs.jobs) == 1
    assert len(api.storage.objects) == 2  # XRechnung XML + ZUGFeRD PDF

    persisted = api.repository.offers[offer.offer_number]
    assert persisted.status is CustomerOfferStatus.APPROVED
    assert persisted.owner == "sales-a"
    assert persisted.erpnext_quotation_name is None
    assert set(persisted.invoice_artifacts) == {"xrechnung", "zugferd"}
    assert api.storage.objects[persisted.invoice_artifacts["xrechnung"]["object_name"]]
    assert api.storage.objects[persisted.invoice_artifacts["zugferd"]["object_name"]].startswith(b"%PDF-")


def test_same_offer_number_with_different_payload_conflicts(api: Any) -> None:
    first = make_offer()
    seed_draft(api, first)
    second = make_offer(customer="Evil GmbH").model_copy(update={"id": first.id})
    assert first.offer_number == second.offer_number

    accepted = api.client.post("/api/v1/approvals/approve", json=approval_body(first), headers=auth(APPROVER))
    rejected = api.client.post(
        "/api/v1/approvals/approve", json=approval_body(second), headers=auth(APPROVER)
    )

    assert accepted.status_code == 200, accepted.text
    assert rejected.status_code == 409
    assert "different" in rejected.text


def test_offer_read_routes_enforce_sales_ownership(api: Any) -> None:
    offer = make_offer(offer_number="AN-2026-0200")
    seed_draft(api, offer)
    approved = api.client.post(
        "/api/v1/approvals/approve",
        json=approval_body(offer, owner="sales-a"),
        headers=auth(APPROVER),
    )
    assert approved.status_code == 200, approved.text
    offer_id = approved.json()["offer"]["id"]

    own = api.client.get(f"/api/v1/offers/{offer_id}", headers=auth(SALES_A))
    other = api.client.get(f"/api/v1/offers/{offer_id}", headers=auth(SALES_B))
    viewer = api.client.get(f"/api/v1/offers/{offer_id}", headers=auth(VIEWER))
    admin = api.client.get(f"/api/v1/offers/{offer_id}", headers=auth(ADMIN))
    approver = api.client.get(f"/api/v1/offers/{offer_id}", headers=auth(APPROVER))

    assert own.status_code == 200
    assert other.status_code == 403
    assert viewer.status_code == 200
    assert admin.status_code == 200
    assert approver.status_code == 200
    assert own.json()["offer"]["offer_number"] == "AN-2026-0200"

    own_list = api.client.get("/api/v1/offers", headers=auth(SALES_A))
    other_list = api.client.get("/api/v1/offers", headers=auth(SALES_B))
    viewer_list = api.client.get("/api/v1/offers", headers=auth(VIEWER))
    approver_list = api.client.get("/api/v1/offers", headers=auth(APPROVER))
    assert own_list.json()["count"] == 1
    assert other_list.json()["count"] == 0
    assert viewer_list.json()["count"] == 1
    assert approver_list.json()["count"] == 1


def test_missing_offer_is_404(api: Any) -> None:
    response = api.client.get(f"/api/v1/offers/{uuid4()}", headers=auth(VIEWER))
    assert response.status_code == 404


def test_offers_can_be_filtered_by_tender(api: Any) -> None:
    tender_id = uuid4()
    matching = make_offer(offer_number="AN-2026-0300", tender_id=tender_id).model_copy(
        update={"owner": "sales-a"}
    )
    unrelated = make_offer(offer_number="AN-2026-0301", tender_id=uuid4()).model_copy(
        update={"owner": "sales-a"}
    )
    api.repository.offers[matching.offer_number] = matching
    api.repository.offers[unrelated.offer_number] = unrelated

    response = api.client.get(
        "/api/v1/offers",
        params={"tender_id": str(tender_id)},
        headers=auth(SALES_A),
    )

    assert response.status_code == 200, response.text
    assert [offer["offer_number"] for offer in response.json()["offers"]] == ["AN-2026-0300"]
    assert response.json()["count"] == 1


def test_approvers_read_every_offer_and_can_filter_by_owner(api: Any) -> None:
    first = make_offer(offer_number="AN-2026-0400").model_copy(update={"owner": "sales-a"})
    second = make_offer(offer_number="AN-2026-0401").model_copy(update={"owner": "sales-b"})
    api.repository.offers[first.offer_number] = first
    api.repository.offers[second.offer_number] = second

    listing = api.client.get("/api/v1/offers", headers=auth(APPROVER))
    assert listing.status_code == 200, listing.text
    assert listing.json()["count"] == 2

    filtered = api.client.get(
        "/api/v1/offers",
        params={"owner": "sales-b"},
        headers=auth(APPROVER),
    )
    assert filtered.status_code == 200, filtered.text
    assert filtered.json()["count"] == 1
    assert filtered.json()["offers"][0]["offer_number"] == "AN-2026-0401"

    detail = api.client.get(f"/api/v1/offers/{first.id}", headers=auth(APPROVER))
    assert detail.status_code == 200, detail.text
    assert detail.json()["offer"]["offer_number"] == "AN-2026-0400"


def test_sales_and_approver_dual_role_sees_the_global_offer_view(api: Any) -> None:
    foreign = make_offer(offer_number="AN-2026-0500").model_copy(update={"owner": "sales-b"})
    api.repository.offers[foreign.offer_number] = foreign
    dual_role = create_access_token(SETTINGS, "sales-a", [Role.SALES, Role.APPROVER])

    listing = api.client.get("/api/v1/offers", headers=auth(dual_role))
    detail = api.client.get(f"/api/v1/offers/{foreign.id}", headers=auth(dual_role))

    assert listing.status_code == 200, listing.text
    assert listing.json()["count"] == 1
    assert detail.status_code == 200, detail.text
    assert detail.json()["offer"]["offer_number"] == "AN-2026-0500"


def test_pure_sales_users_cannot_escape_their_owner_scope(api: Any) -> None:
    foreign = make_offer(offer_number="AN-2026-0550").model_copy(update={"owner": "sales-b"})
    api.repository.offers[foreign.offer_number] = foreign

    response = api.client.get(
        "/api/v1/offers",
        params={"owner": "sales-b"},
        headers=auth(SALES_A),
    )

    assert response.status_code == 200, response.text
    assert response.json()["count"] == 0


def test_offer_detail_includes_the_server_vat_breakdown(api: Any) -> None:
    offer = make_offer(offer_number="AN-2026-0600")
    api.repository.offers[offer.offer_number] = offer

    response = api.client.get(f"/api/v1/offers/{offer.id}", headers=auth(VIEWER))

    assert response.status_code == 200, response.text
    assert response.json()["vat_breakdown"] == [
        {
            "rate": "0.19",
            "taxable_amount": str(offer.total_net),
            "tax_amount": str(offer.total_vat),
        }
    ]


def test_invoice_generation_failure_keeps_the_signed_approval(api: Any) -> None:
    api.app.dependency_overrides[get_object_storage] = lambda: FailingStorage()
    offer = make_offer(offer_number="AN-2026-0700")
    seed_draft(api, offer)

    response = api.client.post(
        "/api/v1/approvals/approve",
        json=approval_body(offer),
        headers=auth(APPROVER),
    )

    assert response.status_code == 422, response.text
    assert "e-invoice generation failed" in response.text
    persisted = api.repository.offers[offer.offer_number]
    assert persisted.status == CustomerOfferStatus.APPROVED
    assert persisted.ed25519_approval_signature is not None
    assert persisted.invoice_artifacts == {}


def test_invoice_seller_profile_reports_missing_company_address(
    api: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(SETTINGS, "company_street", "   ")
    monkeypatch.setattr(SETTINGS, "company_postal_code", "")

    response = api.client.get("/api/v1/invoices/seller-profile", headers=auth(APPROVER))

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["complete"] is False
    assert body["missing_fields"] == ["COMPANY_STREET", "COMPANY_POSTAL_CODE"]
    assert "Official invoice generation is blocked" in body["message"]
    assert "COMPANY_STREET" in body["message"]
    assert "COMPANY_POSTAL_CODE" in body["message"]
    assert body["required_fields"] == [
        "COMPANY_NAME",
        "COMPANY_STREET",
        "COMPANY_POSTAL_CODE",
        "COMPANY_CITY",
    ]

    monkeypatch.setattr(SETTINGS, "company_street", "Hauptstr. 1")
    monkeypatch.setattr(SETTINGS, "company_postal_code", "10115")

    complete = api.client.get("/api/v1/invoices/seller-profile", headers=auth(APPROVER))

    assert complete.status_code == 200, complete.text
    assert complete.json()["complete"] is True
    assert complete.json()["missing_fields"] == []
    assert complete.json()["message"] is None


def test_invoice_generation_blocks_on_missing_postal_code(api: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(SETTINGS, "company_postal_code", " ")
    offer = make_offer(offer_number="AN-2026-0810")
    seed_draft(api, offer)

    blocked = api.client.post(
        "/api/v1/approvals/approve",
        json=approval_body(offer),
        headers=auth(APPROVER),
    )

    assert blocked.status_code == 422, blocked.text
    assert "Official invoice generation is blocked" in blocked.text
    assert "settings (COMPANY_POSTAL_CODE)" in blocked.text
    persisted = api.repository.offers[offer.offer_number]
    assert persisted.invoice_artifacts == {}


def test_invoice_generation_blocks_on_missing_street_then_succeeds(
    api: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(SETTINGS, "company_street", "")
    offer = make_offer(offer_number="AN-2026-0800")
    seed_draft(api, offer)

    blocked = api.client.post(
        "/api/v1/approvals/approve",
        json=approval_body(offer),
        headers=auth(APPROVER),
    )

    assert blocked.status_code == 422, blocked.text
    assert "Official invoice generation is blocked" in blocked.text
    assert "settings (COMPANY_STREET)" in blocked.text
    assert "COMPANY_POSTAL_CODE" in blocked.text
    persisted = api.repository.offers[offer.offer_number]
    assert persisted.status == CustomerOfferStatus.APPROVED
    assert persisted.ed25519_approval_signature is not None
    assert persisted.invoice_artifacts == {}
    assert api.storage.objects == {}

    monkeypatch.setattr(SETTINGS, "company_street", "Hauptstr. 1")

    accepted = api.client.post(
        "/api/v1/approvals/approve",
        json=approval_body(offer),
        headers=auth(APPROVER),
    )

    assert accepted.status_code == 200, accepted.text
    persisted = api.repository.offers[offer.offer_number]
    assert set(persisted.invoice_artifacts) == {"xrechnung", "zugferd"}
    assert len(api.storage.objects) == 2


def test_offer_list_and_detail_expose_the_supplier_identity(api: Any) -> None:
    supplier_id = uuid4()
    source_email_id = uuid4()
    offer = make_offer(offer_number="DRAFT-SUPPLIER1").model_copy(
        update={
            "supplier_id": supplier_id,
            "supplier_name": "NT PAPER",
            "supplier_email": "quotes@nt-paper.example",
            "source_email_id": source_email_id,
            "source_email_subject": "Re: RFQ TED-297828-2026",
        }
    )
    api.repository.offers[offer.offer_number] = offer

    detail = api.client.get(f"/api/v1/offers/{offer.id}", headers=auth(VIEWER))
    assert detail.status_code == 200, detail.text
    payload = detail.json()["offer"]
    assert payload["supplier_id"] == str(supplier_id)
    assert payload["supplier_name"] == "NT PAPER"
    assert payload["supplier_email"] == "quotes@nt-paper.example"
    assert payload["source_email_id"] == str(source_email_id)
    assert payload["source_email_subject"] == "Re: RFQ TED-297828-2026"

    listing = api.client.get("/api/v1/offers", headers=auth(VIEWER))
    assert listing.status_code == 200, listing.text
    listed = listing.json()["offers"][0]
    assert listed["offer_number"] == "DRAFT-SUPPLIER1"
    assert listed["supplier_name"] == "NT PAPER"
    assert listed["supplier_email"] == "quotes@nt-paper.example"
    assert listed["source_email_id"] == str(source_email_id)


def test_offer_without_a_supplier_serialises_null_identity_fields(api: Any) -> None:
    offer = make_offer(offer_number="AN-2026-0900")
    api.repository.offers[offer.offer_number] = offer

    response = api.client.get(f"/api/v1/offers/{offer.id}", headers=auth(VIEWER))

    assert response.status_code == 200, response.text
    payload = response.json()["offer"]
    assert payload["supplier_id"] is None
    assert payload["supplier_name"] is None
    assert payload["supplier_email"] is None
    assert payload["source_email_id"] is None
    assert payload["source_email_subject"] is None


# ---------------------------------------------------------------------------
# Phase 2: draft editing, deletion, Angebot PDF, send and lifecycle
# ---------------------------------------------------------------------------


def approved_offer(
    *,
    offer_number: str = "AN-2026-1000",
    owner: str = "sales-a",
    tender_id: UUID | None = None,
    email: str | None = "einkauf@example.com",
) -> CustomerOffer:
    draft = make_offer(offer_number=offer_number, tender_id=tender_id)
    return draft.model_copy(
        update={
            "owner": owner,
            "customer_contact_email": email,
            "status": CustomerOfferStatus.APPROVED,
            "ed25519_approval_signature": "c2lnbmF0dXJl" * 8,
            "approval_payload_hash": "a" * 64,
            "approved_by": "approver-user",
            "approved_at": NOW,
        }
    )


def pdf_text(response: Any) -> str:
    from io import BytesIO

    from pypdf import PdfReader

    reader = PdfReader(BytesIO(response.content))
    return "\n".join(page.extract_text() or "" for page in reader.pages)


def test_patch_draft_offer_recalculates_totals_and_audits(api: Any) -> None:
    draft = make_offer(offer_number="AN-2026-1000").model_copy(update={"owner": "sales-a"})
    api.repository.offers[draft.offer_number] = draft

    response = api.client.patch(
        f"/api/v1/offers/{draft.id}",
        json={
            "customer_name": "Neue Stadt",
            "lines": [
                {
                    "line_id": str(draft.lines[0].id),
                    "quantity": "20",
                    "margin_rate": "0.2500",
                }
            ],
        },
        headers=auth(SALES_A),
    )

    assert response.status_code == 200, response.text
    body = response.json()["offer"]
    assert body["customer_name"] == "Neue Stadt"
    line = body["lines"][0]
    assert line["unit_price_net"] == "12.5000"
    assert line["total_net"] == "250.00"
    assert body["total_net"] == "250.00"
    assert body["total_vat"] == "47.50"
    assert body["total_gross"] == "297.50"
    assert response.json()["vat_breakdown"] == [
        {"rate": "0.19", "taxable_amount": "250.00", "tax_amount": "47.50"}
    ]
    persisted = api.repository.offers[draft.offer_number]
    assert persisted.total_net == Decimal("250.00")
    assert persisted.lines[0].margin_rate == Decimal("0.2500")
    assert api.audit.event_types() == [AuditEventType.OFFER_UPDATED]


def test_patch_draft_offer_adds_removes_lines_and_edits_unit_price(api: Any) -> None:
    draft = make_offer(offer_number="AN-2026-1100").model_copy(update={"owner": "sales-a"})
    api.repository.offers[draft.offer_number] = draft

    response = api.client.patch(
        f"/api/v1/offers/{draft.id}",
        json={
            "add_lines": [
                {
                    "position_number": "2.1",
                    "description": "Papierhandtücher",
                    "quantity": "5",
                    "unit": "PACK",
                    "cost_unit_price_net": "20.0000",
                    "margin_rate": "0.2000",
                    "vat_rate": "0.0700",
                }
            ],
            "remove_positions": ["1.1"],
        },
        headers=auth(SALES_A),
    )

    assert response.status_code == 200, response.text
    body = response.json()["offer"]
    assert [line["position_number"] for line in body["lines"]] == ["2.1"]
    line = body["lines"][0]
    assert line["unit_price_net"] == "24.0000"
    assert line["total_net"] == "120.00"
    assert body["total_net"] == "120.00"
    assert body["total_vat"] == "8.40"
    assert body["total_gross"] == "128.40"

    repriced = api.client.patch(
        f"/api/v1/offers/{draft.id}",
        json={"lines": [{"position_number": "2.1", "unit_price_net": "30.0000"}]},
        headers=auth(SALES_A),
    )
    assert repriced.status_code == 200, repriced.text
    repriced_body = repriced.json()["offer"]
    repriced_line = repriced_body["lines"][0]
    assert repriced_line["unit_price_net"] == "30.0000"
    assert repriced_line["margin_rate"] == "0.5000"
    assert repriced_line["total_net"] == "150.00"
    assert repriced_body["total_net"] == "150.00"
    assert repriced_body["total_vat"] == "10.50"
    assert repriced_body["total_gross"] == "160.50"

    gross = api.client.patch(
        f"/api/v1/offers/{draft.id}",
        json={
            "lines": [
                {
                    "position_number": "2.1",
                    "margin_mode": "gross",
                    "margin_rate": "0.2500",
                    "discount_rate": "0.1000",
                }
            ]
        },
        headers=auth(SALES_A),
    )
    assert gross.status_code == 200, gross.text
    gross_line = gross.json()["offer"]["lines"][0]
    assert gross_line["margin_mode"] == "gross"
    assert gross_line["discount_rate"] == "0.1000"
    assert gross_line["unit_price_net"] == "24.0000"

    invalid_remove = api.client.patch(
        f"/api/v1/offers/{draft.id}",
        json={"remove_positions": ["9.9"]},
        headers=auth(SALES_A),
    )
    assert invalid_remove.status_code == 422
    assert "do not exist" in invalid_remove.text

    invalid_gross = api.client.patch(
        f"/api/v1/offers/{draft.id}",
        json={
            "lines": [
                {
                    "position_number": "2.1",
                    "margin_mode": "gross",
                    "margin_rate": "1.0000",
                }
            ]
        },
        headers=auth(SALES_A),
    )
    assert invalid_gross.status_code == 422


def test_patch_draft_offer_rebuilds_freight_and_pallet_lines(api: Any) -> None:
    draft = make_offer(offer_number="AN-2026-1001").model_copy(update={"owner": "sales-a"})
    api.repository.offers[draft.offer_number] = draft

    response = api.client.patch(
        f"/api/v1/offers/{draft.id}",
        json={"freight_flat_net": "25.00", "pallet_unit_net": "5.00", "pallet_count": 2},
        headers=auth(SALES_A),
    )

    assert response.status_code == 200, response.text
    body = response.json()["offer"]
    positions = {line["position_number"]: line for line in body["lines"]}
    assert set(positions) == {"1.1", "FREIGHT", "PALLET"}
    assert positions["FREIGHT"]["unit_price_net"] == "25.00"
    assert positions["PALLET"]["quantity"] == "2.0000"
    assert positions["PALLET"]["unit_price_net"] == "5.00"
    assert positions["PALLET"]["total_net"] == "10.00"
    assert body["total_net"] == "150.00"
    assert body["total_vat"] == "28.50"
    assert body["total_gross"] == "178.50"


def test_patch_rejects_approved_offers_and_unknown_lines(api: Any) -> None:
    approved = approved_offer(offer_number="AN-2026-1002")
    api.repository.offers[approved.offer_number] = approved

    locked = api.client.patch(
        f"/api/v1/offers/{approved.id}",
        json={"customer_name": "Changed"},
        headers=auth(SALES_A),
    )
    assert locked.status_code == 409
    assert "DRAFT" in locked.text

    draft = make_offer(offer_number="AN-2026-1003").model_copy(update={"owner": "sales-a"})
    api.repository.offers[draft.offer_number] = draft

    unknown = api.client.patch(
        f"/api/v1/offers/{draft.id}",
        json={"lines": [{"position_number": "9.9", "quantity": "5"}]},
        headers=auth(SALES_A),
    )
    assert unknown.status_code == 422

    inconsistent = api.client.patch(
        f"/api/v1/offers/{draft.id}",
        json={"lines": [{"position_number": "1.1", "margin_rate": "0.10", "unit_price_net": "99.00"}]},
        headers=auth(SALES_A),
    )
    assert inconsistent.status_code == 422
    assert "cost*(1+margin)" in inconsistent.text


def test_patch_draft_offer_enforces_owner_scope(api: Any) -> None:
    draft = make_offer(offer_number="AN-2026-1004").model_copy(update={"owner": "sales-b"})
    api.repository.offers[draft.offer_number] = draft

    response = api.client.patch(
        f"/api/v1/offers/{draft.id}",
        json={"customer_name": "Hijack"},
        headers=auth(SALES_A),
    )

    assert response.status_code == 403
    assert api.repository.offers[draft.offer_number].customer_name == draft.customer_name


def test_delete_draft_offer_removes_it_and_audits(api: Any) -> None:
    draft = make_offer(offer_number="AN-2026-1005").model_copy(update={"owner": "sales-a"})
    api.repository.offers[draft.offer_number] = draft

    response = api.client.delete(f"/api/v1/offers/{draft.id}", headers=auth(SALES_A))

    assert response.status_code == 204, response.text
    assert draft.offer_number not in api.repository.offers
    assert api.audit.event_types() == [AuditEventType.OFFER_DELETED]
    assert api.audit.events[0]["payload"]["offer_number"] == draft.offer_number


def test_delete_refuses_approved_artifacts_and_linked_invoices(api: Any) -> None:
    approved = approved_offer(offer_number="AN-2026-1006")
    api.repository.offers[approved.offer_number] = approved
    assert api.client.delete(f"/api/v1/offers/{approved.id}", headers=auth(SALES_A)).status_code == 409

    artifact_draft = make_offer(offer_number="AN-2026-1007").model_copy(
        update={"owner": "sales-a", "gaeb_export_path": "/tmp/bid.x84"}
    )
    api.repository.offers[artifact_draft.offer_number] = artifact_draft
    assert api.client.delete(f"/api/v1/offers/{artifact_draft.id}", headers=auth(SALES_A)).status_code == 409

    invoice_draft = make_offer(offer_number="AN-2026-1008").model_copy(update={"owner": "sales-a"})
    api.repository.offers[invoice_draft.offer_number] = invoice_draft
    api.repository.linked_invoices.add(invoice_draft.id)
    assert api.client.delete(f"/api/v1/offers/{invoice_draft.id}", headers=auth(SALES_A)).status_code == 409
    assert invoice_draft.offer_number in api.repository.offers
    assert api.audit.events == []


def test_approved_offer_pdf_is_branded_and_audited(api: Any) -> None:
    approved = approved_offer(offer_number="AN-2026-1009")
    api.repository.offers[approved.offer_number] = approved

    response = api.client.get(f"/api/v1/offers/{approved.id}/pdf", headers=auth(SALES_A))

    assert response.status_code == 200, response.text
    assert response.headers["content-type"] == "application/pdf"
    assert response.content.startswith(b"%PDF-")
    assert "Angebot-AN-2026-1009.pdf" in response.headers["content-disposition"]
    assert response.headers["cache-control"] == "no-store"
    text = pdf_text(response)
    assert "AN-2026-1009" in text
    assert "Stadt Muster" in text
    assert "Yasmina GmbH" in text
    assert "Gesamtbetrag" in text
    assert "136,85 EUR" in text
    assert api.audit.event_types() == [AuditEventType.OFFER_PDF_GENERATED]


def test_draft_offer_pdf_is_available_as_preview(api: Any) -> None:
    draft = make_offer(offer_number="AN-2026-1010")
    api.repository.offers[draft.offer_number] = draft

    response = api.client.get(f"/api/v1/offers/{draft.id}/pdf", headers=auth(VIEWER))

    assert response.status_code == 200, response.text
    assert response.content.startswith(b"%PDF-")
    assert response.headers["content-type"] == "application/pdf"
    assert api.audit.events[-1]["event_type"].value == "OFFER_PDF_GENERATED"


def test_external_send_marks_the_offer_sent(api: Any) -> None:
    approved = approved_offer(offer_number="AN-2026-1011")
    api.repository.offers[approved.offer_number] = approved

    response = api.client.post(
        f"/api/v1/offers/{approved.id}/send",
        json={"transport": "external"},
        headers=auth(SALES_A),
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["offer"]["status"] == "SENT"
    assert body["transport"] == "external"
    assert body["channel"] == "external"
    assert body["recipient"] == "einkauf@example.com"
    assert api.repository.offers[approved.offer_number].status is CustomerOfferStatus.SENT
    assert api.email_service.sent == []
    assert api.smtp.offers == []
    assert api.audit.event_types() == [AuditEventType.OFFER_SENT]


def test_send_falls_back_to_smtp_with_the_pdf_attachment(api: Any) -> None:
    approved = approved_offer(offer_number="AN-2026-1012")
    api.repository.offers[approved.offer_number] = approved

    response = api.client.post(
        f"/api/v1/offers/{approved.id}/send",
        json={"channel": "auto", "subject": "Ihr Angebot"},
        headers=auth(SALES_A),
    )

    assert response.status_code == 200, response.text
    assert response.json()["channel"] == "smtp"
    assert len(api.smtp.offers) == 1
    sent = api.smtp.offers[0]
    assert sent.recipient == "einkauf@example.com"
    assert sent.subject == "Ihr Angebot"
    assert sent.pdf.startswith(b"%PDF-")
    assert sent.x84 is None
    assert api.repository.offers[approved.offer_number].status is CustomerOfferStatus.SENT


def test_send_prefers_zoho_and_uploads_the_pdf(api: Any) -> None:
    approved = approved_offer(offer_number="AN-2026-1013")
    api.repository.offers[approved.offer_number] = approved
    api.email_service.available = True

    response = api.client.post(
        f"/api/v1/offers/{approved.id}/send",
        json={"channel": "auto", "cc_emails": ["leitung@example.com"]},
        headers=auth(SALES_A),
    )

    assert response.status_code == 200, response.text
    assert response.json()["channel"] == "zoho"
    assert len(api.email_service.sent) == 1
    sent = api.email_service.sent[0]
    assert sent.to_emails == ("einkauf@example.com",)
    assert sent.cc_emails == ("leitung@example.com",)
    assert sent.actor == "sales-a"
    attachments = sent.attachments
    assert len(attachments) == 1
    assert attachments[0].filename == "Angebot-AN-2026-1013.pdf"
    assert attachments[0].content_type == "application/pdf"
    assert attachments[0].data.startswith(b"%PDF-")
    assert api.smtp.offers == []
    assert api.repository.offers[approved.offer_number].status is CustomerOfferStatus.SENT


def test_send_returns_503_without_any_transport(api: Any) -> None:
    approved = approved_offer(offer_number="AN-2026-1014")
    api.repository.offers[approved.offer_number] = approved
    api.smtp.configured = False

    response = api.client.post(f"/api/v1/offers/{approved.id}/send", json={}, headers=auth(SALES_A))

    assert response.status_code == 503
    assert "SMTP is not configured" in response.text
    assert api.repository.offers[approved.offer_number].status is CustomerOfferStatus.APPROVED


def test_send_zoho_channel_failure_does_not_mark_the_offer_sent(api: Any) -> None:
    approved = approved_offer(offer_number="AN-2026-1015")
    api.repository.offers[approved.offer_number] = approved

    response = api.client.post(
        f"/api/v1/offers/{approved.id}/send",
        json={"channel": "zoho"},
        headers=auth(SALES_A),
    )

    assert response.status_code == 503
    assert "Zoho Mail is unavailable" in response.text
    assert api.repository.offers[approved.offer_number].status is CustomerOfferStatus.APPROVED
    assert api.audit.events == []


def test_send_smtp_failure_does_not_mark_the_offer_sent(api: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    approved = approved_offer(offer_number="AN-2026-1015A")
    api.repository.offers[approved.offer_number] = approved

    async def failing_send(*args: Any, **kwargs: Any) -> bool:
        return False

    monkeypatch.setattr(api.smtp, "send_offer", failing_send)

    response = api.client.post(
        f"/api/v1/offers/{approved.id}/send",
        json={"channel": "smtp"},
        headers=auth(SALES_A),
    )

    assert response.status_code == 502
    assert "could not be delivered" in response.text
    assert api.repository.offers[approved.offer_number].status is CustomerOfferStatus.APPROVED
    assert api.audit.events == []


def test_approval_requires_a_persisted_draft(api: Any) -> None:
    offer = make_offer(offer_number="AN-2026-1023")

    response = api.client.post(
        "/api/v1/approvals/approve",
        json=approval_body(offer),
        headers=auth(APPROVER),
    )

    assert response.status_code == 404
    assert "persisted draft" in response.text
    assert offer.offer_number not in api.repository.offers


def test_approval_rejects_a_rejected_offer(api: Any) -> None:
    offer = make_offer(offer_number="AN-2026-1024").model_copy(
        update={"status": CustomerOfferStatus.REJECTED, "owner": "sales-a"}
    )
    api.repository.offers[offer.offer_number] = offer

    response = api.client.post(
        "/api/v1/approvals/approve",
        json=approval_body(offer),
        headers=auth(APPROVER),
    )

    assert response.status_code == 409
    assert "cannot be approved" in response.text
    assert api.repository.offers[offer.offer_number].status is CustomerOfferStatus.REJECTED


def test_approval_rejects_stale_price_drift(api: Any) -> None:
    draft = make_offer(offer_number="AN-2026-1025")
    draft = draft.model_copy(update={"owner": "sales-a"})
    api.repository.offers[draft.offer_number] = draft
    stale_line = CustomerOfferLine(
        position_number="1.1",
        description="Nitrilhandschuhe blau Gr. M",
        quantity=Decimal("10.0000"),
        unit=UnitOfMeasure.KARTON,
        cost_unit_price_net=Decimal("9.0000"),
        margin_rate=Decimal("0.15"),
        unit_price_net=q4(Decimal("9.0000") * Decimal("1.15")),
        total_net=q2(Decimal("10.0000") * q4(Decimal("9.0000") * Decimal("1.15"))),
    )
    net = stale_line.total_net
    vat = q2(net * Decimal("0.19"))
    stale = draft.model_copy(
        update={
            "lines": [stale_line],
            "total_net": net,
            "total_vat": vat,
            "total_gross": q2(net + vat),
        }
    )

    response = api.client.post(
        "/api/v1/approvals/approve",
        json=approval_body(stale),
        headers=auth(APPROVER),
    )

    assert response.status_code == 409
    assert "stale" in response.text and "price drift" in response.text
    persisted = api.repository.offers[draft.offer_number]
    assert persisted.total_net == draft.total_net
    assert persisted.status is CustomerOfferStatus.DRAFT
    assert persisted.ed25519_approval_signature is None


def test_send_requires_an_approved_offer_and_a_recipient(api: Any) -> None:
    draft = make_offer(offer_number="AN-2026-1016").model_copy(update={"owner": "sales-a"})
    api.repository.offers[draft.offer_number] = draft
    draft_send = api.client.post(
        f"/api/v1/offers/{draft.id}/send",
        json={"transport": "external"},
        headers=auth(SALES_A),
    )
    assert draft_send.status_code == 409

    no_email = approved_offer(offer_number="AN-2026-1017", email=None)
    api.repository.offers[no_email.offer_number] = no_email
    no_recipient = api.client.post(
        f"/api/v1/offers/{no_email.id}/send",
        json={"transport": "email"},
        headers=auth(SALES_A),
    )
    assert no_recipient.status_code == 422
    assert "e-mail address is missing" in no_recipient.text


def test_accepting_an_offer_awards_the_linked_tender(api: Any) -> None:
    tender_id = uuid4()
    approved = approved_offer(offer_number="AN-2026-1018", tender_id=tender_id)
    api.repository.offers[approved.offer_number] = approved
    api.tenders.tenders[tender_id] = FakeTender(tender_id, TenderStatus.PUBLISHED)

    response = api.client.post(
        f"/api/v1/offers/{approved.id}/status",
        json={"status": "ACCEPTED", "note": "Auftrag bestätigt"},
        headers=auth(SALES_A),
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["offer"]["status"] == "ACCEPTED"
    assert body["tender_status"] == "AWARDED"
    assert body["vat_breakdown"][0]["rate"] == "0.19"
    assert api.repository.offers[approved.offer_number].status is CustomerOfferStatus.ACCEPTED
    assert api.tenders.tenders[tender_id].status is TenderStatus.AWARDED
    assert api.audit.event_types() == [AuditEventType.OFFER_STATUS_CHANGED]
    payload = api.audit.events[0]["payload"]
    assert payload["from_status"] == "APPROVED"
    assert payload["to_status"] == "ACCEPTED"
    assert payload["note"] == "Auftrag bestätigt"
    assert payload["tender_status"] == "AWARDED"


def test_rejecting_and_expiring_sent_offers_is_allowed(api: Any) -> None:
    rejected = approved_offer(offer_number="AN-2026-1019").model_copy(
        update={"status": CustomerOfferStatus.SENT}
    )
    expired = approved_offer(offer_number="AN-2026-1020").model_copy(
        update={"status": CustomerOfferStatus.SENT}
    )
    api.repository.offers[rejected.offer_number] = rejected
    api.repository.offers[expired.offer_number] = expired

    lost = api.client.post(
        f"/api/v1/offers/{rejected.id}/status",
        json={"status": "REJECTED"},
        headers=auth(SALES_A),
    )
    stale = api.client.post(
        f"/api/v1/offers/{expired.id}/status",
        json={"status": "EXPIRED"},
        headers=auth(SALES_A),
    )

    assert lost.status_code == 200, lost.text
    assert lost.json()["offer"]["status"] == "REJECTED"
    assert stale.status_code == 200, stale.text
    assert stale.json()["offer"]["status"] == "EXPIRED"


def test_status_changes_reject_invalid_transitions(api: Any) -> None:
    draft = make_offer(offer_number="AN-2026-1021").model_copy(update={"owner": "sales-a"})
    api.repository.offers[draft.offer_number] = draft

    draft_decision = api.client.post(
        f"/api/v1/offers/{draft.id}/status",
        json={"status": "ACCEPTED"},
        headers=auth(SALES_A),
    )
    assert draft_decision.status_code == 409

    accepted = approved_offer(offer_number="AN-2026-1022").model_copy(
        update={"status": CustomerOfferStatus.ACCEPTED}
    )
    api.repository.offers[accepted.offer_number] = accepted
    repeated = api.client.post(
        f"/api/v1/offers/{accepted.id}/status",
        json={"status": "REJECTED"},
        headers=auth(SALES_A),
    )
    assert repeated.status_code == 409

    invalid = api.client.post(
        f"/api/v1/offers/{accepted.id}/status",
        json={"status": "DRAFT"},
        headers=auth(SALES_A),
    )
    assert invalid.status_code == 422


def test_offer_views_expose_the_active_invoice_state(api: Any) -> None:
    offer = approved_offer(offer_number="AN-2026-1100")
    api.repository.offers[offer.offer_number] = offer
    invoice_id = uuid4()
    record = SimpleNamespace(
        id=invoice_id,
        status=InvoiceStatus.ISSUED,
        invoice=SimpleNamespace(invoice_number="INV-2026-0100"),
    )
    api.invoices.records[offer.id] = record

    listing = api.client.get("/api/v1/offers", headers=auth(SALES_A))
    assert listing.status_code == 200, listing.text
    listed = listing.json()["offers"][0]
    assert listed["active_invoice_id"] == str(invoice_id)
    assert listed["active_invoice_number"] == "INV-2026-0100"
    assert listed["active_invoice_status"] == "ISSUED"

    detail = api.client.get(f"/api/v1/offers/{offer.id}", headers=auth(APPROVER))
    assert detail.status_code == 200, detail.text
    assert detail.json()["offer"]["active_invoice_id"] == str(invoice_id)

    record.status = InvoiceStatus.CANCELLED
    cancelled = api.client.get(f"/api/v1/offers/{offer.id}", headers=auth(APPROVER))
    assert cancelled.json()["offer"]["active_invoice_id"] is None
    assert cancelled.json()["offer"]["active_invoice_number"] is None

    record.status = InvoiceStatus.CREDITED
    credited_list = api.client.get("/api/v1/offers", headers=auth(SALES_A))
    assert credited_list.json()["offers"][0]["active_invoice_id"] is None


def test_submit_reject_and_resubmit_offer_persist_review_metadata(api: Any) -> None:
    draft = make_offer(offer_number="AN-2026-1200").model_copy(
        update={
            "owner": "sales-a",
            "rejection_reason": "Old reason",
            "rejected_by": "old-reviewer",
            "rejected_at": NOW,
        }
    )
    api.repository.offers[draft.offer_number] = draft

    submitted = api.client.post(f"/api/v1/offers/{draft.id}/submit", headers=auth(SALES_A))
    assert submitted.status_code == 200, submitted.text
    body = submitted.json()["offer"]
    assert body["status"] == "PENDING_APPROVAL"
    assert body["rejection_reason"] is None
    assert body["rejected_by"] is None
    assert body["rejected_at"] is None
    assert api.audit.event_types()[-1] is AuditEventType.OFFER_SUBMITTED_FOR_APPROVAL

    again = api.client.post(f"/api/v1/offers/{draft.id}/submit", headers=auth(SALES_A))
    assert again.status_code == 409

    wrong_owner = api.client.post(f"/api/v1/offers/{draft.id}/submit", headers=auth(SALES_B))
    assert wrong_owner.status_code == 403

    rejected = api.client.post(
        f"/api/v1/offers/{draft.id}/reject",
        json={"reason": "  margin below target  ", "return_to_draft": True},
        headers=auth(APPROVER),
    )
    assert rejected.status_code == 200, rejected.text
    rejected_body = rejected.json()["offer"]
    assert rejected_body["status"] == "DRAFT"
    assert rejected_body["rejection_reason"] == "margin below target"
    assert rejected_body["rejected_by"] == "approver-user"
    assert rejected_body["rejected_at"] is not None
    assert api.audit.event_types()[-1] is AuditEventType.OFFER_REJECTED

    resubmitted = api.client.post(f"/api/v1/offers/{draft.id}/submit", headers=auth(SALES_A))
    assert resubmitted.status_code == 200, resubmitted.text
    cleared = resubmitted.json()["offer"]
    assert cleared["status"] == "PENDING_APPROVAL"
    assert cleared["rejection_reason"] is None
    assert cleared["rejected_by"] is None
    assert cleared["rejected_at"] is None


def test_approval_clears_returned_offer_rejection_metadata(api: Any) -> None:
    draft = make_offer(offer_number="AN-2026-1201").model_copy(
        update={
            "owner": "sales-a",
            "status": CustomerOfferStatus.PENDING_APPROVAL,
            "rejection_reason": "Returned for revision",
            "rejected_by": "approver-user",
            "rejected_at": NOW,
        }
    )
    api.repository.offers[draft.offer_number] = draft

    approved = api.client.post(
        "/api/v1/approvals/approve",
        json=approval_body(draft, owner="sales-a"),
        headers=auth(APPROVER),
    )
    assert approved.status_code == 200, approved.text
    stored = api.repository.offers[draft.offer_number]
    assert stored.status is CustomerOfferStatus.APPROVED
    assert stored.rejection_reason is None
    assert stored.rejected_by is None
    assert stored.rejected_at is None


def test_sequential_revisions_replace_the_previous_version_suffix(api: Any) -> None:
    draft = make_offer(offer_number="AN-2026-REV").model_copy(update={"owner": "sales-a"})
    api.repository.offers[draft.offer_number] = draft

    v2 = api.client.post(
        f"/api/v1/offers/{draft.id}/revise",
        json={},
        headers=auth(SALES_A),
    )
    assert v2.status_code == 200, v2.text
    assert v2.json()["offer"]["offer_number"] == "AN-2026-REV-V2"

    v3 = api.client.post(
        f"/api/v1/offers/{v2.json()['offer']['id']}/revise",
        json={},
        headers=auth(SALES_A),
    )
    assert v3.status_code == 200, v3.text
    assert v3.json()["offer"]["offer_number"] == "AN-2026-REV-V3"
    assert v3.json()["offer"]["version"] == 3


def test_standalone_offer_exports_x84_and_viewer_downloads_existing_via_get(
    api: Any, tmp_path: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    from pathlib import Path

    monkeypatch.setattr(SETTINGS, "gaeb_export_dir", Path(tmp_path))
    draft = make_offer(offer_number="AN-2026-STANDALONE").model_copy(update={"owner": "sales-a"})
    signed = sign_offer(draft, PRIVATE_KEY, approver="C. Mueller", approved_at=NOW)
    api.repository.offers[signed.offer_number] = signed

    exported = api.client.post(
        f"/api/v1/offers/{signed.id}/x84",
        headers=auth(SALES_A),
    )
    assert exported.status_code == 200, exported.text
    assert b"<GAEB" in exported.content
    download = api.client.get(
        f"/api/v1/offers/{signed.id}/x84",
        headers=auth(VIEWER),
    )
    assert download.status_code == 200
    assert download.content == exported.content
    viewer_post = api.client.post(
        f"/api/v1/offers/{signed.id}/x84",
        headers=auth(VIEWER),
    )
    assert viewer_post.status_code == 403


def test_standalone_offer_create_guards_reserved_positions_and_unit_price_discount(api: Any) -> None:
    reserved = api.client.post(
        "/api/v1/offers",
        json={
            "customer_name": "Stadt Muster",
            "lines": [
                {
                    "position_number": "PALLET",
                    "description": "Reserved",
                    "quantity": "1",
                    "unit": "PALETTE",
                    "unit_price_net": "10.00",
                }
            ],
        },
        headers=auth(SALES_A),
    )
    assert reserved.status_code == 422

    discounted_without_cost = api.client.post(
        "/api/v1/offers",
        json={
            "customer_name": "Stadt Muster",
            "lines": [
                {
                    "position_number": "1",
                    "description": "Item",
                    "quantity": "1",
                    "unit_price_net": "100.00",
                    "discount_rate": "0.1000",
                }
            ],
        },
        headers=auth(SALES_A),
    )
    assert discounted_without_cost.status_code == 422

    offer_discount_without_cost = api.client.post(
        "/api/v1/offers",
        json={
            "customer_name": "Stadt Muster",
            "discount_rate": "0.1000",
            "lines": [
                {
                    "position_number": "1",
                    "description": "Item",
                    "quantity": "1",
                    "unit_price_net": "100.00",
                }
            ],
        },
        headers=auth(SALES_A),
    )
    assert offer_discount_without_cost.status_code == 422

    created = api.client.post(
        "/api/v1/offers",
        json={
            "customer_name": "Stadt Muster",
            "margin_mode": "gross",
            "margin_rate": "0.2000",
            "vat_rate": "0.1900",
            "freight_flat_net": "25.00",
            "pallet_unit_net": "5.00",
            "pallet_count": 2,
            "lines": [
                {
                    "position_number": "1",
                    "description": "High value item",
                    "quantity": "2",
                    "cost_unit_price_net": "150.0000",
                    "margin_rate": "0.1667",
                    "margin_mode": "markup",
                    "unit_price_net": "175.0000",
                }
            ],
        },
        headers=auth(SALES_A),
    )
    assert created.status_code == 201, created.text
    body = created.json()["offer"]
    positions = {line["position_number"]: line for line in body["lines"]}
    assert positions["1"]["unit_price_net"] == "175.0000"
    assert positions["1"]["total_net"] == "350.00"
    assert positions["FREIGHT"]["unit_price_net"] == "25.00"
    assert positions["PALLET"]["total_net"] == "10.00"
    assert set(positions) == {"1", "FREIGHT", "PALLET"}


def test_patch_can_clear_email_and_add_line_with_typed_unit_price(api: Any) -> None:
    draft = make_offer(offer_number="AN-2026-1202").model_copy(update={"owner": "sales-a"})
    api.repository.offers[draft.offer_number] = draft

    cleared = api.client.patch(
        f"/api/v1/offers/{draft.id}",
        json={"customer_contact_email": None},
        headers=auth(SALES_A),
    )
    assert cleared.status_code == 200, cleared.text
    assert cleared.json()["offer"]["customer_contact_email"] is None

    preserved = api.client.patch(
        f"/api/v1/offers/{draft.id}",
        json={"customer_name": "Stadt Neu"},
        headers=auth(SALES_A),
    )
    assert preserved.status_code == 200, preserved.text
    assert preserved.json()["offer"]["customer_contact_email"] is None

    added = api.client.patch(
        f"/api/v1/offers/{draft.id}",
        json={
            "add_lines": [
                {
                    "position_number": "2.1",
                    "description": "High value item",
                    "quantity": "2",
                    "unit": "KARTON",
                    "cost_unit_price_net": "150.0000",
                    "unit_price_net": "175.0000",
                }
            ]
        },
        headers=auth(SALES_A),
    )
    assert added.status_code == 200, added.text
    line = next(entry for entry in added.json()["offer"]["lines"] if entry["position_number"] == "2.1")
    assert line["margin_rate"] == "0.1667"
    assert line["unit_price_net"] == "175.0000"
    assert line["total_net"] == "350.00"
