"""Idempotent CSV import for private-sector purchase opportunities.

The Private Purchases dashboard accepts operator CSV exports (the schema of
``data/private_purchases_seed.csv``): one header row, comma/semicolon/tab
delimited, UTF-8 with or without BOM (Windows-1252 is accepted as a fallback).
Multi-value columns (``cpv_categories``, ``cpv_codes``, ``matched_keywords``)
are separated by ``;``, ``,`` or ``|``.

Rows are validated one at a time so a single bad row never discards the rest of
the file, and every parsed row is upserted through
:class:`~src.repositories.private_purchase_repository.PrivateOpportunityRepository`
so re-importing the same file updates descriptive fields without deleting rows
or resetting workflow status, customer/supplier links and saved drafts.

Spreadsheet formula-injection is neutralized on the way in: values that start
with ``=``, ``+``, ``-`` or ``@`` are apostrophe-prefixed unless they are
phone-like numbers (``+49 7940 15-0``), which must survive untouched.
"""

from __future__ import annotations

import csv
import io
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from urllib.parse import urlsplit

from src.models.enums import PrivateCompanyType, PrivateRecordType
from src.repositories.private_purchase_repository import PrivateOpportunityInput
from src.services.cpv_registry import (
    CPV_CATEGORIES,
    CPV_CATEGORY_BY_SLUG,
    category_for_cpv,
)

__all__ = [
    "MAX_PRIVATE_IMPORT_BYTES",
    "MAX_PRIVATE_IMPORT_ROWS",
    "PRIVATE_IMPORT_COLUMNS",
    "PrivateImportError",
    "PrivateImportParse",
    "PrivateImportRow",
    "parse_private_purchase_csv",
]

MAX_PRIVATE_IMPORT_BYTES = 5 * 1024 * 1024
MAX_PRIVATE_IMPORT_ROWS = 1_000

_HEADER_RE = re.compile(r"[^a-z0-9]+")
_MULTI_VALUE_RE = re.compile(r"[;,|]+")
_CPV_TOKEN_RE = re.compile(r"^(\d{4,8})(?:-(\d))?$")
_PHONE_LIKE_RE = re.compile(r"^[+-][\d\s()/.\-]*$")
_FORMULA_PREFIXES = ("=", "+", "-", "@")

PRIVATE_IMPORT_COLUMNS: tuple[str, ...] = (
    "record_type",
    "company_name",
    "company_type",
    "source_url",
    "portal_registration_url",
    "title",
    "description",
    "cpv_categories",
    "cpv_codes",
    "matched_keywords",
    "street",
    "postal_code",
    "city",
    "bundesland",
    "country",
    "contact_email",
    "contact_phone",
    "website",
)
_REQUIRED_COLUMNS = ("record_type", "company_name", "source_url")

_HEADER_ALIASES: dict[str, str] = {
    "typ": "record_type",
    "eintragstyp": "record_type",
    "datensatztyp": "record_type",
    "unternehmen": "company_name",
    "unternehmensname": "company_name",
    "firma": "company_name",
    "company": "company_name",
    "name": "company_name",
    "unternehmenstyp": "company_type",
    "unternehmensart": "company_type",
    "firmenprofil": "company_type",
    "quelle": "source_url",
    "url": "source_url",
    "link": "source_url",
    "quell_url": "source_url",
    "quellurl": "source_url",
    "registrierung": "portal_registration_url",
    "registrierungs_url": "portal_registration_url",
    "portal_url": "portal_registration_url",
    "portal_registrierung": "portal_registration_url",
    "titel": "title",
    "bezeichnung": "title",
    "beschreibung": "description",
    "zusammenfassung": "description",
    "cpv_kategorien": "cpv_categories",
    "kategorie": "cpv_categories",
    "kategorien": "cpv_categories",
    "cpv_code": "cpv_codes",
    "cpv": "cpv_codes",
    "schlagworte": "matched_keywords",
    "schlagw_rter": "matched_keywords",
    "schlagwoerter": "matched_keywords",
    "keywords": "matched_keywords",
    "suchbegriffe": "matched_keywords",
    "strasse": "street",
    "stra_e": "street",
    "adresse": "street",
    "plz": "postal_code",
    "postleitzahl": "postal_code",
    "zip": "postal_code",
    "stadt": "city",
    "ort": "city",
    "region": "bundesland",
    "state": "bundesland",
    "land": "country",
    "country_code": "country",
    "email": "contact_email",
    "e_mail": "contact_email",
    "mail": "contact_email",
    "kontakt_email": "contact_email",
    "telefon": "contact_phone",
    "tel": "contact_phone",
    "phone": "contact_phone",
    "kontakt_telefon": "contact_phone",
    "webseite": "website",
    "website_url": "website",
    "homepage": "website",
    "web": "website",
}

