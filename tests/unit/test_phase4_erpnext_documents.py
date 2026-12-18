"""Phase 4 ERPNext documents: payloads, idempotent creates and worker dispatch."""

from __future__ import annotations

import json
from dataclasses import replace
from datetime import UTC, date, datetime
from decimal import Decimal
from types import SimpleNamespace
from typing import Any
from urllib.parse import unquote
from uuid import UUID, uuid4

import httpx
import pytest

from src.config import Settings
from src.generators.invoice_models import Invoice, InvoiceLine, InvoiceParty
from src.integrations.erpnext_client import (
    ERPNextClient,
    ERPNextError,
    credit_note_payload,
    payment_entry_payload,
    purchase_invoice_payload,
    purchase_order_payload,
    quotation_payload,
    sales_invoice_payload,
    sales_order_payload,
)
from src.models.enums import CustomerOfferStatus, InvoiceStatus, UnitOfMeasure
from src.models.schemas import CustomerOffer, CustomerOfferLine, q2, q4
from src.repositories.invoice_repository import StoredInvoice
from src.repositories.procurement_repository import (
    PurchaseOrderLineView,
    PurchaseOrderView,
    SupplierInvoiceLineView,
    SupplierInvoiceView,
)
from src.repositories.quotation_sync_repository import QuotationSyncJobView
from src.services.approval_service import generate_keypair, sign_offer
from src.services.quotation_sync import _process_one, queue_erpnext_document

PRIVATE_KEY, PUBLIC_KEY = generate_keypair()
NOW = datetime(2026, 1, 15, 9, 0, tzinfo=UTC)
OFFER_ID = uuid4()


def make_settings(**overrides: Any) -> Settings:
    data: dict[str, Any] = {
        "_env_file": None,
        "database_url": None,
        "erpnext_base_url": "https://erp.example.test",
        "erpnext_api_key": "api-key",
        "erpnext_api_secret": "api-secret",
        "erpnext_retry_backoff_seconds": 0,
        "quotation_sync_backoff_seconds": 10,
        "ed25519_approval_public_key": PUBLIC_KEY,
    }
    data.update(overrides)
    return Settings(**data)


def make_offer() -> CustomerOffer:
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
        id=OFFER_ID,
        offer_number="AN-2026-0001",
        customer_name="Stadt Muster",
        status=CustomerOfferStatus.DRAFT,
        lines=[line],
        margin_rate=margin,
        total_net=net,
        total_vat=vat,
        total_gross=q2(net + vat),
        valid_until=date(2026, 12, 31),
    )
    signed = sign_offer(offer, PRIVATE_KEY, approver="C. Mueller", approved_at=NOW)
    return signed.model_copy(update={"status": CustomerOfferStatus.ACCEPTED})


def make_invoice() -> Invoice:
    line = InvoiceLine(
        line_id=1,
        name="Nitrilhandschuhe blau Gr. M",
        description="Nitrilhandschuhe blau Gr. M",
        quantity=Decimal("10.0000"),
        unit=UnitOfMeasure.KARTON,
        unit_price=Decimal("11.5000"),
        line_total=Decimal("115.00"),
        vat_rate=Decimal("0.19"),
    )
    return Invoice(
        invoice_number="INV-2026-0001",
        issue_date=date(2026, 1, 20),
        due_date=date(2026, 2, 19),
        seller=InvoiceParty(name="OneEuro GmbH"),
        buyer=InvoiceParty(name="Stadt Muster", email="buyer@example.com"),
        lines=[line],
        total_net=Decimal("115.00"),
        total_vat=Decimal("21.85"),
        total_gross=Decimal("136.85"),
    )


def make_stored_invoice(*, paid_amount: Decimal = Decimal("0.00")) -> StoredInvoice:
    return StoredInvoice(
        id=uuid4(),
        offer_id=OFFER_ID,
        invoice=make_invoice(),
        status=InvoiceStatus.ISSUED,
        paid_amount=paid_amount,
        credited_amount=Decimal("0.00"),
        paid_at=None,
        credit_note_number=None,
        dunning_level=0,
        dunning_last_sent_at=None,
        vat_breakdown=({"rate": "0.19", "base": "115.00", "vat": "21.85"},),
        artifacts={"zugferd_pdf": "invoice.pdf"},
    )


