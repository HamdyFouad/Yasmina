"""Live PostgreSQL tests for private opportunity persistence and filters."""

from __future__ import annotations

import os
from datetime import UTC, date, datetime
from decimal import Decimal
from uuid import UUID

import pytest
from sqlalchemy import delete, func, select

from src.config import Settings
from src.db import dispose_engine, get_session_factory
from src.models.enums import PrivateCompanyType, PrivateOpportunityStatus, PrivateRecordType
from src.models.orm import AuditLog, Customer, PrivateOpportunity, PrivateSource, Supplier
from src.repositories.private_purchase_repository import (
    PrivateOpportunityFilter,
    PrivateOpportunityInput,
    PrivateOpportunityRepository,
)
from src.repositories.private_source_repository import PrivateSourceRepository
from src.services.private_procurement import (
    PrivateFetchedPage,
    PrivateProcurementService,
)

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
        jwt_secret_key="private-purchases-jwt-secret-32b",
        api_admin_password="test-admin-password",
    )


def record(suffix: str, *, url: str, title: str) -> PrivateOpportunityInput:
    return PrivateOpportunityInput(
        record_type=PrivateRecordType.PRIVATE_RFP,
        source_domain=f"private-{suffix}.example",
        source_url=url,
        source_label=f"private-{suffix}.example",
        company_name=f"Private Buyer {suffix}",
        company_type=PrivateCompanyType.PRIVATE_ENTERPRISE,
        title=title,
        description="Private-sector hygiene RFP",
        city="München",
        postal_code="80331",
        bundesland="Bayern",
        contact_email=f"buyer-{suffix}@example.test",
        cpv_categories=("waste_bags",),
        cpv_codes=("19640000",),
        matched_keywords=("müllsäcke",),
        deadline_date=date(2026, 6, 30),
        estimated_volume_net=Decimal("125000.00"),
        raw_metadata={"test": True},
    )


async def test_private_upsert_preserves_workflow_and_dedupes_company_domain() -> None:
    suffix = datetime.now(UTC).strftime("%H%M%S%f")
    config = settings()
    factory = get_session_factory(config)
    first_url = f"https://private-{suffix}.example/einkauf/one"
    second_url = f"https://private-{suffix}.example/einkauf/two"
    try:
        async with factory() as session:
            repository = PrivateOpportunityRepository(session)
            inserted, updated = await repository.upsert_many(
                [record(suffix, url=first_url, title="First private RFP")]
            )
            assert (inserted, updated) == (1, 0)

            row = next(
                iter(
                    (
                        await session.execute(
                            select(PrivateOpportunity).where(
                                PrivateOpportunity.source_domain == f"private-{suffix}.example"
                            )
                        )
                    )
                    .scalars()
                    .all()
                )
            )
            row.status = PrivateOpportunityStatus.REVIEWED
            row.outreach_draft_json = {"subject": "Draft", "body": "Body"}
            await session.commit()

            inserted, updated = await repository.upsert_many(
                [record(suffix, url=second_url, title="Updated private RFP")]
            )
            assert (inserted, updated) == (0, 1)
            session.expire_all()
            rows = (
                (
                    await session.execute(
                        select(PrivateOpportunity).where(
                            PrivateOpportunity.source_domain == f"private-{suffix}.example"
                        )
                    )
                )
                .scalars()
                .all()
            )
            assert len(rows) == 1
            stored = rows[0]
            assert stored.source_url == first_url
            assert stored.title == "Updated private RFP"
            assert stored.status is PrivateOpportunityStatus.REVIEWED
            assert stored.outreach_draft_json == {"subject": "Draft", "body": "Body"}

            filters = PrivateOpportunityFilter(
                record_types=(PrivateRecordType.PRIVATE_RFP.value,),
                bundesland="Bayern",
                cpv_prefixes=("1964",),
            )
            assert await repository.count_opportunities(filters) >= 1
            listed = await repository.list_opportunities(filters, limit=10)
            assert any(item.id == stored.id for item in listed)
            summary = await repository.summary()
            assert summary["total"] >= 1
            assert (
                await session.scalar(
                    select(func.count())
                    .select_from(PrivateOpportunity)
                    .where(PrivateOpportunity.source_domain == f"private-{suffix}.example")
                )
                == 1
            )
    finally:
        async with factory() as session:
            await session.execute(
                delete(PrivateOpportunity).where(
                    PrivateOpportunity.source_domain == f"private-{suffix}.example"
                )
            )
            await session.commit()
        await dispose_engine()


