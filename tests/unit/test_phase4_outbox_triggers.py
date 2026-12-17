"""Phase 4 outbox triggers: accepted offers, sent PO, invoices and payments."""

from __future__ import annotations

from datetime import UTC, date, datetime
from decimal import Decimal
from types import SimpleNamespace
from typing import Any
from uuid import UUID, uuid4

import pytest

from src.api.invoices import InvoiceWiringError
from src.api.routes.invoices import create_invoice, record_invoice_payment
from src.api.routes.offers import change_offer_status
from src.api.routes.procurement import approve_supplier_invoice, send_purchase_order
from src.api.schemas import (
    InvoiceCreatePayload,
    InvoicePaymentPayload,
    OfferStatusPayload,
    PurchaseOrderSendPayload,
    SupplierInvoiceResolutionPayload,
)
from src.api.security import Principal, Role
from src.config import Settings
from src.models.enums import CustomerOfferStatus, InvoiceStatus, UnitOfMeasure
from src.models.schemas import CustomerOffer, CustomerOfferLine, q2, q4
from src.repositories.offer_repository import StoredOffer
from src.repositories.procurement_repository import (
    PurchaseOrderLineView,
    PurchaseOrderView,
    SupplierInvoiceLineView,
    SupplierInvoiceView,
)

NOW = datetime(2026, 2, 1, 10, 0, tzinfo=UTC)
SALES = Principal(sub="sales-a", roles=[Role.SALES])
ADMIN = Principal(sub="admin", roles=[Role.ADMIN])


def make_settings() -> Settings:
    return Settings(
        _env_file=None,
        database_url=None,
        app_env="test",
        jwt_secret_key="phase4-trigger-jwt-secret-with-32-bytes",
        api_admin_password="test-admin-password",
        erpnext_base_url="https://erp.example.test",
        erpnext_api_key="erp-key",
        erpnext_api_secret="erp-secret",
    )


def make_offer() -> CustomerOffer:
    line = CustomerOfferLine(
        position_number="1.1",
        description="Nitrilhandschuhe",
        quantity=Decimal("10.0000"),
        unit=UnitOfMeasure.KARTON,
        cost_unit_price_net=Decimal("10.0000"),
        margin_rate=Decimal("0.15"),
        unit_price_net=q4(Decimal("11.5000")),
        total_net=q2(Decimal("115.00")),
    )
    return CustomerOffer(
        offer_number="AN-2026-0001",
        customer_name="Stadt Muster",
        status=CustomerOfferStatus.SENT,
        owner="sales-a",
        lines=[line],
        margin_rate=Decimal("0.15"),
        total_net=Decimal("115.00"),
        total_vat=Decimal("21.85"),
        total_gross=Decimal("136.85"),
        valid_until=date(2026, 12, 31),
        ed25519_approval_signature="a" * 128,
        approval_payload_hash="a" * 64,
        approved_by="C. Mueller",
        approved_at=NOW,
    )


class FakeAudit:
    def __init__(self) -> None:
        self.events: list[dict[str, Any]] = []

    async def append(self, **kwargs: Any) -> None:
        self.events.append(kwargs)


class FakeSyncJobs:
    def __init__(self) -> None:
        self.documents: list[dict[str, Any]] = []
        self._jobs: dict[tuple[str, str, UUID], SimpleNamespace] = {}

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
        key = (doctype, reference_type, reference_id)
        existing = self._jobs.get(key)
        if existing is not None:
            return existing, False
        record = {
            "doctype": doctype,
            "reference_type": reference_type,
            "reference_id": reference_id,
            "reference": reference,
            "offer_id": offer_id,
            "payload": payload,
        }
        self.documents.append(record)
        job = SimpleNamespace(id=uuid4(), **record)
        self._jobs[key] = job
        return job, True


class FakeOfferRepository:
    def __init__(self, offer: CustomerOffer) -> None:
        self.offer = offer
        self.saved: list[CustomerOffer] = []

    async def get(self, offer_id: UUID) -> StoredOffer | None:
        return StoredOffer(offer=self.offer, created=False)

    async def save(self, offer: CustomerOffer, *, commit: bool = True) -> StoredOffer:
        self.saved.append(offer)
        return StoredOffer(offer=offer, created=False)


class FakeTenderRepository:
    async def get(self, tender_id: UUID) -> None:
        return None


