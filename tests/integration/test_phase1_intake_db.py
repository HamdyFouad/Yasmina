"""Live PostgreSQL coverage for Phase 1 manual intake and private conversion."""

from __future__ import annotations

import os
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from uuid import UUID, uuid4

import pytest
from sqlalchemy import delete, select

from src.config import Settings
from src.db import dispose_engine, get_session_factory
from src.models.enums import (
    Currency,
    PrivateCompanyType,
    PrivateRecordType,
    SupplierQuoteStatus,
    TenderSourceFormat,
    UnitOfMeasure,
)
from src.models.orm import PrivateOpportunity, Supplier, Tender
from src.models.orm import SupplierQuote as SupplierQuoteORM
from src.models.schemas import SupplierQuote, SupplierQuoteLine
from src.repositories.private_purchase_repository import (
    PrivateOpportunityInput,
    PrivateOpportunityRepository,
)
from src.repositories.supplier_quote_repository import (
    SupplierQuoteRepository,
    SupplierQuoteRepositoryError,
)
from src.repositories.tender_repository import TenderRepository, build_manual_tender
from src.services.private_procurement import PrivateProcurementService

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
        jwt_secret_key="phase1-intake-jwt-secret-32-bytes",
        api_admin_password="test-admin-password",
    )


async def test_manual_tender_persists_positions_and_private_conversion_links_lead() -> None:
    suffix = datetime.now(UTC).strftime("%H%M%S%f")
    config = settings()
    factory = get_session_factory(config)
    domain = f"phase1-{suffix}.example"
    tender_ids: list[UUID] = []
    try:
        async with factory() as session:
            repository = PrivateOpportunityRepository(session)
            await repository.upsert_many(
                [
                    PrivateOpportunityInput(
                        record_type=PrivateRecordType.PRIVATE_RFP,
                        source_domain=domain,
                        source_url=f"https://{domain}/rfq",
                        source_label=domain,
                        company_name=f"Phase1 Buyer {suffix}",
                        company_type=PrivateCompanyType.HOSPITALITY_HEALTHCARE,
                        title="Hygiene annual supply",
                        description="Private supply inquiry",
                        bundesland="Niedersachsen",
                        contact_email=f"buyer-{suffix}@example.de",
                        cpv_categories=("waste_bags",),
                        cpv_codes=("19640000-4",),
                        deadline_date=(datetime.now(UTC) + timedelta(days=20)).date(),
                        estimated_volume_net=Decimal("25000.00"),
                        raw_metadata={"test": True},
                    )
                ]
            )
            row = (
                await session.execute(
                    select(PrivateOpportunity).where(PrivateOpportunity.source_domain == domain)
                )
            ).scalar_one()
            service = PrivateProcurementService(session, config)

            converted = await service.convert_to_tender(
                row.id,
                actor="tester",
                owner="tester",
                title="Phase1 DB converted tender",
                positions=[
                    {
                        "pos_nr": "1",
                        "short_text": "Waste bags 120L",
                        "quantity": "50",
                        "unit": "Karton",
                    }
                ],
            )
            tender_id = UUID(converted["tender_id"])
            tender_ids.append(tender_id)
            assert converted["created"] is True
            assert converted["opportunity"]["linked_tender_id"] == str(tender_id)
            assert converted["opportunity"]["status"] == "promoted"

            stored = await TenderRepository(session).get(tender_id)
            assert stored is not None
            assert stored.tender.source_format is TenderSourceFormat.MANUAL
            assert stored.tender.metadata["source_portal"] == "PRIVATE_SECTOR"
            assert stored.tender.metadata["private_opportunity_id"] == str(row.id)
            assert len(stored.tender.items) == 1
            assert stored.tender.items[0].unit.value == "KARTON"

            cached = await service.convert_to_tender(row.id, actor="tester")
            assert cached["created"] is False
            assert cached["tender_id"] == str(tender_id)

            manual = build_manual_tender(
                title="Phase1 DB manual tender",
                buyer_name="Manual Buyer GmbH",
                owner="tester",
                positions=[
                    {
                        "pos_nr": "1",
                        "short_text": "Paper towels",
                        "quantity": "10",
                        "unit": "Karton",
                    }
                ],
            )
            manual_stored = await TenderRepository(session).save(manual)
            tender_ids.append(manual_stored.tender.id)
            assert manual_stored.tender.source_format is TenderSourceFormat.MANUAL
            assert manual_stored.tender.items[0].unit.value == "KARTON"
    finally:
        async with factory() as session:
            if tender_ids:
                await session.execute(delete(Tender).where(Tender.id.in_(tender_ids)))
            await session.execute(
                delete(PrivateOpportunity).where(PrivateOpportunity.source_domain == domain)
            )
            await session.commit()
        await dispose_engine()


