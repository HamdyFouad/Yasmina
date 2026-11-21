"""Excel parsing and template generation for supplier bulk imports."""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass
from io import BytesIO
from zipfile import BadZipFile

from openpyxl import Workbook, load_workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter
from openpyxl.utils.exceptions import InvalidFileException
from openpyxl.worksheet.worksheet import Worksheet
from pydantic import ValidationError

from src.api.schemas import SupplierContactPayload, SupplierPayload

__all__ = [
    "MAX_SUPPLIER_IMPORT_BYTES",
    "MAX_SUPPLIER_IMPORT_ROWS",
    "SUPPLIER_TEMPLATE_FILENAME",
    "SupplierImportError",
    "SupplierImportRow",
    "build_supplier_template",
    "parse_supplier_workbook",
]

MAX_SUPPLIER_IMPORT_BYTES = 5 * 1024 * 1024
MAX_SUPPLIER_IMPORT_ROWS = 1_000
SUPPLIER_TEMPLATE_FILENAME = "yasmina-supplier-import-template.xlsx"

_HEADER_RE = re.compile(r"[^a-z0-9]+")
_INTEGER_RE = re.compile(r"^\d+$")

# Common spreadsheet labels are accepted in addition to the canonical headers.
_HEADER_ALIASES = {
    "supplier": "name",
    "supplier_name": "name",
    "firma": "name",
    "lieferant": "name",
    "legalname": "legal_name",
    "e_mail": "email",
    "mail": "email",
    "telephone": "phone",
    "telefon": "phone",
    "address": "street",
    "strasse": "street",
    "stra_e": "street",
    "zip": "postal_code",
    "plz": "postal_code",
    "ort": "city",
    "stadt": "city",
    "country": "country_code",
    "land": "country_code",
    "payment": "payment_terms",
    "zahlungsbedingungen": "payment_terms",
    "categories": "product_categories",
    "product_category": "product_categories",
    "kategorien": "product_categories",
    "kategorie": "product_categories",
    "produkte": "product_categories",
    "sortiment": "product_categories",
    "webseite": "website",
    "web_site": "website",
    "delivery": "delivery_days",
    "lieferzeit": "delivery_days",
    "note": "notes",
    "notizen": "notes",
    "bemerkung": "notes",
    "active": "is_active",
    "aktiv": "is_active",
    "contact": "contact_name",
    "ansprechpartner": "contact_name",
    "contact_position": "contact_role",
    "contact_mail": "contact_email",
    "contact_telephone": "contact_phone",
}


@dataclass(frozen=True, slots=True)
class _Column:
    header: str
    label: str
    required: bool
    description: str
    width: int


_COLUMNS: tuple[_Column, ...] = (
    _Column("name", "Supplier name", True, "Unique supplier name, max. 256 characters.", 32),
    _Column("legal_name", "Legal name", False, "Registered legal name.", 32),
    _Column("email", "E-mail", False, "General supplier e-mail address.", 30),
    _Column("phone", "Phone", False, "General supplier phone number.", 22),
    _Column("website", "Website", False, "Supplier website URL.", 36),
    _Column(
        "product_categories",
        "Product categories",
        False,
        "Semicolon-separated categories, e.g. Tissue; Paper towels.",
        38,
    ),
    _Column("street", "Street", False, "Street and house number.", 26),
    _Column("postal_code", "Postal code", False, "Postal code.", 14),
    _Column("city", "City", False, "City.", 20),
    _Column("country_code", "Country code", False, "Two-letter ISO code; defaults to DE.", 16),
    _Column("payment_terms", "Payment terms", False, "Payment terms text.", 30),
    _Column("delivery_days", "Delivery days", False, "Whole number from 0 to 365.", 16),
    _Column("notes", "Notes", False, "Free-text notes, max. 4000 characters.", 36),
    _Column("is_active", "Active", False, "TRUE or FALSE; defaults to TRUE.", 12),
    _Column("contact_name", "Contact name", False, "Primary contact name.", 24),
    _Column("contact_role", "Contact role", False, "Primary contact role or position.", 22),
    _Column("contact_email", "Contact e-mail", False, "Primary contact e-mail address.", 30),
    _Column("contact_phone", "Contact phone", False, "Primary contact phone number.", 22),
)

_CANONICAL_HEADERS = {column.header for column in _COLUMNS}
_REQUIRED_HEADERS = {column.header for column in _COLUMNS if column.required}


class SupplierImportError(ValueError):
    """Raised when a supplier workbook cannot be parsed or validated."""

    def __init__(self, errors: Sequence[str]) -> None:
        self.errors = tuple(errors)
        super().__init__("\n".join(self.errors))


