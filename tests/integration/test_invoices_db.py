"""Live PostgreSQL tests for gapless invoice numbering and VAT persistence."""

from __future__ import annotations

import os
from datetime import UTC, date, datetime
from decimal import Decimal
from uuid import uuid4

import pytest
from sqlalchemy import delete, text

from src.api.invoices import InvoiceWiringError, create_invoice_from_offer
from src.api.schemas import InvoiceBuyerPayload, InvoiceRequestPayload
from src.config import Settings
from src.db import dispose_engine, get_session_factory
from src.generators.invoice_models import Invoice, InvoiceLine, InvoiceParty
from src.generators.xrechnung_generator import XRechnungGenerator
from src.integrations.minio_client import ObjectStorageError
from src.models.enums import CustomerOfferStatus, InvoiceStatus, UnitOfMeasure
from src.models.orm import (
    CustomerOffer as CustomerOfferORM,
)
from src.models.orm import (
    CustomerOfferLine as CustomerOfferLineORM,
)
from src.models.orm import (
    Invoice as InvoiceORM,
)
from src.models.orm import (
    InvoiceEvent,
    InvoiceNumberSequence,
    InvoiceVatSplit,
)
from src.models.orm import (
    InvoiceLine as InvoiceLineORM,
)
from src.models.schemas import CustomerOffer, CustomerOfferLine, q2, q4
from src.repositories.credit_note_repository import (
    CreditNoteRepository,
    CreditNoteRepositoryError,
)
from src.repositories.invoice_repository import InvoiceRepository, InvoiceRepositoryError
from src.repositories.offer_repository import OfferRepository

DATABASE_URL = os.getenv("YASMINA_TEST_DATABASE_URL")

pytestmark = pytest.mark.skipif(
    not DATABASE_URL,
    reason="set YASMINA_TEST_DATABASE_URL to run PostgreSQL integration tests",
)

YEAR = 2099
NOW = datetime(2099, 1, 15, 9, 0, tzinfo=UTC)


def settings() -> Settings:
    assert DATABASE_URL is not None
    return Settings(
        _env_file=None,
        database_url=DATABASE_URL,
        app_env="test",
        jwt_secret_key="live-test-jwt-secret-with-at-least-32-bytes",
        api_admin_password="test-admin-password",
    )


def make_offer() -> CustomerOffer:
    line = CustomerOfferLine(
        position_number="1.1",
        description="Nitrilhandschuhe blau Gr. M",
        quantity=Decimal("10.0000"),
        unit=UnitOfMeasure.KARTON,
        cost_unit_price_net=Decimal("10.0000"),
        margin_rate=Decimal("0.15"),
        unit_price_net=q4(Decimal("10.0000") * Decimal("1.15")),
        total_net=q2(Decimal("10.0000") * q4(Decimal("10.0000") * Decimal("1.15"))),
    )
    net = line.total_net
    vat = q2(net * Decimal("0.19"))
    return CustomerOffer(
        offer_number=f"P44-{uuid4().hex[:12]}",
        customer_name="Stadt Muster",
        customer_contact_email="einkauf@musterstadt.de",
        status=CustomerOfferStatus.APPROVED,
        lines=[line],
        margin_rate=Decimal("0.15"),
        total_net=net,
        total_vat=vat,
        total_gross=q2(net + vat),
        valid_until=date(2099, 12, 31),
        ed25519_approval_signature="a" * 128,
        approval_payload_hash="a" * 64,
        approved_by="C. Mueller",
        approved_at=NOW,
    )


