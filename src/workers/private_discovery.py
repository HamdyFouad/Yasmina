"""Durable private-sector purchases discovery and custom-source workers."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any
from uuid import UUID

from src.config import Settings
from src.db import get_session_factory
from src.services.private_procurement import PrivateProcurementService

__all__ = ["run_private_discovery_once", "run_private_sources_once"]


async def run_private_discovery_once(
    settings: Settings,
    *,
    cpv_categories: Sequence[str] | None = None,
    cpv_codes: Sequence[str] | None = None,
    select_all: bool | None = True,
    record_type: str = "all",
    bundesland: str | None = None,
    keyword: str | None = None,
    max_results: int | None = None,
    include_sources: bool = True,
    actor: str = "system:private_discovery",
) -> dict[str, Any]:
    factory = get_session_factory(settings)
    async with factory() as session:
        service = PrivateProcurementService(session, settings)
        return await service.discover(
            cpv_categories=cpv_categories,
            cpv_codes=cpv_codes,
            select_all=select_all,
            record_type=record_type,
            bundesland=bundesland,
            keyword=keyword,
            max_results=max_results,
            include_sources=include_sources,
            actor=actor,
        )


async def run_private_sources_once(
    settings: Settings,
    *,
    source_ids: Sequence[UUID] | None = None,
    cpv_categories: Sequence[str] | None = None,
    cpv_codes: Sequence[str] | None = None,
    select_all: bool | None = None,
    actor: str = "system:private_sources",
) -> dict[str, Any]:
    """Fetch every enabled custom private source directly (no web search)."""

    factory = get_session_factory(settings)
    async with factory() as session:
        service = PrivateProcurementService(session, settings)
        return await service.fetch_sources(
            source_ids=source_ids,
            cpv_categories=cpv_categories,
            cpv_codes=cpv_codes,
            select_all=select_all,
            actor=actor,
        )