@dataclass(frozen=True, slots=True)
class SupplierImportRow:
    """One validated supplier row with its original worksheet row number."""

    row_number: int
    payload: SupplierPayload


def _normalise_header(value: object) -> str:
    if not isinstance(value, str):
        raise SupplierImportError(["The first sheet must start with a header row."])
    key = _HEADER_RE.sub("_", value.strip().lower()).strip("_")
    return _HEADER_ALIASES.get(key, key)


def _text(value: object) -> str | None:
    if value is None:
        return None
    if isinstance(value, bool):
        return "TRUE" if value else "FALSE"
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    text = str(value).strip()
    return text or None


def _integer(value: object) -> int | None:
    if value is None:
        return None
    if isinstance(value, bool):
        raise ValueError("must be a whole number")
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        if not value.is_integer():
            raise ValueError("must be a whole number")
        return int(value)
    text = _text(value)
    if text is None:
        return None
    if not _INTEGER_RE.fullmatch(text):
        raise ValueError("must be a whole number")
    return int(text)


def _boolean(value: object) -> bool:
    if value is None:
        return True
    if isinstance(value, bool):
        return value
    text = _text(value)
    if text is None:
        return True
    normalised = text.casefold()
    if normalised in {"true", "yes", "ja", "1", "active", "aktiv", "wahr"}:
        return True
    if normalised in {"false", "no", "nein", "0", "inactive", "inaktiv", "falsch"}:
        return False
    raise ValueError("must be TRUE or FALSE")


def _validation_message(row_number: int, exc: ValidationError) -> str:
    messages = []
    for issue in exc.errors():
        location = ".".join(str(part) for part in issue["loc"])
        messages.append(f"{location}: {issue['msg']}")
    return f"Row {row_number}: " + "; ".join(messages)


def _parse_headers(header_row: Sequence[object]) -> dict[int, str]:
    headers: dict[int, str] = {}
    for index, value in enumerate(header_row):
        if value is None or (isinstance(value, str) and not value.strip()):
            continue
        header = _normalise_header(value)
        if header not in _CANONICAL_HEADERS:
            raise SupplierImportError([f"Unknown column {value!r} in the header row."])
        if header in headers.values():
            raise SupplierImportError([f"Duplicate column {value!r} in the header row."])
        headers[index] = header
    missing = sorted(_REQUIRED_HEADERS - set(headers.values()))
    if missing:
        raise SupplierImportError([f"Missing required column(s): {', '.join(missing)}."])
    return headers


def _row_payload(row: Sequence[object], headers: dict[int, str], row_number: int) -> SupplierPayload:
    values = {header: row[index] if index < len(row) else None for index, header in headers.items()}
    contact_name = _text(values.get("contact_name"))
    contact_email = _text(values.get("contact_email"))
    contact_phone = _text(values.get("contact_phone"))
    contact_role = _text(values.get("contact_role"))
    if contact_name is None and any(
        value is not None for value in (contact_email, contact_phone, contact_role)
    ):
        raise ValueError("Contact name is required when contact details are supplied.")

    raw_categories = _text(values.get("product_categories"))
    categories = (
        [part.strip() for part in re.split(r"[;,]", raw_categories) if part.strip()]
        if raw_categories is not None
        else []
    )
    data: dict[str, object] = {
        "name": _text(values.get("name")) or "",
        "legal_name": _text(values.get("legal_name")),
        "email": _text(values.get("email")),
        "phone": _text(values.get("phone")),
        "website": _text(values.get("website")),
        "product_categories": categories,
        "street": _text(values.get("street")),
        "postal_code": _text(values.get("postal_code")),
        "city": _text(values.get("city")),
        "country_code": _text(values.get("country_code")) or "DE",
        "payment_terms": _text(values.get("payment_terms")),
        "notes": _text(values.get("notes")),
        "is_active": _boolean(values.get("is_active")),
        "contacts": [],
    }
    try:
        data["delivery_days"] = _integer(values.get("delivery_days"))
    except ValueError as exc:
        raise ValueError(f"delivery_days {exc}") from exc
    if contact_name is not None:
        data["contacts"] = [
            SupplierContactPayload(
                name=contact_name,
                role=contact_role,
                email=contact_email,
                phone=contact_phone,
                is_primary=True,
            )
        ]
    try:
        return SupplierPayload.model_validate(data)
    except ValidationError as exc:
        raise SupplierImportError([_validation_message(row_number, exc)]) from exc


