"""Branded customer offer (Angebot) PDF tests."""

from __future__ import annotations

from datetime import UTC, date, datetime
from decimal import Decimal
from io import BytesIO

from pypdf import PdfReader

from src.config import Settings
from src.generators.offer_pdf import build_offer_pdf
from src.models.enums import CustomerOfferStatus, UnitOfMeasure
from src.models.schemas import CustomerOffer, CustomerOfferLine, q2, q4

NOW = datetime(2026, 1, 15, 9, 0, tzinfo=UTC)


def make_settings(**overrides: object) -> Settings:
    values: dict[str, object] = {
        "_env_file": None,
        "database_url": None,
        "company_name": "Yasmina GmbH",
        "company_street": "Hauptstr. 1",
        "company_city": "Berlin",
        "company_postal_code": "10115",
        "company_vat_id": "DE123456789",
        "company_iban": "DE89370400440532013000",
        "company_email": "rechnung@example.com",
        "company_phone": "+49 941 123456",
    }
    values.update(overrides)
    return Settings(**values)  # type: ignore[arg-type]


def make_line(
    *,
    position: str = "1.1",
    description: str = "Nitrilhandschuhe blau Gr. M",
    quantity: str = "10.0000",
    cost: str = "10.0000",
    margin: str = "0.1500",
    vat: str = "0.1900",
    unit: UnitOfMeasure = UnitOfMeasure.KARTON,
) -> CustomerOfferLine:
    quantity_value = Decimal(quantity)
    unit_price = q4(Decimal(cost) * (Decimal(1) + Decimal(margin)))
    return CustomerOfferLine(
        position_number=position,
        description=description,
        quantity=quantity_value,
        unit=unit,
        cost_unit_price_net=Decimal(cost),
        margin_rate=Decimal(margin),
        unit_price_net=unit_price,
        total_net=q2(quantity_value * unit_price),
        vat_rate=Decimal(vat),
    )


def make_offer(
    *,
    lines: list[CustomerOfferLine] | None = None,
    customer: str = "Stadt Muster",
    status: CustomerOfferStatus = CustomerOfferStatus.APPROVED,
) -> CustomerOffer:
    offer_lines = list(lines) if lines is not None else [make_line()]
    total_net = q2(sum((line.total_net for line in offer_lines), start=Decimal("0.00")))
    by_rate: dict[Decimal, Decimal] = {}
    for line in offer_lines:
        by_rate[line.vat_rate] = by_rate.get(line.vat_rate, Decimal("0.00")) + line.total_net
    total_vat = q2(sum((q2(base * rate) for rate, base in by_rate.items()), start=Decimal("0.00")))
    offer = CustomerOffer(
        offer_number="AN-2026-3000",
        customer_name=customer,
        customer_contact_email="einkauf@example.com",
        status=CustomerOfferStatus.DRAFT,
        lines=offer_lines,
        margin_rate=Decimal("0.1500"),
        total_net=total_net,
        vat_rate=Decimal("0.1900"),
        total_vat=total_vat,
        total_gross=q2(total_net + total_vat),
        valid_until=date(2026, 12, 31),
        payment_terms="14 Tage netto",
        delivery_terms="frei Haus",
        notes="Lieferung in zwei Chargen.",
    )
    if status is CustomerOfferStatus.DRAFT:
        return offer
    return offer.model_copy(
        update={
            "status": status,
            "ed25519_approval_signature": "c2lnbmF0dXJl" * 8,
            "approval_payload_hash": "a" * 64,
            "approved_by": "approver-user",
            "approved_at": NOW,
        }
    )


def extract_text(content: bytes) -> str:
    reader = PdfReader(BytesIO(content))
    return "\n".join(page.extract_text() or "" for page in reader.pages)


def test_pdf_is_a_branded_angebot_with_company_and_totals() -> None:
    content = build_offer_pdf(make_offer(), make_settings())

    assert content.startswith(b"%PDF-")
    text = extract_text(content)
    assert "AN-2026-3000" in text
    assert "Stadt Muster" in text
    assert "einkauf@example.com" in text
    assert "Yasmina GmbH" in text
    assert "Hauptstr. 1" in text
    assert "10115 Berlin" in text
    assert "DE123456789" in text
    assert "DE89370400440532013000" in text
    assert "Freigegeben / Approved" in text
    assert "Ed25519 geprüft / signed" in text
    assert "Gültig bis:" in text
    assert "31.12.2026" in text
    assert "Gesamt netto / Net total" in text
    assert "Umsatzsteuer / VAT" in text
    assert "Gesamtbetrag / Total gross" in text
    assert "136,85 EUR" in text
    assert "21,85 EUR" in text
    assert "Zahlungsbedingungen / Payment terms: 14 Tage netto" in text
    assert "Lieferung / Delivery: frei Haus" in text


