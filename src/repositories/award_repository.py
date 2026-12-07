"""Persistence and query helpers for official awarded contract notices."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from typing import Any
from uuid import UUID

from sqlalchemy import Select, Text, cast, exists, false, func, or_, select, text
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from src.models.enums import AwardSourcePortal
from src.models.orm import AwardedContract

__all__ = ["AwardRecord", "AwardRepository", "AwardFilter"]


@dataclass(frozen=True, slots=True)
class AwardRecord:
    """One normalized award notice ready for an idempotent upsert."""

    source_portal: AwardSourcePortal
    source_notice_id: str
    winner_name: str
    winner_normalized_key: str
    title: str | None = None
    tender_reference: str | None = None
    description: str | None = None
    winner_street: str | None = None
    winner_postal_code: str | None = None
    winner_city: str | None = None
    winner_bundesland: str | None = None
    winner_country: str = "DE"
    winner_website: str | None = None
    winner_email: str | None = None
    winner_phone: str | None = None
    contracting_authority: str | None = None
    authority_city: str | None = None
    authority_bundesland: str | None = None
    cpv_codes: tuple[str, ...] = ()
    category_label: str | None = None
    award_date: date | None = None
    award_year: int | None = None
    awarded_value_net: Decimal | None = None
    currency: str = "EUR"
    notice_url: str | None = None
    raw_payload: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class AwardFilter:
    year: int | None = None
    bundesland: str | None = None
    search: str | None = None
    cpv_prefixes: tuple[str, ...] | None = None


_SORT_COLUMNS = {
    "award_date": AwardedContract.award_date,
    "awarded_value_net": AwardedContract.awarded_value_net,
    "winner_name": AwardedContract.winner_name,
    "winner_bundesland": AwardedContract.winner_bundesland,
    "title": AwardedContract.title,
}


def _cpv_condition(prefixes: Sequence[str]) -> Any:
    """Match stored award CPV arrays by exact eight-digit base or family prefix."""

    cleaned = [prefix for prefix in prefixes if prefix]
    if not cleaned:
        return false()
    element = (
        func.jsonb_array_elements_text(AwardedContract.cpv_codes)
        .table_valued("value")
        .alias("award_cpv_filter")
    )
    digits = func.regexp_replace(element.c.value, "[^0-9]", "", "g")
    matches = or_(*(digits.like(f"{prefix}%") for prefix in cleaned))
    return exists(select(1).select_from(element).where(matches).correlate(AwardedContract))


def _conditions(filters: AwardFilter) -> list[Any]:
    conditions: list[Any] = []
    if filters.year is not None:
        conditions.append(AwardedContract.award_year == filters.year)
    if filters.bundesland:
        conditions.append(AwardedContract.winner_bundesland == filters.bundesland)
    if filters.cpv_prefixes is not None:
        conditions.append(_cpv_condition(filters.cpv_prefixes))
    if filters.search:
        pattern = f"%{filters.search.strip()}%"
        conditions.append(
            or_(
                AwardedContract.winner_name.ilike(pattern),
                AwardedContract.title.ilike(pattern),
                AwardedContract.contracting_authority.ilike(pattern),
                cast(AwardedContract.cpv_codes, Text).ilike(pattern),
                AwardedContract.category_label.ilike(pattern),
            )
        )
    return conditions


def _values(record: AwardRecord) -> dict[str, Any]:
    return {
        "source_portal": record.source_portal,
        "source_notice_id": record.source_notice_id,
        "tender_reference": record.tender_reference,
        "title": record.title,
        "description": record.description,
        "winner_name": record.winner_name,
        "winner_normalized_key": record.winner_normalized_key,
        "winner_street": record.winner_street,
        "winner_postal_code": record.winner_postal_code,
        "winner_city": record.winner_city,
        "winner_bundesland": record.winner_bundesland,
        "winner_country": record.winner_country or "DE",
        "winner_website": record.winner_website,
        "winner_email": record.winner_email,
        "winner_phone": record.winner_phone,
        "contracting_authority": record.contracting_authority,
        "authority_city": record.authority_city,
        "authority_bundesland": record.authority_bundesland,
        "cpv_codes": list(record.cpv_codes),
        "category_label": record.category_label,
        "award_date": record.award_date,
        "award_year": record.award_year,
        "awarded_value_net": record.awarded_value_net,
        "currency": record.currency or "EUR",
        "notice_url": record.notice_url,
        "raw_payload": record.raw_payload,
    }


_UPSERT_BATCH_SIZE = 500
_UPSERT_UPDATE_COLUMNS = (
    "tender_reference",
    "title",
    "description",
    "winner_name",
    "winner_normalized_key",
    "winner_street",
    "winner_postal_code",
    "winner_city",
    "winner_bundesland",
    "winner_country",
    "winner_website",
    "winner_email",
    "winner_phone",
    "contracting_authority",
    "authority_city",
    "authority_bundesland",
    "cpv_codes",
    "category_label",
    "award_date",
    "award_year",
    "awarded_value_net",
    "currency",
    "notice_url",
    "raw_payload",
)


class AwardRepository:
    """Query and upsert awarded contracts with idempotent notice keys."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def upsert_many(self, records: Sequence[AwardRecord]) -> tuple[int, int]:
        if not records:
            return 0, 0
        keys = [(record.source_portal, record.source_notice_id) for record in records]
        existing = set(
            (
                await self.session.execute(
                    select(AwardedContract.source_portal, AwardedContract.source_notice_id).where(
                        AwardedContract.source_portal.in_([key[0] for key in keys]),
                        AwardedContract.source_notice_id.in_([key[1] for key in keys]),
                    )
                )
            ).all()
        )
        inserted = sum(1 for key in keys if key not in existing)
        rows = [_values(record) for record in records]
        # asyncpg rejects statements with more than 32,767 bind parameters.
        # Each award row has 26 columns, so upsert in bounded chunks.
        for start in range(0, len(rows), _UPSERT_BATCH_SIZE):
            statement = pg_insert(AwardedContract).values(rows[start : start + _UPSERT_BATCH_SIZE])
            updates = {column: getattr(statement.excluded, column) for column in _UPSERT_UPDATE_COLUMNS}
            updates["updated_at"] = func.now()
            statement = statement.on_conflict_do_update(
                constraint="uq_awarded_contracts_portal_notice",
                set_=updates,
            )
            await self.session.execute(statement)
        await self.session.commit()
        return inserted, len(records) - inserted

    def _statement(self, filters: AwardFilter) -> Select[Any]:
        statement = select(AwardedContract)
        conditions = _conditions(filters)
        if conditions:
            statement = statement.where(*conditions)
        return statement

    async def list_awards(
        self,
        filters: AwardFilter,
        *,
        sort_by: str = "award_date",
        sort_dir: str = "desc",
        limit: int = 100,
        offset: int = 0,
    ) -> list[AwardedContract]:
        column = _SORT_COLUMNS.get(sort_by, AwardedContract.award_date)
        ordering = column.desc() if sort_dir.lower() != "asc" else column.asc()
        if sort_by in {"award_date", "awarded_value_net"}:
            ordering = ordering.nulls_last()
        statement = (
            self._statement(filters)
            .order_by(ordering, AwardedContract.id)
            .limit(max(0, limit))
            .offset(max(0, offset))
        )
        return list((await self.session.execute(statement)).scalars().all())

    async def count_awards(self, filters: AwardFilter) -> int:
        statement = select(func.count()).select_from(AwardedContract)
        conditions = _conditions(filters)
        if conditions:
            statement = statement.where(*conditions)
        return int((await self.session.execute(statement)).scalar_one())

    async def all_awards(self, filters: AwardFilter, *, limit: int = 1_000_000) -> list[AwardedContract]:
        statement = self._statement(filters).limit(limit)
        return list((await self.session.execute(statement)).scalars().all())

    async def rows_for_winner_keys(self, keys: Sequence[str]) -> list[AwardedContract]:
        if not keys:
            return []
        statement = select(AwardedContract).where(AwardedContract.winner_normalized_key.in_(list(keys)))
        return list((await self.session.execute(statement)).scalars().all())

    async def distinct_years(self) -> list[int]:
        statement = (
            select(AwardedContract.award_year)
            .where(AwardedContract.award_year.is_not(None))
            .distinct()
            .order_by(AwardedContract.award_year.desc())
        )
        return [
            int(year) for year in (await self.session.execute(statement)).scalars().all() if year is not None
        ]

    async def get(self, award_id: UUID) -> AwardedContract | None:
        return await self.session.get(AwardedContract, award_id)

    async def save_outreach_draft(self, award_id: UUID, draft: dict[str, Any]) -> AwardedContract | None:
        row = await self.session.get(AwardedContract, award_id)
        if row is None:
            return None
        row.outreach_draft_json = draft
        await self.session.commit()
        await self.session.refresh(row)
        return row

    async def link_supplier(self, award_id: UUID, supplier_id: UUID) -> None:
        row = await self.session.get(AwardedContract, award_id)
        if row is not None:
            row.linked_supplier_id = supplier_id
            await self.session.commit()

    async def link_supplier_for_winner(self, winner_key: str, supplier_id: UUID) -> int:
        statement = select(AwardedContract).where(AwardedContract.winner_normalized_key == winner_key)
        rows = list((await self.session.execute(statement)).scalars().all())
        for row in rows:
            row.linked_supplier_id = supplier_id
        if rows:
            await self.session.commit()
        return len(rows)

    async def count_awards_for_winner(self, winner_key: str) -> int:
        statement = (
            select(func.count())
            .select_from(AwardedContract)
            .where(AwardedContract.winner_normalized_key == winner_key)
        )
        return int((await self.session.execute(statement)).scalar_one())

    async def award_links(self) -> list[tuple[str, UUID, int]]:
        """Return ``(winner_key, supplier_id, count)`` for already-promoted winners."""

        statement = (
            select(
                AwardedContract.winner_normalized_key,
                AwardedContract.linked_supplier_id,
                func.count(),
            )
            .where(AwardedContract.linked_supplier_id.is_not(None))
            .group_by(AwardedContract.winner_normalized_key, AwardedContract.linked_supplier_id)
        )
        rows = (await self.session.execute(statement)).all()
        return [
            (str(key), supplier_id, int(count)) for key, supplier_id, count in rows if supplier_id is not None
        ]

    async def database_now(self) -> str:
        return str((await self.session.execute(text("SELECT now()"))).scalar_one())