_RECORD_TYPE_ALIASES = {
    "rfp": PrivateRecordType.PRIVATE_RFP,
    "private_rfp": PrivateRecordType.PRIVATE_RFP,
    "rfps": PrivateRecordType.PRIVATE_RFP,
    "supplier": PrivateRecordType.PRIVATE_SUPPLIER,
    "private_supplier": PrivateRecordType.PRIVATE_SUPPLIER,
    "lieferant": PrivateRecordType.PRIVATE_SUPPLIER,
    "buyer": PrivateRecordType.CORPORATE_BUYER_PORTAL,
    "buyer_portal": PrivateRecordType.CORPORATE_BUYER_PORTAL,
    "corporate_buyer_portal": PrivateRecordType.CORPORATE_BUYER_PORTAL,
    "einkauf": PrivateRecordType.CORPORATE_BUYER_PORTAL,
}

_COMPANY_TYPE_ALIASES = {
    "marketplace": PrivateCompanyType.B2B_MARKETPLACE,
    "b2b": PrivateCompanyType.B2B_MARKETPLACE,
    "b2b_marketplace": PrivateCompanyType.B2B_MARKETPLACE,
    "marktplatz": PrivateCompanyType.B2B_MARKETPLACE,
    "private": PrivateCompanyType.PRIVATE_ENTERPRISE,
    "enterprise": PrivateCompanyType.PRIVATE_ENTERPRISE,
    "private_enterprise": PrivateCompanyType.PRIVATE_ENTERPRISE,
    "hersteller": PrivateCompanyType.MANUFACTURER,
    "manufacturer": PrivateCompanyType.MANUFACTURER,
    "grosshandel": PrivateCompanyType.WHOLESALER,
    "großhandel": PrivateCompanyType.WHOLESALER,
    "wholesaler": PrivateCompanyType.WHOLESALER,
    "hotel": PrivateCompanyType.HOSPITALITY_HEALTHCARE,
    "klinik": PrivateCompanyType.HOSPITALITY_HEALTHCARE,
    "hospitality_healthcare": PrivateCompanyType.HOSPITALITY_HEALTHCARE,
    "facility": PrivateCompanyType.FACILITY_SERVICE,
    "facility_service": PrivateCompanyType.FACILITY_SERVICE,
    "dienstleister": PrivateCompanyType.FACILITY_SERVICE,
    "other": PrivateCompanyType.OTHER,
    "sonstiges": PrivateCompanyType.OTHER,
}

_CANONICAL_CPV_CODES: dict[str, str] = {}
for _category in CPV_CATEGORIES:
    for _entry in _category.codes:
        # The registry lists a couple of bases twice with different check
        # digits; keep the first canonical form for bare eight-digit input.
        _CANONICAL_CPV_CODES.setdefault(_entry.base, _entry.code)


class PrivateImportError(ValueError):
    """The uploaded file cannot be read as a private-purchases CSV."""


@dataclass(frozen=True, slots=True)
class PrivateImportRow:
    """One validated CSV row with its original 1-based spreadsheet number."""

    row_number: int
    record: PrivateOpportunityInput


@dataclass(frozen=True, slots=True)
class PrivateImportParse:
    """Result of parsing one CSV file, including per-row errors."""

    rows: tuple[PrivateImportRow, ...]
    data_rows: int
    skipped: int
    errors: tuple[str, ...]

    @property
    def records(self) -> tuple[PrivateOpportunityInput, ...]:
        return tuple(row.record for row in self.rows)

    @property
    def record_types(self) -> dict[str, int]:
        counts: dict[str, int] = {}
        for row in self.rows:
            value = row.record.record_type.value
            counts[value] = counts.get(value, 0) + 1
        return counts

    @property
    def cpv_categories(self) -> list[str]:
        return sorted({slug for row in self.rows for slug in row.record.cpv_categories})


