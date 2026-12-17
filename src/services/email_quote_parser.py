"""Deterministic (and optional DeepSeek-assisted) supplier quote extraction."""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from decimal import Decimal, InvalidOperation
from typing import Any

from bs4 import BeautifulSoup
from starlette.concurrency import run_in_threadpool

from src.agents.deepseek import DeepSeekClient, DeepSeekUnavailable
from src.config import Settings
from src.models.email_quotes import ExtractedQuoteLine, ExtractedQuoteTier, ExtractedSupplierQuote
from src.models.enums import EmailQuoteParseStatus

__all__ = [
    "EmailQuoteParser",
    "ParsedEmailQuote",
    "QuoteAttachmentText",
    "attachment_source_label",
    "parse_supplier_quote",
]

logger = logging.getLogger("yasmina.email_quote_parser")

_HEADER_HINTS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("position", ("pos", "position", "item no", "item no.", "nr.")),
    (
        "description",
        (
            "artikel",
            "beschreibung",
            "spezifikation",
            "description",
            "produkt",
            "product",
            "bezeichnung",
        ),
    ),
    ("quantity", ("menge", "quantity", "qty", "qty.", "anzahl", "stückzahl")),
    ("unit", ("verkaufseinheit", "einheit", "unit", "ve", "packung")),
    ("unit_price", ("preis je", "einzelpreis", "unit price", "price per", "price", "preis")),
    (
        "total",
        ("line total", "total price", "net total", "gesamt", "summe", "total", "betrag", "amount"),
    ),
    ("minimum_order_quantity", ("moq", "mindestbestellmenge", "mindestmenge", "minimum order")),
    (
        "pack_size",
        (
            "pack size",
            "packungsgröße",
            "packungsgroesse",
            "packungsinhalt",
            "units per pack",
            "pcs/pack",
            "stück/pack",
            "stueck/pack",
            "inhalt",
        ),
    ),
    (
        "volume_tiers",
        ("staffelpreis", "staffel", "volume price", "volume tier", "price break", "ab menge"),
    ),
    ("lead_time", ("lieferzeit", "lead time", "delivery time", "liefertermin")),
)

