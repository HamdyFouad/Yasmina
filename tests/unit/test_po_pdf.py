"""Branded purchase order (Bestellung) PDF tests."""

from __future__ import annotations

from datetime import UTC, date, datetime
from decimal import Decimal
from io import BytesIO
from types import SimpleNamespace

from pypdf import PdfReader

from src.config import Settings
from src.generators.po_pdf import build_purchase_order_pdf
from src.repositories.procurement_repository import PurchaseOrderLineView, PurchaseOrderView

NOW = datetime(2026, 2, 1, 10, 0, tzinfo=UTC)
PO_ID = "00000000-0000-4000-8000-000000000001"


def make_settings() -> Settings:
    return Settings(
        _env_file=None,
        database_url=None,
        company_name="OneEuro",
        company_street="Wohltbergstr. 21",
        company_postal_code="38440",
        company_city="Wolfsburg",
        company_country_code="DE",
        company_vat_id="DE123456789",
        company_iban="DE89370400440532013000",
        company_email="sales@oneeuro.net",
        company_phone="+49 177 1815223",
        default_vat_rate=0.19,
    )


def make_po(
    *,
    status: str = "DRAFT",
    received_quantity: Decimal = Decimal("0.0000"),
) -> PurchaseOrderView:
    line = PurchaseOrderLineView(
        id="00000000-0000-4000-8000-000000000002",  # type: ignore[arg-type]
        purchase_order_id=PO_ID,  # type: ignore[arg-type]
        supplier_quote_line_id="00000000-0000-4000-8000-000000000003",  # type: ignore[arg-type]
        line_number=1,
        description="Nitrilhandschuhe blau Gr. M",
        tender_item_id=None,
        quantity=Decimal("10.0000"),
        unit="KARTON",
        unit_price_net=Decimal("20.0000"),
        total_net=Decimal("200.00"),
        received_quantity=received_quantity,
    )
    return PurchaseOrderView(
        id=PO_ID,  # type: ignore[arg-type]
        po_number="PO-2026-ABCD1234",
        supplier_id="00000000-0000-4000-8000-000000000004",  # type: ignore[arg-type]
        supplier_name="Hygiene Gross",
        supplier_contact_email="rfq@hygiene-gross.de",
        tender_id=None,
        supplier_quote_id=None,
        customer_offer_id=None,
        status=status,
        currency="EUR",
        order_date=date(2026, 2, 1),
        expected_delivery_date=date(2026, 2, 10),
        sent_at=None,
        confirmed_at=None,
        delivered_at=None,
        cancelled_at=None,
        total_net=Decimal("200.00"),
        notes="Call before delivery",
        requested_by="admin",
        lines=(line,),
        created_at=NOW,
        updated_at=NOW,
    )


def make_supplier() -> SimpleNamespace:
    return SimpleNamespace(
        legal_name="Hygiene Gross GmbH",
        name="Hygiene Gross",
        street="Industriestr. 5",
        postal_code="10115",
        city="Berlin",
        country_code="DE",
        email="rfq@hygiene-gross.de",
        primary_contact=None,
        payment_terms="14 Tage netto",
        delivery_days=5,
    )


def test_po_pdf_contains_branding_supplier_delivery_and_totals() -> None:
    content = build_purchase_order_pdf(make_po(), make_supplier(), make_settings())

    assert content.startswith(b"%PDF-")
    reader = PdfReader(BytesIO(content))
    text = "\n".join(page.extract_text() or "" for page in reader.pages)
    assert "Bestellung / Purchase Order" in text
    assert "PO-2026-ABCD1234" in text
    assert "OneEuro" in text
    assert "Wohltbergstr. 21" in text
    assert "Hygiene Gross GmbH" in text
    assert "Industriestr. 5" in text
    assert "Lieferadresse / Delivery address" in text
    assert "Nitrilhandschuhe blau Gr. M" in text
    assert "200,00 EUR" in text
    assert "238,00 EUR" in text
    assert "Call before delivery" in text


def test_po_pdf_tolerates_a_missing_supplier_record() -> None:
    content = build_purchase_order_pdf(make_po(), None, make_settings())

    assert content.startswith(b"%PDF-")
    text = "\n".join(page.extract_text() or "" for page in PdfReader(BytesIO(content)).pages)
    assert "Hygiene Gross" in text
    assert "rfq@hygiene-gross.de" in text


def test_po_pdf_renders_a_clear_partially_delivered_label() -> None:
    content = build_purchase_order_pdf(
        make_po(status="PARTIALLY_DELIVERED", received_quantity=Decimal("4.0000")),
        make_supplier(),
        make_settings(),
    )

    text = "\n".join(page.extract_text() or "" for page in PdfReader(BytesIO(content)).pages)
    assert "Teilgeliefert / Partially delivered" in text
