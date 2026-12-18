"""Branded purchase order (Bestellung) PDF."""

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
from src.models.enums import PurchaseOrderStatus
from src.models.schemas import q2
from src.repositories.master_data_repository import SupplierView
from src.repositories.procurement_repository import PurchaseOrderView

__all__ = ["build_purchase_order_pdf"]

_FONT_DIR = Path(__file__).resolve().parent / "fonts"
_REGULAR = "YasminaPoDejaVu"
_BOLD = "YasminaPoDejaVu-Bold"
_DARK = colors.HexColor("#111827")
_MUTED = colors.HexColor("#6b7280")
_ACCENT = colors.HexColor("#0f766e")
_LIGHT = colors.HexColor("#f3f4f6")
_BORDER = colors.HexColor("#d1d5db")

_STATUS_LABELS = {
    PurchaseOrderStatus.DRAFT: "Entwurf / Draft",
    PurchaseOrderStatus.SENT: "Versendet / Sent",
    PurchaseOrderStatus.CONFIRMED: "Bestätigt / Confirmed",
    PurchaseOrderStatus.PARTIALLY_DELIVERED: "Teilgeliefert / Partially delivered",
    PurchaseOrderStatus.DELIVERED: "Geliefert / Delivered",
    PurchaseOrderStatus.CANCELLED: "Storniert / Cancelled",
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


def _quantity(value: Decimal | str, unit: str) -> str:
    amount = Decimal(str(value))
    formatted = f"{amount:f}".rstrip("0").rstrip(".") or "0"
    return f"{formatted} {_UNIT_LABELS.get(unit, unit)}"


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


def _supplier_lines(supplier: SupplierView | None, po: PurchaseOrderView) -> list[str]:
    if supplier is None:
        lines = [po.supplier_name]
        if po.supplier_contact_email:
            lines.append(po.supplier_contact_email)
        return lines
    lines = [supplier.legal_name or supplier.name]
    if supplier.street:
        lines.append(supplier.street)
    city = " ".join(part for part in (supplier.postal_code, supplier.city) if part).strip()
    if city:
        lines.append(city)
    if supplier.country_code:
        lines.append(supplier.country_code)
    contact_email = supplier.email or (supplier.primary_contact.email if supplier.primary_contact else None)
    if contact_email:
        lines.append(contact_email)
    return lines


def build_purchase_order_pdf(
    purchase_order: PurchaseOrderView,
    supplier: SupplierView | None,
    settings: Settings,
    *,
    logo: tuple[bytes, str] | None = None,
) -> bytes:
    """Render one DRAFT/SENT purchase order as a branded A4 Bestellung."""

    _register_fonts()
    buffer = BytesIO()
    document = SimpleDocTemplate(
        buffer,
        pagesize=A4,
        leftMargin=18 * mm,
        rightMargin=18 * mm,
        topMargin=16 * mm,
        bottomMargin=16 * mm,
        title=f"Bestellung {purchase_order.po_number}",
        author=settings.company_name or "OneEuro",
        subject=f"Bestellung / Purchase Order {purchase_order.po_number}",
    )

    body = ParagraphStyle(
        "po-body",
        fontName=_REGULAR,
        fontSize=9,
        leading=12.5,
        textColor=_DARK,
        alignment=TA_LEFT,
    )
    small = ParagraphStyle("po-small", parent=body, fontSize=8, leading=10.5, textColor=_MUTED)
    right = ParagraphStyle("po-right", parent=body, alignment=TA_RIGHT)
    right_bold = ParagraphStyle("po-right-bold", parent=right, fontName=_BOLD)
    heading = ParagraphStyle(
        "po-heading",
        fontName=_BOLD,
        fontSize=20,
        leading=24,
        textColor=_ACCENT,
    )
    section = ParagraphStyle(
        "po-section",
        fontName=_BOLD,
        fontSize=10,
        leading=13,
        textColor=_DARK,
        spaceBefore=4,
        spaceAfter=4,
    )

    company = _company_lines(settings)
    header_left = header_with_logo(
        Paragraph(
            "<br/>".join(
                f"<b>{_esc(line)}</b>" if index == 0 else _esc(line) for index, line in enumerate(company)
            ),
            small,
        ),
        logo,
    )
    header_right = Paragraph(
        f"<b>Bestellung / Purchase Order</b><br/>{_esc(purchase_order.po_number)}<br/>"
        f"{_esc(_STATUS_LABELS.get(PurchaseOrderStatus(purchase_order.status), purchase_order.status))}",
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
    story: list[object] = [header, Spacer(1, 8)]

    story.append(Paragraph("Bestellung / Purchase Order", heading))
    story.append(Spacer(1, 6))

    supplier_cell = [
        "<b>Lieferant / Supplier</b>",
        *(_esc(line) for line in _supplier_lines(supplier, purchase_order)),
    ]
    delivery_cell = [
        "<b>Lieferadresse / Delivery address</b>",
        _esc(settings.company_name or "OneEuro"),
    ]
    if settings.company_street:
        delivery_cell.append(_esc(settings.company_street))
    city = " ".join(part for part in (settings.company_postal_code, settings.company_city) if part).strip()
    if city:
        delivery_cell.append(_esc(city))
    if settings.company_country_code:
        delivery_cell.append(_esc(settings.company_country_code))
    meta = [
        f"<b>Bestellnummer:</b> {_esc(purchase_order.po_number)}",
        f"<b>Bestelldatum:</b> {purchase_order.order_date.strftime('%d.%m.%Y')}",
        f"<b>Liefertermin:</b> "
        f"{purchase_order.expected_delivery_date.strftime('%d.%m.%Y') if purchase_order.expected_delivery_date else 'nach Vereinbarung'}",
        f"<b>Währung:</b> {_esc(purchase_order.currency)}",
    ]
    if supplier is not None and supplier.payment_terms:
        meta.append(f"<b>Zahlungsbedingungen:</b> {_esc(supplier.payment_terms)}")
    if supplier is not None and supplier.delivery_days is not None:
        meta.append(f"<b>Lieferzeit:</b> {supplier.delivery_days} Tag(e)")
    addresses = Table(
        [
            [Paragraph("<br/>".join(supplier_cell), body), Paragraph("<br/>".join(delivery_cell), body)],
            [Paragraph("<br/>".join(meta), small), Paragraph("", small)],
        ],
        colWidths=[85 * mm, 85 * mm],
    )
    addresses.setStyle(
        TableStyle(
            [
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
                ("BACKGROUND", (0, 0), (-1, -1), _LIGHT),
                ("BOX", (0, 0), (-1, -1), 0.5, _BORDER),
                ("LEFTPADDING", (0, 0), (-1, -1), 8),
                ("RIGHTPADDING", (0, 0), (-1, -1), 8),
                ("TOPPADDING", (0, 0), (-1, -1), 8),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 8),
                ("SPAN", (0, 1), (-1, 1)),
            ]
        )
    )
    story.extend([addresses, Spacer(1, 12)])

    rows: list[list[object]] = [
        [
            Paragraph("<b>Pos.</b>", body),
            Paragraph("<b>Beschreibung / Description</b>", body),
            Paragraph("<b>Menge</b>", right),
            Paragraph("<b>Einzelpreis netto</b>", right),
            Paragraph("<b>Gesamt netto</b>", right),
        ]
    ]
    for line in purchase_order.lines:
        rows.append(
            [
                Paragraph(_esc(line.line_number), body),
                Paragraph(_esc(line.description), body),
                Paragraph(_quantity(line.quantity, line.unit), right),
                Paragraph(_money(line.unit_price_net, purchase_order.currency), right),
                Paragraph(_money(line.total_net, purchase_order.currency), right),
            ]
        )
    table = Table(rows, colWidths=[13 * mm, 89 * mm, 24 * mm, 28 * mm, 28 * mm], repeatRows=1)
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
                ("TOPPADDING", (0, 0), (-1, -1), 4),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
            ]
        )
    )
    story.extend([table, Spacer(1, 10)])

    vat_rate = Decimal(str(settings.default_vat_rate))
    total_vat = q2(purchase_order.total_net * vat_rate)
    total_gross = q2(purchase_order.total_net + total_vat)
    totals = Table(
        [
            [
                Paragraph("<b>Gesamt netto / Net total</b>", body),
                Paragraph(f"<b>{_money(purchase_order.total_net, purchase_order.currency)}</b>", right_bold),
            ],
            [
                Paragraph(f"<b>Umsatzsteuer / VAT ({vat_rate * 100:.2f} %)</b>", body),
                Paragraph(f"<b>{_money(total_vat, purchase_order.currency)}</b>", right_bold),
            ],
            [
                Paragraph("<b>Gesamtbetrag / Total gross</b>", body),
                Paragraph(f"<b>{_money(total_gross, purchase_order.currency)}</b>", right_bold),
            ],
        ],
        colWidths=[140 * mm, 42 * mm],
        hAlign="RIGHT",
    )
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

    notes: list[str] = []
    if purchase_order.notes:
        notes.append(f"<b>Hinweise / Notes:</b> {_esc(purchase_order.notes)}")
    notes.append(
        "Bitte bestätigen Sie diese Bestellung unter Angabe der Bestellnummer. "
        "Please confirm this purchase order quoting the PO number."
    )
    story.append(KeepTogether([Paragraph("Hinweise / Notes", section), Paragraph("<br/>".join(notes), body)]))
    story.extend(
        [
            Spacer(1, 16),
            Paragraph(
                f"Erstellt mit Yasmina · {purchase_order.updated_at.strftime('%d.%m.%Y %H:%M')}",
                small,
            ),
        ]
    )
    document.build(story)
    return buffer.getvalue()