def parse_private_purchase_csv(
    data: bytes,
    *,
    filename: str = "upload.csv",
) -> PrivateImportParse:
    """Parse and validate a private-purchases CSV file.

    Raises :class:`PrivateImportError` for structural problems (empty file,
    unreadable encoding, missing required header). Row-level problems are
    collected in ``errors`` and the row is skipped.
    """

    if not data or not data.strip():
        raise PrivateImportError("the uploaded CSV file is empty")
    if len(data) > MAX_PRIVATE_IMPORT_BYTES:
        limit = MAX_PRIVATE_IMPORT_BYTES // (1024 * 1024)
        raise PrivateImportError(f"CSV file exceeds {limit} MB")

    text = _decode(data)
    delimiter = _sniff_delimiter(text)
    reader = csv.reader(io.StringIO(text), delimiter=delimiter)
    try:
        header = next(reader)
    except StopIteration:  # pragma: no cover - guarded by the empty check above
        raise PrivateImportError("the CSV file has no header row") from None

    columns = _columns(header)
    missing = [name for name in _REQUIRED_COLUMNS if name not in columns]
    if missing:
        expected = ", ".join(PRIVATE_IMPORT_COLUMNS)
        raise PrivateImportError(
            "missing required column(s): " + ", ".join(missing) + f". Expected header: {expected}"
        )

    rows: list[PrivateImportRow] = []
    errors: list[str] = []
    seen: dict[str, int] = {}
    data_rows = 0
    for row_number, raw in enumerate(reader, start=2):
        if not any(cell.strip() for cell in raw):
            continue
        data_rows += 1
        if data_rows > MAX_PRIVATE_IMPORT_ROWS:
            raise PrivateImportError(f"CSV file has more than {MAX_PRIVATE_IMPORT_ROWS} data rows")
        values = {name: raw[index] if index < len(raw) else "" for name, index in columns.items()}
        try:
            record = _build_record(values, row_number=row_number, filename=filename)
        except ValueError as exc:
            errors.append(f"Row {row_number}: {exc}")
            continue
        first_row = seen.get(record.source_url)
        if first_row is not None:
            errors.append(
                f"Row {row_number}: duplicate source_url {record.source_url} "
                f"(already imported from row {first_row})"
            )
            continue
        seen[record.source_url] = row_number
        rows.append(PrivateImportRow(row_number=row_number, record=record))

    return PrivateImportParse(
        rows=tuple(rows),
        data_rows=data_rows,
        skipped=len(errors),
        errors=tuple(errors),
    )


def _decode(data: bytes) -> str:
    for encoding in ("utf-8-sig", "cp1252"):
        try:
            return data.decode(encoding)
        except UnicodeDecodeError:
            continue
    raise PrivateImportError("the CSV file is not valid UTF-8 or Windows-1252 text")


def _sniff_delimiter(text: str) -> str:
    try:
        return csv.Sniffer().sniff(text[:8192], delimiters=",;\t").delimiter
    except csv.Error:
        return ","


def _normalize_header(value: str) -> str:
    return _HEADER_RE.sub("_", value.strip().lower()).strip("_")


def _columns(header: Sequence[str]) -> dict[str, int]:
    columns: dict[str, int] = {}
    for index, raw in enumerate(header):
        name = _normalize_header(raw)
        if not name:
            continue
        canonical = _HEADER_ALIASES.get(name, name)
        if canonical in PRIVATE_IMPORT_COLUMNS and canonical not in columns:
            columns[canonical] = index
    return columns


def _build_record(
    values: Mapping[str, str],
    *,
    row_number: int,
    filename: str,
) -> PrivateOpportunityInput:
    # Imported lazily: :mod:`src.services.private_procurement` imports this
    # module, and both helpers belong to the discovery-side URL/region rules.
    from src.services.private_procurement import (
        normalize_source_url,
        resolve_private_bundesland,
    )

    record_type = _record_type(values.get("record_type", ""))
    company_name = _cell(values.get("company_name"))
    if not company_name:
        raise ValueError("company_name is required")
    if len(company_name) > 256:
        raise ValueError("company_name exceeds 256 characters")

    raw_url = _cell(values.get("source_url"))
    if not raw_url:
        raise ValueError("source_url is required")
    source_url = normalize_source_url(raw_url)
    if not source_url:
        raise ValueError(f"source_url {raw_url!r} is not an absolute http(s) URL")
    host = (urlsplit(source_url).hostname or "").lower()
    if not host:
        raise ValueError(f"source_url {raw_url!r} has no host")

    categories = _categories(values.get("cpv_categories", ""))
    codes = _codes(values.get("cpv_codes", ""), categories)
    if not categories:
        categories = _categories_from_codes(codes)

    country = _country(values.get("country", ""))
    city = _clip(_cell(values.get("city")), 128) or None
    postal_code = _clip(_cell(values.get("postal_code")), 16) or None
    bundesland = _clip(_cell(values.get("bundesland")), 64) or None
    if bundesland is None and country == "DE":
        bundesland = resolve_private_bundesland(city=city, postal_code=postal_code)

    return PrivateOpportunityInput(
        record_type=record_type,
        source_domain=host,
        source_url=source_url,
        source_label=host[:256],
        company_name=company_name,
        company_type=_company_type(values.get("company_type", ""), record_type),
        title=_clip(_cell(values.get("title")), 512) or None,
        description=_clip(_cell(values.get("description")), 4000) or None,
        street=_clip(_cell(values.get("street")), 256) or None,
        postal_code=postal_code,
        city=city,
        bundesland=bundesland,
        country=country,
        contact_email=_clip(_contact_email(values.get("contact_email")), 320) or None,
        contact_phone=_clip(_cell(values.get("contact_phone")), 64) or None,
        website=_url_or_none(values.get("website"), 500),
        portal_registration_url=_url_or_none(values.get("portal_registration_url"), 1000),
        cpv_categories=categories,
        cpv_codes=codes,
        matched_keywords=_keywords(values.get("matched_keywords", "")),
        raw_metadata={
            "import": {
                "source": "csv",
                "filename": filename[:200],
                "row": row_number,
            }
        },
    )


