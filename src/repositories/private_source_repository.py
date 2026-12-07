"""Persistence helpers for operator-added private-sector source URLs."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from src.models.enums import PrivateRecordType
from src.models.orm import PrivateOpportunity, PrivateSource

__all__ = [
    "PrivateSourceConflict",
    "PrivateSourceInput",
    "PrivateSourceRepository",
]


class PrivateSourceConflict(ValueError):
    """The custom source URL is already registered."""


@dataclass(frozen=True, slots=True)
class PrivateSourceInput:
    """One validated custom private source ready to be stored."""

    name: str
    url: str
    source_domain: str
    record_type: PrivateRecordType
    cpv_categories: tuple[str, ...] = ()
    cpv_codes: tuple[str, ...] = ()
    bundesland: str | None = None
    notes: str | None = None
    created_by: str | None = None


class PrivateSourceRepository:
    """CRUD plus per-run bookkeeping for ``private_sources`` rows."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def list_sources(self, *, enabled_only: bool = False) -> list[PrivateSource]:
        statement = select(PrivateSource).order_by(PrivateSource.created_at.asc(), PrivateSource.id.asc())
        if enabled_only:
            statement = statement.where(PrivateSource.enabled.is_(True))
        return list((await self.session.execute(statement)).scalars().all())

    async def get(self, source_id: UUID) -> PrivateSource | None:
        return await self.session.get(PrivateSource, source_id)

    async def get_by_url(self, url: str) -> PrivateSource | None:
        statement = select(PrivateSource).where(PrivateSource.url == url)
        return (await self.session.execute(statement)).scalars().first()

    async def create(self, source: PrivateSourceInput) -> PrivateSource:
        existing = await self.get_by_url(source.url)
        if existing is not None:
            raise PrivateSourceConflict(f"a private source for {source.url} already exists")
        row = PrivateSource(
            name=source.name,
            url=source.url,
            source_domain=source.source_domain,
            record_type=source.record_type,
            cpv_categories=list(source.cpv_categories),
            cpv_codes=list(source.cpv_codes),
            bundesland=source.bundesland,
            notes=source.notes,
            created_by=source.created_by,
        )
        self.session.add(row)
        await self.session.commit()
        await self.session.refresh(row)
        return row

    async def set_enabled(self, source_id: UUID, enabled: bool) -> PrivateSource | None:
        row = await self.session.get(PrivateSource, source_id)
        if row is None:
            return None
        row.enabled = enabled
        await self.session.commit()
        await self.session.refresh(row)
        return row

    async def delete(self, source_id: UUID) -> bool:
        """Remove the source only; fetched opportunities stay in place."""

        row = await self.session.get(PrivateSource, source_id)
        if row is None:
            return False
        await self.session.delete(row)
        await self.session.commit()
        return True

    async def record_run(
        self,
        source_id: UUID,
        *,
        status: str,
        error: str | None,
        fetched: int,
        inserted: int,
        updated: int,
    ) -> None:
        row = await self.session.get(PrivateSource, source_id)
        if row is None:
            return
        row.status = status[:32]
        row.last_error = error[:2000] if error else None
        row.last_fetched_at = datetime.now(UTC)
        row.fetched_count = max(0, fetched)
        row.inserted_count = max(0, inserted)
        row.updated_count = max(0, updated)
        await self.session.commit()

    async def opportunity_counts(self) -> dict[UUID, int]:
        rows = (
            await self.session.execute(
                select(PrivateOpportunity.private_source_id, func.count())
                .where(PrivateOpportunity.private_source_id.is_not(None))
                .group_by(PrivateOpportunity.private_source_id)
            )
        ).all()
        return {source_id: int(count) for source_id, count in rows if isinstance(source_id, UUID)}
