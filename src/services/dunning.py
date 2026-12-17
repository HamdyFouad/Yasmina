"""Automated dunning escalation for overdue customer invoices."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Any, Protocol
from uuid import UUID

from src.config import Settings
from src.db import get_session_factory
from src.integrations.clamav_client import ClamAVScanner
from src.integrations.smtp_notifier import SmtpNotifier
from src.repositories.invoice_repository import DunningCandidate, InvoiceRepository
from src.services.audit_service import AuditService
from src.services.email_accounts import (
    EmailAccountService,
    EmailAccountServiceError,
    EmailNotFoundError,
)
from src.services.email_oauth import EmailTokenCipher, ZohoMailClient, ZohoOAuthClient

__all__ = [
    "DunningError",
    "DunningNotifier",
    "DunningRouter",
    "DunningRunResult",
    "DunningSent",
    "next_dunning_level",
    "run_dunning",
    "run_dunning_once",
]


class DunningError(RuntimeError):
    """Raised when dunning cannot run with the current configuration."""


class DunningNotifier(Protocol):
    @property
    def configured(self) -> bool: ...

    async def send_dunning(
        self,
        recipient: str,
        *,
        invoice_number: str,
        buyer_name: str | None,
        amount_due: str,
        due_date: str,
        level: int,
        currency: str = "EUR",
    ) -> bool: ...


class DunningRouter:
    """Prefer a connected Zoho Mail account, falling back to SMTP."""

    def __init__(
        self,
        settings: Settings,
        *,
        email_service: EmailAccountService | None = None,
        smtp: SmtpNotifier | None = None,
    ) -> None:
        self.settings = settings
        self.email_service = email_service
        self.smtp = smtp or SmtpNotifier(settings)

    @property
    def configured(self) -> bool:
        zoho = self.email_service is not None and self.email_service.configured
        return bool(zoho or self.smtp.configured)

    async def aconfigured(self) -> bool:
        zoho = False
        if self.email_service is not None and self.email_service.configured:
            checker = getattr(self.email_service, "has_active_account", None)
            if callable(checker):
                try:
                    zoho = bool(await checker())
                except Exception:
                    zoho = False
            else:
                try:
                    await self.email_service.default_account()
                except EmailAccountServiceError:
                    zoho = False
                else:
                    zoho = True
        return bool(zoho or self.smtp.configured)

    async def send_dunning(
        self,
        recipient: str,
        *,
        invoice_number: str,
        buyer_name: str | None,
        amount_due: str,
        due_date: str,
        level: int,
        currency: str = "EUR",
    ) -> bool:
        subject = (
            f"Zahlungserinnerung {level} / Payment reminder {level} – Rechnung {invoice_number}"
            if level == 1
            else f"Mahnung {level} / Final payment reminder – Rechnung {invoice_number}"
        )
        greeting = buyer_name.strip() if buyer_name and buyer_name.strip() else "Damen und Herren"
        body = (
            f"Sehr geehrte {greeting},\n\n"
            f"unsere Rechnung {invoice_number} über {amount_due} {currency} ist am {due_date} "
            f"fällig gewesen. Bitte begleichen Sie den offenen Betrag zeitnah.\n\n"
            f"Dear {greeting},\n\n"
            f"our invoice {invoice_number} for {amount_due} {currency} was due on {due_date}. "
            f"Please settle the outstanding amount promptly.\n\n"
            f"Mit freundlichen Grüßen / Best regards\n{self.settings.company_name or 'OneEuro'}"
        )
        if self.email_service is not None:
            try:
                account = await self.email_service.default_account()
                await self.email_service.send_message(
                    account.id,
                    to_emails=(recipient,),
                    subject=subject,
                    body_text=body,
                    actor="dunning",
                )
                return True
            except (EmailNotFoundError, EmailAccountServiceError):
                pass
        if self.smtp.configured:
            return await self.smtp.send_dunning(
                recipient,
                invoice_number=invoice_number,
                buyer_name=buyer_name,
                amount_due=amount_due,
                due_date=due_date,
                level=level,
                currency=currency,
            )
        return False


@dataclass(frozen=True, slots=True)
class DunningSent:
    invoice_id: UUID
    invoice_number: str
    level: int
    recipient: str
    amount_due: Decimal
    days_overdue: int


@dataclass(frozen=True, slots=True)
class DunningRunResult:
    sent: tuple[DunningSent, ...]
    candidates: int
    skipped: int
    dry_run: bool

    def as_dict(self) -> dict[str, Any]:
        return {
            "sent": [
                {
                    "invoice_id": str(item.invoice_id),
                    "invoice_number": item.invoice_number,
                    "level": item.level,
                    "recipient": item.recipient,
                    "amount_due": str(item.amount_due),
                    "days_overdue": item.days_overdue,
                }
                for item in self.sent
            ],
            "sent_count": len(self.sent),
            "candidates": self.candidates,
            "skipped": self.skipped,
            "dry_run": self.dry_run,
        }


def next_dunning_level(
    *,
    days_overdue: int,
    current_level: int,
    first_reminder_days: int,
    second_reminder_days: int,
) -> int | None:
    """Return the next reminder level, or ``None`` when no reminder is due."""

    if current_level >= 2 or days_overdue < first_reminder_days:
        return None
    if days_overdue >= second_reminder_days:
        return 2 if current_level < 2 else None
    if days_overdue >= first_reminder_days:
        return 1 if current_level < 1 else None
    return None


async def run_dunning(
    repository: InvoiceRepository,
    notifier: DunningNotifier,
    *,
    first_reminder_days: int,
    second_reminder_days: int,
    today: date | None = None,
    now: datetime | None = None,
    dry_run: bool = False,
) -> DunningRunResult:
    """Evaluate candidates and send at most one reminder per invoice per run."""

    configured_check = getattr(notifier, "aconfigured", None)
    notifier_ready = (
        bool(await configured_check()) if callable(configured_check) else bool(notifier.configured)
    )
    if not notifier_ready and not dry_run:
        raise DunningError("no active Zoho Mail account or SMTP transport is configured for dunning")
    current = today or datetime.now(UTC).date()
    sent_at = now or datetime.now(UTC)
    candidates = await repository.list_dunning_candidates(
        today=current,
        first_reminder_days=first_reminder_days,
        second_reminder_days=second_reminder_days,
    )
    sent: list[DunningSent] = []
    skipped = 0
    for candidate in candidates:
        level = next_dunning_level(
            days_overdue=candidate.days_overdue,
            current_level=candidate.dunning_level,
            first_reminder_days=first_reminder_days,
            second_reminder_days=second_reminder_days,
        )
        if level is None or level <= candidate.dunning_level:
            skipped += 1
            continue
        if not dry_run:
            delivered = await notifier.send_dunning(
                candidate.buyer_email,
                invoice_number=candidate.invoice_number,
                buyer_name=candidate.buyer_name,
                amount_due=str(candidate.amount_due),
                due_date=candidate.due_date.isoformat(),
                level=level,
                currency=candidate.currency,
            )
            if not delivered:
                skipped += 1
                continue
            recorded = await repository.record_dunning(
                candidate.id,
                level=level,
                recipient=candidate.buyer_email,
                now=sent_at,
            )
            if not recorded:
                skipped += 1
                continue
        sent.append(_sent(candidate, level))
    return DunningRunResult(
        sent=tuple(sent),
        candidates=len(candidates),
        skipped=skipped,
        dry_run=dry_run,
    )


async def run_dunning_once(
    settings: Settings,
    *,
    notifier: DunningNotifier | None = None,
    today: date | None = None,
    now: datetime | None = None,
    dry_run: bool = False,
) -> DunningRunResult:
    """Run overdue maintenance followed by the dunning ladder for one day."""

    factory = get_session_factory(settings)
    oauth: ZohoOAuthClient | None = None
    mail: ZohoMailClient | None = None
    async with factory() as session:
        repository = InvoiceRepository(session)
        if notifier is not None:
            active_notifier: DunningNotifier = notifier
        elif settings.zoho_oauth_configured:
            oauth = ZohoOAuthClient(settings)
            mail = ZohoMailClient(settings)
            email_service = EmailAccountService(
                session,
                settings,
                oauth=oauth,
                mail=mail,
                cipher=EmailTokenCipher.from_settings(settings),
                audit=AuditService(session),
                scanner=ClamAVScanner(
                    settings.clamav_host,
                    settings.clamav_port,
                    timeout=settings.clamav_timeout_seconds,
                ),
            )
            active_notifier = DunningRouter(settings, email_service=email_service)
        else:
            active_notifier = DunningRouter(settings)
        try:
            if not dry_run:
                await repository.mark_overdue_batch(today=today)
            return await run_dunning(
                repository,
                active_notifier,
                first_reminder_days=settings.dunning_reminder_1_days,
                second_reminder_days=settings.dunning_reminder_2_days,
                today=today,
                now=now,
                dry_run=dry_run,
            )
        finally:
            if oauth is not None:
                await oauth.close()
            if mail is not None:
                await mail.close()


def _sent(candidate: DunningCandidate, level: int) -> DunningSent:
    return DunningSent(
        invoice_id=candidate.id,
        invoice_number=candidate.invoice_number,
        level=level,
        recipient=candidate.buyer_email,
        amount_due=candidate.amount_due,
        days_overdue=candidate.days_overdue,
    )
