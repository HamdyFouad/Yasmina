"""Phase 6 unit coverage: delivery note PDF, 3-way matching, xlsx, ERPNext and dunning."""

from __future__ import annotations

from datetime import UTC, date, datetime
from decimal import Decimal
from io import BytesIO
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import pytest
from openpyxl import load_workbook
from pypdf import PdfReader

from src.config import Settings
from src.generators.delivery_note_pdf import build_delivery_note_pdf
from src.generators.invoice_models import Invoice, InvoiceLine, InvoiceParty
from src.generators.offer_xlsx import build_offer_xlsx
from src.integrations.erpnext_client import (
    credit_note_payload,
    payment_entry_payload,
    sales_invoice_payload,
)
from src.models.enums import (
    Currency,
    CustomerOfferStatus,
    PurchaseOrderStatus,
    SupplierInvoiceStatus,
    TenderSourceFormat,
    UnitOfMeasure,
)
from src.models.schemas import CustomerOffer, CustomerOfferLine, q2, q4
from src.repositories.invoice_repository import StoredInvoice
from src.repositories.procurement_repository import PurchaseOrderLineView, PurchaseOrderView
from src.services.dunning import DunningRouter, DunningRunResult, DunningSent, run_dunning
from src.services.email_accounts import EmailAccountServiceError
from src.services.procurement_service import (
    MatchInvoiceLine,
    MatchPoLine,
    MatchPurchaseOrder,
    MatchSupplierInvoice,
    ensure_purchase_order_transition,
    match_supplier_invoice,
)


def _line(
    position: str = "1.1",
    *,
    quantity: str = "10.0000",
    cost: str = "10.0000",
    margin: str = "0.15",
    vat: str = "0.19",
) -> CustomerOfferLine:
    cost_value = Decimal(cost)
    margin_value = Decimal(margin)
    price = q4(cost_value * (Decimal(1) + margin_value))
    return CustomerOfferLine(
        position_number=position,
        description="Nitrilhandschuhe blau Gr. M",
        quantity=Decimal(quantity),
        unit=UnitOfMeasure.STUECK,
        cost_unit_price_net=cost_value,
        margin_rate=margin_value,
        unit_price_net=price,
        total_net=q2(Decimal(quantity) * price),
        vat_rate=Decimal(vat),
    )


def _offer(lines: list[CustomerOfferLine] | None = None) -> CustomerOffer:
    offer_lines = lines or [_line()]
    net = q2(sum((line.total_net for line in offer_lines), Decimal("0.00")))
    by_rate: dict[Decimal, Decimal] = {}
    for line in offer_lines:
        by_rate[line.vat_rate] = by_rate.get(line.vat_rate, Decimal("0.00")) + line.total_net
    vat = q2(sum((q2(base * rate) for rate, base in by_rate.items()), Decimal("0.00")))
    return CustomerOffer(
        offer_number=f"AN-P6-{uuid4().hex[:8]}",
        customer_name="Stadt Muster",
        customer_contact_email="einkauf@example.com",
        status=CustomerOfferStatus.DRAFT,
        lines=offer_lines,
        margin_rate=offer_lines[0].margin_rate,
        total_net=net,
        vat_rate=Decimal("0.19"),
        total_vat=vat,
        total_gross=q2(net + vat),
        valid_until=date(2099, 12, 31),
    )


def _settings() -> Settings:
    return Settings(
        _env_file=None,
        database_url=None,
        jwt_secret_key="phase6-unit-test-secret-with-32-bytes",
        api_admin_password="test-admin-password",
        company_name="Yasmina GmbH",
        company_street="Hauptstr. 1",
        company_city="Berlin",
        company_postal_code="10115",
        company_vat_id="DE123456789",
        company_iban="DE89370400440532013000",
        company_email="sales@example.com",
        company_phone="+49 30 123456",
    )