async def test_accepting_an_offer_queues_a_sales_order() -> None:
    offer = make_offer()
    sync_jobs = FakeSyncJobs()
    audit = FakeAudit()

    response = await change_offer_status(
        offer.id,
        OfferStatusPayload(status="ACCEPTED"),
        settings=make_settings(),
        repository=FakeOfferRepository(offer),  # type: ignore[arg-type]
        tenders=FakeTenderRepository(),  # type: ignore[arg-type]
        sync_jobs=sync_jobs,  # type: ignore[arg-type]
        audit=audit,  # type: ignore[arg-type]
        principal=SALES,
    )

    assert response["erpnext"]["status"] == "queued"
    assert response["erpnext"]["doctype"] == "Sales Order"
    assert sync_jobs.documents[0]["reference"] == "AN-2026-0001"
    assert sync_jobs.documents[0]["reference_id"] == offer.id
    assert sync_jobs.documents[0]["offer_id"] == offer.id
    assert audit.events[-1]["payload"]["erpnext_status"] == "queued"


async def test_rejecting_an_offer_does_not_queue_erpnext() -> None:
    offer = make_offer()
    sync_jobs = FakeSyncJobs()

    response = await change_offer_status(
        offer.id,
        OfferStatusPayload(status="REJECTED"),
        settings=make_settings(),
        repository=FakeOfferRepository(offer),  # type: ignore[arg-type]
        tenders=FakeTenderRepository(),  # type: ignore[arg-type]
        sync_jobs=sync_jobs,  # type: ignore[arg-type]
        audit=FakeAudit(),  # type: ignore[arg-type]
        principal=SALES,
    )

    assert response["erpnext"] is None
    assert sync_jobs.documents == []


def make_purchase_order() -> PurchaseOrderView:
    line = PurchaseOrderLineView(
        id=uuid4(),
        purchase_order_id=uuid4(),
        supplier_quote_line_id=uuid4(),
        line_number=1,
        description="Nitrilhandschuhe",
        tender_item_id=None,
        quantity=Decimal("10.0000"),
        unit="KARTON",
        unit_price_net=Decimal("10.0000"),
        total_net=Decimal("100.00"),
        received_quantity=Decimal("0.0000"),
    )
    return PurchaseOrderView(
        id=line.purchase_order_id,
        po_number="PO-2026-0001",
        supplier_id=uuid4(),
        supplier_name="Hygiene Gross GmbH",
        supplier_contact_email=None,
        tender_id=None,
        supplier_quote_id=None,
        customer_offer_id=None,
        status="DRAFT",
        currency="EUR",
        order_date=date(2026, 2, 1),
        expected_delivery_date=date(2026, 2, 10),
        sent_at=None,
        confirmed_at=None,
        delivered_at=None,
        cancelled_at=None,
        total_net=Decimal("100.00"),
        notes=None,
        requested_by="sales-a",
        lines=(line,),
        created_at=NOW,
        updated_at=NOW,
    )


class FakeProcurementRepository:
    def __init__(
        self,
        purchase_order: PurchaseOrderView | None = None,
        supplier_invoice: SupplierInvoiceView | None = None,
    ) -> None:
        self.purchase_order = purchase_order
        self.supplier_invoice = supplier_invoice
        self.transitions: list[str] = []

    async def get_purchase_order(self, purchase_order_id: UUID) -> PurchaseOrderView | None:
        return self.purchase_order

    async def transition_purchase_order(self, purchase_order_id: UUID, target: Any) -> Any:
        self.transitions.append(getattr(target, "value", str(target)))
        return SimpleNamespace(
            id=purchase_order_id,
            po_number="PO-2026-0001",
            supplier_name="Hygiene Gross GmbH",
            status="SENT",
            as_dict=lambda: {"id": str(purchase_order_id), "status": "SENT"},
        )

    async def resolve_supplier_invoice(
        self,
        invoice_id: UUID,
        target: Any,
        *,
        note: str,
        actor: str,
    ) -> SupplierInvoiceView:
        self.transitions.append(getattr(target, "value", str(target)))
        assert self.supplier_invoice is not None
        return self.supplier_invoice

    async def get_supplier_invoice(self, invoice_id: UUID) -> SupplierInvoiceView | None:
        return self.supplier_invoice


class FakeSupplierRepository:
    async def get_supplier(self, supplier_id: UUID) -> None:
        return None


async def test_sending_a_purchase_order_queues_the_erpnext_po() -> None:
    purchase_order = make_purchase_order()
    sync_jobs = FakeSyncJobs()

    response = await send_purchase_order(
        purchase_order.id,
        PurchaseOrderSendPayload(transport="external"),
        settings=make_settings(),
        repository=FakeProcurementRepository(purchase_order),  # type: ignore[arg-type]
        suppliers=FakeSupplierRepository(),  # type: ignore[arg-type]
        email_service=SimpleNamespace(configured=False),  # type: ignore[arg-type]
        smtp=SimpleNamespace(configured=False),  # type: ignore[arg-type]
        sync_jobs=sync_jobs,  # type: ignore[arg-type]
        audit=FakeAudit(),  # type: ignore[arg-type]
        principal=SALES,
    )

    assert response["erpnext"]["doctype"] == "Purchase Order"
    assert sync_jobs.documents[0]["reference"] == "PO-2026-0001"
    assert sync_jobs.documents[0]["reference_type"] == "purchase_order"