_AMOUNT_RE = re.compile(r"[+-]?\d[\d.\s]*(?:[,.]\d{1,4})?")
_TOTAL_RE = re.compile(
    r"(?<![A-Za-z])(?:grand[ \t]*total|gesamt(?:betrag|summe)?|summe|total)"
    r"[ \t]*(?:netto|net)?[ \t]*[:\-]?[ \t]*(?:€|eur|usd|chf)?[ \t]*"
    r"([+-]?\d[\d., \t]*(?:[,.]\d{1,4}))",
    re.IGNORECASE,
)
_LEAD_RE = re.compile(
    r"(?:lieferzeit|liefertermin|lead[ \t]*time|delivery[ \t]*time)[ \t]*[:\-]?[ \t]*([^\n;|]{1,100})",
    re.IGNORECASE,
)
_MOQ_RE = re.compile(
    r"(?:moq|mindestbestellmenge|mindestmenge|minimum[ \t]+order[ \t]+quantity)"
    r"[ \t]*[:\-]?[ \t]*([^\n;|]{1,100})",
    re.IGNORECASE,
)
_PAYMENT_RE = re.compile(
    r"(?:zahlungsbedingungen|payment[ \t]+terms)[ \t]*[:\-]?[ \t]*([^\n;|]{1,140})",
    re.IGNORECASE,
)
_VALIDITY_RE = re.compile(
    r"(?:angebotsgültigkeit|angebotsgueltigkeit|gültigkeit|gueltigkeit|gültig[ \t]+bis|"
    r"quotation[ \t]+validity|validity|valid[ \t]+until)[ \t]*[:\-]?[ \t]*([^\n;|]{1,100})",
    re.IGNORECASE,
)
_QUOTE_REF_RE = re.compile(
    r"(?:angebotsnummer|angebot[ \t]*nr\.?|quote[ \t]*(?:no\.?|number|reference)|"
    r"quotation[ \t]*(?:no\.?|number|reference)?|quotation[ \t]*#?)"
    r"[ \t]*[:\-]?[ \t]*([A-Za-z0-9][A-Za-z0-9._/\-]{2,63})",
    re.IGNORECASE,
)
_AMOUNT_TOKEN_RE = re.compile(r"(?<![\d.,])\d{1,3}(?:[.,]\d{3})*[.,]\d{1,4}(?![\d.,])")
_POSITION_RE = re.compile(r"^[ \t]*(?:pos\.?[ \t]*)?(?P<position>\d{1,3}(?:[.,]\d+)?)[ \t]+", re.IGNORECASE)
_QUANTITY_UNIT_RE = re.compile(
    r"(?P<quantity>\d{1,5}(?:[.,]\d+)?)[ \t]*"
    r"(?P<unit>[A-Za-zÄÖÜäöüß][A-Za-zÄÖÜäöüß./\-]{0,15})?[ \t]*$"
)
_METADATA_LINE_RE = re.compile(
    r"^[ \t]*(?:sub[ \t]*total|total|vat|tax|summe|zwischensumme|gesamt|netto|brutto|"
    r"shipping|freight|discount|rabatt|payment|zahlung|lead[ \t]*time|lieferzeit|"
    r"validity|gültig|gueltig|quotation|quote|angebot|invoice|rechnung|date|datum|"
    r"page|seite|staffel\w*|volume[ \t]*price|price[ \t]*break|pack[ \t]*size|"
    r"packungsgröße|packungsgroesse|packungsinhalt|units?[ \t]*per[ \t]*(?:pack|carton)|"
    r"pcs\.?[ \t]*/[ \t]*(?:pack|carton)|stück[ \t]*/[ \t]*(?:pack|karton)|"
    r"incoterms?|lieferbedingung\w*|delivery[ \t]+terms?|versandart)\b",
    re.IGNORECASE,
)
_DESCRIPTION_LINE_RE = re.compile(r"^[ \t]*[A-Za-zÄÖÜäöüß][A-Za-zÄÖÜäöüß0-9 .,()/+&'\-]{5,}[ \t]*$")
_NUMERIC_TOKEN_RE = re.compile(
    r"^[ \t]*(?:€|eur|usd|chf)?[ \t]*\d{1,3}(?:[., \t]\d{3})*(?:[.,]\d{1,4})?[ \t]*"
    r"(?:€|eur|usd|chf|%|rolls?|packs?|pcs\.?|stk\.?|stück|karton|palette|tage|days?)?[ \t]*$",
    re.IGNORECASE,
)
_QUANTITY_TOKEN_RE = re.compile(r"^\d{1,5}(?:[.,]\d+)?$")
_UNIT_TOKEN_RE = re.compile(
    r"^(?:rolls?|packs?|pcs\.?|pieces?|units?|stk\.?|stück|karton|box(?:es)?|"
    r"palette|bags?|sacks?|liter|l|kg|m)$",
    re.IGNORECASE,
)
_INCOTERM_RE = re.compile(
    r"(?:incoterms?|lieferbedingung(?:en)?|delivery[ \t]+terms?|versandart)"
    r"[ \t]*[:\-]?[ \t]*([A-Za-z]{3,12})",
    re.IGNORECASE,
)
_INCOTERM_CODES = frozenset({"DAP", "DDP", "FCA", "EXW", "CPT", "CIP", "FOB", "CFR", "CIF", "DAT", "DDU"})
_PACK_UNIT_RE = re.compile(r"(?:mit|mit[ \t]+|x|×)[ \t]*(\d{1,6})", re.IGNORECASE)
_PACK_SIZE_TEXT_RE = re.compile(
    r"(?:pack[ \t]*size|packungsgröße|packungsgroesse|packungsinhalt|units?[ \t]+per[ \t]+(?:pack|carton)|"
    r"pcs\.?[ \t]*/[ \t]*(?:pack|carton)|stück[ \t]*/[ \t]*(?:pack|karton)|inhalt)"
    r"[ \t]*[:\-]?[ \t]*(\d[\d.,]*)",
    re.IGNORECASE,
)
_PACK_SIZE_PER_RE = re.compile(
    r"(\d[\d.,]*)[ \t]*(?:stück|stueck|pcs\.?|pieces?|units?)[ \t]*(?:pro|/|je)[ \t]*"
    r"(?:pack|packung|karton|carton|box)",
    re.IGNORECASE,
)
_TIER_CONTEXT_RE = re.compile(
    r"(?:staffel\w*|volume[ \t]*price|volume[ \t]*tier|price[ \t]*break|\bab[ \t]+\d|\bfrom[ \t]+\d)",
    re.IGNORECASE,
)
_TIER_RE = re.compile(
    r"(?:ab|from)?[ \t]*(\d+(?:[.,]\d+)?)[ \t]*[^\d:=\n]{0,24}[:=]?[ \t]*(\d(?:[\d.,]*\d)?)",
    re.IGNORECASE,
)


@dataclass(frozen=True, slots=True)
class QuoteAttachmentText:
    filename: str
    text: str


def attachment_source_label(filename: str) -> str:
    """Human-readable evidence prefix that names the attachment type."""

    suffix = filename.rsplit(".", 1)[-1].casefold() if "." in filename else ""
    if suffix == "pdf":
        return f"PDF attachment: {filename}"
    return f"Attachment: {filename}"


@dataclass(frozen=True, slots=True)
class ParsedEmailQuote:
    status: EmailQuoteParseStatus
    quote: ExtractedSupplierQuote

    def as_json(self) -> dict[str, Any]:
        return self.quote.model_dump(mode="json")


def _clean(value: str | None) -> str:
    return re.sub(r"\s+", " ", value or "").strip()


def _normalize_header(value: str) -> str:
    return re.sub(r"[^a-z0-9äöüß ]+", " ", value.casefold()).strip()


