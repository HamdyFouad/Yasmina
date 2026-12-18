"""Branded, deterministic customer offer (Angebot) PDF."""

from __future__ import annotations

import html
from decimal import Decimal
from io import BytesIO
from pathlib import Path

from reportlab.lib import colors
from reportlab.lib.enums import TA_LEFT, TA_RIGHT
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import (
    KeepTogether,
    Paragraph,
    SimpleDocTemplate,
    Spacer,
    Table,
    TableStyle,
)

from src.config import Settings
from src.generators.pdf_logo import header_with_logo
from src.models.enums import CustomerOfferStatus
from src.models.schemas import CustomerOffer, q2

__all__ = ["build_offer_pdf"]

_FONT_DIR = Path(__file__).resolve().parent / "fonts"
_REGULAR = "YasminaOfferDejaVu"
_BOLD = "YasminaOfferDejaVu-Bold"
_DARK = colors.HexColor("#111827")
_MUTED = colors.HexColor("#6b7280")
_ACCENT = colors.HexColor("#0f766e")
_LIGHT = colors.HexColor("#f3f4f6")
_BORDER = colors.HexColor("#d1d5db")

_STATUS_LABELS = {
    CustomerOfferStatus.DRAFT: "DRAFT / Entwurf (Vorschau)",
    CustomerOfferStatus.PENDING_APPROVAL: "PENDING_APPROVAL / Zur Freigabe",
    CustomerOfferStatus.APPROVED: "Freigegeben / Approved",
    CustomerOfferStatus.REJECTED: "Abgelehnt / Rejected",
    CustomerOfferStatus.SENT: "Versendet / Sent",
    CustomerOfferStatus.ACCEPTED: "Angenommen / Won",
    CustomerOfferStatus.EXPIRED: "Abgelaufen / Expired",
}

_UNIT_LABELS = {
    "STUECK": "Stück",
    "KARTON": "Karton",
    "PACK": "Pack",
    "ROLLE": "Rolle",
    "PALETTE": "Palette",
    "KILOGRAMM": "kg",
    "LITER": "l",
    "METER": "m",
    "QUADRATMETER": "m²",
    "NOT_APPLICABLE": "—",
}


def _register_fonts() -> None:
    if _REGULAR in pdfmetrics.getRegisteredFontNames():
        return
    pdfmetrics.registerFont(TTFont(_REGULAR, str(_FONT_DIR / "DejaVuSans.ttf")))
    pdfmetrics.registerFont(TTFont(_BOLD, str(_FONT_DIR / "DejaVuSans-Bold.ttf")))


def _esc(value: object) -> str:
    return html.escape(str(value), quote=False)


def _money(value: Decimal | str | None, currency: str = "EUR") -> str:
    if value is None:
        return "—"
    amount = Decimal(str(value))
    formatted = f"{amount:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")
    return f"{formatted} {currency}"


def _unit_price(value: Decimal | str, currency: str = "EUR") -> str:
    amount = Decimal(str(value))
    formatted = f"{amount:,.4f}".replace(",", "X").replace(".", ",").replace("X", ".")
    return f"{formatted} {currency}"


def _quantity(value: Decimal | str, unit: str) -> str:
    amount = Decimal(str(value))
    formatted = f"{amount:f}".rstrip("0").rstrip(".") or "0"
    return f"{formatted} {_UNIT_LABELS.get(unit, unit)}"


def _rate(value: Decimal | str) -> str:
    percentage = f"{Decimal(str(value)) * 100:.2f}".replace(".", ",")
    return f"{percentage} %"


def _vat_breakdown(offer: CustomerOffer) -> list[tuple[Decimal, Decimal, Decimal]]:
    by_rate: dict[Decimal, Decimal] = {}
    for line in offer.lines:
        by_rate[line.vat_rate] = by_rate.get(line.vat_rate, Decimal("0.00")) + line.total_net
    return [(rate, base, q2(base * rate)) for rate, base in sorted(by_rate.items())]


def _company_lines(settings: Settings) -> list[str]:
    lines = [settings.company_name.strip() or "OneEuro"]
    if settings.company_street:
        lines.append(settings.company_street.strip())
    city = " ".join(part for part in (settings.company_postal_code, settings.company_city) if part).strip()
    if city:
        lines.append(city)
    contact = " · ".join(
        part
        for part in (
            settings.company_phone,
            settings.company_email,
            f"USt-IdNr. {settings.company_vat_id}" if settings.company_vat_id else None,
            f"IBAN {settings.company_iban}" if settings.company_iban else None,
        )
        if part
    )
    if contact:
        lines.append(contact)
    return lines


