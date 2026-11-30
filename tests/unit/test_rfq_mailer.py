"""Direct RFQ formatting: dynamic tender/company context and failure handling."""

from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal
from email.message import EmailMessage
from email.utils import parseaddr
from typing import Any

import pytest

from src.config import Settings
from src.integrations.smtp_notifier import SmtpError, SmtpNotifier
from src.models.enums import ProcurementProcedure, TenderSourceFormat, UnitOfMeasure
from src.models.schemas import Tender, TenderItem
from src.services.rfq_mailer import build_rfq_email

TENDER_A_NUMBER = "DYNAMIC-ALPHA-77"
TENDER_A_TITLE = "Lieferung von Falthandtüchern"
TENDER_A_CLIENT = "Hafenstadt Hamburg"
TENDER_B_NUMBER = "DYNAMIC-BETA-91"
TENDER_B_TITLE = "Rahmenvertrag Nitrilhandschuhe"
TENDER_B_CLIENT = "Klinikum Rheintal"


def make_settings(**overrides: object) -> Settings:
    data: dict[str, object] = {
        "_env_file": None,
        "smtp_host": "smtp.example",
        "smtp_from_email": "rfq@muster.example",
        "smtp_from_name": "Muster Einkauf",
        "company_name": "Muster Hygiene GmbH",
        "company_street": "Hafenstraße 7",
        "company_postal_code": "20457",
        "company_city": "Hamburg",
        "company_country_code": "DE",
        "company_email": "einkauf@muster.example",
        "company_phone": "+49 40 555 1234",
        "company_vat_id": "DE999999999",
    }
    data.update(overrides)
    return Settings(**data)  # type: ignore[arg-type]


def make_tender(
    *,
    number: str = TENDER_A_NUMBER,
    title: str = TENDER_A_TITLE,
    client: str = TENDER_A_CLIENT,
    items: list[TenderItem] | None = None,
    documents_url: str | None = None,
) -> Tender:
    return Tender(
        tender_number=number,
        title=title,
        client_name=client,
        procedure=ProcurementProcedure.OPEN_PROCEDURE,
        source_format=TenderSourceFormat.PORTAL,
        documents_url=documents_url,
        submission_deadline=datetime(2026, 3, 11, 9, 30, tzinfo=UTC),
        items=(
            items
            if items is not None
            else [
                TenderItem(
                    position_number="2.10",
                    short_text="Falthandtücher 2-lagig, weiß",
                    quantity=Decimal("125.5000"),
                    unit=UnitOfMeasure.PACK,
                )
            ]
        ),
    )


def render(
    *,
    settings: Settings,
    tender: Tender,
    response_deadline: datetime | None,
    notes: str | None,
    contact_name: str | None = "Frau Weber",
    reply_to_email: str | None = None,
    sender_email: str | None = None,
) -> EmailMessage:
    return build_rfq_email(
        settings=settings,
        tender=tender,
        recipient="sales@supplier.example",
        supplier_name="Hygiene Gross GmbH",
        contact_name=contact_name,
        sender_email=(
            sender_email or settings.smtp_from_email or settings.company_email or "rfq@muster.example"
        ),
        response_deadline=response_deadline,
        notes=notes,
        reply_to_email=reply_to_email,
    )


async def test_smtp_rfq_renders_runtime_tender_terms_and_custom_company() -> None:
    sent: list[EmailMessage] = []

    async def fake_sender(message: EmailMessage, **kwargs: Any) -> None:
        sent.append(message)

    settings = make_settings()
    notifier = SmtpNotifier(settings, sender=fake_sender)
    await notifier.send_rfq(
        "sales@supplier.example",
        tender=make_tender(),
        supplier_name="Hygiene Gross GmbH",
        contact_name="Frau Weber",
        response_deadline=datetime(2026, 2, 19, 15, 0, tzinfo=UTC),
        notes="Staffelpreise und Palettenpreise erwünscht.",
    )

    assert len(sent) == 1
    message = sent[0]
    assert message["To"] == "sales@supplier.example"
    assert message["Reply-To"] == "einkauf@muster.example"
    assert parseaddr(message["From"] or "") == ("Muster Hygiene GmbH", "rfq@muster.example")
    subject = message["Subject"] or ""
    assert TENDER_A_NUMBER in subject
    assert TENDER_A_TITLE in subject

    body = message.get_content()
    assert "Guten Tag Frau Weber," in body
    assert "Hello Frau Weber," in body
    assert TENDER_A_NUMBER in body
    assert TENDER_A_TITLE in body
    assert TENDER_A_CLIENT in body
    assert "11.03.2026 10:30 CET" in body
    assert "19.02.2026 16:00 CET" in body
    assert "Eine zeitnahe Rückmeldung mit Einzelpreisen (netto, EUR) und Lieferzeit bis zum" in body
    assert "A prompt reply with your unit prices (net, EUR) and lead time by" in body
    assert "Pos. 2.10" in body
    assert "125.5 Pack" in body
    assert "Mindestbestellmenge (MOQ)" in body
    assert "Zahlungsbedingungen und Angebotsgültigkeit" in body
    assert "minimum order quantity (MOQ), payment terms and quotation validity" in body
    assert "Staffelpreise und Palettenpreise erwünscht." in body
    assert "Bitte senden Sie Ihr Angebot per E-Mail an einkauf@muster.example" in body
    assert "Please reply to einkauf@muster.example" in body
    assert "Muster Hygiene GmbH" in body
    assert "Hafenstraße 7" in body
    assert "20457 Hamburg, Deutschland" in body
    assert "E-Mail: einkauf@muster.example · Tel.: +49 40 555 1234" in body
    assert "USt-IdNr.: DE999999999" in body
    assert "BayerClean" not in body
    assert "Reithmayrstraße" not in body
    assert "rechnung@bayerclean.de" not in body


