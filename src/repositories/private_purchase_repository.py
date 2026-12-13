"""Persistence and query helpers for private-sector purchase opportunities."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field, replace
from datetime import date
from decimal import Decimal
from typing import Any
from uuid import UUID

from sqlalchemy import Select, Text, cast, exists, false, func, or_, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from src.models.enums import (
    PrivateCompanyType,
    PrivateOpportunityStatus,
    PrivateRecordType,
)
from src.models.orm import PrivateOpportunity

__all__ = [
    "PrivateOpportunityFilter",
    "PrivateOpportunityInput",
    "PrivateOpportunityRepository",
]


@dataclass(frozen=True, slots=True)
class PrivateOpportunityInput:
    """One normalized private-sector lead ready for an idempotent upsert."""

    record_type: PrivateRecordType
    source_domain: str
    source_url: str
    company_name: str
    company_type: PrivateCompanyType = PrivateCompanyType.OTHER
    source_label: str | None = None
    title: str | None = None
    description: str | None = None
    street: str | None = None
    postal_code: str | None = None
    city: str | None = None
    bundesland: str | None = None
    country: str = "DE"
    contact_email: str | None = None
    contact_phone: str | None = None
    website: str | None = None
    portal_registration_url: str | None = None
    cpv_categories: tuple[str, ...] = ()
    cpv_codes: tuple[str, ...] = ()
    matched_keywords: tuple[str, ...] = ()
    deadline_date: date | None = None
    estimated_volume_net: Decimal | None = None
    currency: str = "EUR"
    raw_metadata: dict[str, Any] = field(default_factory=dict)
    private_source_id: UUID | None = None


@dataclass(frozen=True, slots=True)
class PrivateOpportunityFilter:
    record_types: tuple[str, ...] = ()
    bundesland: str | None = None
    status: str | None = None
    search: str | None = None
    cpv_prefixes: tuple[str, ...] | None = None
    fit_verdicts: tuple[str, ...] = ()
    min_score: int | None = None
    max_score: int | None = None


_SORT_COLUMNS = {
    "discovered_at": PrivateOpportunity.discovered_at,
    "updated_at": PrivateOpportunity.updated_at,
    "deadline_date": PrivateOpportunity.deadline_date,
    "company_name": PrivateOpportunity.company_name,
    "estimated_volume_net": PrivateOpportunity.estimated_volume_net,
    "bundesland": PrivateOpportunity.bundesland,
    "qualification_score": PrivateOpportunity.qualification_score,
}


def _cpv_condition(
    column: Any,
    values: Sequence[str],
) -> Any:
    cleaned = [value for value in values if value]
    if not cleaned:
        return false()
    element = func.jsonb_array_elements_text(column).table_valued("value").alias("private_cpv_filter")
    digits = func.regexp_replace(element.c.value, "[^0-9]", "", "g")
    # Stored codes may carry the CPV check digit (``19640000-4``); compare the
    # eight-digit base so category prefixes and exact codes both match.
    base = func.left(digits, 8)
    matches = or_(*(base.like(f"{prefix}%") for prefix in cleaned))
    return exists(select(1).select_from(element).where(matches).correlate(PrivateOpportunity))


def _conditions(filters: PrivateOpportunityFilter) -> list[Any]:
    conditions: list[Any] = []
    if filters.record_types:
        conditions.append(PrivateOpportunity.record_type.in_(list(filters.record_types)))
    if filters.bundesland:
        conditions.append(PrivateOpportunity.bundesland == filters.bundesland)
    if filters.status:
        conditions.append(PrivateOpportunity.status == filters.status)
    if filters.fit_verdicts:
        conditions.append(PrivateOpportunity.fit_verdict.in_(list(filters.fit_verdicts)))
    if filters.min_score is not None:
        conditions.append(PrivateOpportunity.qualification_score >= filters.min_score)
    if filters.max_score is not None:
        conditions.append(PrivateOpportunity.qualification_score <= filters.max_score)
    if filters.cpv_prefixes is not None:
        conditions.append(_cpv_condition(PrivateOpportunity.cpv_codes, filters.cpv_prefixes))
    if filters.search:
        pattern = f"%{filters.search.strip()}%"
        conditions.append(
            or_(
                PrivateOpportunity.company_name.ilike(pattern),
                PrivateOpportunity.title.ilike(pattern),
                PrivateOpportunity.description.ilike(pattern),
                PrivateOpportunity.city.ilike(pattern),
                PrivateOpportunity.bundesland.ilike(pattern),
                cast(PrivateOpportunity.cpv_codes, Text).ilike(pattern),
                cast(PrivateOpportunity.matched_keywords, Text).ilike(pattern),
            )
        )
    return conditions


def _values(record: PrivateOpportunityInput) -> dict[str, Any]:
    return {
        "record_type": record.record_type.value,
        "source_domain": record.source_domain,
        "source_url": record.source_url,
        "source_label": record.source_label,
        "company_name": record.company_name,
        "company_type": record.company_type.value,
        "title": record.title,
        "description": record.description,
        "street": record.street,
        "postal_code": record.postal_code,
        "city": record.city,
        "bundesland": record.bundesland,
        "country": record.country or "DE",
        "contact_email": record.contact_email,
        "contact_phone": record.contact_phone,
        "website": record.website,
        "portal_registration_url": record.portal_registration_url,
        "cpv_categories": list(record.cpv_categories),
        "cpv_codes": list(record.cpv_codes),
        "matched_keywords": list(record.matched_keywords),
        "deadline_date": record.deadline_date,
        "estimated_volume_net": record.estimated_volume_net,
        "currency": record.currency or "EUR",
        "raw_metadata": record.raw_metadata,
        "private_source_id": record.private_source_id,
    }


# Preserve user-owned workflow fields (status, links, drafts) across discoveries.
_UPSERT_UPDATE_COLUMNS = (
    "source_domain",
    "source_label",
    "company_name",
    "company_type",
    "title",
    "description",
    "street",
    "postal_code",
    "city",
    "bundesland",
    "country",
    "contact_email",
    "contact_phone",
    "website",
    "portal_registration_url",
    "cpv_categories",
    "cpv_codes",
    "matched_keywords",
    "deadline_date",
    "estimated_volume_net",
    "currency",
    "raw_metadata",
)
_UPSERT_BATCH_SIZE = 300


class PrivateOpportunityRepository:
    """Query and upsert private leads without deleting prior discoveries."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def upsert_many(self, records: Sequence[PrivateOpportunityInput]) -> tuple[int, int]:
        if not records:
            return 0, 0
        # A company/domain/type is one durable lead even if search results use
        # different deep links; reuse the first stored source_url. Custom
        # sources are exempt: each of their pages is a distinct opportunity
        # (an RFQ listing legitimately holds many URLs for one buyer).
        domains = {
            record.source_domain
            for record in records
            if record.source_domain and record.private_source_id is None
        }
        canonical: dict[tuple[str, str, str], str] = {}
        if domains:
            existing_rows = (
                await self.session.execute(
                    select(
                        PrivateOpportunity.source_domain,
                        PrivateOpportunity.company_name,
                        PrivateOpportunity.record_type,
                        PrivateOpportunity.source_url,
                    ).where(PrivateOpportunity.source_domain.in_(domains))
                )
            ).all()
            for domain, company_name, record_type, source_url in existing_rows:
                canonical[
                    (
                        str(domain).lower(),
                        str(company_name).casefold(),
                        str(getattr(record_type, "value", record_type)),
                    )
                ] = str(source_url)
        canonicalized = [
            record
            if record.private_source_id is not None
            else replace(
                record,
                source_url=canonical.get(
                    (
                        record.source_domain.lower(),
                        record.company_name.casefold(),
                        record.record_type.value,
                    ),
                    record.source_url,
                ),
            )
            for record in records
        ]
        deduped: dict[str, PrivateOpportunityInput] = {}
        for record in canonicalized:
            deduped[record.source_url] = record
        urls = list(deduped)
        existing = set(
            (
                await self.session.execute(
                    select(PrivateOpportunity.source_url).where(PrivateOpportunity.source_url.in_(urls))
                )
            )
            .scalars()
            .all()
        )
        rows = [_values(record) for record in deduped.values()]
        inserted = sum(1 for url in urls if url not in existing)
        for start in range(0, len(rows), _UPSERT_BATCH_SIZE):
            statement = pg_insert(PrivateOpportunity).values(rows[start : start + _UPSERT_BATCH_SIZE])
            updates = {column: getattr(statement.excluded, column) for column in _UPSERT_UPDATE_COLUMNS}
            updates["updated_at"] = func.now()
            # Keep an existing source link when a later search/import has none.
            updates["private_source_id"] = func.coalesce(
                statement.excluded.private_source_id,
                PrivateOpportunity.private_source_id,
            )
            statement = statement.on_conflict_do_update(
                constraint="uq_private_opportunities_source_url",
                set_=updates,
            )
            await self.session.execute(statement)
        await self.session.commit()
        return inserted, len(rows) - inserted

    def _statement(self, filters: PrivateOpportunityFilter) -> Select[Any]:
        statement = select(PrivateOpportunity)
        conditions = _conditions(filters)
        if conditions:
            statement = statement.where(*conditions)
        return statement

    async def list_opportunities(
        self,
        filters: PrivateOpportunityFilter,
        *,
        sort_by: str = "discovered_at",
        sort_dir: str = "desc",
        limit: int = 100,
        offset: int = 0,
    ) -> list[PrivateOpportunity]:
        column = _SORT_COLUMNS.get(sort_by, PrivateOpportunity.discovered_at)
        ordering = column.desc() if sort_dir.lower() != "asc" else column.asc()
        ordering = (
            ordering.nulls_last()
            if sort_by in {"deadline_date", "estimated_volume_net", "qualification_score"}
            else ordering
        )
        statement = (
            self._statement(filters)
            .order_by(ordering, PrivateOpportunity.id)
            .limit(max(0, limit))
            .offset(max(0, offset))
        )
        return list((await self.session.execute(statement)).scalars().all())

    async def count_opportunities(self, filters: PrivateOpportunityFilter) -> int:
        statement = select(func.count()).select_from(PrivateOpportunity)
        conditions = _conditions(filters)
        if conditions:
            statement = statement.where(*conditions)
        return int((await self.session.execute(statement)).scalar_one())

    async def all_opportunities(
        self,
        filters: PrivateOpportunityFilter,
        *,
        limit: int = 1_000_000,
    ) -> list[PrivateOpportunity]:
        return list((await self.session.execute(self._statement(filters).limit(limit))).scalars().all())

    async def summary(self) -> dict[str, Any]:
        total = int(
            (await self.session.execute(select(func.count()).select_from(PrivateOpportunity))).scalar_one()
        )
        type_rows = (
            await self.session.execute(
                select(PrivateOpportunity.record_type, func.count())
                .group_by(PrivateOpportunity.record_type)
                .order_by(func.count().desc())
            )
        ).all()
        state_rows = (
            await self.session.execute(
                select(PrivateOpportunity.bundesland, func.count())
                .where(PrivateOpportunity.bundesland.is_not(None))
                .group_by(PrivateOpportunity.bundesland)
                .order_by(func.count().desc(), PrivateOpportunity.bundesland)
                .limit(5)
            )
        ).all()
        counts = {str(record_type): int(count) for record_type, count in type_rows}
        verdict_rows = (
            await self.session.execute(
                select(PrivateOpportunity.fit_verdict, func.count())
                .where(PrivateOpportunity.fit_verdict.is_not(None))
                .group_by(PrivateOpportunity.fit_verdict)
            )
        ).all()
        verdicts = {str(verdict.value): int(count) for verdict, count in verdict_rows if verdict is not None}
        average_score = (
            await self.session.execute(
                select(func.avg(PrivateOpportunity.qualification_score)).where(
                    PrivateOpportunity.qualification_score.is_not(None)
                )
            )
        ).scalar_one()
        return {
            "total": total,
            "private_rfp": counts.get(PrivateRecordType.PRIVATE_RFP.value, 0),
            "corporate_buyer_portal": counts.get(PrivateRecordType.CORPORATE_BUYER_PORTAL.value, 0),
            "private_supplier": counts.get(PrivateRecordType.PRIVATE_SUPPLIER.value, 0),
            "buyer_portals": counts.get(PrivateRecordType.PRIVATE_RFP.value, 0)
            + counts.get(PrivateRecordType.CORPORATE_BUYER_PORTAL.value, 0),
            "pursue": verdicts.get("pursue", 0),
            "review": verdicts.get("review", 0),
            "skip": verdicts.get("skip", 0),
            "unqualified": total - sum(verdicts.values()),
            "average_score": round(float(average_score), 1) if average_score is not None else None,
            "top_bundeslaender": [
                {"bundesland": str(state), "count": int(count)}
                for state, count in state_rows
                if state is not None
            ],
        }

    async def get(self, opportunity_id: UUID) -> PrivateOpportunity | None:
        return await self.session.get(PrivateOpportunity, opportunity_id)

    async def save_outreach_draft(
        self,
        opportunity_id: UUID,
        draft: dict[str, Any],
    ) -> PrivateOpportunity | None:
        row = await self.session.get(PrivateOpportunity, opportunity_id)
        if row is None:
            return None
        row.outreach_draft_json = draft
        await self.session.commit()
        await self.session.refresh(row)
        return row

    async def link_customer(self, opportunity_id: UUID, customer_id: UUID) -> None:
        row = await self.session.get(PrivateOpportunity, opportunity_id)
        if row is not None:
            row.linked_customer_id = customer_id
            row.status = PrivateOpportunityStatus.PROMOTED
            await self.session.commit()

    async def link_supplier(self, opportunity_id: UUID, supplier_id: UUID) -> None:
        row = await self.session.get(PrivateOpportunity, opportunity_id)
        if row is not None:
            row.linked_supplier_id = supplier_id
            row.status = PrivateOpportunityStatus.PROMOTED
            await self.session.commit()

    async def link_tender(self, opportunity_id: UUID, tender_id: UUID) -> PrivateOpportunity | None:
        row = await self.session.get(PrivateOpportunity, opportunity_id)
        if row is None:
            return None
        row.linked_tender_id = tender_id
        row.status = PrivateOpportunityStatus.PROMOTED
        await self.session.commit()
        await self.session.refresh(row)
        return row

    async def set_status(
        self,
        opportunity_id: UUID,
        status: PrivateOpportunityStatus,
    ) -> PrivateOpportunity | None:
        row = await self.session.get(PrivateOpportunity, opportunity_id)
        if row is None:
            return None
        row.status = status
        await self.session.commit()
        await self.session.refresh(row)
        return row