async def test_reparse_never_overwrites_an_accepted_supplier_quote() -> None:
    suffix = datetime.now(UTC).strftime("%H%M%S%f")
    config = settings()
    factory = get_session_factory(config)
    supplier_id = uuid4()
    quote_id = uuid4()
    tender_id: UUID | None = None
    try:
        async with factory() as session:
            supplier = Supplier(
                id=supplier_id,
                name=f"Accepted Quote Supplier {suffix}",
                email="accepted-supplier@example.de",
                country_code="DE",
            )
            session.add(supplier)
            tender = build_manual_tender(
                title=f"Accepted quote tender {suffix}",
                buyer_name="Accepted Buyer GmbH",
                positions=[
                    {
                        "pos_nr": "1",
                        "short_text": "Paper towels",
                        "quantity": "10",
                        "unit": "Karton",
                    }
                ],
            )
            stored_tender = await TenderRepository(session).save(tender)
            tender_id = stored_tender.tender.id
            item_id = stored_tender.tender.items[0].id

            quote = SupplierQuote(
                id=quote_id,
                supplier_id=supplier_id,
                supplier_name=supplier.name,
                quote_reference="ACCEPTED-Q-1",
                tender_id=tender_id,
                status=SupplierQuoteStatus.RECEIVED,
                currency=Currency.EUR,
                valid_until=date.today() + timedelta(days=30),
                total_net=Decimal("256.00"),
                source_document="email:test",
                raw_extraction={"source": "email", "email_message_id": "message-1"},
                lines=[
                    SupplierQuoteLine(
                        id=uuid4(),
                        supplier_quote_id=quote_id,
                        line_number=1,
                        description="Paper towels",
                        tender_item_id=item_id,
                        quantity=Decimal("10"),
                        unit=UnitOfMeasure.KARTON,
                        unit_price_net=Decimal("25.6000"),
                    )
                ],
            )
            repository = SupplierQuoteRepository(session)
            created = await repository.upsert_from_email(quote, email_message_id="message-1")
            assert created.created is True

            orm = await session.get(SupplierQuoteORM, quote_id)
            assert orm is not None
            orm.status = SupplierQuoteStatus.ACCEPTED
            orm.accepted_at = datetime.now(UTC)
            orm.accepted_by = "tester"
            await session.commit()

            changed = quote.model_copy(
                update={
                    "total_net": Decimal("200.00"),
                    "lines": [
                        quote.lines[0].model_copy(
                            update={
                                "unit_price_net": Decimal("20.0000"),
                            }
                        )
                    ],
                }
            )
            result = await repository.upsert_from_email(
                changed,
                existing_quote_id=quote_id,
                email_message_id="message-1",
            )
            assert result.created is False
            assert result.updated is False

            session.expire_all()
            reloaded = await repository.get(quote_id)
            assert reloaded is not None
            assert reloaded.status is SupplierQuoteStatus.ACCEPTED
            assert reloaded.total_net == Decimal("256.00")
            assert reloaded.lines[0].unit_price_net == Decimal("25.6000")
    finally:
        async with factory() as session:
            await session.execute(delete(SupplierQuoteORM).where(SupplierQuoteORM.id == quote_id))
            if tender_id is not None:
                await session.execute(delete(Tender).where(Tender.id == tender_id))
            await session.execute(delete(Supplier).where(Supplier.id == supplier_id))
            await session.commit()
        await dispose_engine()