def _header_map(cells: list[str]) -> dict[str, int]:
    """Map header cells to quote fields, preferring the most specific match.

    A cell such as ``Preis je VE`` contains both the unit hint ``ve`` and the
    price hint ``preis je``; scoring by the longest matched phrase keeps the
    price column from being mistaken for the unit column.
    """

    mapping: dict[str, int] = {}
    for index, cell in enumerate(cells):
        normalized = _normalize_header(cell)
        if not normalized:
            continue
        best_field: str | None = None
        best_word = ""
        for field, words in _HEADER_HINTS:
            if field in mapping:
                continue
            if field == "unit_price" and "staffel" in normalized:
                continue
            for word in words:
                if word in normalized and len(word) > len(best_word):
                    best_field = field
                    best_word = word
        if best_field is not None:
            mapping[best_field] = index
    return mapping


def _cell(cells: list[str], mapping: dict[str, int], field: str) -> str | None:
    index = mapping.get(field)
    if index is None or index >= len(cells):
        return None
    value = cells[index].strip()
    return value or None


def _parse_decimal(value: str | None) -> Decimal | None:
    if value is None:
        return None
    raw = value.strip().replace("\u00a0", " ")
    if not raw or raw.casefold() in {"not provided", "n/a", "na", "-", "—", "auf anfrage"}:
        return None
    raw = re.sub(r"(?i)\b(eur|euro|netto|net|zzgl\.?|mwst\.?|ust\.?)\b", " ", raw)
    raw = raw.replace("€", " ").replace("%", " ")
    raw = re.sub(r"[^0-9,.\-]", "", raw)
    if not raw or raw in {"-", ".", ","}:
        return None
    if "," in raw and "." in raw:
        if raw.rfind(",") > raw.rfind("."):
            raw = raw.replace(".", "").replace(",", ".")
        else:
            raw = raw.replace(",", "")
    elif "," in raw:
        if raw.count(",") > 1:
            parts = raw.split(",")
            raw = "".join(parts[:-1]) + "." + parts[-1]
        else:
            raw = raw.replace(",", ".")
    elif raw.count(".") > 1:
        parts = raw.split(".")
        if all(len(part) == 3 for part in parts[1:]) and _is_nonzero_integer(parts[0]):
            raw = "".join(parts)
        else:
            raw = "".join(parts[:-1]) + "." + parts[-1]
    elif "." in raw:
        before, after = raw.split(".", 1)
        # ``0.045`` / ``-0.045`` are decimal prices with three decimals, not
        # German thousands groupings. Only a non-zero integer prefix followed
        # by exactly three digits may be a thousands separator.
        if len(after) == 3 and _is_nonzero_integer(before):
            raw = before + after
    try:
        return Decimal(raw)
    except InvalidOperation:
        return None


def _is_nonzero_integer(value: str) -> bool:
    if not value:
        return False
    digits = value[1:] if value.startswith("-") else value
    return bool(digits) and digits.isdigit() and any(char != "0" for char in digits)


def _decimal_text(value: Decimal | None) -> str | None:
    if value is None:
        return None
    text = format(value, "f")
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    return text or "0"


def _parse_pack_size(value: str | None) -> int | None:
    if not value:
        return None
    match = re.search(r"\d[\d.,]*", value)
    if match is None:
        return None
    raw = re.sub(r"[.,]", "", match.group(0))
    if not raw.isdigit():
        return None
    size = int(raw)
    return size if 0 < size <= 1_000_000 else None


def _pack_size_from_unit(unit: str | None) -> int | None:
    if not unit:
        return None
    match = _PACK_UNIT_RE.search(unit)
    if match is not None:
        size = int(match.group(1))
        return size if 0 < size <= 1_000_000 else None
    for pattern in (_PACK_SIZE_TEXT_RE, _PACK_SIZE_PER_RE):
        found = pattern.search(unit)
        if found is not None:
            fallback_size = _parse_pack_size(found.group(1))
            if fallback_size is not None:
                return fallback_size
    return None


def _pack_size_from_text(text: str) -> int | None:
    for pattern in (_PACK_SIZE_TEXT_RE, _PACK_SIZE_PER_RE):
        match = pattern.search(text)
        if match is not None:
            size = _parse_pack_size(match.group(1))
            if size is not None:
                return size
    return None


def _tiers_from_text(text: str) -> list[ExtractedQuoteTier]:
    """Extract volume tiers from non-tabular text without inventing pairs."""

    tiers: list[ExtractedQuoteTier] = []
    seen: set[str] = set()
    for line in text.splitlines():
        if not _TIER_CONTEXT_RE.search(line):
            continue
        for tier in _parse_tiers(line):
            if tier.min_quantity not in seen:
                seen.add(tier.min_quantity)
                tiers.append(tier)
    if not tiers and _TIER_CONTEXT_RE.search(text):
        for tier in _parse_tiers(text):
            if tier.min_quantity not in seen:
                seen.add(tier.min_quantity)
                tiers.append(tier)
    return sorted(tiers, key=lambda tier: Decimal(tier.min_quantity))


