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
from src.models.email_quotes import ExtractedQuoteLine, ExtractedSupplierQuote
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
    ("position", ("pos", "position", "item no", "nr.")),
    ("description", ("artikel", "beschreibung", "spezifikation", "description", "produkt", "bezeichnung")),
    ("quantity", ("menge", "quantity", "anzahl", "stückzahl")),
    ("unit", ("verkaufseinheit", "einheit", "unit", "ve", "packung")),
    ("unit_price", ("preis je", "einzelpreis", "unit price", "preis")),
    ("total", ("gesamt", "summe", "total", "betrag")),
    ("minimum_order_quantity", ("moq", "mindestbestellmenge", "mindestmenge", "minimum order")),
    ("lead_time", ("lieferzeit", "lead time", "delivery time", "liefertermin")),
)

_AMOUNT_RE = re.compile(r"[+-]?\d[\d.\s]*(?:[,.]\d{2})?")
_TOTAL_RE = re.compile(
    r"(?:gesamt(?:betrag|summe)?|summe|total)\s*(?:netto|net)?\s*[:\-]?\s*([+-]?\d[\d.,\s]*(?:[,.]\d{2})?)",
    re.IGNORECASE,
)
_LEAD_RE = re.compile(
    r"(?:lieferzeit|liefertermin|lead\s*time|delivery\s*time)\s*[:\-]?\s*([^\n;|]{1,100})",
    re.IGNORECASE,
)
_MOQ_RE = re.compile(
    r"(?:moq|mindestbestellmenge|mindestmenge|minimum\s+order\s+quantity)\s*[:\-]?\s*([^\n;|]{1,100})",
    re.IGNORECASE,
)
_PAYMENT_RE = re.compile(
    r"(?:zahlungsbedingungen|payment\s+terms)\s*[:\-]?\s*([^\n;|]{1,140})",
    re.IGNORECASE,
)
_VALIDITY_RE = re.compile(
    r"(?:angebotsgültigkeit|angebotsgueltigkeit|gültigkeit|gueltigkeit|gültig\s+bis|"
    r"quotation\s+validity|valid\s+until)\s*[:\-]?\s*([^\n;|]{1,100})",
    re.IGNORECASE,
)
_QUOTE_REF_RE = re.compile(
    r"(?:angebotsnummer|angebot\s*nr\.?|quote\s*(?:no|number|reference)|quotation\s+no)\s*[:\-]?\s*([A-Za-z0-9._/\-]{1,64})",
    re.IGNORECASE,
)
_LINE_ITEM_RE = re.compile(
    r"^\s*(?:pos\.?\s*)?(?P<position>\d+(?:[.,]\d+)?)?\s*[-|]?\s*"
    r"(?P<description>.{3,}?)\s+(?P<price>\d{1,3}(?:[.,]\d{3})*[.,]\d{2})\s*(?:€|eur)?\s*$",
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
        if all(len(part) == 3 for part in parts[1:]):
            raw = "".join(parts)
        else:
            raw = "".join(parts[:-1]) + "." + parts[-1]
    elif "." in raw:
        before, after = raw.split(".", 1)
        if len(after) == 3 and before:
            raw = before + after
    try:
        return Decimal(raw)
    except InvalidOperation:
        return None


def _decimal_text(value: Decimal | None) -> str | None:
    if value is None:
        return None
    text = format(value, "f")
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    return text or "0"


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
    return ExtractedQuoteLine(
        position_number=_cell(cells, mapping, "position"),
        description=_clean(description),
        quantity=_decimal_text(quantity),
        unit=_cell(cells, mapping, "unit"),
        unit_price_net=_decimal_text(unit_price),
        total_net=_decimal_text(total),
        minimum_order_quantity=_cell(cells, mapping, "minimum_order_quantity"),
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


def _regex_lines(text: str, source: str) -> tuple[list[ExtractedQuoteLine], list[str]]:
    lines: list[ExtractedQuoteLine] = []
    evidence: list[str] = []
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line or "|" in line:
            continue
        match = _LINE_ITEM_RE.match(line)
        if match is None:
            continue
        price = _parse_decimal(match.group("price"))
        if price is None:
            continue
        description = _clean(match.group("description"))
        if not description:
            continue
        lines.append(
            ExtractedQuoteLine(
                position_number=match.group("position"),
                description=description,
                unit_price_net=_decimal_text(price),
                source=source,
            )
        )
        evidence.append(f"{source}: {line}"[:500])
    return lines, evidence


def _first_match(pattern: re.Pattern[str], text: str) -> str | None:
    match = pattern.search(text)
    return _clean(match.group(1)) if match else None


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
    quote_reference = _first_match(_QUOTE_REF_RE, combined)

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
        confidence=_confidence(lines, total, metadata_count),
        source_evidence=_dedupe_evidence(evidence),
    )
    return ParsedEmailQuote(status=status, quote=quote)


def _merge_quotes(
    deterministic: ExtractedSupplierQuote,
    enriched: ExtractedSupplierQuote,
) -> ExtractedSupplierQuote:
    lines = deterministic.line_items or enriched.line_items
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
