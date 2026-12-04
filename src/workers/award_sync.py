"""Durable market-intelligence award-notice synchronization worker."""

from __future__ import annotations

import logging
from collections.abc import Sequence
from typing import Any

from src.config import Settings
from src.db import get_session_factory
from src.services.award_intelligence import AwardIntelligenceService

__all__ = ["run_award_sync_once"]

logger = logging.getLogger("yasmina.award_sync")


async def run_award_sync_once(
    settings: Settings,
    *,
    year: int | None = None,
    keyword: str | None = None,
    cpv_categories: Sequence[str] | None = None,
    cpv_codes: Sequence[str] | None = None,
    select_all: bool | None = None,
    actor: str = "system:award_sync",
) -> dict[str, Any]:
    """Ingest award notices for the rolling five-year window or one year."""

    factory = get_session_factory(settings)
    async with factory() as session:
        service = AwardIntelligenceService(session, settings)
        return await service.sync(
            year=year,
            keyword=keyword,
            cpv_categories=cpv_categories,
            cpv_codes=cpv_codes,
            select_all=select_all,
            actor=actor,
        )