def _parse_tiers(value: str | None) -> list[ExtractedQuoteTier]:
    if not value:
        return []
    tiers: list[ExtractedQuoteTier] = []
    seen: set[str] = set()
    for match in _TIER_RE.finditer(value):
        minimum = _parse_decimal(match.group(1))
        price = _parse_decimal(match.group(2))
        if minimum is None or price is None or minimum <= 0:
            continue
        minimum_text = _decimal_text(minimum)
        if minimum_text is None or minimum_text in seen:
            continue
        seen.add(minimum_text)
        tiers.append(
            ExtractedQuoteTier(
                min_quantity=minimum_text,
                unit_price_net=_decimal_text(price) or "0",
            )
        )
    return sorted(tiers, key=lambda tier: Decimal(tier.min_quantity))


def _incoterms(text: str) -> str | None:
    for match in _INCOTERM_RE.finditer(text):
        candidate = match.group(1).strip().upper()
        if candidate in _INCOTERM_CODES:
            return candidate
    for code in sorted(_INCOTERM_CODES):
        if re.search(rf"(?<![A-Za-z]){code}(?![A-Za-z])", text, re.IGNORECASE):
            return code
    return None


def _cell_row(cells: list[str], mapping: dict[str, int], source: str) -> ExtractedQuoteLine | None:
    description = _cell(cells, mapping, "description")
    if description is None:
        return None
    unit_price = _parse_decimal(_cell(cells, mapping, "unit_price"))
    total = _parse_decimal(_cell(cells, mapping, "total"))
    quantity = _parse_decimal(_cell(cells, mapping, "quantity"))
    if unit_price is None and total is None:
        return None
    if unit_price is None and total is not None and quantity is not None and quantity > 0:
        unit_price = total / quantity
    if total is None and unit_price is not None and quantity is not None:
        total = quantity * unit_price
    unit = _cell(cells, mapping, "unit")
    pack_size = _parse_pack_size(_cell(cells, mapping, "pack_size")) or _pack_size_from_unit(unit)
    return ExtractedQuoteLine(
        position_number=_cell(cells, mapping, "position"),
        description=_clean(description),
        quantity=_decimal_text(quantity),
        unit=unit,
        unit_price_net=_decimal_text(unit_price),
        total_net=_decimal_text(total),
        minimum_order_quantity=_cell(cells, mapping, "minimum_order_quantity"),
        pack_size=pack_size,
        volume_tiers=_parse_tiers(_cell(cells, mapping, "volume_tiers")),
        lead_time_text=_cell(cells, mapping, "lead_time"),
        source=source,
    )


def _html_rows(html: str, source: str) -> tuple[list[ExtractedQuoteLine], list[str]]:
    soup = BeautifulSoup(html, "html.parser")
    lines: list[ExtractedQuoteLine] = []
    evidence: list[str] = []
    for table in soup.find_all("table"):
        mapping: dict[str, int] | None = None
        for row in table.find_all("tr"):
            cells = [_clean(cell.get_text(" ", strip=True)) for cell in row.find_all(["th", "td"])]
            if not cells or not any(cells):
                continue
            if mapping is None:
                candidate = _header_map(cells)
                if "description" in candidate and (
                    "unit_price" in candidate or "total" in candidate or "quantity" in candidate
                ):
                    mapping = candidate
                    continue
                continue
            line = _cell_row(cells, mapping, source)
            if line is not None:
                lines.append(line)
                evidence.append(f"{source}: {' | '.join(cells)}"[:500])
    return lines, evidence


def _text_rows(text: str, source: str) -> tuple[list[ExtractedQuoteLine], list[str]]:
    lines: list[ExtractedQuoteLine] = []
    evidence: list[str] = []
    mapping: dict[str, int] | None = None
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        if line.startswith("[Sheet:") or line.startswith("[Page "):
            mapping = None
            continue
        if "|" not in line:
            continue
        cells = [_clean(cell) for cell in line.split("|")]
        if mapping is None:
            candidate = _header_map(cells)
            if "description" in candidate and (
                "unit_price" in candidate or "total" in candidate or "quantity" in candidate
            ):
                mapping = candidate
            continue
        item = _cell_row(cells, mapping, source)
        if item is not None:
            lines.append(item)
            evidence.append(f"{source}: {' | '.join(cells)}"[:500])
    return lines, evidence


