"""Direct SMTP RFQ formatting and failure propagation."""

from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal
from email.message import EmailMessage
from typing import Any

import pytest

from src.config import Settings
from src.integrations.smtp_notifier import SmtpError, SmtpNotifier
from src.models.enums import ProcurementProcedure, TenderSourceFormat, UnitOfMeasure
from src.models.schemas import Tender, TenderItem


def make_settings() -> Settings:
    return Settings(
        _env_file=None,
        smtp_host="smtp.example.de",
        smtp_from_email="einkauf@bayerclean.de",
        smtp_from_name="BayerClean Einkauf",
        company_name="BayerClean GmbH",
        company_street="Reithmayrstraße 52",
        company_postal_code="93055",
        company_city="Regensburg",
        company_country_code="DE",
        company_email="einkauf@bayerclean.de",
        company_phone="+49 941 123456",
        company_vat_id="DE123456789",
    )


def make_tender() -> Tender:
    return Tender(
        tender_number="T-2026-100",
        title="Rahmenvertrag Hygiene",
        client_name="Stadt Muster",
        procedure=ProcurementProcedure.OPEN_PROCEDURE,
        source_format=TenderSourceFormat.PORTAL,
        submission_deadline=datetime(2026, 2, 1, 10, 0, tzinfo=UTC),
        items=[
            TenderItem(
                position_number="1.1",
                short_text="Nitrilhandschuhe blau Gr. M",
                quantity=Decimal("10.0000"),
                unit=UnitOfMeasure.KARTON,
            )
        ],
    )


async def test_smtp_rfq_message_contains_tender_positions_and_sender_info() -> None:
    sent: list[EmailMessage] = []

    async def fake_sender(message: EmailMessage, **kwargs: Any) -> None:
        sent.append(message)

    notifier = SmtpNotifier(make_settings(), sender=fake_sender)
    await notifier.send_rfq(
        "sales@supplier.example",
        tender=make_tender(),
        supplier_name="Hygiene Gross GmbH",
        contact_name="Frau Müller",
        response_deadline=datetime(2026, 1, 20, 12, 0, tzinfo=UTC),
        notes="Bitte Lieferzeit und Mindestbestellmenge angeben.",
    )

    assert len(sent) == 1
    message = sent[0]
    assert message["To"] == "sales@supplier.example"
    assert message["Reply-To"] == "einkauf@bayerclean.de"
    assert "T-2026-100" in message["Subject"]
    body = message.get_content()
    assert "Guten Tag Frau Müller" in body
    assert "Rahmenvertrag Hygiene" in body
    assert "Pos. 1.1" in body
    assert "10 Karton" in body
    assert "20.01.2026" in body
    assert "Bitte Lieferzeit und Mindestbestellmenge angeben." in body
    assert "BayerClean GmbH" in body
    assert "Reithmayrstraße 52" in body
    assert "Kind regards" in body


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