def make_purchase_order() -> PurchaseOrderView:
    line = PurchaseOrderLineView(
        id=uuid4(),
        purchase_order_id=uuid4(),
        supplier_quote_line_id=uuid4(),
        line_number=1,
        description="Nitrilhandschuhe blau Gr. M",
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
        supplier_contact_email="sales@example.com",
        tender_id=None,
        supplier_quote_id=None,
        customer_offer_id=None,
        status="SENT",
        currency="EUR",
        order_date=date(2026, 1, 16),
        expected_delivery_date=date(2026, 1, 23),
        sent_at=NOW,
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


def make_supplier_invoice() -> SupplierInvoiceView:
    line_id = uuid4()
    line = SupplierInvoiceLineView(
        id=uuid4(),
        supplier_invoice_id=uuid4(),
        purchase_order_line_id=line_id,
        description="Nitrilhandschuhe blau Gr. M",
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
        invoice_date=date(2026, 1, 24),
        delivery_date=date(2026, 1, 23),
        due_date=date(2026, 2, 23),
        currency="EUR",
        total_net=Decimal("100.00"),
        total_vat=Decimal("19.00"),
        total_gross=Decimal("119.00"),
        status="APPROVED",
        exception_codes=(),
        variance_net=Decimal("0.00"),
        match_details={},
        matched_at=NOW,
        notes=None,
        received_by="sales-a",
        lines=(line,),
        created_at=NOW,
        updated_at=NOW,
    )


# --------------------------------------------------------------------------- payloads


def test_sales_order_payload_uses_offer_reference() -> None:
    offer = make_offer()
    payload = sales_order_payload(
        offer,
        company="Yasmina",
        selling_price_list="Standard Selling",
        sales_order_series="SAL-ORD-.YYYY.-",
    )

    assert payload["customer"] == "Stadt Muster"
    assert payload["po_no"] == "YAS-AN-2026-0001"
    assert payload["transaction_date"] == "2026-01-15"
    assert payload["delivery_date"] == "2026-12-31"
    assert payload["naming_series"] == "SAL-ORD-.YYYY.-"
    assert payload["items"][0]["item_code"] == "YAS-AN-2026-0001-1-1"
    assert payload["items"][0]["rate"] == "11.5000"
    assert payload["remarks"] == "Yasmina offer AN-2026-0001"


def test_purchase_order_payload_maps_supplier_and_schedule() -> None:
    payload = purchase_order_payload(
        make_purchase_order(),
        company="Yasmina",
        buying_price_list="Standard Buying",
    )

    assert payload["supplier"] == "Hygiene Gross GmbH"
    assert payload["schedule_date"] == "2026-01-23"
    assert payload["naming_series"] == "PUR-ORD-.YYYY.-"
    assert payload["remarks"] == "Yasmina PO PO-2026-0001"
    assert payload["items"][0]["item_code"] == "YAS-PO-2026-0001-1"
    assert payload["items"][0]["uom"] == "Carton"


def test_sales_invoice_payload_reuses_offer_item_codes() -> None:
    payload = sales_invoice_payload(
        make_stored_invoice(),
        make_offer(),
        company="Yasmina",
        selling_price_list="Standard Selling",
    )

    assert payload["customer"] == "Stadt Muster"
    assert payload["posting_date"] == "2026-01-20"
    assert payload["due_date"] == "2026-02-19"
    assert payload["remarks"] == "Yasmina invoice INV-2026-0001"
    assert payload["items"][0]["item_code"] == "YAS-AN-2026-0001-1-1"
    assert payload["items"][0]["amount"] == "115.00"


def test_purchase_invoice_payload_uses_bill_number() -> None:
    payload = purchase_invoice_payload(
        make_supplier_invoice(),
        company="Yasmina",
        buying_price_list="Standard Buying",
    )

    assert payload["supplier"] == "Hygiene Gross GmbH"
    assert payload["bill_no"] == "RE-2026-777"
    assert payload["bill_date"] == "2026-01-24"
    assert payload["naming_series"] == "PINV-.YYYY.-"
    assert payload["items"][0]["item_code"] == "YAS-PINV-RE-2026-777-1"


def test_payment_entry_payload_uses_reference_and_amount() -> None:
    payload = payment_entry_payload(
        make_stored_invoice(),
        amount=Decimal("50.005"),
        reference="TRX-77",
        company="Yasmina",
    )

    assert payload["payment_type"] == "Receive"
    assert payload["party"] == "Stadt Muster"
    assert payload["reference_no"] == "TRX-77"
    assert payload["paid_amount"] == "50.01"
    assert payload["received_amount"] == "50.01"
    assert payload["naming_series"] == "ACC-PAY-.YYYY.-"
    assert "paid_from" not in payload
    assert "paid_to" not in payload


def test_erpnext_invoice_payloads_include_vat_tax_lines_and_rates() -> None:
    sales = sales_invoice_payload(
        make_stored_invoice(),
        make_offer(),
        company="Yasmina",
        selling_price_list="Standard Selling",
    )
    assert sales["items"][0]["tax_rate"] == "19.00"
    assert sales["items"][0]["tax_amount"] == "21.85"
    assert sales["items"][0]["total_amount"] == "136.85"
    assert sales["taxes"] == [
        {
            "charge_type": "On Net Total",
            "account_head": "VAT",
            "description": "VAT 19.00%",
            "rate": "19.00",
            "tax_amount": "21.85",
            "total": "136.85",
        }
    ]

    purchase = purchase_invoice_payload(
        make_supplier_invoice(),
        company="Yasmina",
        buying_price_list="Standard Buying",
    )
    assert purchase["items"][0]["tax_rate"] == "19.00"
    assert purchase["taxes"][0]["account_head"] == "Input VAT"
    assert purchase["taxes"][0]["tax_amount"] == "19.00"
    assert purchase["taxes"][0]["rate"] == "19.00"


def test_quotation_payload_mixed_vat_uses_actual_tax_rows_and_cumulative_totals() -> None:
    base = make_offer()
    low_rate_line = CustomerOfferLine(
        position_number="1.2",
        description="Toilettenpapier 3-lagig",
        quantity=Decimal("10.0000"),
        unit=UnitOfMeasure.KARTON,
        cost_unit_price_net=Decimal("10.0000"),
        margin_rate=Decimal("0.15"),
        unit_price_net=Decimal("11.5000"),
        total_net=Decimal("115.00"),
        vat_rate=Decimal("0.07"),
    )
    offer = base.model_copy(
        update={
            "lines": [*base.lines, low_rate_line],
            "total_net": Decimal("230.00"),
            "total_vat": Decimal("29.90"),
            "total_gross": Decimal("259.90"),
        }
    )

    payload = quotation_payload(
        offer,
        company="Yasmina",
        selling_price_list="Standard Selling",
    )

    assert payload["taxes"] == [
        {
            "charge_type": "Actual",
            "account_head": "VAT",
            "description": "VAT 7.00%",
            "rate": "7.00",
            "tax_amount": "8.05",
            "total": "123.05",
        },
        {
            "charge_type": "Actual",
            "account_head": "VAT",
            "description": "VAT 19.00%",
            "rate": "19.00",
            "tax_amount": "21.85",
            "total": "259.90",
        },
    ]


def test_credit_note_payload_uses_reconciled_negative_vat_breakdown() -> None:
    note = SimpleNamespace(
        id=uuid4(),
        invoice_id=uuid4(),
        credit_note_number="GS-2026-0002",
        issue_date=date(2026, 2, 1),
        lines=(
            {
                "description": "Korrektur 7%",
                "net_amount": "50.00",
                "vat_rate": "0.07",
                "tax_amount": "3.50",
                "gross_amount": "53.50",
            },
            {
                "description": "Korrektur 19%",
                "net_amount": "100.00",
                "vat_rate": "0.19",
                "tax_amount": "19.00",
                "gross_amount": "119.00",
            },
        ),
        vat_breakdown=(
            {"rate": "0.07", "taxable_amount": "50.00", "tax_amount": "3.50"},
            {"rate": "0.19", "taxable_amount": "100.00", "tax_amount": "19.00"},
        ),
        total_net=Decimal("150.00"),
        total_vat=Decimal("22.50"),
        total_gross=Decimal("172.50"),
    )

    payload = credit_note_payload(
        note,  # type: ignore[arg-type]
        make_stored_invoice(),
        company="Yasmina",
        selling_price_list="Standard Selling",
        sales_invoice_name="SINV-2026-0044",
    )

    assert payload["is_return"] == 1
    assert [item["tax_amount"] for item in payload["items"]] == ["-3.50", "-19.00"]
    assert payload["taxes"] == [
        {
            "charge_type": "Actual",
            "account_head": "VAT",
            "description": "VAT 7.00%",
            "rate": "7.00",
            "tax_amount": "-3.50",
            "total": "-53.50",
        },
        {
            "charge_type": "Actual",
            "account_head": "VAT",
            "description": "VAT 19.00%",
            "rate": "19.00",
            "tax_amount": "-19.00",
            "total": "-172.50",
        },
    ]


def test_credit_note_payload_keeps_reverse_vat_zero_drift() -> None:
    note = SimpleNamespace(
        id=uuid4(),
        invoice_id=uuid4(),
        credit_note_number="GS-2026-0003",
        issue_date=date(2026, 2, 1),
        lines=(
            {
                "description": "Korrektur Kleinstbetrag",
                "net_amount": "0.03",
                "vat_rate": "0.19",
                "tax_amount": "0.00",
                "gross_amount": "0.03",
            },
        ),
        vat_breakdown=({"rate": "0.19", "taxable_amount": "0.03", "tax_amount": "0.00"},),
        total_net=Decimal("0.03"),
        total_vat=Decimal("0.00"),
        total_gross=Decimal("0.03"),
    )

    payload = credit_note_payload(
        note,  # type: ignore[arg-type]
        make_stored_invoice(),
        company="Yasmina",
        selling_price_list="Standard Selling",
    )

    assert payload["items"][0]["tax_amount"] == "0.00"
    assert payload["taxes"] == [
        {
            "charge_type": "On Net Total",
            "account_head": "VAT",
            "description": "VAT 19.00%",
            "rate": "19.00",
            "tax_amount": "0.00",
            "total": "-0.03",
        }
    ]


def test_payment_entry_payload_uses_actual_payment_date() -> None:
    payload = payment_entry_payload(
        make_stored_invoice(),
        amount=Decimal("50.00"),
        reference="TRX-77",
        company="Yasmina",
        payment_date=date(2026, 2, 3),
    )

    assert payload["posting_date"] == "2026-02-03"
    assert payload["reference_date"] == "2026-02-03"
    assert payload["references"][0]["allocated_amount"] == "50.00"


# --------------------------------------------------------------------------- client


class FakeERPNextStore:
    """Minimal Frappe resource store keyed by doctype and filter fields."""

    def __init__(self, *, existing: dict[str, list[dict[str, Any]]] | None = None) -> None:
        self.docs: dict[str, list[dict[str, Any]]] = {
            doctype: list(rows) for doctype, rows in (existing or {}).items()
        }
        self.writes: list[tuple[str, dict[str, Any]]] = []
        self.lookups: list[tuple[str, list[list[str]]]] = []
        self.counter = 0

    def handler(self, request: httpx.Request) -> httpx.Response:
        parts = [unquote(part) for part in request.url.path.split("/") if part]
        doctype = parts[2] if len(parts) > 2 else ""
        if request.method == "GET" and len(parts) == 3:
            filters = json.loads(request.url.params.get("filters", "[]"))
            self.lookups.append((doctype, filters))
            rows = [
                row
                for row in self.docs.get(doctype, [])
                if all(str(row.get(field[1])) == str(field[3]) for field in filters)
            ]
            return httpx.Response(200, json={"data": rows})
        if request.method == "POST" and len(parts) == 3:
            body = json.loads(request.content)
            self.counter += 1
            name = f"{doctype.upper().replace(' ', '-')}-{self.counter:04d}"
            self.writes.append((doctype, body))
            self.docs.setdefault(doctype, []).append({"name": name, **body})
            return httpx.Response(200, json={"data": {"name": name}})
        if request.method == "PUT" and len(parts) == 4:
            body = json.loads(request.content)
            for row in self.docs.get(doctype, []):
                if row.get("name") == parts[3]:
                    row.update(body)
            return httpx.Response(200, json={"data": {"name": parts[3]}})
        raise AssertionError(f"unexpected request {request.method} {request.url}")


async def test_create_sales_order_is_idempotent_by_po_no() -> None:
    store = FakeERPNextStore(existing={"Sales Order": [{"name": "SO-OLD", "po_no": "YAS-AN-2026-0001"}]})
    async with httpx.AsyncClient(transport=httpx.MockTransport(store.handler)) as http:
        client = ERPNextClient(make_settings(), client=http, sleep=_noop_sleep)
        result = await client.create_sales_order(make_offer())

    assert (result.name, result.created) == ("SO-OLD", False)
    assert [doctype for doctype, _ in store.writes] == ["Customer", "Item"]


async def test_create_sales_order_creates_customer_items_and_document() -> None:
    store = FakeERPNextStore()
    async with httpx.AsyncClient(transport=httpx.MockTransport(store.handler)) as http:
        client = ERPNextClient(make_settings(), client=http, sleep=_noop_sleep)
        result = await client.create_sales_order(make_offer())

    assert result.created is True
    assert result.doctype == "Sales Order"
    doctypes = [doctype for doctype, _ in store.writes]
    assert doctypes == ["Customer", "Item", "Sales Order"]
    order = next(body for doctype, body in store.writes if doctype == "Sales Order")
    assert order["po_no"] == "YAS-AN-2026-0001"
    assert order["items"][0]["rate"] == "11.5000"


async def test_create_purchase_order_is_idempotent_by_remarks() -> None:
    purchase_order = make_purchase_order()
    store = FakeERPNextStore(
        existing={"Purchase Order": [{"name": "PO-OLD", "remarks": f"Yasmina PO {purchase_order.po_number}"}]}
    )
    async with httpx.AsyncClient(transport=httpx.MockTransport(store.handler)) as http:
        client = ERPNextClient(make_settings(), client=http, sleep=_noop_sleep)
        first = await client.create_purchase_order(purchase_order)
        second = await client.create_purchase_order(purchase_order)

    assert first.name == "PO-OLD"
    assert second.name == "PO-OLD"
    assert not [doctype for doctype, _ in store.writes if doctype == "Purchase Order"]


async def test_create_sales_invoice_is_idempotent_by_remarks() -> None:
    store = FakeERPNextStore(
        existing={"Sales Invoice": [{"name": "SINV-OLD", "remarks": "Yasmina invoice INV-2026-0001"}]}
    )
    async with httpx.AsyncClient(transport=httpx.MockTransport(store.handler)) as http:
        client = ERPNextClient(make_settings(), client=http, sleep=_noop_sleep)
        result = await client.create_sales_invoice(make_stored_invoice(), make_offer())

    assert (result.name, result.created) == ("SINV-OLD", False)


async def test_create_purchase_invoice_is_idempotent_by_bill_and_supplier() -> None:
    store = FakeERPNextStore(
        existing={
            "Purchase Invoice": [
                {
                    "name": "PINV-OLD",
                    "bill_no": "RE-2026-777",
                    "supplier": "Hygiene Gross GmbH",
                }
            ]
        }
    )
    async with httpx.AsyncClient(transport=httpx.MockTransport(store.handler)) as http:
        client = ERPNextClient(make_settings(), client=http, sleep=_noop_sleep)
        result = await client.create_purchase_invoice(make_supplier_invoice())

    assert (result.name, result.created) == ("PINV-OLD", False)


async def test_create_credit_note_sends_negative_lines_and_parent_docname() -> None:
    note = SimpleNamespace(
        id=uuid4(),
        invoice_id=uuid4(),
        credit_note_number="GS-2026-0001",
        issue_date=date(2026, 2, 1),
        lines=(
            {
                "description": "Korrektur zu Rechnung INV-2026-0001",
                "net_amount": "10.00",
                "vat_rate": "0.19",
                "tax_amount": "1.90",
                "gross_amount": "11.90",
            },
        ),
        vat_breakdown=(),
        total_net=Decimal("10.00"),
        total_vat=Decimal("1.90"),
        total_gross=Decimal("11.90"),
    )
    store = FakeERPNextStore()
    async with httpx.AsyncClient(transport=httpx.MockTransport(store.handler)) as http:
        client = ERPNextClient(make_settings(), client=http, sleep=_noop_sleep)
        result = await client.create_credit_note(
            note,  # type: ignore[arg-type]
            make_stored_invoice(),
            sales_invoice_name="SINV-2026-0044",
        )

    assert result.created is True
    written = next(body for doctype, body in store.writes if doctype == "Sales Invoice")
    assert written["is_return"] == 1
    assert written["return_against"] == "SINV-2026-0044"
    assert written["items"][0]["qty"] == -1
    assert written["items"][0]["rate"] == "10.00"
    assert written["items"][0]["amount"] == "-10.00"


async def test_create_payment_entry_is_idempotent_by_reference_and_party() -> None:
    store = FakeERPNextStore(
        existing={"Payment Entry": [{"name": "PE-OLD", "reference_no": "TRX-77", "party": "Stadt Muster"}]}
    )
    async with httpx.AsyncClient(transport=httpx.MockTransport(store.handler)) as http:
        client = ERPNextClient(make_settings(), client=http, sleep=_noop_sleep)
        result = await client.create_payment_entry(
            make_stored_invoice(), amount=Decimal("50.00"), reference="TRX-77"
        )

    assert (result.name, result.created) == ("PE-OLD", False)
    assert not [doctype for doctype, _ in store.writes if doctype == "Payment Entry"]


async def test_duplicate_create_falls_back_to_existing_document() -> None:
    store = FakeERPNextStore()

    def handler(request: httpx.Request) -> httpx.Response:
        path = unquote(request.url.path)
        if request.method == "POST" and path.endswith("/Sales Order"):
            store.docs.setdefault("Sales Order", []).append({"name": "SO-RACE", "po_no": "YAS-AN-2026-0001"})
            return httpx.Response(409, text="duplicate")
        return store.handler(request)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        client = ERPNextClient(make_settings(), client=http, sleep=_noop_sleep)
        result = await client.create_sales_order(make_offer())

    assert (result.name, result.created) == ("SO-RACE", False)


async def test_disabled_erpnext_client_is_not_configured() -> None:
    client = ERPNextClient(make_settings(erpnext_enabled=False))
    try:
        assert client.configured is False
    finally:
        await client.aclose()


# --------------------------------------------------------------------------- worker


class FakeJobs:
    def __init__(self) -> None:
        self.session = SimpleNamespace(rollback=self._rollback)
        self.rollbacks = 0
        self.completed: list[tuple[UUID, str]] = []
        self.skipped: list[tuple[UUID, str | None]] = []
        self.failed: list[tuple[UUID, str, int]] = []

    async def _rollback(self) -> None:
        self.rollbacks += 1

    async def complete(self, job_id: UUID, *, quotation_name: str) -> None:
        self.completed.append((job_id, quotation_name))

    parent_job: Any | None = None

    async def get_by_document(
        self,
        doctype: str,
        reference_type: str,
        reference_id: UUID,
    ) -> Any | None:
        if (
            self.parent_job is not None
            and doctype == "Sales Invoice"
            and reference_type == "customer_invoice"
        ):
            return self.parent_job
        return None

    async def skip(self, job_id: UUID, reason: str | None = None) -> None:
        self.skipped.append((job_id, reason))

    async def fail(self, job_id: UUID, error: str, *, retry_backoff_seconds: int) -> str:
        self.failed.append((job_id, error, retry_backoff_seconds))
        return "failed" if self.terminal else "pending"

    terminal = False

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
        self.enqueued = (doctype, reference_type, reference_id, reference, offer_id, payload)
        return SimpleNamespace(id=uuid4()), True


class FakeOffers:
    def __init__(self, offer: CustomerOffer | None) -> None:
        self.offer = offer
        self.saved: list[Any] = []

    async def get(self, offer_id: UUID) -> Any:
        if self.offer is None or self.offer.id != offer_id:
            return None
        return SimpleNamespace(offer=self.offer, offer_number=self.offer.offer_number)

    async def save(self, offer: CustomerOffer, *, commit: bool = True) -> Any:
        self.saved.append(offer)
        return SimpleNamespace(offer=offer)


class FakeAudit:
    def __init__(self) -> None:
        self.events: list[dict[str, Any]] = []

    async def append(self, **kwargs: Any) -> None:
        self.events.append(kwargs)


class FakeClient:
    def __init__(self, *, error: Exception | None = None) -> None:
        self.error = error
        self.calls: list[tuple[str, Any]] = []

    async def create_sales_order(self, offer: CustomerOffer) -> Any:
        return self._record("Sales Order", offer)

    async def create_purchase_order(self, purchase_order: Any) -> Any:
        return self._record("Purchase Order", purchase_order)

    async def create_sales_invoice(self, stored: Any, offer: CustomerOffer) -> Any:
        return self._record("Sales Invoice", (stored, offer))

    async def create_purchase_invoice(self, invoice: Any) -> Any:
        return self._record("Purchase Invoice", invoice)

    async def create_payment_entry(
        self,
        stored: Any,
        *,
        amount: Any,
        reference: Any,
        sales_invoice_name: str | None = None,
        payment_date: Any = None,
    ) -> Any:
        return self._record(
            "Payment Entry",
            (stored, amount, reference, sales_invoice_name, payment_date),
        )

    async def create_credit_note(
        self,
        note: Any,
        original: Any,
        *,
        sales_invoice_name: str | None = None,
    ) -> Any:
        return self._record("Sales Invoice", (note, original, sales_invoice_name))

    def _record(self, doctype: str, argument: Any) -> Any:
        if self.error is not None:
            raise self.error
        self.calls.append((doctype, argument))
        return SimpleNamespace(doctype=doctype, name=f"{doctype}-0001", created=True)

    async def aclose(self) -> None:
        return None


class FakeInvoices:
    def __init__(self, stored: StoredInvoice | None) -> None:
        self.stored = stored

    async def get_by_id(self, invoice_id: UUID) -> StoredInvoice | None:
        return self.stored


class FakeCreditNotes:
    def __init__(self, note: Any) -> None:
        self.note = note

    async def get(self, credit_note_id: UUID) -> Any | None:
        return self.note if self.note.id == credit_note_id else None


class FakeProcurement:
    def __init__(
        self,
        purchase_order: PurchaseOrderView | None = None,
        supplier_invoice: SupplierInvoiceView | None = None,
    ) -> None:
        self.purchase_order = purchase_order
        self.supplier_invoice = supplier_invoice

    async def get_purchase_order(self, purchase_order_id: UUID) -> PurchaseOrderView | None:
        if self.purchase_order is None or self.purchase_order.id != purchase_order_id:
            return None
        return self.purchase_order

    async def get_supplier_invoice(self, invoice_id: UUID) -> SupplierInvoiceView | None:
        if self.supplier_invoice is None or self.supplier_invoice.id != invoice_id:
            return None
        return self.supplier_invoice


def make_job(
    *,
    doctype: str,
    reference_type: str,
    reference_id: UUID | None,
    offer_id: UUID | None = None,
    reference: str = "REF-1",
    payload: dict[str, Any] | None = None,
    quotation_name: str | None = None,
    attempts: int = 1,
) -> QuotationSyncJobView:
    return QuotationSyncJobView(
        id=uuid4(),
        offer_id=offer_id,
        offer_number=reference,
        status="processing",
        attempts=attempts,
        max_attempts=6,
        available_at=NOW,
        quotation_name=quotation_name,
        last_error=None,
        created_at=NOW,
        updated_at=NOW,
        doctype=doctype,
        reference_type=reference_type,
        reference_id=reference_id,
        payload=payload or {},
    )


async def test_sales_order_job_creates_and_audits() -> None:
    offer = make_offer()
    job = make_job(
        doctype="Sales Order",
        reference_type="customer_offer",
        reference_id=offer.id,
        offer_id=offer.id,
        reference=offer.offer_number,
    )
    jobs = FakeJobs()
    audit = FakeAudit()
    client = FakeClient()

    summary = await _process_one(
        job,
        jobs=jobs,  # type: ignore[arg-type]
        offers=FakeOffers(offer),  # type: ignore[arg-type]
        audit=audit,  # type: ignore[arg-type]
        client=client,  # type: ignore[arg-type]
        settings=make_settings(),
    )

    assert summary["status"] == "succeeded"
    assert summary["document_name"] == "Sales Order-0001"
    assert jobs.completed == [(job.id, "Sales Order-0001")]
    assert audit.events[0]["event_type"].value == "ERP_SALES_ORDER_CREATED"
    assert audit.events[0]["entity_type"] == "customer_offer"
    assert audit.events[0]["payload"]["doctype"] == "Sales Order"


async def test_purchase_order_job_uses_procurement_repository() -> None:
    purchase_order = make_purchase_order()
    job = make_job(
        doctype="Purchase Order",
        reference_type="purchase_order",
        reference_id=purchase_order.id,
        reference=purchase_order.po_number,
    )
    jobs = FakeJobs()

    summary = await _process_one(
        job,
        jobs=jobs,  # type: ignore[arg-type]
        offers=FakeOffers(None),  # type: ignore[arg-type]
        audit=FakeAudit(),  # type: ignore[arg-type]
        client=FakeClient(),  # type: ignore[arg-type]
        settings=make_settings(),
        procurement=FakeProcurement(purchase_order=purchase_order),  # type: ignore[arg-type]
    )

    assert summary["status"] == "succeeded"
    assert summary["doctype"] == "Purchase Order"


async def test_purchase_order_job_without_procurement_is_skipped() -> None:
    job = make_job(
        doctype="Purchase Order",
        reference_type="purchase_order",
        reference_id=uuid4(),
    )
    jobs = FakeJobs()

    summary = await _process_one(
        job,
        jobs=jobs,  # type: ignore[arg-type]
        offers=FakeOffers(None),  # type: ignore[arg-type]
        audit=FakeAudit(),  # type: ignore[arg-type]
        client=FakeClient(),  # type: ignore[arg-type]
        settings=make_settings(),
    )

    assert summary["status"] == "skipped"
    assert jobs.skipped[0][0] == job.id


async def test_sales_invoice_job_creates_from_stored_invoice_and_offer() -> None:
    offer = make_offer()
    stored = make_stored_invoice()
    job = make_job(
        doctype="Sales Invoice",
        reference_type="customer_invoice",
        reference_id=stored.id,
        offer_id=offer.id,
        reference=stored.invoice.invoice_number,
    )
    jobs = FakeJobs()
    audit = FakeAudit()

    summary = await _process_one(
        job,
        jobs=jobs,  # type: ignore[arg-type]
        offers=FakeOffers(offer),  # type: ignore[arg-type]
        audit=audit,  # type: ignore[arg-type]
        client=FakeClient(),  # type: ignore[arg-type]
        settings=make_settings(),
        invoices=FakeInvoices(stored),  # type: ignore[arg-type]
    )

    assert summary["status"] == "succeeded"
    assert audit.events[0]["event_type"].value == "ERP_SALES_INVOICE_CREATED"


async def test_payment_entry_job_uses_payload_amount() -> None:
    stored = make_stored_invoice(paid_amount=Decimal("136.85"))
    job = make_job(
        doctype="Payment Entry",
        reference_type="customer_invoice",
        reference_id=stored.id,
        reference=stored.invoice.invoice_number,
        payload={"amount": "50.00", "reference": "TRX-9"},
    )
    client = FakeClient()

    summary = await _process_one(
        job,
        jobs=FakeJobs(),  # type: ignore[arg-type]
        offers=FakeOffers(None),  # type: ignore[arg-type]
        audit=FakeAudit(),  # type: ignore[arg-type]
        client=client,  # type: ignore[arg-type]
        settings=make_settings(),
        invoices=FakeInvoices(stored),  # type: ignore[arg-type]
    )

    assert summary["status"] == "succeeded"
    assert client.calls[0][0] == "Payment Entry"
    _, amount, reference, sales_invoice_name, payment_date = client.calls[0][1]
    assert amount == Decimal("50.00")
    assert reference == "TRX-9"
    assert sales_invoice_name == stored.invoice.invoice_number
    assert payment_date is None


async def test_payment_entry_job_resolves_invoice_from_payload_and_generates_fallback_reference() -> None:
    stored = make_stored_invoice(paid_amount=Decimal("136.85"))
    event_id = uuid4()
    job = make_job(
        doctype="Payment Entry",
        reference_type="customer_invoice",
        reference_id=event_id,
        reference=stored.invoice.invoice_number,
        payload={"amount": "50.00", "invoice_id": str(stored.id)},
    )
    client = FakeClient()

    class StrictInvoices:
        async def get_by_id(self, invoice_id: UUID) -> StoredInvoice | None:
            return stored if invoice_id == stored.id else None

    summary = await _process_one(
        job,
        jobs=FakeJobs(),  # type: ignore[arg-type]
        offers=FakeOffers(None),  # type: ignore[arg-type]
        audit=FakeAudit(),  # type: ignore[arg-type]
        client=client,  # type: ignore[arg-type]
        settings=make_settings(),
        invoices=StrictInvoices(),  # type: ignore[arg-type]
    )

    assert summary["status"] == "succeeded"
    _, amount, reference, sales_invoice_name, payment_date = client.calls[0][1]
    assert amount == Decimal("50.00")
    assert reference == f"{stored.invoice.invoice_number}-PAY-{event_id}"
    assert sales_invoice_name == stored.invoice.invoice_number
    assert payment_date is None


async def test_payment_entry_job_uses_the_synced_sales_invoice_docname() -> None:
    stored = make_stored_invoice(paid_amount=Decimal("136.85"))
    job = make_job(
        doctype="Payment Entry",
        reference_type="customer_invoice",
        reference_id=stored.id,
        reference=stored.invoice.invoice_number,
        payload={"amount": "50.00", "reference": "TRX-10"},
    )
    jobs = FakeJobs()
    jobs.parent_job = SimpleNamespace(quotation_name="SINV-2026-0042", status="succeeded")
    client = FakeClient()

    summary = await _process_one(
        job,
        jobs=jobs,  # type: ignore[arg-type]
        offers=FakeOffers(None),  # type: ignore[arg-type]
        audit=FakeAudit(),  # type: ignore[arg-type]
        client=client,  # type: ignore[arg-type]
        settings=make_settings(),
        invoices=FakeInvoices(stored),  # type: ignore[arg-type]
    )

    assert summary["status"] == "succeeded"
    _, amount, reference, sales_invoice_name, payment_date = client.calls[0][1]
    assert amount == Decimal("50.00")
    assert reference == "TRX-10"
    assert sales_invoice_name == "SINV-2026-0042"
    assert payment_date is None


async def test_credit_note_job_resolves_parent_docname_and_audits_distinctly() -> None:
    stored = make_stored_invoice()
    note = SimpleNamespace(
        id=uuid4(),
        invoice_id=stored.id,
        credit_note_number="GS-2026-0001",
        issue_date=date(2026, 2, 1),
        lines=(
            {
                "description": "Korrektur zu Rechnung INV-2026-0001",
                "net_amount": "10.00",
                "vat_rate": "0.19",
                "tax_amount": "1.90",
                "gross_amount": "11.90",
            },
        ),
        vat_breakdown=(),
        total_net=Decimal("10.00"),
        total_vat=Decimal("1.90"),
        total_gross=Decimal("11.90"),
    )
    job = make_job(
        doctype="Sales Invoice",
        reference_type="credit_note",
        reference_id=note.id,
        reference="GS-2026-0001",
    )
    jobs = FakeJobs()
    jobs.parent_job = SimpleNamespace(quotation_name="SINV-2026-0043", status="succeeded")
    audit = FakeAudit()
    client = FakeClient()

    summary = await _process_one(
        job,
        jobs=jobs,  # type: ignore[arg-type]
        offers=FakeOffers(None),  # type: ignore[arg-type]
        audit=audit,  # type: ignore[arg-type]
        client=client,  # type: ignore[arg-type]
        settings=make_settings(),
        invoices=FakeInvoices(stored),  # type: ignore[arg-type]
        credit_notes=FakeCreditNotes(note),  # type: ignore[arg-type]
    )

    assert summary["status"] == "succeeded"
    assert audit.events[0]["event_type"].value == "ERP_CREDIT_NOTE_CREATED"
    assert audit.events[0]["entity_type"] == "credit_note"
    assert audit.events[0]["payload"]["document_kind"] == "credit_note"
    assert audit.events[0]["payload"]["reference_type"] == "credit_note"
    calls = client.calls[0][1]
    assert calls[0] is note
    assert calls[1] is stored
    assert calls[2] == "SINV-2026-0043"


async def test_unsupported_doctype_is_skipped() -> None:
    job = make_job(doctype="Delivery Note", reference_type="delivery", reference_id=uuid4())
    jobs = FakeJobs()

    summary = await _process_one(
        job,
        jobs=jobs,  # type: ignore[arg-type]
        offers=FakeOffers(None),  # type: ignore[arg-type]
        audit=FakeAudit(),  # type: ignore[arg-type]
        client=FakeClient(),  # type: ignore[arg-type]
        settings=make_settings(),
    )

    assert summary["status"] == "skipped"
    assert "unsupported" in (jobs.skipped[0][1] or "")


async def test_generic_document_failure_uses_retry_backoff() -> None:
    purchase_order = make_purchase_order()
    job = make_job(
        doctype="Purchase Order",
        reference_type="purchase_order",
        reference_id=purchase_order.id,
        attempts=2,
    )
    jobs = FakeJobs()

    summary = await _process_one(
        job,
        jobs=jobs,  # type: ignore[arg-type]
        offers=FakeOffers(None),  # type: ignore[arg-type]
        audit=FakeAudit(),  # type: ignore[arg-type]
        client=FakeClient(error=ERPNextError("ERPNext unavailable", status_code=503)),  # type: ignore[arg-type]
        settings=make_settings(),
        procurement=FakeProcurement(purchase_order=purchase_order),  # type: ignore[arg-type]
    )

    assert summary["status"] == "pending"
    assert jobs.failed[0][2] == 20


async def test_queue_erpnext_document_returns_job_and_created_flag() -> None:
    jobs = FakeJobs()
    result = await queue_erpnext_document(
        jobs,  # type: ignore[arg-type]
        make_settings(),
        doctype="Sales Order",
        reference_type="customer_offer",
        reference_id=OFFER_ID,
        reference="AN-2026-0001",
        offer_id=OFFER_ID,
    )

    assert result["status"] == "queued"
    assert result["doctype"] == "Sales Order"
    assert result["created"] is True
    assert jobs.enqueued[0] == "Sales Order"
    assert jobs.enqueued[4] == OFFER_ID


async def test_existing_document_name_completes_without_creating() -> None:
    job = replace(
        make_job(
            doctype="Sales Order",
            reference_type="customer_offer",
            reference_id=OFFER_ID,
            offer_id=OFFER_ID,
        ),
        quotation_name="SO-OLD",
    )
    jobs = FakeJobs()
    client = FakeClient()

    summary = await _process_one(
        job,
        jobs=jobs,  # type: ignore[arg-type]
        offers=FakeOffers(make_offer()),  # type: ignore[arg-type]
        audit=FakeAudit(),  # type: ignore[arg-type]
        client=client,  # type: ignore[arg-type]
        settings=make_settings(),
    )

    assert summary["status"] == "succeeded"
    assert summary["document_name"] == "SO-OLD"
    assert client.calls == []


async def _noop_sleep(delay: float) -> None:
    return None


@pytest.mark.parametrize(
    ("doctype", "reference_type"),
    [
        ("Sales Order", "customer_offer"),
        ("Purchase Order", "purchase_order"),
        ("Sales Invoice", "customer_invoice"),
        ("Purchase Invoice", "supplier_invoice"),
        ("Payment Entry", "customer_invoice"),
    ],
)
def test_audit_event_mapping_covers_every_doctype(doctype: str, reference_type: str) -> None:
    from src.services.quotation_sync import _AUDIT_EVENTS

    assert doctype in _AUDIT_EVENTS
    assert reference_type