def make_invoice(*, duplicate_line: bool = False) -> Invoice:
    lines = [
        InvoiceLine(
            line_id=1,
            name="Nitrilhandschuhe",
            quantity=Decimal("10"),
            unit=UnitOfMeasure.STUECK,
            unit_price=Decimal("10.00"),
            line_total=Decimal("100.00"),
            vat_rate=Decimal("0.19"),
        ),
        InvoiceLine(
            line_id=2,
            name="Papierhandtücher",
            quantity=Decimal("2"),
            unit=UnitOfMeasure.PACK,
            unit_price=Decimal("50.00"),
            line_total=Decimal("100.00"),
            vat_rate=Decimal("0.07"),
        ),
        InvoiceLine(
            line_id=3,
            name="Pflegeleistung",
            quantity=Decimal("1"),
            unit=UnitOfMeasure.STUECK,
            unit_price=Decimal("50.00"),
            line_total=Decimal("50.00"),
            vat_rate=Decimal("0"),
        ),
    ]
    if duplicate_line:
        lines.append(
            InvoiceLine(
                line_id=3,
                name="Doppelte Position",
                quantity=Decimal("1"),
                unit=UnitOfMeasure.STUECK,
                unit_price=Decimal("50.00"),
                line_total=Decimal("50.00"),
                vat_rate=Decimal("0"),
            )
        )
    net = q2(sum((line.line_total for line in lines), start=Decimal("0.00")))
    vat = q2(
        sum(
            (
                q2(
                    sum(
                        (line.line_total for line in lines if line.vat_rate == rate),
                        start=Decimal("0.00"),
                    )
                    * rate
                )
                for rate in {line.vat_rate for line in lines}
            ),
            start=Decimal("0.00"),
        )
    )
    return Invoice(
        invoice_number="PENDING",
        issue_date=date(YEAR, 1, 15),
        due_date=date(YEAR, 2, 14),
        delivery_date=date(YEAR, 1, 15),
        seller=InvoiceParty(
            name="BayerClean",
            street="Reithmayrstraße 52",
            city="Regensburg",
            postal_code="93055",
            vat_id="DE123456789",
            email="rechnung@bayerclean.de",
            contact_name="Buchhaltung",
            telephone="+49 941 123456",
        ),
        buyer=InvoiceParty(
            name="Stadt Muster",
            street="Rathausstr. 2",
            city="Musterstadt",
            postal_code="12345",
            email="einkauf@musterstadt.de",
        ),
        buyer_reference="991-03730-19",
        lines=lines,
        total_net=net,
        total_vat=vat,
        total_gross=q2(net + vat),
        iban="DE89370400440532013000",
    )


async def _cleanup(session) -> None:  # type: ignore[no-untyped-def]
    offer_ids = (
        (await session.execute(text("select id from customer_offers where offer_number like 'P44-%'")))
        .scalars()
        .all()
    )
    for offer_id in offer_ids:
        invoice_ids = (
            (
                await session.execute(
                    text("select id from invoices where offer_id = :offer_id"),
                    {"offer_id": offer_id},
                )
            )
            .scalars()
            .all()
        )
        for invoice_id in invoice_ids:
            await session.execute(
                text("ALTER TABLE invoice_events DISABLE TRIGGER trg_invoice_events_append_only")
            )
            await session.execute(delete(InvoiceEvent).where(InvoiceEvent.invoice_id == invoice_id))
            await session.execute(
                text("ALTER TABLE invoice_events ENABLE TRIGGER trg_invoice_events_append_only")
            )
            await session.execute(delete(InvoiceVatSplit).where(InvoiceVatSplit.invoice_id == invoice_id))
            await session.execute(delete(InvoiceLineORM).where(InvoiceLineORM.invoice_id == invoice_id))
            await session.execute(delete(InvoiceORM).where(InvoiceORM.id == invoice_id))
        await session.execute(delete(CustomerOfferLineORM).where(CustomerOfferLineORM.offer_id == offer_id))
        await session.execute(delete(CustomerOfferORM).where(CustomerOfferORM.id == offer_id))
    await session.execute(delete(InvoiceNumberSequence).where(InvoiceNumberSequence.year == YEAR))
    await session.commit()


async def test_invoice_sequence_is_gapless_after_rolled_back_insert() -> None:
    factory = get_session_factory(settings())
    try:
        async with factory() as session:
            await _cleanup(session)
            offers = OfferRepository(session)
            invoices = InvoiceRepository(session)

            first_offer = (await offers.save(make_offer())).offer
            first = await invoices.create(make_invoice(), offer_id=first_offer.id)
            assert first.invoice.invoice_number == "INV-2099-0001"

            second_offer = (await offers.save(make_offer())).offer
            with pytest.raises(InvoiceRepositoryError):
                await invoices.create(make_invoice(duplicate_line=True), offer_id=second_offer.id)

            retry = await invoices.create(make_invoice(), offer_id=second_offer.id)
            assert retry.invoice.invoice_number == "INV-2099-0002"
            assert [line.line_id for line in retry.invoice.lines] == [1, 2, 3]
    finally:
        async with factory() as session:
            await _cleanup(session)
        await dispose_engine()