def test_partial_receipt_transitions_and_three_way_match() -> None:
    ensure_purchase_order_transition(PurchaseOrderStatus.SENT, PurchaseOrderStatus.PARTIALLY_DELIVERED)
    ensure_purchase_order_transition(PurchaseOrderStatus.CONFIRMED, PurchaseOrderStatus.PARTIALLY_DELIVERED)
    ensure_purchase_order_transition(PurchaseOrderStatus.PARTIALLY_DELIVERED, PurchaseOrderStatus.DELIVERED)
    po_line_id = uuid4()
    line = MatchPoLine(
        id=po_line_id,
        line_number=1,
        description="Handschuhe",
        quantity=Decimal("10"),
        unit_price_net=Decimal("10"),
        total_net=Decimal("100"),
        received_quantity=Decimal("4"),
    )
    po = MatchPurchaseOrder(
        id=uuid4(),
        total_net=Decimal("100"),
        expected_delivery_date=None,
        lines=(line,),
    )
    partial_invoice = MatchSupplierInvoice(
        id=uuid4(),
        total_net=Decimal("40"),
        delivery_date=None,
        lines=(
            MatchInvoiceLine(
                id=uuid4(),
                purchase_order_line_id=po_line_id,
                description="Handschuhe",
                quantity=Decimal("4"),
                unit_price_net=Decimal("10"),
                total_net=Decimal("40"),
            ),
        ),
    )
    result = match_supplier_invoice(po, partial_invoice, matched_at=datetime.now(UTC))
    assert result.quantity_basis == "received"
    assert result.status is SupplierInvoiceStatus.MATCHED
    assert result.exception_codes == ()
    assert result.variance_net == Decimal("0.00")

    full_invoice = MatchSupplierInvoice(
        id=uuid4(),
        total_net=Decimal("100"),
        delivery_date=None,
        lines=(
            MatchInvoiceLine(
                id=uuid4(),
                purchase_order_line_id=po_line_id,
                description="Handschuhe",
                quantity=Decimal("10"),
                unit_price_net=Decimal("10"),
                total_net=Decimal("100"),
            ),
        ),
    )
    mismatch = match_supplier_invoice(po, full_invoice, matched_at=datetime.now(UTC))
    assert mismatch.status is SupplierInvoiceStatus.EXCEPTION
    assert "QUANTITY_MISMATCH" in mismatch.exception_codes
    assert "TOTAL_MISMATCH" in mismatch.exception_codes
    assert mismatch.variance_net == Decimal("60.00")

    ordered_only_line = MatchPoLine(
        id=po_line_id,
        line_number=1,
        description="Handschuhe",
        quantity=Decimal("10"),
        unit_price_net=Decimal("10"),
        total_net=Decimal("100"),
    )
    fallback = match_supplier_invoice(
        MatchPurchaseOrder(
            id=uuid4(),
            total_net=Decimal("100"),
            expected_delivery_date=None,
            lines=(ordered_only_line,),
        ),
        full_invoice,
        matched_at=datetime.now(UTC),
    )
    assert fallback.quantity_basis == "ordered"
    assert fallback.status is SupplierInvoiceStatus.MATCHED