async def test_rfq_without_response_deadline_or_notes_uses_clean_prompt() -> None:
    settings = make_settings()
    tender = make_tender(
        number=TENDER_B_NUMBER,
        title=TENDER_B_TITLE,
        client=TENDER_B_CLIENT,
        items=[],
        documents_url="https://portal.example/tenders/DYNAMIC-BETA-91/documents",
    )

    message = render(settings=settings, tender=tender, response_deadline=None, notes=None)
    body = message.get_content()

    assert "Guten Tag Frau Weber," in body
    assert "Hello Frau Weber," in body
    assert TENDER_B_NUMBER in body
    assert TENDER_B_TITLE in body
    assert TENDER_B_CLIENT in body
    assert "https://portal.example/tenders/DYNAMIC-BETA-91/documents" in body
    assert "RÜCKMELDEFRIST" not in body
    assert "RESPONSE DEADLINE" not in body
    assert "keine separate Frist" not in body
    assert "no separate deadline" not in body
    assert "HINWEISE / NOTES" not in body
    assert "NOTES" not in body
    assert (
        "Eine zeitnahe Rückmeldung mit Einzelpreisen (netto, EUR) und Lieferzeit "
        "hilft uns, Ihr Angebot frühzeitig"
    ) in body
    assert (
        "A prompt reply with your unit prices (net, EUR) and lead time will help us include your offer early"
    ) in body
    assert "bis zum" not in body


async def test_default_company_identity_has_no_legacy_fallback() -> None:
    settings = Settings(_env_file=None)
    assert settings.company_name == "OneEuro"
    assert settings.company_city == "Wolfsburg"
    assert settings.company_country_code == "DE"
    assert settings.company_email == "sales@oneeuro.net"
    assert settings.company_phone == "+49 177 1815223"

    message = render(
        settings=settings,
        tender=make_tender(),
        response_deadline=None,
        notes=None,
        contact_name=None,
    )
    body = message.get_content()

    assert message["Reply-To"] == "sales@oneeuro.net"
    assert parseaddr(message["From"] or "") == ("OneEuro", "sales@oneeuro.net")
    assert "Guten Tag,\n" in body
    assert "Hello,\n" in body
    assert "OneEuro" in body
    assert "Wolfsburg, Deutschland" in body
    assert "sales@oneeuro.net" in body
    assert "+49 177 1815223" in body
    assert "BayerClean" not in body
    assert "Reithmayrstraße" not in body
    assert "93055 Regensburg" not in body
    assert "rechnung@bayerclean.de" not in body


async def test_two_rfqs_do_not_leak_each_others_tender_values() -> None:
    settings = make_settings()
    first = render(
        settings=settings,
        tender=make_tender(),
        response_deadline=datetime(2026, 2, 19, 15, 0, tzinfo=UTC),
        notes=None,
    )
    second = render(
        settings=settings,
        tender=make_tender(
            number=TENDER_B_NUMBER,
            title=TENDER_B_TITLE,
            client=TENDER_B_CLIENT,
        ),
        response_deadline=datetime(2026, 2, 23, 8, 0, tzinfo=UTC),
        notes=None,
    )
    first_body = first.get_content()
    second_body = second.get_content()

    assert TENDER_A_NUMBER in first_body
    assert TENDER_B_NUMBER not in first_body
    assert TENDER_A_CLIENT in first_body
    assert TENDER_B_CLIENT not in first_body
    assert "19.02.2026 16:00 CET" in first_body
    assert "23.02.2026 09:00 CET" not in first_body

    assert TENDER_B_NUMBER in second_body
    assert TENDER_A_NUMBER not in second_body
    assert TENDER_B_CLIENT in second_body
    assert TENDER_A_CLIENT not in second_body
    assert "23.02.2026 09:00 CET" in second_body
    assert "19.02.2026 16:00 CET" not in second_body


async def test_smtp_rfq_raises_clear_error_on_delivery_failure() -> None:
    async def failing_sender(message: EmailMessage, **kwargs: Any) -> None:
        raise OSError("connection refused")

    notifier = SmtpNotifier(make_settings(), sender=failing_sender)
    with pytest.raises(SmtpError, match="connection refused"):
        await notifier.send_rfq(
            "sales@supplier.example",
            tender=make_tender(),
            supplier_name="Hygiene Gross GmbH",
            contact_name=None,
            response_deadline=None,
            notes=None,
        )
