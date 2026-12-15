"""Live operational alerts for the in-app notification center."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from src.models.enums import EmailDirection, InvoiceStatus, SupplierInvoiceStatus
from src.models.orm import CustomerOffer as CustomerOfferORM
from src.models.orm import EmailMessage as EmailMessageORM
from src.models.orm import Invoice as InvoiceORM
from src.models.orm import QuotationSyncJob as QuotationSyncJobORM
from src.models.orm import SupplierInvoice as SupplierInvoiceORM
from src.models.orm import Tender as TenderORM
from src.models.orm import TenderIngestionJob as TenderIngestionJobORM

__all__ = ["NotificationAlert", "NotificationRepository"]


@dataclass(frozen=True, slots=True)
class NotificationAlert:
    id: str
    severity: str
    title: str
    message: str
    count: int
    href: str

    def as_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "severity": self.severity,
            "title": self.title,
            "message": self.message,
            "count": self.count,
            "href": self.href,
        }


class NotificationRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def _supplier_reply_href(self, *, owner: str | None = None) -> str:
        """Deep-link the operator to the newest unread linked supplier reply."""

        statement = (
            select(EmailMessageORM.id, EmailMessageORM.account_id)
            .join(TenderORM, TenderORM.id == EmailMessageORM.matched_tender_id)
            .where(
                EmailMessageORM.direction == EmailDirection.INBOUND,
                EmailMessageORM.matched_supplier_id.is_not(None),
                EmailMessageORM.matched_tender_id.is_not(None),
                EmailMessageORM.is_unread.is_(True),
            )
            .order_by(EmailMessageORM.received_at.desc())
            .limit(1)
        )
        if owner is not None:
            statement = statement.where(TenderORM.owner == owner)
        row = (await self.session.execute(statement)).first()
        if row is None:
            return "/email-accounts?filter=supplier"
        return f"/email-accounts?filter=supplier&account={row.account_id}&message={row.id}"

    async def notifications(
        self,
        *,
        roles: frozenset[str] | None = None,
        owner: str | None = None,
    ) -> dict[str, Any]:
        """Return unresolved operational alerts scoped to the caller's role/owner.

        ``roles=None`` keeps the unscoped aggregate for system callers and tests.
        Role-gated surfaces (worker/ingestion admin console, outbox) are hidden
        from callers without access, and sales users only see overdue invoices
        and unread supplier replies for their own offers/tenders.
        """

        role_set = frozenset(roles) if roles is not None else None
        include_admin_alerts = role_set is None or "admin" in role_set
        include_outbox_alert = role_set is None or bool(
            role_set.intersection({"admin", "approver", "viewer"})
        )
        procurement = (
            select(func.count())
            .select_from(SupplierInvoiceORM)
            .where(SupplierInvoiceORM.status == SupplierInvoiceStatus.EXCEPTION)
            .scalar_subquery()
        )
        quarantine = (
            select(func.count())
            .select_from(TenderIngestionJobORM)
            .where(
                TenderIngestionJobORM.status == "failed",
                TenderIngestionJobORM.quarantined.is_(True),
            )
            .scalar_subquery()
        )
        dead_letter = (
            select(func.count())
            .select_from(TenderIngestionJobORM)
            .where(
                TenderIngestionJobORM.status == "failed",
                TenderIngestionJobORM.quarantined.is_(False),
            )
            .scalar_subquery()
        )
        outbox = (
            select(func.count())
            .select_from(QuotationSyncJobORM)
            .where(QuotationSyncJobORM.status == "failed")
            .scalar_subquery()
        )
        overdue_statement = (
            select(func.count())
            .select_from(InvoiceORM)
            .outerjoin(CustomerOfferORM, CustomerOfferORM.id == InvoiceORM.offer_id)
            .where(InvoiceORM.status == InvoiceStatus.OVERDUE)
        )
        if owner is not None:
            overdue_statement = overdue_statement.where(
                func.coalesce(CustomerOfferORM.owner, InvoiceORM.owner) == owner
            )
        overdue = overdue_statement.scalar_subquery()
        supplier_replies_statement = (
            select(func.count())
            .select_from(EmailMessageORM)
            .join(TenderORM, TenderORM.id == EmailMessageORM.matched_tender_id)
            .where(
                EmailMessageORM.direction == EmailDirection.INBOUND,
                EmailMessageORM.matched_supplier_id.is_not(None),
                EmailMessageORM.matched_tender_id.is_not(None),
                EmailMessageORM.is_unread.is_(True),
            )
        )
        if owner is not None:
            supplier_replies_statement = supplier_replies_statement.where(TenderORM.owner == owner)
        supplier_replies = supplier_replies_statement.scalar_subquery()
        (
            procurement_count,
            quarantine_count,
            dead_count,
            outbox_count,
            overdue_count,
            supplier_reply_count,
        ) = (
            await self.session.execute(
                select(
                    procurement,
                    quarantine,
                    dead_letter,
                    outbox,
                    overdue,
                    supplier_replies,
                )
            )
        ).one()
        procurement_count = int(procurement_count or 0)
        quarantine_count = int(quarantine_count or 0) if include_admin_alerts else 0
        dead_count = int(dead_count or 0) if include_admin_alerts else 0
        outbox_count = int(outbox_count or 0) if include_outbox_alert else 0
        overdue_count = int(overdue_count or 0)
        supplier_reply_count = int(supplier_reply_count or 0)

        alerts: list[NotificationAlert] = []
        supplier_reply_href = (
            await self._supplier_reply_href(owner=owner)
            if supplier_reply_count
            else "/email-accounts?filter=supplier"
        )
        if procurement_count:
            alerts.append(
                NotificationAlert(
                    id="procurement-exceptions",
                    severity="critical",
                    title="Procurement exceptions",
                    message=f"{int(procurement_count)} supplier invoice(s) need review.",
                    count=int(procurement_count),
                    href="/procurement",
                )
            )
        if quarantine_count:
            alerts.append(
                NotificationAlert(
                    id="clamav-quarantine",
                    severity="critical",
                    title="ClamAV quarantines",
                    message=f"{int(quarantine_count)} quarantined ingestion job(s) need review.",
                    count=int(quarantine_count),
                    href="/ops/workers#ingestion-quarantine",
                )
            )
        if dead_count:
            alerts.append(
                NotificationAlert(
                    id="dead-letter",
                    severity="critical" if int(dead_count) >= 5 else "warning",
                    title="Dead-letter queue",
                    message=f"{int(dead_count)} ingestion job(s) exhausted their retry budget.",
                    count=int(dead_count),
                    href="/ops/workers#ingestion-dead-letter",
                )
            )
        if outbox_count:
            alerts.append(
                NotificationAlert(
                    id="outbox-failures",
                    severity="warning",
                    title="ERPNext outbox failures",
                    message=f"{int(outbox_count)} quotation sync job(s) failed.",
                    count=int(outbox_count),
                    href="/ops/outbox?status=failed",
                )
            )
        if overdue_count:
            alerts.append(
                NotificationAlert(
                    id="overdue-invoices",
                    severity="warning",
                    title="Overdue invoices",
                    message=f"{int(overdue_count)} invoice(s) are past due.",
                    count=int(overdue_count),
                    href="/invoices",
                )
            )
        if supplier_reply_count:
            alerts.append(
                NotificationAlert(
                    id="supplier-replies",
                    severity="warning",
                    title="Supplier replies",
                    message=f"{int(supplier_reply_count)} unread supplier reply/replies linked to tenders.",
                    count=int(supplier_reply_count),
                    href=supplier_reply_href,
                )
            )
        return {
            "alerts": [alert.as_dict() for alert in alerts],
            "count": len(alerts),
            "total_count": sum(alert.count for alert in alerts),
        }