async def test_supplier_quote_update_reject_and_delete_lifecycle() -> None:
    suffix = datetime.now(UTC).strftime("%H%M%S%f")
    config = settings()
    factory = get_session_factory(config)
    supplier_id = uuid4()
    quote_id = uuid4()
    tender_id: UUID | None = None
    second_id: UUID | None = None
    other_tender_id: UUID | None = None
    try:
        async with factory() as session:
            supplier = Supplier(
                id=supplier_id,
                name=f"Lifecycle Quote Supplier {suffix}",
                email="lifecycle-supplier@example.de",
                country_code="DE",
            )
            session.add(supplier)
            tender = build_manual_tender(
                title=f"Lifecycle quote tender {suffix}",
                buyer_name="Lifecycle Buyer GmbH",
                positions=[
                    {
                        "pos_nr": "1",
                        "short_text": "Nitrile gloves",
                        "quantity": "10",
                        "unit": "Karton",
                    }
                ],
            )
            stored_tender = await TenderRepository(session).save(tender)
            tender_id = stored_tender.tender.id
            item_id = stored_tender.tender.items[0].id
            quote = SupplierQuote(
                id=quote_id,
                supplier_id=supplier_id,
                supplier_name=supplier.name,
                quote_reference="LIFECYCLE-Q-1",
                tender_id=tender_id,
                status=SupplierQuoteStatus.RECEIVED,
                currency=Currency.EUR,
                delivery_days=4,
                total_net=Decimal("256.00"),
                source_document="manual:test",
                raw_extraction={"source": "dashboard"},
                lines=[
                    SupplierQuoteLine(
                        id=uuid4(),
                        supplier_quote_id=quote_id,
                        line_number=1,
                        description="Nitrile gloves",
                        tender_item_id=item_id,
                        quantity=Decimal("10"),
                        unit=UnitOfMeasure.KARTON,
                        unit_price_net=Decimal("25.6000"),
                    )
                ],
            )
            repository = SupplierQuoteRepository(session)
            created = await repository.save(quote)
            assert created.created is True

            other_tender = await TenderRepository(session).save(
                build_manual_tender(
                    title=f"Other lifecycle quote tender {suffix}",
                    buyer_name="Other Buyer GmbH",
                    positions=[
                        {
                            "pos_nr": "1",
                            "short_text": "Nitrile gloves",
                            "quantity": "5",
                            "unit": "Karton",
                        }
                    ],
                )
            )
            other_tender_id = other_tender.tender.id
            mismatched = quote.model_copy(
                update={
                    "id": uuid4(),
                    "quote_reference": "LIFECYCLE-Q-MISMATCH",
                    "tender_id": other_tender_id,
                    "lines": [
                        quote.lines[0].model_copy(update={"id": uuid4(), "supplier_quote_id": uuid4()})
                    ],
                }
            )
            with pytest.raises(SupplierQuoteRepositoryError, match="different tender"):
                await repository.save(mismatched)

            updated_quote = quote.model_copy(
                update={
                    "quote_reference": "LIFECYCLE-Q-1-REV",
                    "delivery_days": 2,
                    "payment_terms": "Net 14",
                    "currency": Currency.USD,
                    "notes": "Call-off notes",
                    "total_net": Decimal("200.00"),
                    "lines": [
                        quote.lines[0].model_copy(
                            update={
                                "id": uuid4(),
                                "quantity": Decimal("20"),
                                "unit_price_net": Decimal("10.0000"),
                                "pack_size": 12,
                                "notes": "Corrected",
                            }
                        )
                    ],
                }
            )
            persisted = await repository.update(updated_quote)
            assert persisted.quote_reference == "LIFECYCLE-Q-1-REV"
            assert persisted.delivery_days == 2
            assert persisted.payment_terms == "Net 14"
            assert persisted.currency is Currency.USD
            assert persisted.notes == "Call-off notes"
            assert persisted.total_net == Decimal("200.00")
            assert persisted.lines[0].quantity == Decimal("20")
            assert persisted.lines[0].unit_price_net == Decimal("10.0000")
            assert persisted.lines[0].pack_size == 12

            rejected = await repository.reject(quote_id, reason="Too expensive")
            assert rejected.status is SupplierQuoteStatus.REJECTED
            assert rejected.accepted_at is None
            assert rejected.raw_extraction["rejection_reason"] == "Too expensive"
            assert all(not line.is_accepted for line in rejected.lines)

            session.expire_all()
            loaded = await repository.get(quote_id)
            assert loaded is not None
            assert loaded.status is SupplierQuoteStatus.REJECTED
            assert loaded.lines[0].unit_price_net == Decimal("10.0000")

            await repository.delete(quote_id)
            session.expire_all()
            assert await repository.get(quote_id) is None

            # Accepted quotes stay immutable.
            second_id = uuid4()
            second = quote.model_copy(
                update={
                    "id": second_id,
                    "quote_reference": "LIFECYCLE-Q-2",
                    "lines": [
                        quote.lines[0].model_copy(update={"id": uuid4(), "supplier_quote_id": second_id})
                    ],
                }
            )
            await repository.save(second)
            accepted = await repository.accept(second_id, actor="tester")
            assert accepted.status is SupplierQuoteStatus.ACCEPTED
            with pytest.raises(SupplierQuoteRepositoryError):
                await repository.update(
                    accepted.model_copy(
                        update={
                            "payment_terms": "Should not persist",
                            "lines": [accepted.lines[0].model_copy(update={"id": uuid4()})],
                        }
                    )
                )
            with pytest.raises(SupplierQuoteRepositoryError):
                await repository.reject(second_id)
            with pytest.raises(SupplierQuoteRepositoryError):
                await repository.delete(second_id)
            await session.execute(delete(SupplierQuoteORM).where(SupplierQuoteORM.id == second_id))
            await session.commit()
    finally:
        async with factory() as session:
            quote_ids = [quote_id] + ([second_id] if second_id is not None else [])
            await session.execute(delete(SupplierQuoteORM).where(SupplierQuoteORM.id.in_(quote_ids)))
            if tender_id is not None:
                await session.execute(delete(Tender).where(Tender.id == tender_id))
            if other_tender_id is not None:
                await session.execute(delete(Tender).where(Tender.id == other_tender_id))
            await session.execute(delete(Supplier).where(Supplier.id == supplier_id))
            await session.commit()
        await dispose_engine()