async def test_reissued_invoice_after_cancellation_keeps_both_rows() -> None:
    factory = get_session_factory(settings())
    try:
        async with factory() as session:
            await _cleanup(session)
            offer = (await OfferRepository(session).save(make_offer())).offer
            invoices = InvoiceRepository(session)

            first = await invoices.create(make_invoice(), offer_id=offer.id)
            await invoices.cancel(first.id, reason="wrong buyer address")
            cancelled = await invoices.get_by_id(first.id)
            assert cancelled is not None
            assert cancelled.status is InvoiceStatus.CANCELLED

            second = await invoices.create(
                make_invoice(),
                offer_id=offer.id,
                allow_reissue=True,
            )

            assert second.id != first.id
            assert second.invoice.invoice_number == "INV-2099-0002"
            latest = await invoices.get_by_offer(offer.id)
            assert latest is not None
            assert latest.id == second.id
            history = (
                (
                    await session.execute(
                        text("select count(*) from invoices where offer_id = :offer_id"),
                        {"offer_id": offer.id},
                    )
                )
                .scalars()
                .one()
            )
            assert history == 2
    finally:
        async with factory() as session:
            await _cleanup(session)
        await dispose_engine()


async def test_invoice_records_credit_status_and_note_number() -> None:
    factory = get_session_factory(settings())
    try:
        async with factory() as session:
            await _cleanup(session)
            offer = (await OfferRepository(session).save(make_offer())).offer
            stored = await InvoiceRepository(session).create(make_invoice(), offer_id=offer.id)
            repository = InvoiceRepository(session)

            partial = await repository.record_credit(
                stored.id,
                Decimal("100.00"),
                credit_note_number="GS-2099-0001",
            )
            assert partial.status.value == "PARTIALLY_CREDITED"
            assert partial.credit_note_number == "GS-2099-0001"

            full = await repository.record_credit(
                stored.id,
                Decimal("176.00"),
                credit_note_number="GS-2099-0001",
            )
            assert full.status.value == "CREDITED"
            assert full.credited_amount == Decimal("276.00")
    finally:
        async with factory() as session:
            await _cleanup(session)
        await dispose_engine()


async def test_invoice_persists_multi_rate_vat_splits_and_payment_status() -> None:
    factory = get_session_factory(settings())
    try:
        async with factory() as session:
            await _cleanup(session)
            offer = (await OfferRepository(session).save(make_offer())).offer
            stored = await InvoiceRepository(session).create(make_invoice(), offer_id=offer.id)

            assert stored.invoice.total_net == Decimal("250.00")
            assert stored.invoice.total_vat == Decimal("26.00")
            assert stored.invoice.seller.telephone == "+49 941 123456"
            xml = XRechnungGenerator().build(stored.invoice)
            assert b"INV-2099-" in xml
            assert stored.vat_breakdown == (
                {"rate": "0.19", "taxable_amount": "100.00", "tax_amount": "19.00"},
                {"rate": "0.07", "taxable_amount": "100.00", "tax_amount": "7.00"},
                {"rate": "0", "taxable_amount": "50.00", "tax_amount": "0.00"},
            )

            split_rows = (
                await session.execute(
                    text(
                        "select rate, taxable_amount, tax_amount from invoice_vat_splits "
                        "where invoice_id = :invoice_id order by rate desc"
                    ),
                    {"invoice_id": stored.id},
                )
            ).all()
            assert [(row[0], row[1], row[2]) for row in split_rows] == [
                (Decimal("0.1900"), Decimal("100.00"), Decimal("19.00")),
                (Decimal("0.0700"), Decimal("100.00"), Decimal("7.00")),
                (Decimal("0.0000"), Decimal("50.00"), Decimal("0.00")),
            ]

            paid = await InvoiceRepository(session).record_payment(stored.id, Decimal("100.00"))
            assert paid.status.value == "PARTIALLY_PAID"
            assert paid.paid_amount == Decimal("100.00")
            full = await InvoiceRepository(session).record_payment(stored.id, Decimal("176.00"))
            assert full.status.value == "PAID"
            assert full.paid_at is not None
    finally:
        async with factory() as session:
            await _cleanup(session)
        await dispose_engine()


async def test_overdue_batch_marks_only_past_due_eligible_invoices() -> None:
    factory = get_session_factory(settings())
    try:
        async with factory() as session:
            await _cleanup(session)
            offer = (await OfferRepository(session).save(make_offer())).offer
            stored = await InvoiceRepository(session).create(make_invoice(), offer_id=offer.id)
            repository = InvoiceRepository(session)

            future = await repository.mark_overdue_batch(today=date(2099, 2, 1))
            assert [item.id for item in future] == []
            overdue = await repository.mark_overdue_batch(today=date(2099, 3, 1))
            assert [item.id for item in overdue] == [stored.id]
            assert overdue[0].status.value == "OVERDUE"
            assert [event["event_type"] for event in await repository.events(stored.id)][-1] == (
                "STATUS_CHANGED"
            )
            assert await repository.mark_overdue_batch(today=date(2099, 3, 2)) == []
    finally:
        async with factory() as session:
            await _cleanup(session)
        await dispose_engine()


