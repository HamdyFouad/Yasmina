"""Durable/manual Zoho Mail synchronization worker."""

from __future__ import annotations

import logging
from typing import Any
from uuid import UUID

from src.config import Settings
from src.db import get_session_factory
from src.integrations.clamav_client import ClamAVScanner
from src.models.enums import EmailAccountStatus
from src.repositories.email_repository import EmailAccountRepository
from src.services.email_accounts import EmailAccountService
from src.services.email_oauth import EmailTokenCipher, ZohoMailClient, ZohoOAuthClient

__all__ = ["run_email_sync_once"]

logger = logging.getLogger("yasmina.email_sync")


async def run_email_sync_once(
    settings: Settings,
    *,
    account_id: UUID | None = None,
    actor: str = "email_sync",
) -> dict[str, Any]:
    """Sync every active connected mailbox (or one explicit account)."""

    summary: dict[str, Any] = {
        "accounts": 0,
        "synced": 0,
        "fetched": 0,
        "stored": 0,
        "supplier_linked": 0,
        "tender_linked": 0,
        "attachments_scanned": 0,
        "quotes_extracted": 0,
        "draft_offers_created": 0,
        "supplier_quotes_created": 0,
        "errors": [],
    }
    if not settings.zoho_oauth_configured:
        return summary
    factory = get_session_factory(settings)
    oauth = ZohoOAuthClient(settings)
    mail = ZohoMailClient(settings)
    try:
        async with factory() as session:
            repository = EmailAccountRepository(session)
            if account_id is not None:
                row = await repository.get(account_id)
                rows = [row] if row is not None else []
            else:
                rows = await repository.list_rows()
            summary["accounts"] = len(rows)
            service = EmailAccountService(
                session,
                settings,
                oauth=oauth,
                mail=mail,
                cipher=EmailTokenCipher.from_settings(settings),
                scanner=ClamAVScanner(
                    settings.clamav_host,
                    settings.clamav_port,
                    timeout=settings.clamav_timeout_seconds,
                ),
            )
            for row in rows:
                if row is None:
                    continue
                if row.status is not EmailAccountStatus.ACTIVE:
                    summary["errors"].append(
                        {
                            "account_id": str(row.id),
                            "error": f"account status is {row.status.value}",
                        }
                    )
                    continue
                try:
                    result = await service.sync_account(row.id, actor=actor)
                except Exception as exc:
                    summary["errors"].append({"account_id": str(row.id), "error": str(exc)[:500]})
                    logger.warning(
                        "email sync failed account=%s: %s",
                        row.email_address,
                        exc,
                    )
                    continue
                summary["synced"] += 1
                summary["fetched"] += result.fetched
                summary["stored"] += result.stored
                summary["supplier_linked"] += result.supplier_linked
                summary["tender_linked"] += result.tender_linked
                summary["attachments_scanned"] += result.attachments_scanned
                summary["quotes_extracted"] += result.quotes_extracted
                summary["draft_offers_created"] += result.draft_offers_created
                summary["supplier_quotes_created"] += result.supplier_quotes_created
    finally:
        await mail.close()
        await oauth.close()
    return summary