def _parse_line_item(line: str, source: str) -> ExtractedQuoteLine | None:
    """Parse one layout row (description, quantity/unit, unit price, total).

    Rows with two amounts use the last as the line total and the one before as
    the unit price; a single amount is treated as the unit price. A trailing
    ``quantity unit`` pair before the amounts is split off the description.
    """

    amounts = list(_AMOUNT_TOKEN_RE.finditer(line))
    if not amounts:
        return None
    prices = [value for match in amounts if (value := _parse_decimal(match.group(0))) is not None]
    if not prices:
        return None
    description_part = line[: amounts[0].start()]
    position: str | None = None
    position_match = _POSITION_RE.match(description_part)
    if position_match is not None:
        position = position_match.group("position")
        description_part = description_part[position_match.end() :]
    quantity: str | None = None
    unit: str | None = None
    description = _clean(re.sub(r"[€$]+\s*$", "", description_part))
    if len(prices) >= 2:
        quantity_match = _QUANTITY_UNIT_RE.search(description)
        if quantity_match is not None:
            quantity = quantity_match.group("quantity")
            unit = quantity_match.group("unit")
            description = _clean(description[: quantity_match.start()])
    if len(description) < 3:
        return None
    pack_size = _pack_size_from_unit(unit) or _pack_size_from_text(line)
    tiers = _parse_tiers(line) if _TIER_CONTEXT_RE.search(line) else []
    return ExtractedQuoteLine(
        position_number=position,
        description=description[:300],
        quantity=quantity,
        unit=unit,
        unit_price_net=_decimal_text(prices[-2] if len(prices) >= 2 else prices[-1]),
        total_net=_decimal_text(prices[-1]) if len(prices) >= 2 else None,
        pack_size=pack_size,
        volume_tiers=tiers,
        source=source,
    )


def _regex_lines(text: str, source: str) -> tuple[list[ExtractedQuoteLine], list[str]]:
    lines: list[ExtractedQuoteLine] = []
    evidence: list[str] = []
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line or "|" in line:
            continue
        if _METADATA_LINE_RE.match(line):
            # Non-tabular PDFs often emit commercial metadata on the line
            # after the item row. Attach it to the preceding item rather than
            # dropping the tier or pack size or parsing it as a bogus line.
            if lines and _TIER_CONTEXT_RE.search(line):
                tiers = _parse_tiers(line)
                if tiers:
                    existing = lines[-1]
                    merged = {tier.min_quantity: tier for tier in existing.volume_tiers}
                    for tier in tiers:
                        merged.setdefault(tier.min_quantity, tier)
                    lines[-1] = existing.model_copy(
                        update={
                            "volume_tiers": sorted(
                                merged.values(), key=lambda tier: Decimal(tier.min_quantity)
                            )
                        }
                    )
            if lines:
                pack_size = _pack_size_from_text(line)
                if pack_size is not None and lines[-1].pack_size is None:
                    lines[-1] = lines[-1].model_copy(update={"pack_size": pack_size})
            continue
        item = _parse_line_item(line, source)
        if item is None:
            continue
        lines.append(item)
        evidence.append(f"{source}: {line}"[:500])
    return lines, evidence


def _fragmented_rows(
    text: str,
    source: str,
) -> tuple[list[ExtractedQuoteLine], list[str]]:
    """Reconstruct rows from PDFs that emit one table cell per line.

    ``pypdf`` often returns borderless table cells as separate lines
    (``Toilet paper`` / ``100`` / ``12.50`` / ``1,250.00``). This fallback groups
    a description line with the numeric lines that follow it, using the last
    amount as the line total and the amount before it as the unit price.
    """

    rows = [line.strip() for line in text.splitlines() if line.strip()]
    lines: list[ExtractedQuoteLine] = []
    evidence: list[str] = []
    index = 0
    while index < len(rows) and len(lines) < 60:
        line = rows[index]
        index += 1
        if "|" in line or _METADATA_LINE_RE.match(line):
            continue
        if len(line.split()) < 2 or not _DESCRIPTION_LINE_RE.match(line):
            continue
        window: list[str] = []
        cursor = index
        while cursor < len(rows) and len(window) < 8:
            token = rows[cursor]
            if not (_NUMERIC_TOKEN_RE.match(token) or _UNIT_TOKEN_RE.match(token)):
                break
            window.append(token)
            cursor += 1
        numeric = [token for token in window if _NUMERIC_TOKEN_RE.match(token)]
        if len(numeric) < 2:
            continue
        amounts = [token for token in numeric if re.search(r"[.,]\d{2,4}\b", token)]
        if not amounts:
            continue
        total = _parse_decimal(amounts[-1])
        unit_price = _parse_decimal(amounts[-2]) if len(amounts) >= 2 else total
        if total is None or unit_price is None:
            continue
        quantity = None
        unit = None
        first_amount_index = min(
            offset for offset, token in enumerate(window) if re.search(r"[.,]\d{2,4}\b", token)
        )
        for offset, token in enumerate(window[:first_amount_index]):
            if _QUANTITY_TOKEN_RE.match(token):
                quantity = token
                if offset + 1 < len(window) and _UNIT_TOKEN_RE.match(window[offset + 1]):
                    unit = window[offset + 1].lower()
                break
        lines.append(
            ExtractedQuoteLine(
                position_number=None,
                description=line[:300],
                quantity=quantity,
                unit=unit,
                unit_price_net=_decimal_text(unit_price),
                total_net=_decimal_text(total),
                pack_size=_pack_size_from_unit(unit),
                source=source,
            )
        )
        evidence.append(f"{source}: {line} | {' | '.join(window)}"[:500])
        index = cursor
    return lines, evidence