async def test_private_promotion_and_draft_persist_without_sending() -> None:
    suffix = datetime.now(UTC).strftime("%H%M%S%f")
    config = settings()
    factory = get_session_factory(config)
    company = f"Private Buyer {suffix}"
    supplier_name = f"Private Supplier {suffix}"
    try:
        async with factory() as session:
            repository = PrivateOpportunityRepository(session)
            buyer = record(suffix, url=f"https://private-{suffix}.example/einkauf", title="RFP")
            supplier = PrivateOpportunityInput(
                record_type=PrivateRecordType.PRIVATE_SUPPLIER,
                source_domain=f"private-supplier-{suffix}.example",
                source_url=f"https://private-supplier-{suffix}.example",
                source_label=f"private-supplier-{suffix}.example",
                company_name=supplier_name,
                company_type=PrivateCompanyType.WHOLESALER,
                contact_email=f"sales-{suffix}@example.test",
                cpv_categories=("cleaning_products",),
                raw_metadata={"test": True},
            )
            await repository.upsert_many([buyer, supplier])
            service = PrivateProcurementService(session, config, repository=repository)

            buyer_row = next(
                iter(
                    (
                        await session.execute(
                            select(PrivateOpportunity).where(
                                PrivateOpportunity.source_domain == buyer.source_domain
                            )
                        )
                    )
                    .scalars()
                    .all()
                )
            )
            supplier_row = next(
                iter(
                    (
                        await session.execute(
                            select(PrivateOpportunity).where(
                                PrivateOpportunity.source_domain == supplier.source_domain
                            )
                        )
                    )
                    .scalars()
                    .all()
                )
            )
            buyer_id = buyer_row.id
            supplier_id = supplier_row.id

            customer_result = await service.promote_customer(buyer_id, actor="tester")
            supplier_result = await service.promote_supplier(supplier_id, actor="tester")
            draft = await service.draft_outreach(buyer_id, language="de_en", actor="tester")
            saved = await service.save_draft(
                buyer_id,
                {
                    "recipient_email": "einkauf@example.test",
                    "subject": draft["subject"],
                    "body": draft["body"],
                    "language": "de",
                },
                actor="tester",
            )

            session.expire_all()
            refreshed = await repository.get(buyer_id)
            assert refreshed is not None
            assert refreshed.linked_customer_id is not None
            assert refreshed.status is PrivateOpportunityStatus.PROMOTED
            assert refreshed.outreach_draft_json is not None
            assert saved["status"] == "pending_review"
            assert customer_result["customer"]["name"] == company
            assert supplier_result["supplier"]["name"] == supplier_name
    finally:
        async with factory() as session:
            await session.execute(
                delete(PrivateOpportunity).where(PrivateOpportunity.company_name == company)
            )
            await session.execute(
                delete(PrivateOpportunity).where(PrivateOpportunity.company_name == supplier_name)
            )
            await session.execute(delete(Customer).where(Customer.name == company))
            await session.execute(delete(Supplier).where(Supplier.name == supplier_name))
            await session.commit()
        await dispose_engine()