def build_offer_pdf(
    offer: CustomerOffer,
    settings: Settings,
    *,
    logo: tuple[bytes, str] | None = None,
) -> bytes:
    """Render an approved/sent/accepted offer as a branded A4 PDF."""

    _register_fonts()
    buffer = BytesIO()
    document = SimpleDocTemplate(
        buffer,
        pagesize=A4,
        leftMargin=18 * mm,
        rightMargin=18 * mm,
        topMargin=16 * mm,
        bottomMargin=16 * mm,
        title=f"Angebot {offer.offer_number}",
        author=settings.company_name or "OneEuro",
        subject=f"Angebot / Quotation {offer.offer_number}",
    )

    body = ParagraphStyle(
        "offer-body",
        fontName=_REGULAR,
        fontSize=9,
        leading=12.5,
        textColor=_DARK,
        alignment=TA_LEFT,
    )
    small = ParagraphStyle(
        "offer-small",
        parent=body,
        fontSize=8,
        leading=10.5,
        textColor=_MUTED,
    )
    right = ParagraphStyle("offer-right", parent=body, alignment=TA_RIGHT)
    right_bold = ParagraphStyle("offer-right-bold", parent=right, fontName=_BOLD)
    heading = ParagraphStyle(
        "offer-heading",
        fontName=_BOLD,
        fontSize=20,
        leading=24,
        textColor=_ACCENT,
    )
    section = ParagraphStyle(
        "offer-section",
        fontName=_BOLD,
        fontSize=10,
        leading=13,
        textColor=_DARK,
        spaceBefore=4,
        spaceAfter=4,
    )

    story: list[object] = []
    company = _company_lines(settings)
    header_left = header_with_logo(
        Paragraph(
            "<br/>".join(
                f"<b>{_esc(company[0])}</b>" if index == 0 else _esc(line)
                for index, line in enumerate(company)
            ),
            small,
        ),
        logo,
    )
    header_right = Paragraph(
        f"<b>Angebot / Quotation</b><br/>{_esc(offer.offer_number)}<br/>"
        f"{_esc(_STATUS_LABELS.get(offer.status, offer.status.value))}",
        right,
    )
    header = Table([[header_left, header_right]], colWidths=[110 * mm, 60 * mm])
    header.setStyle(
        TableStyle(
            [
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 8),
                ("LINEBELOW", (0, 0), (-1, -1), 1, _ACCENT),
            ]
        )
    )
    story.extend([header, Spacer(1, 8)])

    story.append(Paragraph("Angebot / Quotation", heading))
    story.append(Spacer(1, 6))

    customer: list[str] = ["<b>Kunde / Customer</b>", _esc(offer.customer_name)]
    if offer.customer_contact_email:
        customer.append(_esc(offer.customer_contact_email))
    if offer.customer_reference:
        customer.append(f"Referenz: {_esc(offer.customer_reference)}")
    meta = [
        f"<b>Angebotsnummer:</b> {_esc(offer.offer_number)}",
        f"<b>Gültig bis:</b> {offer.valid_until.strftime('%d.%m.%Y')}",
        f"<b>Währung:</b> {_esc(offer.currency.value)}",
    ]
    if offer.approved_by:
        meta.append(f"<b>Freigegeben von:</b> {_esc(offer.approved_by)}")
    if offer.approved_at:
        meta.append(f"<b>Freigabe:</b> {offer.approved_at.strftime('%d.%m.%Y %H:%M')}")
    meta.append(
        "<b>Signatur:</b> "
        + ("Ed25519 geprüft / signed" if offer.ed25519_approval_signature else "nicht signiert")
    )
    address = Table(
        [
            [Paragraph("<br/>".join(customer), body), Paragraph("<br/>".join(meta), small)],
        ],
        colWidths=[85 * mm, 85 * mm],
    )
    address.setStyle(
        TableStyle(
            [
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
                ("BACKGROUND", (0, 0), (-1, -1), _LIGHT),
                ("BOX", (0, 0), (-1, -1), 0.5, _BORDER),
                ("LEFTPADDING", (0, 0), (-1, -1), 8),
                ("RIGHTPADDING", (0, 0), (-1, -1), 8),
                ("TOPPADDING", (0, 0), (-1, -1), 8),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 8),
            ]
        )
    )
    story.extend([address, Spacer(1, 12)])

    rows: list[list[object]] = [
        [
            Paragraph("<b>Pos.</b>", body),
            Paragraph("<b>Beschreibung / Description</b>", body),
            Paragraph("<b>Menge</b>", right),
            Paragraph("<b>Einzelpreis netto</b>", right),
            Paragraph("<b>Rabatt</b>", right),
            Paragraph("<b>Gesamt netto</b>", right),
            Paragraph("<b>USt.</b>", right),
        ]
    ]
    for line in offer.lines:
        rows.append(
            [
                Paragraph(_esc(line.position_number), body),
                Paragraph(_esc(line.description), body),
                Paragraph(_quantity(line.quantity, line.unit.value), right),
                Paragraph(_unit_price(line.unit_price_net, offer.currency.value), right),
                Paragraph(
                    _rate(line.discount_rate) if line.discount_rate > 0 else "—",
                    right,
                ),
                Paragraph(_money(line.total_net, offer.currency.value), right),
                Paragraph(_rate(line.vat_rate), right),
            ]
        )
    table = Table(
        rows,
        colWidths=[11 * mm, 55 * mm, 20 * mm, 25 * mm, 18 * mm, 25 * mm, 20 * mm],
        repeatRows=1,
    )
    table.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, 0), _LIGHT),
                ("TEXTCOLOR", (0, 0), (-1, 0), _DARK),
                ("FONTNAME", (0, 0), (-1, 0), _BOLD),
                ("FONTSIZE", (0, 0), (-1, -1), 8.5),
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
                ("GRID", (0, 0), (-1, -1), 0.4, _BORDER),
                ("ALIGN", (2, 1), (-1, -1), "RIGHT"),
                ("FONTSIZE", (0, 0), (-1, -1), 8),
                ("LEFTPADDING", (0, 0), (-1, -1), 3),
                ("RIGHTPADDING", (0, 0), (-1, -1), 3),
                ("TOPPADDING", (0, 0), (-1, -1), 4),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
            ]
        )
    )
    story.extend([table, Spacer(1, 10)])

    totals_rows: list[list[object]] = []
    for rate, base, tax in _vat_breakdown(offer):
        totals_rows.append(
            [
                Paragraph(f"Netto {_rate(rate)}", body),
                Paragraph(_money(base, offer.currency.value), right),
                Paragraph(f"USt. {_money(tax, offer.currency.value)}", right),
            ]
        )
    totals_rows.extend(
        [
            [
                Paragraph("<b>Gesamt netto / Net total</b>", body),
                Paragraph(f"<b>{_money(offer.total_net, offer.currency.value)}</b>", right_bold),
                Paragraph("", right),
            ],
            [
                Paragraph("<b>Umsatzsteuer / VAT</b>", body),
                Paragraph(f"<b>{_money(offer.total_vat, offer.currency.value)}</b>", right_bold),
                Paragraph("", right),
            ],
            [
                Paragraph("<b>Gesamtbetrag / Total gross</b>", body),
                Paragraph(f"<b>{_money(offer.total_gross, offer.currency.value)}</b>", right_bold),
                Paragraph("", right),
            ],
        ]
    )
    totals = Table(totals_rows, colWidths=[95 * mm, 40 * mm, 35 * mm], hAlign="RIGHT")
    totals.setStyle(
        TableStyle(
            [
                ("ALIGN", (0, 0), (-1, -1), "RIGHT"),
                ("LINEABOVE", (0, 0), (-1, 0), 0.4, _BORDER),
                ("LINEABOVE", (0, -1), (-1, -1), 0.8, _DARK),
                ("TOPPADDING", (0, 0), (-1, -1), 3),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 3),
            ]
        )
    )
    story.extend([totals, Spacer(1, 14)])

    terms: list[str] = []
    currency_code = _esc(offer.currency.value)
    if offer.notes:
        terms.append(f"Hinweise / Notes: {_esc(offer.notes)}")
    if offer.payment_terms:
        terms.append(f"Zahlungsbedingungen / Payment terms: {_esc(offer.payment_terms)}")
    if offer.delivery_terms:
        terms.append(f"Lieferung / Delivery: {_esc(offer.delivery_terms)}")
    terms.append(
        f"Alle Preise in {currency_code} netto zzgl. gesetzlicher Umsatzsteuer. "
        "Es gelten unsere allgemeinen Geschäftsbedingungen."
    )
    terms.append(
        f"This quotation is valid until the date stated above. Prices in {currency_code} "
        "are net of statutory VAT."
    )
    story.append(KeepTogether([Paragraph("Hinweise / Notes", section), Paragraph("<br/>".join(terms), body)]))

    story.extend(
        [
            Spacer(1, 16),
            Paragraph(
                f"Erstellt mit Yasmina · {offer.updated_at.strftime('%d.%m.%Y %H:%M')}",
                small,
            ),
        ]
    )
    document.build(story)
    return buffer.getvalue()