def _first_match(pattern: re.Pattern[str], text: str) -> str | None:
    match = pattern.search(text)
    return _clean(match.group(1)) if match else None


def _quote_reference(text: str) -> str | None:
    """Return a quote reference only when the captured token looks like an id."""

    value = _first_match(_QUOTE_REF_RE, text)
    if value is None:
        return None
    if len(value) < 3 or not re.search(r"\d", value):
        return None
    return value


def _days_from_text(value: str | None) -> int | None:
    if not value:
        return None
    numbers = [int(number) for number in re.findall(r"\d+", value)]
    if not numbers:
        return None
    days = max(numbers)
    lowered = value.casefold()
    if "woche" in lowered or "week" in lowered:
        days *= 7
    return days


def _valid_until_from_text(value: str | None) -> date | None:
    if not value:
        return None
    patterns: tuple[tuple[str, str], ...] = (
        (r"\b(\d{1,2}\.\d{1,2}\.\d{4})\b", "%d.%m.%Y"),
        (r"\b(\d{1,2}\.\d{1,2}\.\d{2})\b", "%d.%m.%y"),
        (r"\b(\d{4}-\d{2}-\d{2})\b", "%Y-%m-%d"),
        (r"\b(\d{1,2}/\d{1,2}/\d{4})\b", "%d/%m/%Y"),
    )
    for pattern, fmt in patterns:
        match = re.search(pattern, value)
        if match is not None:
            try:
                return datetime.strptime(match.group(1), fmt).date()
            except ValueError:
                continue
    lowered = value.casefold()
    numbers = [int(number) for number in re.findall(r"\d+", lowered)]
    if not numbers:
        return None
    if "monat" in lowered or "month" in lowered:
        return date.today() + timedelta(days=30 * max(numbers))
    if "woche" in lowered or "week" in lowered:
        return date.today() + timedelta(days=7 * max(numbers))
    if "tag" in lowered or "day" in lowered:
        return date.today() + timedelta(days=max(numbers))
    return None


def _confidence(lines: list[ExtractedQuoteLine], total: Decimal | None, metadata: int) -> float:
    priced = [line for line in lines if line.unit_price_net or line.total_net]
    if not priced and total is None:
        return 0.0
    score = 0.55 if total is not None and not priced else 0.0
    if priced:
        score = 0.72 if len(priced) == 1 else 0.9
    score += min(metadata, 3) * 0.025
    return round(min(score, 0.99), 4)


def _dedupe_lines(lines: list[ExtractedQuoteLine]) -> list[ExtractedQuoteLine]:
    result: list[ExtractedQuoteLine] = []
    seen: set[tuple[str, str, str, str]] = set()
    for line in lines:
        key = (
            re.sub(r"[^0-9a-z]+", "", (line.position_number or "").casefold()),
            re.sub(r"[^0-9a-z]+", "", line.description.casefold()),
            line.unit_price_net or "",
            line.total_net or "",
        )
        if key in seen:
            continue
        seen.add(key)
        result.append(line)
    return result


def _dedupe_evidence(values: list[str]) -> list[str]:
    return list(dict.fromkeys(value for value in values if value))[:30]


def _attachment_lines(
    attachment: QuoteAttachmentText,
) -> tuple[list[ExtractedQuoteLine], list[str]]:
    source = attachment_source_label(attachment.filename)
    found, found_evidence = _text_rows(attachment.text, source)
    if not found:
        found, found_evidence = _regex_lines(attachment.text, source)
    if not found:
        found, found_evidence = _fragmented_rows(attachment.text, source)
    return found, found_evidence


def _body_lines(
    body_text: str,
    body_html: str | None,
) -> tuple[list[ExtractedQuoteLine], list[str]]:
    if body_html:
        found, found_evidence = _html_rows(body_html, "email_html")
        if found:
            return found, found_evidence
    found, found_evidence = _text_rows(body_text, "email_body")
    if found:
        return found, found_evidence
    return _regex_lines(body_text, "email_body")