async def test_payment_and_credit_guards_reject_cancelled_and_draft_invoices() -> None:
    factory = get_session_factory(settings())
    try:
        async with factory() as session:
            await _cleanup(session)
            offers = OfferRepository(session)
            invoices = InvoiceRepository(session)
            credits = CreditNoteRepository(session)

            cancelled_offer = (await offers.save(make_offer())).offer
            cancelled_invoice = await invoices.create(make_invoice(), offer_id=cancelled_offer.id)
            await invoices.cancel(
                cancelled_invoice.id,
                actor="admin-user",
                reason="Duplicate delivery",
            )
            with pytest.raises(InvoiceRepositoryError, match="cannot record a payment"):
                await invoices.record_payment(cancelled_invoice.id, Decimal("10.00"))
            await session.rollback()
            with pytest.raises(InvoiceRepositoryError, match="cannot record a credit"):
                await invoices.record_credit(
                    cancelled_invoice.id,
                    Decimal("10.00"),
                    credit_note_number="GS-2099-9999",
                )
            await session.rollback()
            with pytest.raises(CreditNoteRepositoryError, match="cannot issue a credit note"):
                await credits.issue(
                    cancelled_invoice.id,
                    amount=Decimal("10.00"),
                    reason="Retoure",
                )

            draft_offer = (await offers.save(make_offer())).offer
            draft_invoice = await invoices.create(make_invoice(), offer_id=draft_offer.id)
            row = await session.get(InvoiceORM, draft_invoice.id)
            assert row is not None
            row.status = InvoiceStatus.DRAFT
            await session.commit()
            with pytest.raises(InvoiceRepositoryError, match="cannot record a payment"):
                await invoices.record_payment(draft_invoice.id, Decimal("10.00"))
            await session.rollback()
            with pytest.raises(InvoiceRepositoryError, match="cannot record a credit"):
                await invoices.record_credit(
                    draft_invoice.id,
                    Decimal("10.00"),
                    credit_note_number="GS-2099-9999",
                )
            await session.rollback()
            with pytest.raises(CreditNoteRepositoryError, match="cannot issue a credit note"):
                await credits.issue(
                    draft_invoice.id,
                    amount=Decimal("10.00"),
                    reason="Retoure",
                )
    finally:
        async with factory() as session:
            await _cleanup(session)
        await dispose_engine()


async def test_failed_invoice_generation_rolls_back_number_and_row() -> None:
    class FailingStorage:
        async def put_bytes(self, object_name: str, data: bytes, content_type: str) -> str:
            raise ObjectStorageError("MinIO unavailable")

    class MemoryStorage:
        def __init__(self) -> None:
            self.objects: dict[str, bytes] = {}

        async def put_bytes(self, object_name: str, data: bytes, content_type: str) -> str:
            self.objects[object_name] = data
            return object_name

    invoice_settings = Settings(
        _env_file=None,
        database_url=DATABASE_URL,
        app_env="test",
        jwt_secret_key="live-test-jwt-secret-with-at-least-32-bytes",
        api_admin_password="test-admin-password",
        company_name="Yasmina GmbH",
        company_street="Hauptstr. 1",
        company_postal_code="10115",
        company_city="Berlin",
        company_vat_id="DE123456789",
        company_iban="DE89370400440532013000",
    )
    factory = get_session_factory(settings())
    try:
        async with factory() as session:
            await _cleanup(session)
            offer = (await OfferRepository(session).save(make_offer())).offer
            invoices = InvoiceRepository(session)
            buyer = InvoiceBuyerPayload(
                street="Rathausstr. 2",
                city="Musterstadt",
                postal_code="12345",
            )

            invalid_leitweg = InvoiceRequestPayload(
                buyer=buyer,
                buyer_reference="991-03730-20",
                due_date=date(YEAR, 2, 14),
                issue_date=date(YEAR, 1, 15),
            )
            with pytest.raises(InvoiceWiringError, match="check digit"):
                await create_invoice_from_offer(
                    offer,
                    invoice_settings,
                    invalid_leitweg,
                    MemoryStorage(),  # type: ignore[arg-type]
                    invoice_repository=invoices,
                    actor="billing-test",
                )
            assert await invoices.get_by_offer(offer.id) is None
            sequence = await session.get(InvoiceNumberSequence, YEAR)
            assert sequence is None or sequence.last_value == 0

            valid_request = InvoiceRequestPayload(
                buyer=buyer,
                buyer_reference="991-03730-19",
                due_date=date(YEAR, 2, 14),
                issue_date=date(YEAR, 1, 15),
            )
            with pytest.raises(ObjectStorageError, match="MinIO unavailable"):
                await create_invoice_from_offer(
                    offer,
                    invoice_settings,
                    valid_request,
                    FailingStorage(),  # type: ignore[arg-type]
                    invoice_repository=invoices,
                    actor="billing-test",
                )
            assert await invoices.get_by_offer(offer.id) is None
            sequence = await session.get(InvoiceNumberSequence, YEAR)
            assert sequence is None or sequence.last_value == 0

            storage = MemoryStorage()
            stored, artifacts = await create_invoice_from_offer(
                offer,
                invoice_settings,
                valid_request,
                storage,  # type: ignore[arg-type]
                invoice_repository=invoices,
                actor="billing-test",
            )
            assert stored.invoice.invoice_number == "INV-2099-0001"
            assert set(artifacts) == {"xrechnung", "zugferd"}
            assert len(storage.objects) == 2
    finally:
        async with factory() as session:
            await _cleanup(session)
        await dispose_engine()