async def test_private_csv_import_is_idempotent_and_preserves_workflow() -> None:
    suffix = datetime.now(UTC).strftime("%H%M%S%f")
    config = settings()
    factory = get_session_factory(config)
    domain = f"import-{suffix}.example"
    supplier_domain = f"supplier-import-{suffix}.example"
    buyer_name = f"Import Buyer {suffix}"
    supplier_name = f"Import Supplier {suffix}"
    data = (
        b"\xef\xbb\xbf"
        + (
            "record_type,company_name,company_type,source_url,title,description,"
            "cpv_categories,cpv_codes,matched_keywords,street,postal_code,city,"
            "bundesland,country,contact_email,contact_phone,website\n"
            f"corporate_buyer_portal,{buyer_name},b2b_marketplace,https://{domain}/einkauf,"
            "Lieferantenportal,Beschreibung fuer Hygiene,"
            "waste_bags|cleaning_reinigung,,Einkauf,"
            "Musterstr 1,10115,Berlin,,DE,buyer@example.test,+49 30 123456,"
            f"https://{domain}\n"
            f"private_supplier,{supplier_name},wholesaler,https://{supplier_domain}/,"
            "Grosshandel,Beschreibung fuer PSA,ppe_safety,,PSA,"
            "Musterstr 2,20095,Hamburg,,DE,sales@example.test,,"
            f"https://{supplier_domain}\n"
        ).encode()
    )
    try:
        async with factory() as session:
            service = PrivateProcurementService(session, config)
            first = await service.import_csv(data, filename="leads.csv", actor="tester")
            assert first["rows"] == 2
            assert first["stored"] == 2
            assert first["imported"] == 2
            assert first["updated"] == 0
            assert first["skipped"] == 0
            assert first["record_types"] == {
                "corporate_buyer_portal": 1,
                "private_supplier": 1,
            }
            assert first["cpv_categories"] == [
                "cleaning_reinigung",
                "ppe_safety",
                "waste_bags",
            ]

            stored = (
                (
                    await session.execute(
                        select(PrivateOpportunity).where(PrivateOpportunity.source_domain == domain)
                    )
                )
                .scalars()
                .one()
            )
            stored.status = PrivateOpportunityStatus.REVIEWED
            await session.commit()
            opportunity_id = stored.id

            second = await service.import_csv(data, filename="leads.csv", actor="tester")
            assert second["imported"] == 0
            assert second["updated"] == 2

            session.expire_all()
            refreshed = await session.get(PrivateOpportunity, opportunity_id)
            assert refreshed is not None
            assert refreshed.status is PrivateOpportunityStatus.REVIEWED
            assert refreshed.company_type is PrivateCompanyType.B2B_MARKETPLACE
            assert refreshed.contact_phone == "+49 30 123456"
            assert refreshed.cpv_codes[:3] == ["19640000-4", "19641000-1", "19642000-8"]
            assert refreshed.matched_keywords == ["Einkauf"]
            assert refreshed.raw_metadata["import"]["row"] == 2

            filters = PrivateOpportunityFilter(cpv_prefixes=("19640000",))
            matching = await PrivateOpportunityRepository(session).list_opportunities(filters, limit=10)
            assert opportunity_id in {row.id for row in matching}

            search_filter = PrivateOpportunityFilter(search="Lieferantenportal")
            searched = await PrivateOpportunityRepository(session).list_opportunities(search_filter, limit=10)
            assert opportunity_id in {row.id for row in searched}

            events = (
                await session.execute(
                    select(func.count())
                    .select_from(AuditLog)
                    .where(AuditLog.event_type == "PRIVATE_OPPORTUNITIES_IMPORTED")
                )
            ).scalar_one()
            assert events >= 2
    finally:
        async with factory() as session:
            await session.execute(
                delete(PrivateOpportunity).where(
                    PrivateOpportunity.source_domain.in_([domain, supplier_domain])
                )
            )
            await session.commit()
        await dispose_engine()


class _PageFetcher:
    """Deterministic stand-in for the robots-aware web fetcher."""

    def __init__(self, pages: dict[str, PrivateFetchedPage]) -> None:
        self.pages = pages
        self.fetched: list[str] = []

    async def search(self, *args: object, **kwargs: object) -> list[object]:
        return []

    async def fetch(self, url: str) -> PrivateFetchedPage:
        self.fetched.append(url)
        return self.pages[url]


def _page(url: str, title: str, body: str, *, html: str | None = None) -> PrivateFetchedPage:
    return PrivateFetchedPage(
        url=url,
        final_url=url,
        title=title,
        text=body,
        html=html or f"<html><body><p>{body}</p></body></html>",
        status_code=200,
    )