def parse_supplier_quote(
    *,
    subject: str,
    body_text: str,
    body_html: str | None = None,
    attachments: tuple[QuoteAttachmentText, ...] = (),
    context: str = "",
) -> ParsedEmailQuote:
    """Deterministically extract a supplier quotation from mail content.

    A PDF attachment is treated as the authoritative quote when present: its
    tables are parsed first, its evidence leads, and its metadata wins over the
    e-mail body. Replies in a thread commonly carry an updated quote PDF while
    the body only says "see attached", and an older body may still be quoted.
    """

    del context  # reserved for the optional LLM enrichment path
    pdf_attachments = tuple(
        attachment for attachment in attachments if attachment.filename.casefold().endswith(".pdf")
    )
    other_attachments = tuple(attachment for attachment in attachments if attachment not in pdf_attachments)
    ordered_attachments = (*pdf_attachments, *other_attachments) if pdf_attachments else attachments

    lines: list[ExtractedQuoteLine] = []
    evidence: list[str] = []
    body_lines: list[ExtractedQuoteLine] = []
    body_evidence: list[str] = []
    attachment_lines: list[tuple[QuoteAttachmentText, list[ExtractedQuoteLine], list[str]]] = []
    for attachment in ordered_attachments:
        found, found_evidence = _attachment_lines(attachment)
        attachment_lines.append((attachment, found, found_evidence))
    if pdf_attachments:
        for _attachment, found, found_evidence in attachment_lines:
            lines.extend(found)
            evidence.extend(found_evidence)
        body_lines, body_evidence = _body_lines(body_text, body_html)
        lines.extend(body_lines)
        evidence.extend(body_evidence)
    else:
        body_lines, body_evidence = _body_lines(body_text, body_html)
        lines.extend(body_lines)
        evidence.extend(body_evidence)
        for _attachment, found, found_evidence in attachment_lines:
            lines.extend(found)
            evidence.extend(found_evidence)
    lines = _dedupe_lines(lines)

    html_text = BeautifulSoup(body_html, "html.parser").get_text("\n", strip=True) if body_html else ""
    attachment_texts = [attachment.text for attachment in ordered_attachments]
    body_texts = [body_text, html_text]
    combined_parts = [*attachment_texts, *body_texts] if pdf_attachments else [*body_texts, *attachment_texts]
    combined = "\n".join(combined_parts)

    if lines:
        fallback_pack = _pack_size_from_text(combined)
        fallback_tiers = _tiers_from_text(combined)
        if fallback_pack is not None or fallback_tiers:
            updated_lines: list[ExtractedQuoteLine] = []
            tiers_assigned = False
            for line in lines:
                updates: dict[str, Any] = {}
                if line.pack_size is None and fallback_pack is not None:
                    updates["pack_size"] = fallback_pack
                if not line.volume_tiers and fallback_tiers and not tiers_assigned:
                    updates["volume_tiers"] = fallback_tiers
                    tiers_assigned = True
                updated_lines.append(line.model_copy(update=updates) if updates else line)
            lines = updated_lines
    lead_time_text = next(
        (line.lead_time_text for line in lines if line.lead_time_text),
        None,
    ) or _first_match(_LEAD_RE, combined)
    minimum_order_quantity = next(
        (line.minimum_order_quantity for line in lines if line.minimum_order_quantity),
        None,
    ) or _first_match(_MOQ_RE, combined)
    payment_terms = _first_match(_PAYMENT_RE, combined)
    quotation_validity = _first_match(_VALIDITY_RE, combined)
    quote_reference = _quote_reference(combined)
    incoterms = _incoterms(combined)

    explicit_total = _parse_decimal(_first_match(_TOTAL_RE, combined))
    line_total = sum(
        (Decimal(line.total_net) for line in lines if line.total_net),
        start=Decimal("0"),
    )
    total = explicit_total or (line_total if line_total > 0 else None)
    metadata_count = sum(
        1
        for value in (
            lead_time_text,
            minimum_order_quantity,
            payment_terms,
            quotation_validity,
            quote_reference,
            incoterms,
        )
        if value
    )
    priced = any(line.unit_price_net or line.total_net for line in lines)
    status = (
        EmailQuoteParseStatus.EXTRACTED
        if priced or total is not None
        else EmailQuoteParseStatus.NO_QUOTE_FOUND
    )
    if subject:
        evidence.append(f"subject: {subject}"[:500])
    quote = ExtractedSupplierQuote(
        line_items=lines,
        quote_reference=quote_reference,
        total_amount_net=_decimal_text(total),
        lead_time_days=_days_from_text(lead_time_text),
        lead_time_text=lead_time_text,
        minimum_order_quantity=minimum_order_quantity,
        payment_terms=payment_terms,
        quotation_validity=quotation_validity,
        incoterms=incoterms,
        confidence=_confidence(lines, total, metadata_count),
        source_evidence=_dedupe_evidence(evidence),
    )
    return ParsedEmailQuote(status=status, quote=quote)