def make_supplier_invoice() -> SupplierInvoiceView:
    line = SupplierInvoiceLineView(
        id=uuid4(),
        supplier_invoice_id=uuid4(),
        purchase_order_line_id=uuid4(),
        description="Nitrilhandschuhe",
        quantity=Decimal("10.0000"),
        unit="KARTON",
        unit_price_net=Decimal("10.0000"),
        total_net=Decimal("100.00"),
    )
    return SupplierInvoiceView(
        id=uuid4(),
        purchase_order_id=uuid4(),
        po_number="PO-2026-0001",
        supplier_id=uuid4(),
        supplier_name="Hygiene Gross GmbH",
        invoice_number="RE-2026-777",
        invoice_date=date(2026, 2, 1),
        delivery_date=date(2026, 2, 2),
        due_date=date(2026, 3, 1),
        currency="EUR",
        total_net=Decimal("100.00"),
        total_vat=Decimal("19.00"),
        total_gross=Decimal("119.00"),
        status="EXCEPTION",
        exception_codes=("PRICE_VARIANCE",),
        variance_net=Decimal("2.00"),
        match_details={},
        matched_at=NOW,
        notes=None,
        received_by="sales-a",
        lines=(line,),
        created_at=NOW,
        updated_at=NOW,
    )


async def test_approving_a_supplier_invoice_queues_the_erpnext_purchase_invoice() -> None:
    supplier_invoice = make_supplier_invoice()
    sync_jobs = FakeSyncJobs()
    repository = FakeProcurementRepository(supplier_invoice=supplier_invoice)

    response = await approve_supplier_invoice(
        supplier_invoice.id,
        SupplierInvoiceResolutionPayload(note="variance accepted"),
        settings=make_settings(),
        repository=repository,  # type: ignore[arg-type]
        sync_jobs=sync_jobs,  # type: ignore[arg-type]
        audit=FakeAudit(),  # type: ignore[arg-type]
        principal=SALES,
    )

    assert response["erpnext"]["doctype"] == "Purchase Invoice"
    assert sync_jobs.documents[0]["reference"] == "RE-2026-777"
    assert repository.transitions == ["APPROVED"]


class FakeInvoiceRepository:
    def __init__(self, invoice_id: UUID) -> None:
        self.invoice_id = invoice_id
        self.payments: list[tuple[UUID, Decimal, str | None]] = []
        self.payment_events: list[dict[str, Any]] = []

    async def record_payment(
        self,
        invoice_id: UUID,
        amount: Decimal,
        *,
        actor: str | None = None,
        reference: str | None = None,
    ) -> SimpleNamespace:
        self.payments.append((invoice_id, amount, reference))
        self.payment_events.append(
            {
                "id": str(uuid4()),
                "event_type": "PAYMENT_RECORDED",
                "sequence": len(self.payment_events) + 2,
                "occurred_at": NOW.isoformat(),
            }
        )
        return SimpleNamespace(
            offer_id=uuid4(),
            invoice=SimpleNamespace(invoice_number="INV-2026-0001"),
            status=InvoiceStatus.PARTIALLY_PAID,
            paid_amount=amount,
            as_dict=lambda: {"id": str(invoice_id), "invoice_number": "INV-2026-0001"},
        )

    async def events(self, invoice_id: UUID) -> list[dict[str, Any]]:
        return list(self.payment_events)


async def test_recording_a_payment_queues_a_payment_entry() -> None:
    invoice_id = uuid4()
    sync_jobs = FakeSyncJobs()
    repository = FakeInvoiceRepository(invoice_id)

    audit = FakeAudit()
    response = await record_invoice_payment(
        invoice_id,
        InvoicePaymentPayload(amount=Decimal("50.00"), reference="TRX-77"),
        settings=make_settings(),
        repository=repository,  # type: ignore[arg-type]
        sync_jobs=sync_jobs,  # type: ignore[arg-type]
        audit=audit,  # type: ignore[arg-type]
        principal=ADMIN,
    )

    assert audit.events[-1]["event_type"].value == "INVOICE_PAYMENT_RECORDED"
    assert response["erpnext"]["doctype"] == "Payment Entry"
    assert sync_jobs.documents[0]["reference_id"] == UUID(repository.payment_events[0]["id"])
    assert sync_jobs.documents[0]["payload"] == {
        "amount": "50.00",
        "reference": "TRX-77",
        "invoice_id": str(invoice_id),
        "payment_date": NOW.date().isoformat(),
    }


