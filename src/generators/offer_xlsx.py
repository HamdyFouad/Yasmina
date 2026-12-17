"""Excel (LV / Leistungsverzeichnis) export for customer offers."""

from __future__ import annotations

from io import BytesIO
from typing import Any

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from src.models.schemas import CustomerOffer

__all__ = ["build_offer_xlsx"]


def _safe_text(value: Any) -> Any:
    if isinstance(value, str) and value.startswith(("=", "+", "-", "@")):
        return f"'{value}"
    return value


def _safe_filename_part(value: str) -> str:
    cleaned = "".join(char if char.isalnum() or char in "._-" else "-" for char in value)
    return cleaned.strip("-")[:120] or "offer"


def offer_xlsx_filename(offer: CustomerOffer) -> str:
    return f"Leistungsverzeichnis-{_safe_filename_part(offer.offer_number)}.xlsx"


def build_offer_xlsx(offer: CustomerOffer) -> bytes:
    """Render an LV-style workbook with positions, unit prices and VAT totals."""

    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "Leistungsverzeichnis"

    header_fill = PatternFill("solid", fgColor="0F766E")
    header_font = Font(bold=True, color="FFFFFF")
    muted_font = Font(italic=True, color="6B7280")

    sheet["A1"] = "Leistungsverzeichnis / Offer Position List"
    sheet["A1"].font = Font(bold=True, size=14, color="0F766E")
    sheet["A2"] = "Angebot / Offer"
    sheet["B2"] = _safe_text(offer.offer_number)
    sheet["A3"] = "Kunde / Customer"
    sheet["B3"] = _safe_text(offer.customer_name)
    sheet["A4"] = "Gültig bis / Valid until"
    sheet["B4"] = offer.valid_until.isoformat()
    sheet["A5"] = "Währung / Currency"
    sheet["B5"] = offer.currency.value
    if offer.customer_reference:
        sheet["A6"] = "Kundenreferenz / Customer reference"
        sheet["B6"] = _safe_text(offer.customer_reference)
    for row in range(2, 7):
        sheet.cell(row=row, column=1).font = Font(bold=True)

    table_header_row = 8
    headers = [
        "Pos.",
        "Beschreibung / Description",
        "Menge / Qty",
        "Einheit / Unit",
        "Einzelpreis netto / Unit price net",
        "Gesamt netto / Total net",
        "USt-Satz / VAT rate",
        "Rabatt / Discount",
    ]
    for column, label in enumerate(headers, start=1):
        cell = sheet.cell(row=table_header_row, column=column, value=label)
        cell.fill = header_fill
        cell.font = header_font
        cell.alignment = Alignment(horizontal="left" if column in (1, 2, 4) else "right")

    row_number = table_header_row + 1
    for line in offer.lines:
        sheet.cell(row=row_number, column=1, value=_safe_text(line.position_number))
        sheet.cell(row=row_number, column=2, value=_safe_text(line.description))
        sheet.cell(row=row_number, column=3, value=float(line.quantity))
        sheet.cell(row=row_number, column=4, value=line.unit.value)
        sheet.cell(row=row_number, column=5, value=float(line.unit_price_net))
        sheet.cell(row=row_number, column=6, value=float(line.total_net))
        sheet.cell(row=row_number, column=7, value=float(line.vat_rate))
        sheet.cell(row=row_number, column=8, value=float(line.discount_rate))
        sheet.cell(row=row_number, column=5).number_format = "#,##0.0000"
        sheet.cell(row=row_number, column=6).number_format = "#,##0.00"
        sheet.cell(row=row_number, column=7).number_format = "0.00%"
        sheet.cell(row=row_number, column=8).number_format = "0.00%"
        row_number += 1

    row_number += 1
    totals = [
        ("Gesamt netto / Net total", offer.total_net),
        ("Umsatzsteuer / VAT", offer.total_vat),
        ("Gesamtbetrag brutto / Total gross", offer.total_gross),
    ]
    for label, amount in totals:
        sheet.cell(row=row_number, column=5, value=label).font = Font(bold=True)
        amount_cell = sheet.cell(row=row_number, column=6, value=float(amount))
        amount_cell.number_format = (
            '#,##0.00 "€"' if offer.currency.value == "EUR" else f'#,##0.00 "{offer.currency.value}"'
        )
        amount_cell.font = Font(bold=True)
        row_number += 1

    if offer.payment_terms:
        row_number += 1
        sheet.cell(row=row_number, column=1, value="Zahlungsbedingungen / Payment terms").font = Font(
            bold=True
        )
        row_number += 1
        sheet.cell(row=row_number, column=1, value=_safe_text(offer.payment_terms))
    if offer.delivery_terms:
        row_number += 2
        sheet.cell(row=row_number, column=1, value="Lieferbedingungen / Delivery terms").font = Font(
            bold=True
        )
        row_number += 1
        sheet.cell(row=row_number, column=1, value=_safe_text(offer.delivery_terms))
    if offer.notes:
        row_number += 2
        sheet.cell(row=row_number, column=1, value="Hinweise / Notes").font = Font(bold=True)
        row_number += 1
        sheet.cell(row=row_number, column=1, value=_safe_text(offer.notes))
    row_number += 2
    sheet.cell(
        row=row_number,
        column=1,
        value=f"Erstellt mit Yasmina · Version {offer.version}",
    ).font = muted_font

    widths = [10, 46, 14, 12, 22, 20, 12, 14]
    for index, width in enumerate(widths, start=1):
        sheet.column_dimensions[get_column_letter(index)].width = width
    sheet.freeze_panes = f"A{table_header_row + 1}"

    buffer = BytesIO()
    workbook.save(buffer)
    return buffer.getvalue()