async def test_email_reparse_preserves_manual_packaging_and_immutable_statuses() -> None:
    suffix = datetime.now(UTC).strftime("%H%M%S%f")
    config = settings()
    factory = get_session_factory(config)
    supplier_id = uuid4()
    quote_id = uuid4()
    tender_id: UUID | None = None
    try:
        async with factory() as session:
            supplier = Supplier(
                id=supplier_id,
                name=f"Packaging Quote Supplier {suffix}",
                email="packaging-supplier@example.de",
                country_code="DE",
            )
            session.add(supplier)
            tender = build_manual_tender(
                title=f"Packaging preservation tender {suffix}",
                buyer_name="Packaging Buyer GmbH",
                positions=[
                    {
                        "pos_nr": "1",
                        "short_text": "Paper towels",
                        "quantity": "10",
                        "unit": "Karton",
                    }
                ],
            )
            stored_tender = await TenderRepository(session).save(tender)
            tender_id = stored_tender.tender.id
            item_id = stored_tender.tender.items[0].id

            quote = SupplierQuote(
                id=quote_id,
                supplier_id=supplier_id,
                supplier_name=supplier.name,
                quote_reference="PACKAGING-Q-1",
                tender_id=tender_id,
                status=SupplierQuoteStatus.RECEIVED,
                currency=Currency.EUR,
                total_net=Decimal("256.00"),
                source_document="email:test",
                raw_extraction={"source": "email", "email_message_id": "message-1"},
                lines=[
                    SupplierQuoteLine(
                        id=uuid4(),
                        supplier_quote_id=quote_id,
                        line_number=1,
                        description="Paper towels",
                        tender_item_id=item_id,
                        quantity=Decimal("10"),
                        unit=UnitOfMeasure.KARTON,
                        unit_price_net=Decimal("25.6000"),
                        attributes={
                            "units_per_pack": 20,
                            "packs_per_carton": 10,
                            "units_per_carton": 200,
                            "units_per_palette": 4000,
                            "cartons_per_palette": 20,
                            "meters_per_roll": 120,
                        },
                    )
                ],
            )
            repository = SupplierQuoteRepository(session)
            created = await repository.upsert_from_email(quote, email_message_id="message-1")
            assert created.created is True

            reparse = quote.model_copy(
                update={
                    "total_net": Decimal("240.00"),
                    "raw_extraction": {"source": "email", "email_message_id": "message-1"},
                    "lines": [
                        quote.lines[0].model_copy(
                            update={
                                "unit_price_net": Decimal("24.0000"),
                                "attributes": {
                                    "source": "PDF attachment: quote.pdf",
                                    "position_number": "1",
                                },
                            }
                        )
                    ],
                }
            )
            updated = await repository.upsert_from_email(
                reparse,
                existing_quote_id=quote_id,
                email_message_id="message-1",
            )
            assert updated.updated is True
            assert updated.created is False
            assert updated.skipped_reason is None

            session.expire_all()
            reloaded = await repository.get(quote_id)
            assert reloaded is not None
            assert reloaded.total_net == Decimal("240.00")
            attrs = reloaded.lines[0].attributes
            assert attrs["units_per_pack"] == 20
            assert attrs["packs_per_carton"] == 10
            assert attrs["units_per_carton"] == 200
            assert attrs["units_per_palette"] == 4000
            assert attrs["cartons_per_palette"] == 20
            assert attrs["meters_per_roll"] == 120
            assert attrs["source"] == "PDF attachment: quote.pdf"

            orm = await session.get(SupplierQuoteORM, quote_id)
            assert orm is not None
            for status in (
                SupplierQuoteStatus.REJECTED,
                SupplierQuoteStatus.EXPIRED,
                SupplierQuoteStatus.ACCEPTED,
            ):
                orm.status = status
                if status is SupplierQuoteStatus.ACCEPTED:
                    orm.accepted_at = datetime.now(UTC)
                    orm.accepted_by = "tester"
                await session.commit()
                blocked = await repository.upsert_from_email(
                    reparse,
                    existing_quote_id=quote_id,
                    email_message_id="message-1",
                )
                assert blocked.created is False
                assert blocked.updated is False
                assert blocked.skipped_reason is not None
                assert status.value.lower() in blocked.skipped_reason
                session.expire_all()
                reloaded = await repository.get(quote_id)
                assert reloaded is not None
                assert reloaded.status is status
                assert reloaded.total_net == Decimal("240.00")
                orm = await session.get(SupplierQuoteORM, quote_id)
                assert orm is not None
    finally:
        async with factory() as session:
            await session.execute(delete(SupplierQuoteORM).where(SupplierQuoteORM.id == quote_id))
            if tender_id is not None:
                await session.execute(delete(Tender).where(Tender.id == tender_id))
            await session.execute(delete(Supplier).where(Supplier.id == supplier_id))
            await session.commit()
        await dispose_engine()
