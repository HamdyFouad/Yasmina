"""Live PostgreSQL coverage for Phase 1 manual intake and private conversion."""

from __future__ import annotations

import os
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from uuid import UUID

import pytest
from sqlalchemy import delete, select

from src.config import Settings
from src.db import dispose_engine, get_session_factory
from src.models.enums import PrivateCompanyType, PrivateRecordType, TenderSourceFormat
from src.models.orm import PrivateOpportunity, Tender
from src.repositories.private_purchase_repository import (
    PrivateOpportunityInput,
    PrivateOpportunityRepository,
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
