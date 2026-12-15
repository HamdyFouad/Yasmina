"""Live PostgreSQL role/owner-scoped notification aggregates."""

from __future__ import annotations

import os
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from uuid import uuid4

import pytest
from sqlalchemy import delete

from src.config import Settings
from src.db import dispose_engine, get_session_factory
from src.models.enums import (
    Currency,
    CustomerOfferStatus,
    EmailDirection,
    InvoiceStatus,
    ProcurementProcedure,
    TenderSourceFormat,
    TenderStatus,
)
from src.models.orm import (
    CustomerOffer,
    EmailMessage,
    Invoice,
    QuotationSyncJob,
    Supplier,
    Tender,
    TenderIngestionJob,
)
from src.repositories.notification_repository import NotificationRepository

DATABASE_URL = os.getenv("YASMINA_TEST_DATABASE_URL")

pytestmark = pytest.mark.skipif(
    not DATABASE_URL,
    reason="set YASMINA_TEST_DATABASE_URL to run PostgreSQL integration tests",
)


def settings() -> Settings:
    assert DATABASE_URL is not None
    return Settings(
        _env_file=None,
        database_url=DATABASE_URL,
        app_env="test",
        jwt_secret_key="notifications-live-secret-with-32-bytes",
        api_admin_password="test-admin-password",
    )


def tender_row(tender_id, *, owner: str, suffix: str, label: str) -> Tender:
    return Tender(
        id=tender_id,
        tender_number=f"NOTIF-{label}-{suffix[-6:]}",
        title="Scoped notification test",
        client_name="Stadt Muster",
        procedure=ProcurementProcedure.OPEN_PROCEDURE,
        source_format=TenderSourceFormat.GAEB_X83,
        submission_deadline=datetime.now(UTC) + timedelta(days=30),
        status=TenderStatus.PUBLISHED,
        owner=owner,
    )


def offer_row(offer_id, *, owner: str, suffix: str, label: str) -> CustomerOffer:
    return CustomerOffer(
        id=offer_id,
        offer_number=f"NOTIF-O-{label}-{suffix[-10:]}",
        customer_name="Stadt Muster",
        status=CustomerOfferStatus.ACCEPTED,
        currency=Currency.EUR,
        margin_rate=Decimal("0.4000"),
        total_net=Decimal("100.00"),
        vat_rate=Decimal("0.1900"),
        total_vat=Decimal("19.00"),
        total_gross=Decimal("119.00"),
        valid_until=date.today() + timedelta(days=14),
        ed25519_approval_signature="a" * 128,
        approval_payload_hash="b" * 64,
        approved_by="admin",
        approved_at=datetime.now(UTC),
        owner=owner,
    )