async def test_multiple_payments_queue_distinct_payment_entry_jobs() -> None:
    invoice_id = uuid4()
    sync_jobs = FakeSyncJobs()
    repository = FakeInvoiceRepository(invoice_id)

    audit = FakeAudit()
    first = await record_invoice_payment(
        invoice_id,
        InvoicePaymentPayload(amount=Decimal("50.00"), reference="TRX-77"),
        settings=make_settings(),
        repository=repository,  # type: ignore[arg-type]
        sync_jobs=sync_jobs,  # type: ignore[arg-type]
        audit=audit,  # type: ignore[arg-type]
        principal=ADMIN,
    )
    second = await record_invoice_payment(
        invoice_id,
        InvoicePaymentPayload(amount=Decimal("69.00"), reference="TRX-78"),
        settings=make_settings(),
        repository=repository,  # type: ignore[arg-type]
        sync_jobs=sync_jobs,  # type: ignore[arg-type]
        audit=audit,  # type: ignore[arg-type]
        principal=ADMIN,
    )

    assert first["erpnext"]["created"] is True
    assert second["erpnext"]["created"] is True
    assert len(sync_jobs.documents) == 2
    assert {job["reference_id"] for job in sync_jobs.documents} == {
        UUID(event["id"]) for event in repository.payment_events
    }
    assert all(job["payload"]["invoice_id"] == str(invoice_id) for job in sync_jobs.documents)


class FakeOffersForInvoice:
    def __init__(self, offer: CustomerOffer) -> None:
        self.offer = offer
        self.saved: list[CustomerOffer] = []

    async def get(self, offer_id: UUID) -> StoredOffer | None:
        return StoredOffer(offer=self.offer, created=False)

    async def save(self, offer: CustomerOffer, *, commit: bool = True) -> StoredOffer:
        self.saved.append(offer)
        return StoredOffer(offer=offer, created=False)


async def test_creating_an_invoice_queues_a_sales_invoice(monkeypatch: pytest.MonkeyPatch) -> None:
    offer = make_offer()
    stored_invoice = SimpleNamespace(
        id=uuid4(),
        invoice=SimpleNamespace(invoice_number="INV-2026-0001", total_gross=Decimal("136.85")),
        as_dict=lambda: {"id": "x", "invoice_number": "INV-2026-0001"},
    )

    async def fake_create(*args: Any, **kwargs: Any) -> tuple[Any, dict[str, Any]]:
        return stored_invoice, {"zugferd": {}}

    monkeypatch.setattr(
        "src.api.routes.invoices.create_invoice_from_offer",
        fake_create,
    )
    sync_jobs = FakeSyncJobs()
    repository = SimpleNamespace(events=lambda *args, **kwargs: _empty_events())
    offers = FakeOffersForInvoice(offer)

    response = await create_invoice(
        InvoiceCreatePayload(
            offer_id=offer.id,
            buyer={
                "street": "Musterstr. 1",
                "city": "Berlin",
                "postal_code": "10115",
                "email": "buyer@example.com",
            },
            buyer_reference="REF-12345",
            due_date=date(2026, 3, 1),
        ),
        settings=make_settings(),
        storage=SimpleNamespace(),  # type: ignore[arg-type]
        repository=repository,  # type: ignore[arg-type]
        offers=offers,  # type: ignore[arg-type]
        sync_jobs=sync_jobs,  # type: ignore[arg-type]
        audit=FakeAudit(),  # type: ignore[arg-type]
        principal=SALES,
    )

    assert response["erpnext"]["doctype"] == "Sales Invoice"
    assert sync_jobs.documents[0]["reference"] == "INV-2026-0001"
    assert sync_jobs.documents[0]["reference_id"] == stored_invoice.id
    assert offers.saved[-1].invoice_artifacts == {"zugferd": {}}


async def _empty_events() -> list[dict[str, Any]]:
    return []


async def test_queueing_is_skipped_when_erpnext_is_not_configured() -> None:
    settings = Settings(
        _env_file=None,
        database_url=None,
        app_env="test",
        jwt_secret_key="phase4-trigger-jwt-secret-with-32-bytes",
        api_admin_password="test-admin-password",
    )
    offer = make_offer()
    sync_jobs = FakeSyncJobs()
    audit = FakeAudit()

    response = await change_offer_status(
        offer.id,
        OfferStatusPayload(status="ACCEPTED"),
        settings=settings,
        repository=FakeOfferRepository(offer),  # type: ignore[arg-type]
        tenders=FakeTenderRepository(),  # type: ignore[arg-type]
        sync_jobs=sync_jobs,  # type: ignore[arg-type]
        audit=audit,  # type: ignore[arg-type]
        principal=SALES,
    )

    assert response["erpnext"]["status"] == "skipped"
    assert sync_jobs.documents == []
    assert audit.events[-1]["payload"]["erpnext_status"] == "skipped"


def test_invoice_wiring_error_is_still_importable() -> None:
    assert issubclass(InvoiceWiringError, Exception)
