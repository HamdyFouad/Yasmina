"""Live PostgreSQL tests for private-sector qualification persistence."""

from __future__ import annotations

import os
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

import pytest
from sqlalchemy import delete, select

from src.config import Settings
from src.db import dispose_engine, get_session_factory
from src.models.enums import PrivateCompanyType, PrivateFitVerdict, PrivateRecordType
from src.models.orm import PrivateOpportunity
from src.repositories.private_purchase_repository import (
    PrivateOpportunityFilter,
    PrivateOpportunityInput,
    PrivateOpportunityRepository,
)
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
        jwt_secret_key="private-qualification-jwt-secret-32b",
        api_admin_password="test-admin-password",
    )


def record(suffix: str, *, slug: str, **overrides: object) -> PrivateOpportunityInput:
    values: dict[str, object] = {
        "record_type": PrivateRecordType.PRIVATE_RFP,
        "source_domain": f"qualification-{suffix}.example",
        "source_url": f"https://qualification-{suffix}.example/{slug}",
        "source_label": f"qualification-{suffix}.example",
        "company_name": f"Qualification Buyer {suffix}",
        "company_type": PrivateCompanyType.HOSPITALITY_HEALTHCARE,
        "title": "Müllsäcke und Hygieneartikel",
        "description": "Private Ausschreibung für Müllsäcke.",
        "city": "München",
        "postal_code": "80331",
        "bundesland": "Bayern",
        "contact_email": f"buyer-{suffix}@example.test",
        "cpv_categories": ("waste_bags",),
        "cpv_codes": ("19640000-4",),
        "matched_keywords": ("müllsäcke",),
        "deadline_date": date.today() + timedelta(days=30),
        "estimated_volume_net": Decimal("125000.00"),
        "raw_metadata": {"test": True},
    }
    values.update(overrides)
    return PrivateOpportunityInput(**values)  # type: ignore[arg-type]


async def test_qualification_persists_filters_and_batch() -> None:
    suffix = datetime.now(UTC).strftime("%H%M%S%f")
    config = settings()
    factory = get_session_factory(config)
    domain = f"qualification-{suffix}.example"
    try:
        async with factory() as session:
            repository = PrivateOpportunityRepository(session)
            await repository.upsert_many(
                [
                    record(suffix, slug="strong"),
                    record(
                        suffix,
                        slug="weak",
                        company_name=f"Weak Buyer {suffix}",
                        company_type=PrivateCompanyType.OTHER,
                        cpv_categories=("ppe_safety",),
                        cpv_codes=("18100000-0",),
                        matched_keywords=(),
                        title="Schutzausrüstung",
                        description="Allgemeine Schutzausrüstung.",
                        contact_email=None,
                        deadline_date=None,
                        estimated_volume_net=None,
                    ),
                ]
            )
            service = PrivateProcurementService(session, config)
            result = await service.qualify_batch(actor="tester", limit=10, force=True)
            assert result["evaluated"] >= 2
            assert result["pursue"] >= 1
            assert result["skip"] >= 1

            session.expire_all()
            rows = list(
                (
                    await session.execute(
                        select(PrivateOpportunity).where(PrivateOpportunity.source_domain == domain)
                    )
                )
                .scalars()
                .all()
            )
            strong = next(row for row in rows if row.source_url.endswith("/strong"))
            weak = next(row for row in rows if row.source_url.endswith("/weak"))
            assert strong.qualification_score is not None
            assert strong.qualification_score >= 7
            assert strong.fit_verdict is PrivateFitVerdict.PURSUE
            assert strong.fit_reasons
            assert strong.qualification_summary
            assert strong.qualification_json is not None
            assert strong.qualification_json["fingerprint"]
            assert strong.qualification_profile_version is not None
            assert strong.qualified_at is not None
            assert weak.fit_verdict is PrivateFitVerdict.SKIP
            assert weak.risk_flags

            pursue = await repository.list_opportunities(
                PrivateOpportunityFilter(fit_verdicts=("pursue",), min_score=7),
                sort_by="qualification_score",
                limit=50,
            )
            assert any(row.id == strong.id for row in pursue)
            assert all(row.id != weak.id for row in pursue)

            summary = await repository.summary()
            assert summary["pursue"] >= 1
            assert summary["skip"] >= 1
            assert summary["average_score"] is not None

            # A second evaluation without force is a cheap no-op.
            cached = await service.qualify_batch(actor="tester", limit=10)
            assert cached["evaluated"] == 0
            assert cached["skipped"] >= 2

            single = await service.qualify_opportunity(strong.id, actor="tester")
            assert single["qualification_score"] == strong.qualification_score
            assert single["fit_verdict"] == "pursue"
    finally:
        async with factory() as session:
            await session.execute(
                delete(PrivateOpportunity).where(PrivateOpportunity.source_domain == domain)
            )
            await session.commit()
        await dispose_engine()