async def test_notifications_are_role_and_owner_scoped() -> None:
    factory = get_session_factory(settings())
    suffix = datetime.now(UTC).strftime("%H%M%S%f")
    suffix_key = suffix[-8:]
    sales_a = f"notif-sales-a-{suffix_key}"
    sales_b = f"notif-sales-b-{suffix_key}"
    supplier_id = uuid4()
    tender_a_id = uuid4()
    tender_b_id = uuid4()
    offer_a_id = uuid4()
    offer_b_id = uuid4()
    message_a_id = uuid4()
    message_b_id = uuid4()
    ingestion_a_id = uuid4()
    ingestion_b_id = uuid4()
    outbox_id = uuid4()
    invoice_ids: tuple[object, ...] = ()
    try:
        async with factory() as session:
            supplier = Supplier(
                id=supplier_id,
                name=f"NOTIF-SUP-{suffix_key}",
                email="notify@example.de",
                country_code="DE",
            )
            tender_a = tender_row(tender_a_id, owner=sales_a, suffix=suffix, label="A")
            tender_b = tender_row(tender_b_id, owner=sales_b, suffix=suffix, label="B")
            offer_a = offer_row(offer_a_id, owner=sales_a, suffix=suffix, label="A")
            offer_b = offer_row(offer_b_id, owner=sales_b, suffix=suffix, label="B")
            now = datetime.now(UTC)
            message_a = EmailMessage(
                id=message_a_id,
                provider_message_id=f"msg-a-{suffix}",
                direction=EmailDirection.INBOUND,
                from_email="supplier@example.de",
                subject="Quote A",
                received_at=now,
                is_unread=True,
                matched_supplier_id=supplier_id,
                matched_tender_id=tender_a_id,
            )
            message_b = EmailMessage(
                id=message_b_id,
                provider_message_id=f"msg-b-{suffix}",
                direction=EmailDirection.INBOUND,
                from_email="supplier@example.de",
                subject="Quote B",
                received_at=now - timedelta(minutes=5),
                is_unread=True,
                matched_supplier_id=supplier_id,
                matched_tender_id=tender_b_id,
            )
            ingestion_a = TenderIngestionJob(
                id=ingestion_a_id,
                tender_id=tender_a_id,
                portal_name="test-portal",
                status="failed",
                attempts=5,
                quarantined=True,
                quarantine_reason="Eicar",
            )
            ingestion_b = TenderIngestionJob(
                id=ingestion_b_id,
                tender_id=tender_b_id,
                portal_name="test-portal",
                status="failed",
                attempts=5,
                quarantined=False,
            )
            outbox = QuotationSyncJob(
                id=outbox_id,
                offer_id=None,
                offer_number=f"NOTIF-Q-{suffix_key}",
                doctype="Quotation",
                reference_type="customer_offer",
                reference_id=None,
                status="failed",
                attempts=6,
            )
            sequence = 1000 + (int(suffix) % 9000)
            invoice_a = Invoice(
                offer_id=offer_a_id,
                owner=None,
                invoice_number=f"INV-2026-{sequence:04d}",
                invoice_year=2026,
                sequence_number=sequence,
                status=InvoiceStatus.OVERDUE,
                currency=Currency.EUR,
                issue_date=date(2026, 1, 1),
                due_date=date.today() - timedelta(days=10),
                seller_name="Yasmina GmbH",
                seller_street="Hauptstr. 1",
                seller_city="Berlin",
                seller_postal_code="10115",
                buyer_name="Stadt Muster",
                buyer_street="Rathausplatz 1",
                buyer_city="Regensburg",
                buyer_postal_code="93047",
                total_net=Decimal("100.00"),
                total_vat=Decimal("19.00"),
                total_gross=Decimal("119.00"),
                paid_amount=Decimal("0.00"),
                credited_amount=Decimal("0.00"),
            )
            invoice_b = Invoice(
                offer_id=offer_b_id,
                owner=None,
                invoice_number=f"INV-2026-{((sequence + 1) % 10000):04d}",
                invoice_year=2026,
                sequence_number=(sequence + 1) % 10000,
                status=InvoiceStatus.OVERDUE,
                currency=Currency.EUR,
                issue_date=date(2026, 1, 1),
                due_date=date.today() - timedelta(days=10),
                seller_name="Yasmina GmbH",
                seller_street="Hauptstr. 1",
                seller_city="Berlin",
                seller_postal_code="10115",
                buyer_name="Stadt Muster",
                buyer_street="Rathausplatz 1",
                buyer_city="Regensburg",
                buyer_postal_code="93047",
                total_net=Decimal("100.00"),
                total_vat=Decimal("19.00"),
                total_gross=Decimal("119.00"),
                paid_amount=Decimal("0.00"),
                credited_amount=Decimal("0.00"),
            )
            session.add(supplier)
            await session.flush()
            session.add_all([tender_a, tender_b])
            await session.flush()
            session.add_all([offer_a, offer_b])
            await session.flush()
            session.add_all([message_a, message_b, ingestion_a, ingestion_b, outbox, invoice_a, invoice_b])
            await session.flush()
            invoice_ids = (invoice_a.id, invoice_b.id)
            await session.commit()

        async with factory() as session:
            repository = NotificationRepository(session)
            sales_alerts = (await repository.notifications(roles=frozenset({"sales"}), owner=sales_a))[
                "alerts"
            ]
            sales_ids = {alert["id"] for alert in sales_alerts}
            assert "clamav-quarantine" not in sales_ids
            assert "dead-letter" not in sales_ids
            assert "outbox-failures" not in sales_ids
            assert "overdue-invoices" in sales_ids
            assert "supplier-replies" in sales_ids
            replies = next(alert for alert in sales_alerts if alert["id"] == "supplier-replies")
            assert replies["count"] == 1
            assert replies["href"].endswith(f"message={message_a_id}")
            assert str(message_b_id) not in replies["href"]

            approver_alerts = (await repository.notifications(roles=frozenset({"approver"}), owner=None))[
                "alerts"
            ]
            approver_ids = {alert["id"] for alert in approver_alerts}
            assert "outbox-failures" in approver_ids
            assert "clamav-quarantine" not in approver_ids
            assert "dead-letter" not in approver_ids
            approver_replies = next(alert for alert in approver_alerts if alert["id"] == "supplier-replies")
            assert approver_replies["href"].endswith(f"message={message_a_id}")

            admin_alerts = (await repository.notifications(roles=frozenset({"admin"}), owner=None))["alerts"]
            admin_ids = {alert["id"] for alert in admin_alerts}
            assert {"clamav-quarantine", "dead-letter", "outbox-failures"} <= admin_ids

        async with factory() as session:
            await session.execute(
                delete(EmailMessage).where(EmailMessage.id.in_((message_a_id, message_b_id)))
            )
            await session.execute(
                delete(TenderIngestionJob).where(TenderIngestionJob.id.in_((ingestion_a_id, ingestion_b_id)))
            )
            await session.execute(delete(QuotationSyncJob).where(QuotationSyncJob.id == outbox_id))
            await session.execute(delete(Invoice).where(Invoice.id.in_(invoice_ids)))
            await session.execute(delete(CustomerOffer).where(CustomerOffer.id.in_((offer_a_id, offer_b_id))))
            await session.execute(delete(Tender).where(Tender.id.in_((tender_a_id, tender_b_id))))
            await session.execute(delete(Supplier).where(Supplier.id == supplier_id))
            await session.commit()
    finally:
        await dispose_engine()