async def test_partially_credited_invoices_enter_overdue_and_dunning_when_outstanding() -> None:
    factory = get_session_factory(settings())
    try:
        async with factory() as session:
            await _cleanup(session)
            offers = OfferRepository(session)
            invoices = InvoiceRepository(session)

            first_offer = (await offers.save(make_offer())).offer
            first = await invoices.create(make_invoice(), offer_id=first_offer.id)
            await invoices.record_credit(
                first.id,
                Decimal("50.00"),
                credit_note_number="GS-2099-1001",
            )
            candidates = await invoices.list_dunning_candidates(today=date(2099, 3, 1))
            assert first.id in {candidate.id for candidate in candidates}
            assert await invoices.record_dunning(
                first.id,
                level=1,
                recipient="einkauf@musterstadt.de",
                now=NOW,
            )
            overdue = await invoices.mark_overdue(first.id, today=date(2099, 3, 1))
            assert overdue.status is InvoiceStatus.OVERDUE

            second_offer = (await offers.save(make_offer())).offer
            second = await invoices.create(make_invoice(), offer_id=second_offer.id)
            await invoices.record_credit(
                second.id,
                Decimal("50.00"),
                credit_note_number="GS-2099-1002",
            )
            batch = await invoices.mark_overdue_batch(today=date(2099, 3, 1))
            assert second.id in {invoice.id for invoice in batch}

            fully_credited_offer = (await offers.save(make_offer())).offer
            fully_credited = await invoices.create(make_invoice(), offer_id=fully_credited_offer.id)
            await invoices.record_credit(
                fully_credited.id,
                Decimal("276.00"),
                credit_note_number="GS-2099-1003",
            )
            candidates_after = await invoices.list_dunning_candidates(today=date(2099, 3, 1))
            assert fully_credited.id not in {candidate.id for candidate in candidates_after}
            assert (
                await invoices.record_dunning(
                    fully_credited.id,
                    level=1,
                    recipient="einkauf@musterstadt.de",
                    now=NOW,
                )
                is False
            )
            marked_after = await invoices.mark_overdue_batch(today=date(2099, 3, 1))
            assert fully_credited.id not in {invoice.id for invoice in marked_after}
    finally:
        async with factory() as session:
            await _cleanup(session)
        await dispose_engine()


async def test_cancel_invoice_rejects_payments_and_is_idempotently_guarded() -> None:
    factory = get_session_factory(settings())
    try:
        async with factory() as session:
            await _cleanup(session)
            offer = (await OfferRepository(session).save(make_offer())).offer
            stored = await InvoiceRepository(session).create(make_invoice(), offer_id=offer.id)
            repository = InvoiceRepository(session)

            cancelled = await repository.cancel(
                stored.id,
                actor="admin-user",
                reason="Duplicate delivery",
            )
            assert cancelled.status.value == "CANCELLED"
            assert [event["event_type"] for event in await repository.events(stored.id)][-1] == ("CANCELLED")
            with pytest.raises(InvoiceRepositoryError, match="cannot be cancelled"):
                await repository.cancel(
                    stored.id,
                    actor="admin-user",
                    reason="Second attempt",
                )

            second_offer = (await OfferRepository(session).save(make_offer())).offer
            paid_invoice = await repository.create(make_invoice(), offer_id=second_offer.id)
            await repository.record_payment(paid_invoice.id, Decimal("10.00"))
            with pytest.raises(InvoiceRepositoryError, match="credit note"):
                await repository.cancel(
                    paid_invoice.id,
                    actor="admin-user",
                    reason="Paid invoice",
                )
    finally:
        async with factory() as session:
            await _cleanup(session)
        await dispose_engine()