async def test_private_sources_persist_fetch_and_delete_without_data_loss() -> None:
    suffix = datetime.now(UTC).strftime("%H%M%S%f")
    config = settings()
    factory = get_session_factory(config)
    domain = f"custom-source-{suffix}.example"
    source_url = f"https://{domain}/"
    child_url = f"https://{domain}/rfq/reinigung-2026"
    pages = {
        source_url: _page(
            source_url,
            "Lieferantenportal",
            "Lieferantenportal des Unternehmens mit Ausschreibungen und RFQs.",
            html=(
                "<html><body><p>Lieferantenportal mit Ausschreibungen.</p>"
                '<a href="/rfq/reinigung-2026">Ausschreibung Reinigung 2026</a>'
                "</body></html>"
            ),
        ),
        child_url: _page(
            child_url,
            "Ausschreibung Reinigung 2026",
            "Ausschreibung Reinigungsmittel und Müllsäcke. Abgabefrist: 15.03.2026. "
            "Lieferung an Musterstraße 12, 80331 München. CPV 19640000.",
        ),
    }
    try:
        async with factory() as session:
            service = PrivateProcurementService(
                session,
                config,
                source=_PageFetcher(pages),
                sources=PrivateSourceRepository(session),
            )
            created = await service.add_source(
                url=source_url,
                record_type="corporate_buyer_portal",
                name="Custom Buyer",
                cpv_categories=["waste_bags"],
                bundesland="Bayern",
                notes="Test portal",
                actor="tester",
            )
            source_id = UUID(created["id"])
            assert created["cpv_categories"] == ["waste_bags"]
            assert created["cpv_codes"] == []

            first = await service.fetch_sources(actor="tester")
            assert first["count"] == 1
            assert first["inserted"] == 2
            assert first["updated"] == 0
            assert first["sources"][0]["status"] == "ok"

            session.expire_all()
            rows = (
                (
                    await session.execute(
                        select(PrivateOpportunity).where(PrivateOpportunity.source_domain == domain)
                    )
                )
                .scalars()
                .all()
            )
            assert len(rows) == 2
            assert {row.source_url for row in rows} == {source_url, child_url}
            assert all(str(row.private_source_id) == str(source_id) for row in rows)
            rfq = next(row for row in rows if row.source_url == child_url)
            assert rfq.deadline_date == date(2026, 3, 15)
            assert rfq.bundesland == "Bayern"
            assert rfq.company_name == "Custom Buyer"
            assert rfq.private_source_id == source_id

            listing = await service.list_sources()
            assert listing["count"] == 1
            assert listing["enabled"] == 1
            assert listing["sources"][0]["opportunity_count"] == 2
            assert listing["sources"][0]["status"] == "ok"

            second = await service.fetch_sources(actor="tester")
            assert second["inserted"] == 0
            assert second["updated"] == 2

            before = await session.scalar(
                select(func.count())
                .select_from(PrivateOpportunity)
                .where(PrivateOpportunity.source_domain == domain)
            )
            matching = PrivateOpportunityFilter(cpv_prefixes=("1964",))
            assert await PrivateOpportunityRepository(session).list_opportunities(matching, limit=10)
            unrelated = PrivateOpportunityFilter(cpv_prefixes=("9091",))
            await PrivateOpportunityRepository(session).list_opportunities(unrelated, limit=10)
            after = await session.scalar(
                select(func.count())
                .select_from(PrivateOpportunity)
                .where(PrivateOpportunity.source_domain == domain)
            )
            assert before == after == 2

            disabled = await service.set_source_enabled(source_id, False, actor="tester")
            assert disabled["enabled"] is False
            skipped = await service.fetch_sources(actor="tester")
            assert skipped["count"] == 0

            deleted = await service.delete_source(source_id, actor="tester")
            assert deleted["deleted"] is True
            session.expire_all()
            remaining = (
                (
                    await session.execute(
                        select(PrivateOpportunity).where(PrivateOpportunity.source_domain == domain)
                    )
                )
                .scalars()
                .all()
            )
            assert len(remaining) == 2
            assert all(row.private_source_id is None for row in remaining)
    finally:
        async with factory() as session:
            await session.execute(
                delete(PrivateOpportunity).where(PrivateOpportunity.source_domain == domain)
            )
            await session.execute(delete(PrivateSource).where(PrivateSource.source_domain == domain))
            await session.commit()
        await dispose_engine()