def test_delivery_note_pdf_is_branded_and_contains_quantities() -> None:
    po_id = uuid4()
    received = Decimal("4.0000")
    po = PurchaseOrderView(
        id=po_id,
        po_number="PO-2026-TEST0001",
        supplier_id=uuid4(),
        supplier_name="Hygiene Gross GmbH",
        supplier_contact_email="sales@hygiene.example",
        tender_id=None,
        supplier_quote_id=uuid4(),
        customer_offer_id=None,
        status=PurchaseOrderStatus.PARTIALLY_DELIVERED.value,
        currency="EUR",
        order_date=date(2026, 1, 15),
        expected_delivery_date=date(2026, 2, 1),
        sent_at=datetime(2026, 1, 15, 9, tzinfo=UTC),
        confirmed_at=None,
        delivered_at=None,
        cancelled_at=None,
        total_net=Decimal("200.00"),
        notes="Partial delivery pallet 1",
        requested_by="sales-a",
        lines=(
            PurchaseOrderLineView(
                id=uuid4(),
                purchase_order_id=po_id,
                supplier_quote_line_id=uuid4(),
                line_number=1,
                description="Nitrilhandschuhe blau Gr. M",
                tender_item_id=None,
                quantity=Decimal("10.0000"),
                unit="KARTON",
                unit_price_net=Decimal("20.0000"),
                total_net=Decimal("200.00"),
                received_quantity=received,
            ),
        ),
        created_at=datetime(2026, 1, 15, 9, tzinfo=UTC),
        updated_at=datetime(2026, 1, 16, 9, tzinfo=UTC),
    )
    content = build_delivery_note_pdf(po, None, _settings())
    assert content.startswith(b"%PDF-")
    reader = PdfReader(BytesIO(content))
    text = "\n".join(page.extract_text() or "" for page in reader.pages)
    assert "Lieferschein" in text
    assert "Delivery Note" in text
    assert "PO-2026-TEST0001" in text
    assert "LS-PO-2026-TEST0001" in text
    assert "Nitrilhandschuhe" in text


def test_offer_xlsx_preserves_four_decimal_unit_price_format() -> None:
    offer = _offer([_line(cost="9.0000", margin="0.125", quantity="2.0000")])
    content = build_offer_xlsx(offer)
    workbook = load_workbook(BytesIO(content))
    sheet = workbook["Leistungsverzeichnis"]

    assert sheet["E9"].value == pytest.approx(10.125)
    assert sheet["E9"].number_format == "#,##0.0000"
    assert sheet["F9"].number_format == "#,##0.00"


def test_offer_xlsx_contains_positions_totals_and_surcharges() -> None:
    freight = CustomerOfferLine(
        position_number="FREIGHT",
        description="Fracht / Freight",
        quantity=Decimal("1"),
        unit=UnitOfMeasure.STUECK,
        cost_unit_price_net=Decimal("25.00"),
        margin_rate=Decimal("0"),
        unit_price_net=Decimal("25.00"),
        total_net=Decimal("25.00"),
        vat_rate=Decimal("0.19"),
    )
    offer = _offer([_line(), freight])
    content = build_offer_xlsx(offer)
    workbook = load_workbook(BytesIO(content))
    sheet = workbook["Leistungsverzeichnis"]
    values = [str(cell.value) for row in sheet.iter_rows() for cell in row if cell.value is not None]
    joined = " | ".join(values)
    assert offer.offer_number in joined
    assert "Nitrilhandschuhe blau Gr. M" in joined
    assert "FREIGHT" in joined
    assert any("Gesamt netto" in value for value in values)
    assert any("Gesamtbetrag brutto" in value for value in values)


def test_offer_xlsx_renders_discount_notes_and_currency() -> None:
    discounted = CustomerOfferLine(
        position_number="1.1",
        description="Nitrilhandschuhe blau Gr. M",
        quantity=Decimal("10.0000"),
        unit=UnitOfMeasure.STUECK,
        cost_unit_price_net=Decimal("10.0000"),
        margin_rate=Decimal("0.1500"),
        unit_price_net=Decimal("10.3500"),
        total_net=Decimal("103.50"),
        discount_rate=Decimal("0.1000"),
        vat_rate=Decimal("0.1900"),
    )
    offer = _offer([discounted]).model_copy(
        update={
            "currency": Currency.CHF,
            "notes": "Zahlung nach Abnahme.",
        }
    )
    content = build_offer_xlsx(offer)
    workbook = load_workbook(BytesIO(content))
    sheet = workbook["Leistungsverzeichnis"]
    assert sheet["H8"].value == "Rabatt / Discount"
    assert sheet["H9"].value == pytest.approx(0.1)
    assert sheet["H9"].number_format == "0.00%"
    values = [str(cell.value) for row in sheet.iter_rows() for cell in row if cell.value is not None]
    assert any("Zahlung nach Abnahme." in value for value in values)
    assert sheet["B5"].value == "CHF"


