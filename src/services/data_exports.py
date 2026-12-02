"""Full-dataset XLSX and PDF exports shared by the operational screens."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime
from decimal import Decimal, InvalidOperation
from functools import lru_cache
from io import BytesIO
from pathlib import Path
from typing import Any, Literal
from xml.sax.saxutils import escape

from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter
from reportlab.lib import colors
from reportlab.lib.enums import TA_LEFT, TA_RIGHT
from reportlab.lib.pagesizes import A4, landscape
from reportlab.lib.styles import ParagraphStyle
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import (
    LongTable,
    PageBreak,
    Paragraph,
    SimpleDocTemplate,
    Spacer,
    TableStyle,
)

__all__ = [
    "ExportColumn",
    "ExportDataset",
    "ExportTable",
    "build_pdf",
    "build_xlsx",
    "export_filename",
    "format_currency_eur",
    "format_date_de",
    "format_percent_de",
    "safe_excel_text",
]

ExportFormat = Literal["xlsx", "pdf"]
ColumnKind = Literal["text", "int", "currency", "percent", "date", "datetime"]

_MEDIA_TYPES = {
    "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    "pdf": "application/pdf",
}
_HEADER_FILL = PatternFill("solid", fgColor="1F3A5F")
_HEADER_FONT = Font(name="Calibri", size=9, bold=True, color="FFFFFF")
_BODY_FONT = Font(name="Calibri", size=9)
_TITLE_FONT = Font(name="Calibri", size=14, bold=True, color="1F3A5F")
_META_FONT = Font(name="Calibri", size=9, color="475569")
_THIN = Side(style="thin", color="D7DEE8")
_BORDER = Border(left=_THIN, right=_THIN, top=_THIN, bottom=_THIN)


@dataclass(frozen=True, slots=True)
class ExportColumn:
    key: str
    header: str
    kind: ColumnKind = "text"
    weight: float = 1.0
    wrap: bool = False


@dataclass(frozen=True, slots=True)
class ExportTable:
    name: str
    title: str
    columns: tuple[ExportColumn, ...]
    rows: Sequence[Mapping[str, Any]]


@dataclass(frozen=True, slots=True)
class ExportDataset:
    filename_base: str
    title: str
    tables: tuple[ExportTable, ...]
    filters: Mapping[str, str]


def _decimal(value: Any) -> Decimal | None:
    if value is None or value == "":
        return None
    try:
        return Decimal(str(value))
    except (InvalidOperation, ValueError):
        return None


def safe_excel_text(value: Any) -> str:
    """Protect text cells from spreadsheet formula injection."""

    text = "" if value is None else str(value)
    if text.startswith(("=", "+", "-", "@", "\t", "\r")):
        return "'" + text
    return text


def format_currency_eur(value: Any) -> str:
    amount = _decimal(value)
    if amount is None:
        return ""
    formatted = f"{amount:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")
    return f"{formatted} €"


def format_percent_de(value: Any) -> str:
    if value is None or value == "":
        return ""
    try:
        number = float(value)
    except (TypeError, ValueError):
        return str(value)
    return f"{number:.1f}".replace(".", ",") + " %"


def format_date_de(value: Any, *, with_time: bool = False) -> str:
    if value is None or value == "":
        return ""
    if isinstance(value, datetime):
        return value.strftime("%d.%m.%Y %H:%M") if with_time else value.strftime("%d.%m.%Y")
    if isinstance(value, date):
        return value.strftime("%d.%m.%Y")
    text = str(value)
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return text
    return parsed.strftime("%d.%m.%Y %H:%M") if with_time else parsed.strftime("%d.%m.%Y")


def _display(value: Any, kind: ColumnKind) -> str:
    if value is None or value == "":
        return ""
    if kind == "currency":
        return format_currency_eur(value)
    if kind == "percent":
        return format_percent_de(value)
    if kind == "date":
        return format_date_de(value)
    if kind == "datetime":
        return format_date_de(value, with_time=True)
    return str(value)


def _xlsx_value(value: Any, kind: ColumnKind) -> Any:
    if value is None or value == "":
        return None
    if kind in {"currency", "percent"}:
        amount = _decimal(value) if kind == "currency" else None
        if amount is not None:
            return float(amount)
        try:
            return float(value)
        except (TypeError, ValueError):
            return safe_excel_text(value)
    if kind == "int":
        try:
            return int(value)
        except (TypeError, ValueError):
            return safe_excel_text(value)
    if kind == "date":
        return _excel_naive(value) if isinstance(value, datetime) else value
    if kind == "datetime":
        return _excel_naive(value) if isinstance(value, datetime) else value
    return safe_excel_text(value)


def _excel_naive(value: datetime) -> datetime:
    """Excel rejects timezone-aware datetimes; render them in UTC."""

    if value.tzinfo is None:
        return value
    return value.astimezone(UTC).replace(tzinfo=None)


_XLSX_NUMBER_FORMATS = {
    "currency": '#,##0.00 "€"',
    "percent": '0.0"%"',
    "date": "DD.MM.YYYY",
    "datetime": "DD.MM.YYYY HH:MM",
    "int": "0",
}


def _filters_text(filters: Mapping[str, str]) -> str:
    active = [f"{key}: {value}" for key, value in filters.items() if value not in ("", None)]
    return ", ".join(active) if active else "None"


def _write_sheet(
    workbook: Workbook,
    table: ExportTable,
    *,
    generated: datetime,
    filters: Mapping[str, str],
) -> None:
    sheet = workbook.create_sheet(table.name[:31])
    last_column = get_column_letter(len(table.columns))
    sheet.merge_cells(f"A1:{last_column}1")
    sheet["A1"] = table.title
    sheet["A1"].font = _TITLE_FONT
    sheet["A1"].alignment = Alignment(vertical="center")
    sheet.row_dimensions[1].height = 24

    metadata = (
        f"Generated: {generated.strftime('%d.%m.%Y %H:%M UTC')}",
        f"Total records: {len(table.rows)}",
        f"Filters: {_filters_text(filters)}",
    )
    for offset, text in enumerate(metadata, start=2):
        sheet.merge_cells(f"A{offset}:{last_column}{offset}")
        cell = sheet.cell(row=offset, column=1, value=text)
        cell.font = _META_FONT

    header_row = 6
    for index, column in enumerate(table.columns, start=1):
        cell = sheet.cell(row=header_row, column=index, value=column.header)
        cell.fill = _HEADER_FILL
        cell.font = _HEADER_FONT
        cell.alignment = Alignment(vertical="center", wrap_text=True)
        cell.border = _BORDER

    widths: dict[int, int] = {
        index: max(8, min(60, len(column.header) + 2)) for index, column in enumerate(table.columns, start=1)
    }
    for row_index, row in enumerate(table.rows, start=header_row + 1):
        for index, column in enumerate(table.columns, start=1):
            value = _xlsx_value(row.get(column.key), column.kind)
            cell = sheet.cell(row=row_index, column=index, value=value)
            cell.font = _BODY_FONT
            cell.border = _BORDER
            if row_index % 2 == 0:
                cell.fill = PatternFill("solid", fgColor="F6F8FB")
            if column.kind in {"currency", "percent", "int"}:
                cell.alignment = Alignment(horizontal="right", vertical="top")
            else:
                cell.alignment = Alignment(vertical="top", wrap_text=column.wrap)
            if column.kind in _XLSX_NUMBER_FORMATS:
                cell.number_format = _XLSX_NUMBER_FORMATS[column.kind]
            display = _display(row.get(column.key), column.kind)
            widths[index] = max(widths[index], min(60, len(display) + 2))

    for index, width in widths.items():
        sheet.column_dimensions[get_column_letter(index)].width = width

    data_end = max(header_row, header_row + len(table.rows))
    sheet.auto_filter.ref = f"A{header_row}:{last_column}{data_end}"
    sheet.freeze_panes = f"A{header_row + 1}"
    sheet.sheet_view.showGridLines = False
    sheet.page_setup.orientation = "landscape"
    sheet.page_setup.fitToWidth = 1
    sheet.page_setup.fitToHeight = 0
    sheet.print_title_rows = f"1:{header_row}"


def build_xlsx(dataset: ExportDataset, *, generated_at: datetime | None = None) -> bytes:
    generated = (generated_at or datetime.now(UTC)).astimezone(UTC)
    workbook = Workbook()
    workbook.remove(workbook.active)
    for table in dataset.tables:
        _write_sheet(workbook, table, generated=generated, filters=dataset.filters)
    workbook.properties.title = dataset.title
    workbook.properties.creator = "Yasmina"
    workbook.properties.created = generated
    buffer = BytesIO()
    workbook.save(buffer)
    return buffer.getvalue()


def _register_pdf_fonts() -> tuple[str, str]:
    fonts_dir = Path(__file__).resolve().parents[1] / "generators" / "fonts"

    @lru_cache(maxsize=1)
    def register() -> tuple[str, str]:
        regular = "YasminaExport"
        bold = "YasminaExport-Bold"
        if regular not in pdfmetrics.getRegisteredFontNames():
            pdfmetrics.registerFont(TTFont(regular, str(fonts_dir / "DejaVuSans.ttf")))
        if bold not in pdfmetrics.getRegisteredFontNames():
            pdfmetrics.registerFont(TTFont(bold, str(fonts_dir / "DejaVuSans-Bold.ttf")))
        return regular, bold

    return register()


def _pdf_cell(
    value: Any,
    column: ExportColumn,
    *,
    regular: str,
    bold: str,
    header: bool = False,
) -> Any:
    text = escape(_display(value, column.kind)) if not header else escape(column.header)
    if not text:
        text = "—"
    align = TA_RIGHT if column.kind in {"currency", "percent", "int"} else TA_LEFT
    style = ParagraphStyle(
        name=f"export-{column.key}-{'header' if header else 'body'}",
        fontName=bold if header else regular,
        fontSize=6.1 if not header else 6.4,
        leading=7.3 if not header else 7.6,
        textColor=colors.white if header else colors.HexColor("#1e293b"),
        alignment=align,
        splitLongWords=1,
    )
    return Paragraph(text, style)


def _pdf_table(
    table: ExportTable,
    *,
    available_width: float,
    regular: str,
    bold: str,
) -> LongTable:
    total_weight = sum(max(column.weight, 0.5) for column in table.columns)
    widths = [max(24.0, available_width * max(column.weight, 0.5) / total_weight) for column in table.columns]
    scale = available_width / sum(widths)
    widths = [width * scale for width in widths]

    data: list[list[Any]] = [
        [_pdf_cell(None, column, regular=regular, bold=bold, header=True) for column in table.columns]
    ]
    for row in table.rows:
        data.append(
            [_pdf_cell(row.get(column.key), column, regular=regular, bold=bold) for column in table.columns]
        )
    pdf_table = LongTable(data, colWidths=widths, repeatRows=1, splitByRow=1)
    pdf_table.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#1F3A5F")),
                ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
                ("GRID", (0, 0), (-1, -1), 0.35, colors.HexColor("#CBD5E1")),
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
                ("LEFTPADDING", (0, 0), (-1, -1), 3),
                ("RIGHTPADDING", (0, 0), (-1, -1), 3),
                ("TOPPADDING", (0, 0), (-1, -1), 2),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 2),
                ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#F6F8FB")]),
            ]
        )
    )
    return pdf_table


def build_pdf(dataset: ExportDataset, *, generated_at: datetime | None = None) -> bytes:
    generated = (generated_at or datetime.now(UTC)).astimezone(UTC)
    regular, bold = _register_pdf_fonts()
    page_size = landscape(A4)
    buffer = BytesIO()
    document = SimpleDocTemplate(
        buffer,
        pagesize=page_size,
        leftMargin=18,
        rightMargin=18,
        topMargin=22,
        bottomMargin=26,
        title=dataset.title,
        author="Yasmina",
    )
    title_style = ParagraphStyle(
        "export-title",
        fontName=bold,
        fontSize=16,
        leading=19,
        textColor=colors.HexColor("#1F3A5F"),
    )
    meta_style = ParagraphStyle(
        "export-meta",
        fontName=regular,
        fontSize=8,
        leading=10,
        textColor=colors.HexColor("#475569"),
    )
    section_style = ParagraphStyle(
        "export-section",
        fontName=bold,
        fontSize=10,
        leading=12,
        textColor=colors.HexColor("#1F3A5F"),
        spaceBefore=4,
    )
    story: list[Any] = [
        Paragraph(escape(dataset.title), title_style),
        Spacer(1, 4),
        Paragraph(
            f"Generated: {generated.strftime('%d.%m.%Y %H:%M UTC')} &nbsp;&nbsp; "
            f"Filters: {escape(_filters_text(dataset.filters))}",
            meta_style,
        ),
        Spacer(1, 8),
    ]
    for index, table in enumerate(dataset.tables):
        if index > 0:
            story.append(PageBreak())
        story.append(Paragraph(f"{escape(table.title)} ({len(table.rows)} records)", section_style))
        story.append(Spacer(1, 4))
        story.append(
            _pdf_table(
                table,
                available_width=page_size[0] - 36,
                regular=regular,
                bold=bold,
            )
        )
        if not table.rows:
            story.append(Spacer(1, 6))
            story.append(Paragraph("No records matched the active filters.", meta_style))

    def footer(canvas: Any, doc: Any) -> None:
        canvas.saveState()
        canvas.setFont(regular, 6)
        canvas.setFillColor(colors.HexColor("#64748B"))
        canvas.drawString(18, 12, f"Yasmina · {dataset.title}")
        canvas.drawRightString(page_size[0] - 18, 12, f"Page {doc.page}")
        canvas.restoreState()

    document.build(story, onFirstPage=footer, onLaterPages=footer)
    return buffer.getvalue()


def export_filename(
    dataset: ExportDataset,
    format_name: ExportFormat,
    *,
    generated_at: datetime | None = None,
) -> str:
    generated = (generated_at or datetime.now(UTC)).astimezone(UTC)
    return f"{dataset.filename_base}-{generated.date().isoformat()}.{format_name}"


def export_media_type(format_name: ExportFormat) -> str:
    return _MEDIA_TYPES[format_name]