def _merge_quotes(
    deterministic: ExtractedSupplierQuote,
    enriched: ExtractedSupplierQuote,
) -> ExtractedSupplierQuote:
    if deterministic.line_items:
        merged_lines: list[ExtractedQuoteLine] = []
        for index, line in enumerate(deterministic.line_items):
            match: ExtractedQuoteLine | None = None
            if len(deterministic.line_items) == len(enriched.line_items):
                match = enriched.line_items[index]
            else:
                normalized_description = _normalize_header(line.description)
                for candidate in enriched.line_items:
                    if (
                        normalized_description
                        and normalized_description in _normalize_header(candidate.description)
                    ) or (
                        line.position_number is not None and line.position_number == candidate.position_number
                    ):
                        match = candidate
                        break
            if match is None:
                merged_lines.append(line)
                continue
            updates: dict[str, Any] = {}
            if line.pack_size is None and match.pack_size is not None:
                updates["pack_size"] = match.pack_size
            if not line.volume_tiers and match.volume_tiers:
                updates["volume_tiers"] = match.volume_tiers
            if line.minimum_order_quantity is None and match.minimum_order_quantity is not None:
                updates["minimum_order_quantity"] = match.minimum_order_quantity
            if line.lead_time_text is None and match.lead_time_text is not None:
                updates["lead_time_text"] = match.lead_time_text
            if line.unit is None and match.unit is not None:
                updates["unit"] = match.unit
            if line.quantity is None and match.quantity is not None:
                updates["quantity"] = match.quantity
            merged_lines.append(line.model_copy(update=updates) if updates else line)
        lines = merged_lines
    else:
        lines = enriched.line_items
    total = deterministic.total_amount_net or enriched.total_amount_net
    if total is None:
        line_total = sum(
            (Decimal(line.total_net) for line in lines if line.total_net),
            start=Decimal("0"),
        )
        total = _decimal_text(line_total) if line_total > 0 else None
    evidence = _dedupe_evidence(
        [*deterministic.source_evidence, *(f"LLM: {item}" for item in enriched.source_evidence)]
    )
    return ExtractedSupplierQuote(
        line_items=lines,
        quote_reference=deterministic.quote_reference or enriched.quote_reference,
        total_amount_net=total,
        lead_time_days=deterministic.lead_time_days or enriched.lead_time_days,
        lead_time_text=deterministic.lead_time_text or enriched.lead_time_text,
        minimum_order_quantity=(deterministic.minimum_order_quantity or enriched.minimum_order_quantity),
        payment_terms=deterministic.payment_terms or enriched.payment_terms,
        quotation_validity=deterministic.quotation_validity or enriched.quotation_validity,
        incoterms=deterministic.incoterms or enriched.incoterms,
        currency=deterministic.currency or enriched.currency,
        confidence=max(deterministic.confidence, min(enriched.confidence, 0.9)),
        source_evidence=evidence,
    )


class EmailQuoteParser:
    """Parse quote text deterministically and optionally enrich with DeepSeek."""

    def __init__(self, settings: Settings, *, llm: DeepSeekClient | None = None) -> None:
        self.settings = settings
        self._llm = llm
        self._llm_checked = llm is not None

    def _get_llm(self) -> DeepSeekClient | None:
        if self._llm_checked:
            return self._llm
        self._llm_checked = True
        if self.settings.deepseek_api_key is None:
            return None
        try:
            self._llm = DeepSeekClient.from_settings(self.settings)
        except DeepSeekUnavailable as exc:
            logger.info("DeepSeek quote enrichment unavailable: %s", exc)
            self._llm = None
        return self._llm

    async def parse(
        self,
        *,
        subject: str,
        body_text: str,
        body_html: str | None = None,
        attachments: tuple[QuoteAttachmentText, ...] = (),
        context: str = "",
    ) -> ParsedEmailQuote:
        deterministic = parse_supplier_quote(
            subject=subject,
            body_text=body_text,
            body_html=body_html,
            attachments=attachments,
            context=context,
        )
        llm = self._get_llm()
        if llm is None:
            return deterministic
        needs_enrichment = (
            deterministic.status is EmailQuoteParseStatus.NO_QUOTE_FOUND
            or not deterministic.quote.line_items
            or deterministic.quote.total_amount_net is None
            or deterministic.quote.lead_time_text is None
            or deterministic.quote.payment_terms is None
            or deterministic.quote.quotation_validity is None
            or deterministic.quote.incoterms is None
            or any(line.pack_size is None or not line.volume_tiers for line in deterministic.quote.line_items)
        )
        if not needs_enrichment:
            return deterministic
        content = "\n\n".join(
            [
                f"SUBJECT: {subject}",
                f"EMAIL:\n{body_text}",
                *(
                    f"{attachment_source_label(attachment.filename)}:\n{attachment.text}"
                    for attachment in attachments
                ),
            ]
        )[:60_000]
        try:
            enriched = await run_in_threadpool(
                llm.extract_supplier_quote,
                content=content,
                context=context,
            )
        except Exception:
            logger.warning("DeepSeek supplier quote enrichment failed", exc_info=True)
            return deterministic
        quote = _merge_quotes(deterministic.quote, enriched)
        priced = any(line.unit_price_net or line.total_net for line in quote.line_items)
        status = (
            EmailQuoteParseStatus.EXTRACTED
            if priced or quote.total_amount_net is not None
            else EmailQuoteParseStatus.NO_QUOTE_FOUND
        )
        return ParsedEmailQuote(status=status, quote=quote)


def quote_valid_until(value: str | None, *, default_days: int) -> date:
    """Resolve an extracted validity text to an offer validity date."""

    parsed = _valid_until_from_text(value)
    if parsed is not None:
        return parsed
    return date.today() + timedelta(days=max(default_days, 1))