def _stored_invoice(*, offer_id=None, order_reference: str | None = "PO-REF-1") -> StoredInvoice:
    line = InvoiceLine(
        line_id=1,
        name="Nitrilhandschuhe",
        quantity=Decimal("10"),
        unit=UnitOfMeasure.STUECK,
        unit_price=Decimal("10.00"),
        line_total=Decimal("100.00"),
        vat_rate=Decimal("0.19"),
    )
    invoice = Invoice(
        invoice_number="INV-2026-0001",
        issue_date=date(2026, 1, 15),
        due_date=date(2026, 2, 14),
        seller=InvoiceParty(name="Yasmina GmbH"),
        buyer=InvoiceParty(name="Stadt Muster", email="einkauf@example.com"),
        order_reference=order_reference,
        lines=[line],
        total_net=Decimal("100.00"),
        total_vat=Decimal("19.00"),
        total_gross=Decimal("119.00"),
    )
    return StoredInvoice(
        id=uuid4(),
        offer_id=offer_id,
        invoice=invoice,
        status=SimpleNamespace(value="ISSUED"),  # type: ignore[arg-type]
        paid_amount=Decimal("0.00"),
        credited_amount=Decimal("0.00"),
        paid_at=None,
        credit_note_number=None,
        dunning_level=0,
        dunning_last_sent_at=None,
        vat_breakdown=(),
        artifacts={},
        owner=None,
    )


def test_erpnext_standalone_invoice_payment_references_and_credit_note_payload() -> None:
    stored = _stored_invoice()
    standalone = sales_invoice_payload(
        stored,
        None,
        company="Yasmina GmbH",
        selling_price_list="Standard Selling",
    )
    assert standalone["po_no"] == "PO-REF-1"
    assert standalone["remarks"] == "Yasmina invoice INV-2026-0001"
    assert standalone["items"][0]["item_code"].startswith("YAS-INV-")

    payment = payment_entry_payload(
        stored,
        amount=Decimal("59.50"),
        reference="BANK-1",
        company="Yasmina GmbH",
    )
    assert payment["references"] == [
        {
            "reference_doctype": "Sales Invoice",
            "reference_name": "INV-2026-0001",
            "allocated_amount": "59.50",
        }
    ]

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
    )
    credit = credit_note_payload(
        note,  # type: ignore[arg-type]
        stored,
        company="Yasmina GmbH",
        selling_price_list="Standard Selling",
    )
    assert credit["is_return"] == 1
    assert credit["return_against"] == "INV-2026-0001"
    assert "GS-2026-0001" in credit["remarks"]
    assert credit["items"][0]["rate"] == "10.00"
    assert credit["items"][0]["qty"] == -1
    assert credit["items"][0]["amount"] == "-10.00"

    resolved_payment = payment_entry_payload(
        stored,
        amount=Decimal("59.50"),
        reference="BANK-1",
        company="Yasmina GmbH",
        sales_invoice_name="SINV-2026-0001",
    )
    assert resolved_payment["references"][0]["reference_name"] == "SINV-2026-0001"
    resolved_credit = credit_note_payload(
        note,  # type: ignore[arg-type]
        stored,
        company="Yasmina GmbH",
        selling_price_list="Standard Selling",
        sales_invoice_name="SINV-2026-0001",
    )
    assert resolved_credit["return_against"] == "SINV-2026-0001"


class _FakeZoho:
    configured = True

    def __init__(self, *, fail: bool = False) -> None:
        self.fail = fail
        self.messages: list[dict[str, object]] = []

    async def default_account(self) -> SimpleNamespace:
        return SimpleNamespace(id=uuid4())

    async def send_message(self, account_id, **kwargs) -> None:  # type: ignore[no-untyped-def]
        if self.fail:
            raise EmailAccountServiceError("zoho unavailable")
        self.messages.append({"account_id": account_id, **kwargs})