def test_pdf_preserves_four_decimal_unit_prices() -> None:
    line = make_line(quantity="2.0000", cost="9.0000", margin="0.1250")
    assert line.unit_price_net == Decimal("10.1250")
    offer = make_offer(lines=[line])

    text = extract_text(build_offer_pdf(offer, make_settings()))

    assert "10,1250 EUR" in text
    assert "20,25 EUR" in text


def test_pdf_renders_the_multi_rate_vat_breakdown() -> None:
    lines = [
        make_line(position="1.1", vat="0.1900"),
        make_line(position="1.2", quantity="5.0000", vat="0.0700"),
    ]
    offer = make_offer(lines=lines)

    text = extract_text(build_offer_pdf(offer, make_settings()))

    assert "Netto 19,00 %" in text
    assert "Netto 7,00 %" in text
    assert "USt. 21,85 EUR" in text
    assert "USt. 4,03 EUR" in text
    assert "198,38 EUR" in text


def test_pdf_escapes_customer_markup() -> None:
    offer = make_offer(customer="<b>Evil & Co</b>")

    text = extract_text(build_offer_pdf(offer, make_settings()))

    assert "<b>Evil & Co</b>" in text


def test_pdf_uses_the_runtime_company_branding() -> None:
    offer = make_offer()
    settings = make_settings(
        company_name="BayerClean Hygiene",
        company_street="Reithmayrstr. 12",
        company_city="Regensburg",
        company_postal_code="93055",
        company_vat_id="DE999999999",
    )

    text = extract_text(build_offer_pdf(offer, settings))

    assert "BayerClean Hygiene" in text
    assert "Reithmayrstr. 12" in text
    assert "93055 Regensburg" in text
    assert "DE999999999" in text
    assert "Yasmina GmbH" not in text


def test_pdf_tolerates_missing_optional_company_fields() -> None:
    settings = make_settings(
        company_street=None,
        company_postal_code=None,
        company_city=None,
        company_vat_id=None,
        company_iban=None,
        company_email=None,
        company_phone=None,
    )

    content = build_offer_pdf(make_offer(), settings)

    assert content.startswith(b"%PDF-")
    text = extract_text(content)
    assert "Yasmina GmbH" in text
    assert "USt-IdNr." not in text
    assert "IBAN" not in text


def test_pdf_marks_draft_and_unsigned_offers() -> None:
    offer = make_offer(status=CustomerOfferStatus.DRAFT)

    text = extract_text(build_offer_pdf(offer, make_settings()))

    assert "DRAFT" in text
    assert "nicht signiert" in text


def test_pdf_marks_accepted_offers_as_won() -> None:
    offer = make_offer(status=CustomerOfferStatus.ACCEPTED)

    text = extract_text(build_offer_pdf(offer, make_settings()))

    assert "Angenommen / Won" in text


def test_pdf_renders_notes_currency_and_line_discount() -> None:
    from src.models.enums import Currency

    line = CustomerOfferLine(
        position_number="1.1",
        description="Nitrilhandschuhe blau Gr. M",
        quantity=Decimal("10.0000"),
        unit=UnitOfMeasure.KARTON,
        cost_unit_price_net=Decimal("10.0000"),
        margin_rate=Decimal("0.1500"),
        unit_price_net=Decimal("10.3500"),
        total_net=Decimal("103.50"),
        discount_rate=Decimal("0.1000"),
        vat_rate=Decimal("0.1900"),
    )
    offer = make_offer(lines=[line]).model_copy(
        update={
            "currency": Currency.CHF,
            "notes": "Lieferung nur vormittags.",
        }
    )

    text = extract_text(build_offer_pdf(offer, make_settings()))

    assert "Hinweise / Notes: Lieferung nur vormittags." in text
    assert "Alle Preise in CHF" in text
    assert "Rabatt" in text
    assert "10,00 %" in text
