"""Direct SMTP RFQ e-mail formatting.

The n8n path keeps its signed JSON envelope; this module only builds a
professional supplier-facing message for ``RFQ_DISPATCH_TRANSPORT=smtp``.
"""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from email.message import EmailMessage
from email.utils import formataddr
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from src.config import Settings
from src.models.schemas import Tender

__all__ = ["build_rfq_email"]

_UNIT_LABELS = {
    "STUECK": "Stück",
    "PACK": "Pack",
    "KARTON": "Karton",
    "PALETTE": "Palette",
    "ROLLE": "Rolle",
    "KILOGRAMM": "kg",
    "LITER": "l",
    "METER": "m",
    "QUADRATMETER": "m²",
    "NOT_APPLICABLE": "—",
}


def _header(value: str) -> str:
    return " ".join(value.replace("\r", " ").replace("\n", " ").split())


def _format_deadline(value: datetime | None, timezone: str) -> str:
    if value is None:
        return "keine separate Frist gesetzt / no separate deadline"
    try:
        zone = ZoneInfo(timezone)
    except (ZoneInfoNotFoundError, ValueError):
        zone = ZoneInfo("UTC")
    return value.astimezone(zone).strftime("%d.%m.%Y %H:%M %Z")


def _format_quantity(value: Decimal) -> str:
    formatted = format(value, "f")
    if "." in formatted:
        formatted = formatted.rstrip("0").rstrip(".")
    return formatted


def _unit(value: object) -> str:
    raw = getattr(value, "value", value)
    return _UNIT_LABELS.get(str(raw), str(raw))


def _company_block(settings: Settings, *, contact_email: str | None = None) -> list[str]:
    lines = [settings.company_name]
    if settings.company_street:
        lines.append(settings.company_street)
    city_line = " ".join(part for part in (settings.company_postal_code, settings.company_city) if part)
    if city_line:
        lines.append(city_line)
    if settings.company_country_code:
        lines.append(settings.company_country_code.upper())
    contact = []
    email = contact_email or settings.company_email
    if email:
        contact.append(f"E-Mail: {email}")
    if settings.company_phone:
        contact.append(f"Tel.: {settings.company_phone}")
    if contact:
        lines.append(" · ".join(contact))
    if settings.company_vat_id:
        lines.append(f"USt-IdNr.: {settings.company_vat_id}")
    return lines


def build_rfq_email(
    *,
    settings: Settings,
    tender: Tender,
    recipient: str,
    supplier_name: str,
    contact_name: str | None,
    sender_email: str,
    response_deadline: datetime | None,
    notes: str | None,
    reply_to_email: str | None = None,
) -> EmailMessage:
    """Build one plain-text bilingual RFQ message for a supplier contact."""

    greeting_name = (contact_name or supplier_name).strip()
    reply_to = (reply_to_email or settings.company_email or sender_email).strip()
    deadline = _format_deadline(response_deadline, settings.app_timezone)
    submission_deadline = _format_deadline(tender.submission_deadline, settings.app_timezone)

    positions: list[str] = []
    for item in sorted(tender.items, key=lambda entry: entry.position_number):
        lot = f" ({item.lot})" if item.lot else ""
        positions.append(
            f"- Pos. {item.position_number}{lot} | {item.short_text} | "
            f"Menge / Quantity: {_format_quantity(item.quantity)} {_unit(item.unit)}"
        )
    if not positions:
        positions.append("- Siehe Ausschreibungsunterlagen / see tender documents.")

    greeting = f"Guten Tag {greeting_name}," if greeting_name else "Guten Tag,"
    lines = [
        greeting,
        "",
        "wir bitten um ein Angebot (RFQ) für die folgende Ausschreibung:",
        "",
        "AUSSCHREIBUNG / TENDER",
        f"- Nummer / Number: {tender.tender_number}",
        f"- Titel / Title: {tender.title}",
        f"- Auftraggeber / Client: {tender.client_name}",
        f"- Einreichungsfrist / Submission deadline: {submission_deadline}",
        "",
        "POSITIONEN / POSITIONS",
        *positions,
        "",
        "RÜCKMELDEFRIST / RESPONSE DEADLINE",
        f"- {deadline}",
        "",
        "HINWEISE / NOTES",
        notes.strip() if notes and notes.strip() else "- keine / none",
        "",
        "Bitte senden Sie Ihr Angebot per E-Mail an "
        f"{reply_to} und nennen Sie Einzelpreise (netto, EUR), Lieferzeit, "
        "Mindestbestellmenge, Zahlungsbedingungen und Angebotsgültigkeit.",
        "",
        "ENGLISH",
        "We request a quotation for the tender above. Please reply to "
        f"{reply_to} with unit prices (net, EUR), lead time, minimum order "
        "quantity, payment terms and quotation validity.",
        "",
        "This RFQ was sent because you are a registered supplier contact.",
        "",
        "Mit freundlichen Grüßen / Kind regards",
        *(_company_block(settings, contact_email=reply_to)),
    ]
    message = EmailMessage()
    message["From"] = formataddr((_header(settings.smtp_from_name), _header(sender_email)))
    message["To"] = _header(recipient)
    message["Subject"] = _header(f"RFQ {tender.tender_number} – {tender.title}")[:250]
    if reply_to:
        message["Reply-To"] = _header(reply_to)
    message.set_content("\n".join(lines))
    return message