def parse_supplier_workbook(data: bytes) -> list[SupplierImportRow]:
    """Parse and validate the first sheet of an XLSX supplier workbook.

    The whole file is validated before anything is persisted. Blank rows are
    ignored; every other row becomes a :class:`SupplierImportRow`.
    """

    if not data:
        raise SupplierImportError(["The uploaded workbook is empty."])
    if len(data) > MAX_SUPPLIER_IMPORT_BYTES:
        raise SupplierImportError(
            [f"The workbook exceeds the {MAX_SUPPLIER_IMPORT_BYTES // (1024 * 1024)} MB limit."]
        )
    try:
        workbook = load_workbook(
            BytesIO(data),
            read_only=True,
            data_only=True,
            keep_links=False,
        )
    except (BadZipFile, InvalidFileException, KeyError, OSError, ValueError) as exc:
        raise SupplierImportError(["The file is not a valid .xlsx workbook."]) from exc

    try:
        sheet: Worksheet = workbook["Suppliers"] if "Suppliers" in workbook.sheetnames else workbook.active
        rows = sheet.iter_rows(values_only=True)
        try:
            header_row = next(rows)
        except StopIteration as exc:
            raise SupplierImportError(["The workbook has no header row."]) from exc
        headers = _parse_headers(header_row)

        parsed: list[SupplierImportRow] = []
        errors: list[str] = []
        data_rows = 0
        for row_number, row in enumerate(rows, start=2):
            if all(value is None or (isinstance(value, str) and not value.strip()) for value in row):
                continue
            data_rows += 1
            if data_rows > MAX_SUPPLIER_IMPORT_ROWS:
                raise SupplierImportError(
                    [f"The workbook exceeds the {MAX_SUPPLIER_IMPORT_ROWS} supplier row limit."]
                )
            try:
                payload = _row_payload(row, headers, row_number)
            except SupplierImportError as exc:
                errors.extend(exc.errors)
                continue
            except ValueError as exc:
                errors.append(f"Row {row_number}: {exc}")
                continue
            parsed.append(SupplierImportRow(row_number=row_number, payload=payload))
    finally:
        workbook.close()

    if not parsed and not errors:
        raise SupplierImportError(["The workbook contains no supplier rows."])

    seen: dict[str, int] = {}
    for item in parsed:
        key = item.payload.name.casefold()
        previous = seen.get(key)
        if previous is not None:
            errors.append(f"Row {item.row_number}: supplier name duplicates row {previous}.")
        else:
            seen[key] = item.row_number
    if errors:
        if len(errors) > 20:
            errors = errors[:20] + [f"... and {len(errors) - 20} more problem(s)."]
        raise SupplierImportError(errors)
    return parsed


def build_supplier_template() -> bytes:
    """Build the downloadable XLSX template, including instructions."""

    workbook = Workbook()
    suppliers = workbook.active
    suppliers.title = "Suppliers"
    header_fill = PatternFill("solid", fgColor="1D4ED8")
    header_font = Font(bold=True, color="FFFFFF")
    for index, column in enumerate(_COLUMNS, start=1):
        cell = suppliers.cell(row=1, column=index, value=column.header)
        cell.fill = header_fill
        cell.font = header_font
        cell.alignment = Alignment(horizontal="left", vertical="center")
        suppliers.column_dimensions[get_column_letter(index)].width = column.width
    suppliers.freeze_panes = "A2"
    suppliers.auto_filter.ref = f"A1:{get_column_letter(len(_COLUMNS))}1"

    instructions = workbook.create_sheet("Instructions")
    instructions.append(["Column", "Required", "Format / example"])
    for column in _COLUMNS:
        instructions.append(
            [f"{column.header} ({column.label})", "Yes" if column.required else "No", column.description]
        )
    instructions.append([])
    instructions.append(["Notes", "", "One supplier per row. Blank rows are ignored."])
    instructions.append(["Limits", "", f"Maximum {MAX_SUPPLIER_IMPORT_ROWS} rows and 5 MB."])
    instructions.append(
        ["Example", "", "Hygiene Partner Nord GmbH | DE | 30 days net | 7 | TRUE | Erika Muster"]
    )
    instructions.column_dimensions["A"].width = 22
    instructions.column_dimensions["B"].width = 12
    instructions.column_dimensions["C"].width = 78
    for cell in instructions[1]:
        cell.fill = header_fill
        cell.font = header_font
    instructions.freeze_panes = "A2"

    workbook.properties.title = "Yasmina supplier import template"
    output = BytesIO()
    workbook.save(output)
    workbook.close()
    return output.getvalue()
