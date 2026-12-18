"""Branded bilingual delivery note (Lieferschein / Delivery Note) PDF."""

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
from src.repositories.master_data_repository import SupplierView
from src.repositories.procurement_repository import PurchaseOrderView

__all__ = ["build_delivery_note_pdf"]

_FONT_DIR = Path(__file__).resolve().parent / "fonts"
_REGULAR = "YasminaDeliveryDejaVu"
_BOLD = "YasminaDeliveryDejaVu-Bold"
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


def delivery_note_number(po_number: str) -> str:
    """Derive the stable delivery-note reference from a purchase order number."""

    return f"LS-{po_number}"


def build_delivery_note_pdf(
    purchase_order: PurchaseOrderView,
    supplier: SupplierView | None,
    settings: Settings,
    *,
    logo: tuple[bytes, str] | None = None,
) -> bytes:
    """Render one purchase order as a branded A4 Lieferschein / Delivery Note."""

    _register_fonts()
    buffer = BytesIO()
    document = SimpleDocTemplate(
        buffer,
        pagesize=A4,
        leftMargin=18 * mm,
        rightMargin=18 * mm,
        topMargin=16 * mm,
        bottomMargin=16 * mm,
        title=f"Lieferschein {delivery_note_number(purchase_order.po_number)}",
        author=settings.company_name or "OneEuro",
        subject=f"Lieferschein / Delivery Note {purchase_order.po_number}",
    )

    body = ParagraphStyle(
        "dn-body",
        fontName=_REGULAR,
        fontSize=9,
        leading=12.5,
        textColor=_DARK,
        alignment=TA_LEFT,
    )
    small = ParagraphStyle("dn-small", parent=body, fontSize=8, leading=10.5, textColor=_MUTED)
    right = ParagraphStyle("dn-right", parent=body, alignment=TA_RIGHT)
    heading = ParagraphStyle(
        "dn-heading",
        fontName=_BOLD,
        fontSize=20,
        leading=24,
        textColor=_ACCENT,
    )
    section = ParagraphStyle(
        "dn-section",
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
        f"<b>Lieferschein / Delivery Note</b><br/>"
        f"{_esc(delivery_note_number(purchase_order.po_number))}<br/>"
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
    story: list[object] = [header, Spacer(1, 8), Paragraph("Lieferschein / Delivery Note", heading)]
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
        f"<b>Lieferschein-Nr.:</b> {_esc(delivery_note_number(purchase_order.po_number))}",
        f"<b>Bestellnummer / PO:</b> {_esc(purchase_order.po_number)}",
        f"<b>Bestelldatum:</b> {purchase_order.order_date.strftime('%d.%m.%Y')}",
        "<b>Liefertermin:</b> "
        f"{purchase_order.expected_delivery_date.strftime('%d.%m.%Y') if purchase_order.expected_delivery_date else 'nach Vereinbarung'}",
    ]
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

    has_receipts = any(Decimal(line.received_quantity) > 0 for line in purchase_order.lines)
    rows: list[list[object]] = [
        [
            Paragraph("<b>Pos.</b>", body),
            Paragraph("<b>Beschreibung / Description</b>", body),
            Paragraph("<b>Bestellt / Ordered</b>", right),
            Paragraph("<b>Geliefert / Delivered</b>", right),
        ]
    ]
    for line in purchase_order.lines:
        delivered = line.received_quantity if has_receipts else line.quantity
        rows.append(
            [
                Paragraph(_esc(line.line_number), body),
                Paragraph(_esc(line.description), body),
                Paragraph(_quantity(line.quantity, line.unit), right),
                Paragraph(_quantity(delivered, line.unit), right),
            ]
        )
    table = Table(rows, colWidths=[13 * mm, 103 * mm, 30 * mm, 34 * mm], repeatRows=1)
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

    notes: list[str] = []
    if purchase_order.notes:
        notes.append(f"<b>Hinweise / Notes:</b> {_esc(purchase_order.notes)}")
    notes.append(
        "Diese Lieferung erfolgt gemäß der Bestellung. Bitte prüfen Sie die Mengen bei Erhalt und "
        "bestätigen Sie den Wareneingang. / This delivery is made under the referenced purchase "
        "order; please check quantities on receipt and confirm goods receipt."
    )
    story.append(KeepTogether([Paragraph("Hinweise / Notes", section), Paragraph("<br/>".join(notes), body)]))

    signature = Table(
        [
            [
                Paragraph("Übergabe durch / Handed over by", small),
                Paragraph("Wareneingang bestätigt / Goods receipt confirmed", small),
            ],
            [
                Paragraph("________________________", body),
                Paragraph("________________________", body),
            ],
            [
                Paragraph("Datum / Date, Unterschrift / Signature", small),
                Paragraph("Datum / Date, Unterschrift / Signature", small),
            ],
        ],
        colWidths=[88 * mm, 88 * mm],
    )
    signature.setStyle(
        TableStyle(
            [
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
                ("TOPPADDING", (0, 0), (-1, -1), 6),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 2),
            ]
        )
    )
    story.extend(
        [
            Spacer(1, 18),
            signature,
            Spacer(1, 14),
            Paragraph(
                f"Erstellt mit Yasmina · {purchase_order.updated_at.strftime('%d.%m.%Y %H:%M')}",
                small,
            ),
        ]
    )
    document.build(story)
    return buffer.getvalue()