class _FakeSmtp:
    def __init__(self, *, configured: bool = True) -> None:
        self.configured = configured
        self.sent: list[dict[str, object]] = []

    async def send_dunning(self, recipient: str, **kwargs) -> bool:  # type: ignore[no-untyped-def]
        self.sent.append({"recipient": recipient, **kwargs})
        return True


@pytest.mark.asyncio
async def test_dunning_router_prefers_zoho_and_falls_back_to_smtp() -> None:
    settings = _settings()
    zoho = _FakeZoho()
    smtp = _FakeSmtp()
    router = DunningRouter(settings, email_service=zoho, smtp=smtp)  # type: ignore[arg-type]
    assert router.configured is True
    delivered = await router.send_dunning(
        "einkauf@example.com",
        invoice_number="INV-2026-0001",
        buyer_name="Stadt Muster",
        amount_due="119.00",
        due_date="2026-02-14",
        level=1,
    )
    assert delivered is True
    assert len(zoho.messages) == 1
    assert smtp.sent == []
    assert "Zahlungserinnerung" in str(zoho.messages[0]["subject"])

    zoho_fail = _FakeZoho(fail=True)
    router_fallback = DunningRouter(settings, email_service=zoho_fail, smtp=smtp)  # type: ignore[arg-type]
    delivered_fallback = await router_fallback.send_dunning(
        "einkauf@example.com",
        invoice_number="INV-2026-0001",
        buyer_name="Stadt Muster",
        amount_due="119.00",
        due_date="2026-02-14",
        level=2,
    )
    assert delivered_fallback is True
    assert len(smtp.sent) == 1


class _DunningRepo:
    async def list_dunning_candidates(self, **kwargs):  # type: ignore[no-untyped-def]
        return [
            SimpleNamespace(
                id=uuid4(),
                invoice_number="INV-2026-0002",
                buyer_name="Stadt Muster",
                buyer_email="einkauf@example.com",
                due_date=date(2026, 1, 1),
                total_gross=Decimal("119.00"),
                paid_amount=Decimal("0.00"),
                credited_amount=Decimal("0.00"),
                currency="EUR",
                dunning_level=0,
                days_overdue=20,
                amount_due=Decimal("119.00"),
            )
        ]

    async def record_dunning(self, *args, **kwargs):  # type: ignore[no-untyped-def]
        return True


@pytest.mark.asyncio
async def test_dunning_dry_run_returns_per_invoice_preview_list() -> None:
    result = await run_dunning(
        _DunningRepo(),  # type: ignore[arg-type]
        DunningRouter(_settings()),
        first_reminder_days=7,
        second_reminder_days=30,
        today=date(2026, 1, 21),
        dry_run=True,
    )
    assert isinstance(result, DunningRunResult)
    assert result.dry_run is True
    assert len(result.sent) == 1
    assert isinstance(result.sent[0], DunningSent)
    payload = result.as_dict()
    assert payload["sent"][0]["invoice_number"] == "INV-2026-0002"
    assert payload["sent"][0]["level"] == 1
    assert payload["sent"][0]["days_overdue"] == 20


def test_offer_pdf_accepts_draft_status_label() -> None:
    from src.generators.offer_pdf import build_offer_pdf

    offer = _offer()
    content = build_offer_pdf(offer, _settings())
    reader = PdfReader(BytesIO(content))
    text = "\n".join(page.extract_text() or "" for page in reader.pages)
    assert "DRAFT" in text


def test_phase6_source_files_exist() -> None:
    assert Path("src/generators/delivery_note_pdf.py").is_file()
    assert Path("src/generators/offer_xlsx.py").is_file()
    assert TenderSourceFormat.MANUAL.value == "MANUAL"
