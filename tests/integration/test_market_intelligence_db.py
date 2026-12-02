"""Live PostgreSQL tests for awarded-contract ingestion, analytics and promotion."""

from __future__ import annotations

import os
from datetime import UTC, date, datetime
from decimal import Decimal
from uuid import UUID

import pytest
from sqlalchemy import delete, select

from src.config import Settings
from src.db import dispose_engine, get_session_factory
from src.models.enums import AwardSourcePortal, SupplierRelationshipType
from src.models.orm import AuditLog, AwardedContract, Supplier
from src.repositories.award_repository import AwardFilter, AwardRecord, AwardRepository
from src.services.award_intelligence import AwardIntelligenceService, normalize_winner_key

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
        jwt_secret_key="market-intelligence-jwt-secret-32b",
        api_admin_password="test-admin-password",
    )


def record(
    notice_id: str,
    *,
    winner: str,
    year: int,
    state: str,
    value: str,
    title: str = "Hygienepapier",
    authority: str = "Stadt Muster",
) -> AwardRecord:
    return AwardRecord(
        source_portal=AwardSourcePortal.TED,
        source_notice_id=notice_id,
        winner_name=winner,
        winner_normalized_key=normalize_winner_key(winner),
        title=title,
        winner_bundesland=state,
        winner_city="München" if state == "Bayern" else "Kassel",
        contracting_authority=authority,
        award_date=date(year, 3, 1),
        award_year=year,
        awarded_value_net=Decimal(value),
        cpv_codes=("39830000",),
        raw_payload={"source": "test"},
    )


async def test_award_upsert_analytics_promotion_and_draft() -> None:
    suffix = datetime.now(UTC).strftime("%H%M%S%f")
    config = settings()
    factory = get_session_factory(config)
    notice_ids = [f"MI-{suffix}-2022", f"MI-{suffix}-2023", f"MI-{suffix}-2024"]
    supplier_name = f"MI Winner {suffix}"
    try:
        async with factory() as session:
            repository = AwardRepository(session)
            inserted, updated = await repository.upsert_many(
                [
                    record(notice_ids[0], winner=supplier_name, year=2022, state="Bayern", value="100000"),
                    record(notice_ids[1], winner=supplier_name, year=2023, state="Hessen", value="150000"),
                ]
            )
            assert inserted == 2
            assert updated == 0

            inserted, updated = await repository.upsert_many(
                [
                    record(notice_ids[0], winner=supplier_name, year=2022, state="Bayern", value="110000"),
                    record(
                        notice_ids[2],
                        winner=f"MI Other {suffix}",
                        year=2024,
                        state="Bayern",
                        value="20000",
                    ),
                ]
            )
            assert inserted == 1
            assert updated == 1
            assert await repository.count_awards(AwardFilter()) == 3

            service = AwardIntelligenceService(session, config)
            winners = await service.winners(AwardFilter(), sort_by="wins_count")
            assert winners["count"] == 2
            top = winners["winners"][0]
            assert top["winner_name"] == supplier_name
            assert top["wins_count"] == 2
            assert top["win_share_count_pct"] == 66.7
            assert top["total_awarded_value_net"] == "260000.00"
            assert top["estimated_size_tier"] == "medium"

            bayern = await service.winners(AwardFilter(bundesland="Bayern"))
            assert bayern["count"] == 2
            assert sum(item["wins_count"] for item in bayern["winners"]) == 2

            analytics = await service.analytics(AwardFilter(year=2024))
            assert analytics["summary"]["total_awarded_tenders"] == 1
            assert analytics["summary"]["top_winner"]["winner_name"] == f"MI Other {suffix}"

            award = (
                await session.execute(
                    select(AwardedContract).where(AwardedContract.source_notice_id == notice_ids[0])
                )
            ).scalar_one()
            promoted = await service.promote(
                award.id,
                relationship_type="subcontracting_partner",
                actor="integration-test",
            )
            assert promoted["created"] is True
            supplier_id = promoted["supplier"]["id"]
            supplier_row = await session.get(Supplier, UUID(supplier_id))
            assert supplier_row is not None
            assert supplier_row.relationship_type is not None
            assert supplier_row.relationship_type.value == "subcontracting_partner"

            linked = (
                (
                    await session.execute(
                        select(AwardedContract).where(
                            AwardedContract.winner_normalized_key == normalize_winner_key(supplier_name)
                        )
                    )
                )
                .scalars()
                .all()
            )
            assert all(row.linked_supplier_id == supplier_row.id for row in linked)

            re_promoted = await service.promote(
                award.id,
                relationship_type="competitor",
                actor="integration-test",
            )
            assert re_promoted["created"] is False
            assert re_promoted["supplier"]["relationship_type"] == "competitor"
            await session.refresh(supplier_row)
            assert supplier_row.relationship_type == SupplierRelationshipType.COMPETITOR

            draft = await service.draft_outreach(award.id, language="de_en", actor="integration-test")
            assert "English version" in draft["body"]
            refreshed = await session.get(AwardedContract, award.id)
            assert refreshed is not None
            assert refreshed.outreach_draft_json is not None
            assert refreshed.outreach_draft_json["language"] == "de_en"

            audit_events = (
                (
                    await session.execute(
                        select(AuditLog.event_type).where(
                            AuditLog.entity_id.in_([str(award.id), supplier_id])
                        )
                    )
                )
                .scalars()
                .all()
            )
            assert "OUTREACH_DRAFT_CREATED" in {event.value for event in audit_events}
            assert "WINNER_PROMOTED_TO_SUPPLIER" in {event.value for event in audit_events}
    finally:
        async with factory() as session:
            await session.execute(
                delete(AwardedContract).where(AwardedContract.source_notice_id.in_(notice_ids))
            )
            await session.execute(delete(Supplier).where(Supplier.name == supplier_name))
            await session.commit()
        await dispose_engine()
