"""Direct SMTP/Zoho RFQ e-mail formatting.

The n8n path keeps its signed JSON envelope; this module builds the
supplier-facing message used by the direct SMTP and Zoho Mail transports.
Every tender, deadline, position and company value is read from the runtime
context; no tender or legacy company sample is embedded in the template.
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

_COUNTRY_LABELS = {
    "DE": "Deutschland",
    "AT": "Österreich",
    "CH": "Schweiz",
}


def _header(value: str) -> str:
    return " ".join(value.replace("\r", " ").replace("\n", " ").split())


def _format_deadline(value: datetime | None, timezone: str) -> str | None:
    if value is None:
        return None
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


def _location_line(settings: Settings) -> str:
    postal_code = (settings.company_postal_code or "").strip()
    city = (settings.company_city or "").strip()
    city_line = " ".join(part for part in (postal_code, city) if part)
    country_code = (settings.company_country_code or "").strip().upper()
    country = _COUNTRY_LABELS.get(country_code, country_code)
    if city_line and country:
        return f"{city_line}, {country}"
    return city_line or country


def _company_block(settings: Settings, *, contact_email: str | None = None) -> list[str]:
    name = (settings.company_name or "").strip()
    lines = [name] if name else []
    street = (settings.company_street or "").strip()
    if street:
        lines.append(street)
    location = _location_line(settings)
    if location:
        lines.append(location)
    contact = []
    email = (contact_email or settings.company_email or "").strip()
    if email:
        contact.append(f"E-Mail: {email}")
    phone = (settings.company_phone or "").strip()
    if phone:
        contact.append(f"Tel.: {phone}")
    if contact:
        lines.append(" · ".join(contact))
    vat_id = (settings.company_vat_id or "").strip()
    if vat_id:
        lines.append(f"USt-IdNr.: {vat_id}")
    return lines


def _position_lines(tender: Tender) -> list[str]:
    positions: list[str] = []
    for item in sorted(tender.items, key=lambda entry: entry.position_number):
        lot = f" ({item.lot})" if item.lot else ""
        positions.append(
            f"- Pos. {item.position_number}{lot} | {item.short_text} | "
            f"Menge / Quantity: {_format_quantity(item.quantity)} {_unit(item.unit)}"
        )
    if positions:
        return positions
    if tender.documents_url:
        return [f"- Unterlagen / Documents: {tender.documents_url}"]
    return ["- Siehe Ausschreibungsunterlagen / see tender documents."]


def _response_encouragement(deadline: str | None, *, language: str) -> str:
    if language == "de":
        if deadline:
            return (
                "Eine zeitnahe Rückmeldung mit Einzelpreisen (netto, EUR) und "
                f"Lieferzeit bis zum {deadline} hilft uns, Ihr Angebot frühzeitig "
                "in unsere Angebotskalkulation einzubeziehen."
            )
        return (
            "Eine zeitnahe Rückmeldung mit Einzelpreisen (netto, EUR) und "
            "Lieferzeit hilft uns, Ihr Angebot frühzeitig in unsere "
            "Angebotskalkulation einzubeziehen."
        )
    if deadline:
        return (
            "A prompt reply with your unit prices (net, EUR) and lead time by "
            f"{deadline} will help us include your offer early in our bid "
            "pricing calculation."
        )
    return (
        "A prompt reply with your unit prices (net, EUR) and lead time will "
        "help us include your offer early in our bid pricing calculation."
    )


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

    greeting_name = (contact_name or "").strip()
    reply_to = (reply_to_email or settings.company_email or sender_email).strip()
    deadline = _format_deadline(response_deadline, settings.app_timezone)
    submission_deadline = _format_deadline(tender.submission_deadline, settings.app_timezone)
    notes_text = notes.strip() if notes else ""
    positions = _position_lines(tender)

    german_greeting = f"Guten Tag {greeting_name}," if greeting_name else "Guten Tag,"
    english_greeting = f"Hello {greeting_name}," if greeting_name else "Hello,"

    lines = [
        german_greeting,
        "",
        "wir bereiten derzeit ein Angebot für die folgende Ausschreibung vor und "
        "bitten Sie um ein Angebot (RFQ):",
        "",
        "AUSSCHREIBUNG / TENDER",
        f"- Nummer / Number: {tender.tender_number}",
        f"- Titel / Title: {tender.title}",
        f"- Auftraggeber / Client: {tender.client_name}",
        f"- Einreichungsfrist / Submission deadline: {submission_deadline or '—'}",
        "",
        "POSITIONEN / POSITIONS",
        *positions,
    ]
    if deadline:
        lines.extend(["", "RÜCKMELDEFRIST / RESPONSE DEADLINE", f"- {deadline}"])
    if notes_text:
        lines.extend(["", "HINWEISE / NOTES", notes_text])
    lines.extend(
        [
            "",
            _response_encouragement(deadline, language="de"),
            "Bitte senden Sie Ihr Angebot per E-Mail an "
            f"{reply_to} und nennen Sie Einzelpreise (netto, EUR; ggf. Staffel- "
            "und Palettenpreise), Lieferzeit/Verfügbarkeit, Mindestbestellmenge "
            "(MOQ), Zahlungsbedingungen und Angebotsgültigkeit.",
            "",
            "ENGLISH",
            english_greeting,
            "",
            "We are currently preparing a bid for the following tender and "
            "request a supplier quotation (RFQ):",
            "",
            "TENDER",
            f"- Number: {tender.tender_number}",
            f"- Title: {tender.title}",
            f"- Client: {tender.client_name}",
            f"- Submission deadline: {submission_deadline or '—'}",
            "",
            "POSITIONS",
            *positions,
        ]
    )
    if deadline:
        lines.extend(["", "RESPONSE DEADLINE", f"- {deadline}"])
    if notes_text:
        lines.extend(["", "NOTES", notes_text])
    lines.extend(
        [
            "",
            _response_encouragement(deadline, language="en"),
            "Please reply to "
            f"{reply_to} with unit prices (net, EUR, including volume and pallet "
            "pricing where applicable), lead time/availability, minimum order "
            "quantity (MOQ), payment terms and quotation validity.",
            "",
            "This RFQ was sent because you are a registered supplier contact.",
            "",
            "Mit freundlichen Grüßen / Kind regards",
            *_company_block(settings, contact_email=reply_to),
        ]
    )

    message = EmailMessage()
    from_name = (settings.company_name or settings.smtp_from_name or "").strip()
    message["From"] = formataddr((_header(from_name), _header(sender_email)))
    message["To"] = _header(recipient)
    message["Subject"] = _header(f"RFQ {tender.tender_number} – {tender.title}")[:250]
    if reply_to:
        message["Reply-To"] = _header(reply_to)
    message.set_content("\n".join(lines))
    return message