def _cell(value: str | None) -> str:
    """Strip control characters and neutralize spreadsheet formulas."""

    text = (value or "").replace("\x00", "").strip()
    if text.startswith(_FORMULA_PREFIXES) and not _PHONE_LIKE_RE.match(text):
        return f"'{text}"
    return text


def _clip(value: str, limit: int) -> str:
    return value[:limit]


def _contact_email(value: str | None) -> str:
    text = _cell(value)
    return text.removeprefix("mailto:").strip()


def _url_or_none(value: str | None, limit: int) -> str | None:
    text = _cell(value)
    if not text:
        return None
    if not text.lower().startswith(("http://", "https://")):
        return None
    return text[:limit]


def _split_terms(raw: str) -> list[str]:
    return [token.strip() for token in _MULTI_VALUE_RE.split(raw) if token.strip()]


def _record_type(raw: str) -> PrivateRecordType:
    token = raw.strip().lower()
    if not token:
        raise ValueError("record_type is required")
    resolved = _RECORD_TYPE_ALIASES.get(token)
    if resolved is None:
        allowed = ", ".join(value.value for value in PrivateRecordType)
        raise ValueError(f"unknown record_type {raw!r}; expected one of {allowed}")
    return resolved


def _company_type(raw: str, record_type: PrivateRecordType) -> PrivateCompanyType:
    token = raw.strip().lower()
    if not token:
        if record_type is PrivateRecordType.PRIVATE_SUPPLIER:
            return PrivateCompanyType.OTHER
        return PrivateCompanyType.PRIVATE_ENTERPRISE
    resolved = _COMPANY_TYPE_ALIASES.get(token)
    if resolved is None:
        allowed = ", ".join(value.value for value in PrivateCompanyType)
        raise ValueError(f"unknown company_type {raw!r}; expected one of {allowed}")
    return resolved


def _country(raw: str) -> str:
    token = _cell(raw).upper() or "DE"
    if len(token) != 2 or not token.isalpha():
        raise ValueError(f"invalid country {raw!r}; expected a two-letter ISO code such as DE")
    return token


def _categories(raw: str) -> tuple[str, ...]:
    slugs: list[str] = []
    for token in _split_terms(raw):
        slug = token.lower()
        if slug not in CPV_CATEGORY_BY_SLUG:
            allowed = ", ".join(sorted(CPV_CATEGORY_BY_SLUG))
            raise ValueError(f"unknown CPV category {token!r}; expected one of {allowed}")
        if slug not in slugs:
            slugs.append(slug)
    return tuple(slugs)


def _categories_from_codes(codes: Sequence[str]) -> tuple[str, ...]:
    slugs: list[str] = []
    for code in codes:
        category = category_for_cpv(code)
        if category is not None and category.slug not in slugs:
            slugs.append(category.slug)
    return tuple(slugs)


def _codes(raw: str, categories: Sequence[str]) -> tuple[str, ...]:
    codes: list[str] = []
    for token in _split_terms(raw):
        match = _CPV_TOKEN_RE.fullmatch(token)
        if match is None:
            raise ValueError(
                f"invalid CPV code {token!r}; expected eight digits with an optional check digit"
            )
        digits, check = match.groups()
        if len(digits) != 8:
            raise ValueError(f"invalid CPV code {token!r}; eight digits are required")
        # Keep an explicit check digit from the file; complete bare bases from
        # the shared registry so filtering works for hand-written CSVs too.
        canonical = f"{digits}-{check}" if check else _CANONICAL_CPV_CODES.get(digits, digits)
        if canonical not in codes:
            codes.append(canonical)
    if codes:
        return tuple(codes)
    for slug in categories:
        category = CPV_CATEGORY_BY_SLUG[slug]
        for entry in category.codes:
            if entry.code not in codes:
                codes.append(entry.code)
    return tuple(codes)


def _keywords(raw: str) -> tuple[str, ...]:
    keywords: list[str] = []
    for token in _split_terms(raw):
        keyword = _clip(token, 80)
        if keyword and keyword.casefold() not in {value.casefold() for value in keywords}:
            keywords.append(keyword)
        if len(keywords) >= 25:
            break
    return tuple(keywords)
