"""SMTP delivery for password-reset tokens.

The API never returns reset tokens in JSON. SMTP is preferred when configured
because it reaches the account's mailbox directly; Telegram remains the
best-effort fallback for operators without an e-mail address.
"""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable
from datetime import datetime
from email.message import EmailMessage
from email.utils import formataddr
from typing import Any

import aiosmtplib

from src.config import Settings
from src.models.schemas import Tender
from src.services.rfq_mailer import build_rfq_email

__all__ = ["SmtpError", "SmtpNotifier"]

logger = logging.getLogger("yasmina.integrations.smtp")

SendCallable = Callable[..., Awaitable[Any]]


class SmtpError(RuntimeError):
    """Raised when an SMTP message cannot be sent."""


class SmtpNotifier:
    """Send transactional mail through a configured SMTP relay."""

    def __init__(self, settings: Settings, *, sender: SendCallable | None = None) -> None:
        self.settings = settings
        self._sender = sender or aiosmtplib.send

    @property
    def sender_email(self) -> str:
        return (self.settings.smtp_from_email or self.settings.smtp_username or "").strip()

    @property
    def configured(self) -> bool:
        return bool(self.settings.smtp_host and self.sender_email)

    async def _deliver(self, message: EmailMessage, *, context: str) -> str | None:
        password = self.settings.smtp_password
        try:
            await self._sender(
                message,
                hostname=self.settings.smtp_host,
                port=self.settings.smtp_port,
                username=self.settings.smtp_username,
                password=password.get_secret_value() if password is not None else None,
                start_tls=self.settings.smtp_starttls,
                use_tls=self.settings.smtp_ssl,
                timeout=self.settings.smtp_timeout_seconds,
            )
        except (aiosmtplib.SMTPException, OSError, TimeoutError) as exc:
            logger.warning("SMTP %s delivery failed: %s", context, exc)
            return str(exc)
        logger.info("SMTP %s message sent", context)
        return None

    async def _send(self, message: EmailMessage, *, context: str) -> bool:
        return await self._deliver(message, context=context) is None

    async def send_password_reset(
        self,
        recipient: str,
        *,
        username: str,
        token: str,
        expires_minutes: int,
    ) -> bool:
        """Deliver a reset token, returning ``False`` when delivery fails."""

        if not self.configured:
            raise SmtpError("SMTP is not configured")
        if not recipient.strip():
            raise SmtpError("recipient e-mail address is missing")

        message = EmailMessage()
        message["From"] = formataddr((self.settings.smtp_from_name, self.sender_email))
        message["To"] = recipient.strip()
        message["Subject"] = "Yasmina password reset"
        message.set_content(
            f"Hello {username},\n\n"
            "A password reset was requested for your Yasmina account.\n\n"
            f"Reset token: {token}\n\n"
            f"The token is valid for {expires_minutes} minutes and can be used once.\n"
            "If you did not request this reset, ignore this e-mail.\n"
        )
        return await self._send(message, context="password-reset")

    async def send_invoice(
        self,
        recipient: str,
        *,
        invoice_number: str,
        pdf: bytes,
        xml: bytes,
        buyer_name: str | None = None,
        subject: str | None = None,
        message_text: str | None = None,
        cc_emails: tuple[str, ...] = (),
    ) -> bool:
        """Send the ZUGFeRD PDF and XRechnung XML to the buyer."""

        if not self.configured:
            raise SmtpError("SMTP is not configured")
        if not recipient.strip():
            raise SmtpError("recipient e-mail address is missing")

        message = EmailMessage()
        message["From"] = formataddr((self.settings.smtp_from_name, self.sender_email))
        message["To"] = recipient.strip()
        cleaned_cc = tuple(item.strip() for item in cc_emails if item.strip())
        if cleaned_cc:
            message["Cc"] = ", ".join(cleaned_cc)
        message["Subject"] = subject or f"Yasmina invoice {invoice_number}"
        greeting = f"Hello {buyer_name}," if buyer_name else "Hello,"
        body = (
            f"{greeting}\n\n"
            f"Please find invoice {invoice_number} attached as a ZUGFeRD PDF and "
            "XRechnung XML document.\n\n"
        )
        if message_text and message_text.strip():
            body += f"{message_text.strip()}\n\n"
        body += "This message was sent by Yasmina.\n"
        message.set_content(body)
        message.add_attachment(
            pdf,
            maintype="application",
            subtype="pdf",
            filename=f"{invoice_number}.pdf",
        )
        message.add_attachment(
            xml,
            maintype="application",
            subtype="xml",
            filename=f"{invoice_number}.xml",
        )
        return await self._send(message, context="invoice")

    async def send_offer(
        self,
        recipient: str,
        *,
        offer_number: str,
        customer_name: str,
        pdf: bytes,
        subject: str | None = None,
        message_text: str | None = None,
        cc_emails: tuple[str, ...] = (),
        x84: bytes | None = None,
        x84_filename: str | None = None,
    ) -> bool:
        """Send the branded Angebot PDF (and optional GAEB .x84) to the customer."""

        if not self.configured:
            raise SmtpError("SMTP is not configured")
        if not recipient.strip():
            raise SmtpError("recipient e-mail address is missing")

        message = EmailMessage()
        message["From"] = formataddr((self.settings.smtp_from_name, self.sender_email))
        message["To"] = recipient.strip()
        if cc_emails:
            message["Cc"] = ", ".join(item for item in cc_emails if item.strip())
        message["Subject"] = subject or f"Angebot {offer_number} / Quotation {offer_number}"
        greeting = "Sehr geehrte Damen und Herren,"
        body = (
            f"{greeting}\n\n"
            f"anbei erhalten Sie unser Angebot {offer_number} für {customer_name}.\n"
            f"Please find our quotation {offer_number} attached.\n\n"
        )
        if message_text:
            body += f"{message_text.strip()}\n\n"
        body += "Mit freundlichen Grüßen / Kind regards\n"
        body += f"{self.settings.company_name or 'OneEuro'}\n"
        message.set_content(body)
        message.add_attachment(
            pdf,
            maintype="application",
            subtype="pdf",
            filename=f"Angebot-{offer_number}.pdf",
        )
        if x84 is not None and x84_filename:
            message.add_attachment(
                x84,
                maintype="application",
                subtype="xml",
                filename=x84_filename,
            )
        error = await self._deliver(message, context="offer")
        if error is not None:
            raise SmtpError(error)
        return True

    async def send_purchase_order(
        self,
        recipient: str,
        *,
        po_number: str,
        supplier_name: str,
        pdf: bytes,
        subject: str | None = None,
        message_text: str | None = None,
        cc_emails: tuple[str, ...] = (),
    ) -> bool:
        """Send the branded Bestellung PDF to a supplier."""

        if not self.configured:
            raise SmtpError("SMTP is not configured")
        if not recipient.strip():
            raise SmtpError("recipient e-mail address is missing")

        message = EmailMessage()
        message["From"] = formataddr((self.settings.smtp_from_name, self.sender_email))
        message["To"] = recipient.strip()
        if cc_emails:
            message["Cc"] = ", ".join(item for item in cc_emails if item.strip())
        message["Subject"] = subject or f"Bestellung {po_number} / Purchase Order {po_number}"
        body = (
            "Sehr geehrte Damen und Herren,\n\n"
            f"anbei erhalten Sie unsere Bestellung {po_number} für {supplier_name}.\n"
            f"Please find our purchase order {po_number} attached.\n\n"
        )
        if message_text:
            body += f"{message_text.strip()}\n\n"
        body += "Mit freundlichen Grüßen / Kind regards\n"
        body += f"{self.settings.company_name or 'OneEuro'}\n"
        message.set_content(body)
        message.add_attachment(
            pdf,
            maintype="application",
            subtype="pdf",
            filename=f"Bestellung-{po_number}.pdf",
        )
        return await self._send(message, context="purchase-order")

    async def send_rfq(
        self,
        recipient: str,
        *,
        tender: Tender,
        supplier_name: str,
        contact_name: str | None,
        response_deadline: datetime | None,
        notes: str | None,
    ) -> None:
        """Send one supplier-facing RFQ and raise a clear SMTP error on failure."""

        if not self.configured:
            raise SmtpError("SMTP is not configured")
        if not recipient.strip():
            raise SmtpError("recipient e-mail address is missing")
        try:
            message = build_rfq_email(
                settings=self.settings,
                tender=tender,
                recipient=recipient,
                supplier_name=supplier_name,
                contact_name=contact_name,
                sender_email=self.sender_email,
                response_deadline=response_deadline,
                notes=notes,
            )
        except Exception as exc:
            raise SmtpError(f"could not build RFQ e-mail: {exc}") from exc
        error = await self._deliver(message, context="rfq")
        if error is not None:
            raise SmtpError(f"SMTP delivery failed: {error}")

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
        """Send one dunning reminder for an overdue invoice."""

        if not self.configured:
            raise SmtpError("SMTP is not configured")
        if not recipient.strip():
            raise SmtpError("recipient e-mail address is missing")

        reminder = "Reminder 1" if level == 1 else "Reminder 2"
        message = EmailMessage()
        message["From"] = formataddr((self.settings.smtp_from_name, self.sender_email))
        message["To"] = recipient.strip()
        message["Subject"] = f"Yasmina {reminder.lower()} for invoice {invoice_number}"
        greeting = f"Hello {buyer_name}," if buyer_name else "Hello,"
        urgency = (
            "Please arrange payment at your earliest convenience."
            if level == 1
            else "This invoice is now significantly overdue. Please arrange payment immediately "
            "or contact us to discuss the outstanding balance."
        )
        message.set_content(
            f"{greeting}\n\n"
            f"Our records show that invoice {invoice_number} remains unpaid.\n\n"
            f"Outstanding amount: {amount_due} {currency}\n"
            f"Due date: {due_date}\n\n"
            f"{urgency}\n\n"
            "If you have already paid, please disregard this message.\n\n"
            "This message was sent by Yasmina.\n"
        )
        return await self._send(message, context="dunning")
