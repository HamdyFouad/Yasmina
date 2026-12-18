"""Market intelligence: award ingestion, winner analytics and outreach drafts."""

from __future__ import annotations

import asyncio
import logging
import re
from collections import Counter, defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import UTC, date, datetime
from decimal import Decimal, InvalidOperation
from typing import Any
from urllib.parse import quote
from uuid import UUID

import httpx
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from src.config import Settings
from src.models.enums import (
    AuditEventType,
    AwardSourcePortal,
    OutreachDraftStatus,
    SupplierRelationshipType,
    WinnerSizeTier,
)
from src.models.orm import AwardedContract
from src.repositories.award_repository import AwardFilter, AwardRecord, AwardRepository
from src.repositories.master_data_repository import SupplierInput, SupplierRepository
from src.services.audit_service import AuditService, AuditServiceError
from src.services.cpv_registry import cpv_search_pattern, resolve_cpv_selection, split_cpv_values

logger = logging.getLogger("yasmina.award_intelligence")

__all__ = [
    "AwardFilter",
    "AwardIntelligenceService",
    "AwardRecord",
    "AwardSourceError",
    "TedAwardSource",
    "build_outreach_draft",
    "build_ted_query",
    "normalize_winner_key",
    "parse_ted_award",
    "resolve_bundesland",
    "rolling_years",
    "size_tier_for",
]

BUNDESLAENDER: tuple[str, ...] = (
    "Baden-Württemberg",
    "Bayern",
    "Berlin",
    "Brandenburg",
    "Bremen",
    "Hamburg",
    "Hessen",
    "Mecklenburg-Vorpommern",
    "Niedersachsen",
    "Nordrhein-Westfalen",
    "Rheinland-Pfalz",
    "Saarland",
    "Sachsen",
    "Sachsen-Anhalt",
    "Schleswig-Holstein",
    "Thüringen",
)

DEFAULT_CPV_CODES: tuple[str, ...] = (
    "3983*",  # cleaning products
    "3376*",  # toilet paper / hygiene paper
    "3377*",  # sanitary paper products
    "3314*",  # medical consumables
    "3951*",  # hospital linen / textiles
    "9091*",  # cleaning services (all sub-codes)
    "3929*",  # furnishing / general supplies
    "3019*",  # office supplies
)
TED_AWARD_NOTICE_TYPES: tuple[str, ...] = ("can-standard", "can-social", "can-tran")

_PLZ_STATE: dict[str, str] = {
    "01": "Sachsen",
    "02": "Sachsen",
    "03": "Brandenburg",
    "04": "Sachsen",
    "06": "Sachsen-Anhalt",
    "07": "Thüringen",
    "08": "Sachsen",
    "09": "Sachsen",
    "10": "Berlin",
    "12": "Berlin",
    "13": "Berlin",
    "14": "Brandenburg",
    "15": "Brandenburg",
    "16": "Brandenburg",
    "17": "Mecklenburg-Vorpommern",
    "18": "Mecklenburg-Vorpommern",
    "19": "Mecklenburg-Vorpommern",
    "20": "Hamburg",
    "21": "Hamburg",
    "22": "Hamburg",
    "23": "Schleswig-Holstein",
    "24": "Schleswig-Holstein",
    "25": "Schleswig-Holstein",
    "26": "Niedersachsen",
    "27": "Niedersachsen",
    "28": "Bremen",
    "29": "Niedersachsen",
    "30": "Niedersachsen",
    "31": "Niedersachsen",
    "32": "Nordrhein-Westfalen",
    "33": "Nordrhein-Westfalen",
    "34": "Hessen",
    "35": "Hessen",
    "36": "Hessen",
    "37": "Niedersachsen",
    "38": "Niedersachsen",
    "39": "Sachsen-Anhalt",
    "40": "Nordrhein-Westfalen",
    "41": "Nordrhein-Westfalen",
    "42": "Nordrhein-Westfalen",
    "44": "Nordrhein-Westfalen",
    "45": "Nordrhein-Westfalen",
    "46": "Nordrhein-Westfalen",
    "47": "Nordrhein-Westfalen",
    "48": "Nordrhein-Westfalen",
    "49": "Niedersachsen",
    "50": "Nordrhein-Westfalen",
    "51": "Nordrhein-Westfalen",
    "52": "Nordrhein-Westfalen",
    "53": "Nordrhein-Westfalen",
    "54": "Rheinland-Pfalz",
    "55": "Rheinland-Pfalz",
    "56": "Rheinland-Pfalz",
    "57": "Nordrhein-Westfalen",
    "58": "Nordrhein-Westfalen",
    "59": "Nordrhein-Westfalen",
    "60": "Hessen",
    "61": "Hessen",
    "63": "Hessen",
    "64": "Hessen",
    "65": "Hessen",
    "66": "Saarland",
    "67": "Rheinland-Pfalz",
    "68": "Baden-Württemberg",
    "69": "Baden-Württemberg",
    "70": "Baden-Württemberg",
    "71": "Baden-Württemberg",
    "72": "Baden-Württemberg",
    "73": "Baden-Württemberg",
    "74": "Baden-Württemberg",
    "75": "Baden-Württemberg",
    "76": "Baden-Württemberg",
    "77": "Baden-Württemberg",
    "78": "Baden-Württemberg",
    "79": "Baden-Württemberg",
    "80": "Bayern",
    "81": "Bayern",
    "82": "Bayern",
    "83": "Bayern",
    "84": "Bayern",
    "85": "Bayern",
    "86": "Bayern",
    "87": "Bayern",
    "88": "Baden-Württemberg",
    "89": "Baden-Württemberg",
    "90": "Bayern",
    "91": "Bayern",
    "92": "Bayern",
    "93": "Bayern",
    "94": "Bayern",
    "95": "Bayern",
    "96": "Bayern",
    "97": "Bayern",
    "98": "Thüringen",
    "99": "Thüringen",
}

_CITY_STATE: dict[str, str] = {
    "münchen": "Bayern",
    "muenchen": "Bayern",
    "nürnberg": "Bayern",
    "nuernberg": "Bayern",
    "augsburg": "Bayern",
    "würzburg": "Bayern",
    "regensburg": "Bayern",
    "ingolstadt": "Bayern",
    "fürth": "Bayern",
    "hamburg": "Hamburg",
    "berlin": "Berlin",
    "bremen": "Bremen",
    "bremerhaven": "Bremen",
    "köln": "Nordrhein-Westfalen",
    "koeln": "Nordrhein-Westfalen",
    "düsseldorf": "Nordrhein-Westfalen",
    "duesseldorf": "Nordrhein-Westfalen",
    "dortmund": "Nordrhein-Westfalen",
    "essen": "Nordrhein-Westfalen",
    "duisburg": "Nordrhein-Westfalen",
    "bochum": "Nordrhein-Westfalen",
    "bonn": "Nordrhein-Westfalen",
    "münster": "Nordrhein-Westfalen",
    "muenster": "Nordrhein-Westfalen",
    "aachen": "Nordrhein-Westfalen",
    "bielefeld": "Nordrhein-Westfalen",
    "frankfurt": "Hessen",
    "frankfurt am main": "Hessen",
    "wiesbaden": "Hessen",
    "kassel": "Hessen",
    "darmstadt": "Hessen",
    "stuttgart": "Baden-Württemberg",
    "mannheim": "Baden-Württemberg",
    "karlsruhe": "Baden-Württemberg",
    "freiburg": "Baden-Württemberg",
    "heidelberg": "Baden-Württemberg",
    "ulm": "Baden-Württemberg",
    "hannover": "Niedersachsen",
    "braunschweig": "Niedersachsen",
    "osnabrück": "Niedersachsen",
    "osnabrueck": "Niedersachsen",
    "oldenburg": "Niedersachsen",
    "göttingen": "Niedersachsen",
    "goettingen": "Niedersachsen",
    "wolfsburg": "Niedersachsen",
    "leipzig": "Sachsen",
    "dresden": "Sachsen",
    "chemnitz": "Sachsen",
    "halle": "Sachsen-Anhalt",
    "magdeburg": "Sachsen-Anhalt",
    "erfurt": "Thüringen",
    "jena": "Thüringen",
    "gera": "Thüringen",
    "kiel": "Schleswig-Holstein",
    "lübeck": "Schleswig-Holstein",
    "luebeck": "Schleswig-Holstein",
    "flensburg": "Schleswig-Holstein",
    "rostock": "Mecklenburg-Vorpommern",
    "schwerin": "Mecklenburg-Vorpommern",
    "neubrandenburg": "Mecklenburg-Vorpommern",
    "potsdam": "Brandenburg",
    "cottbus": "Brandenburg",
    "frankfurt (oder)": "Brandenburg",
    "mainz": "Rheinland-Pfalz",
    "ludwigshafen": "Rheinland-Pfalz",
    "koblenz": "Rheinland-Pfalz",
    "trier": "Rheinland-Pfalz",
    "saarbrücken": "Saarland",
    "saarbruecken": "Saarland",
    "homburg": "Saarland",
}

_STATE_ALIASES: dict[str, str] = {
    "baden-württemberg": "Baden-Württemberg",
    "baden-wuerttemberg": "Baden-Württemberg",
    "baden-wurttemberg": "Baden-Württemberg",
    "bayern": "Bayern",
    "bavaria": "Bayern",
    "berlin": "Berlin",
    "brandenburg": "Brandenburg",
    "bremen": "Bremen",
    "hamburg": "Hamburg",
    "hessen": "Hessen",
    "hesse": "Hessen",
    "mecklenburg-vorpommern": "Mecklenburg-Vorpommern",
    "mecklenburg": "Mecklenburg-Vorpommern",
    "niedersachsen": "Niedersachsen",
    "lower saxony": "Niedersachsen",
    "nordrhein-westfalen": "Nordrhein-Westfalen",
    "nordrhein westfalen": "Nordrhein-Westfalen",
    "nrw": "Nordrhein-Westfalen",
    "rheinland-pfalz": "Rheinland-Pfalz",
    "rheinland pfalz": "Rheinland-Pfalz",
    "saarland": "Saarland",
    "sachsen": "Sachsen",
    "saxony": "Sachsen",
    "sachsen-anhalt": "Sachsen-Anhalt",
    "sachsen anhalt": "Sachsen-Anhalt",
    "schleswig-holstein": "Schleswig-Holstein",
    "schleswig holstein": "Schleswig-Holstein",
    "thüringen": "Thüringen",
    "thueringen": "Thüringen",
    "thuringia": "Thüringen",
}

_LEGAL_FORMS = {
    "gmbh",
    "mbh",
    "ag",
    "kg",
    "kgaa",
    "ohg",
    "gbr",
    "ug",
    "se",
    "ev",
    "e.v.",
    "ek",
    "e.k.",
    "co",
    "holding",
    "gruppe",
    "group",
    "deutschland",
    "germany",
    "&",
    "und",
    "and",
}

_CATEGORY_BY_CPV: dict[str, str] = {
    "3983": "Hygiene- und Reinigungsprodukte",
    "3376": "Papier- und Hygieneartikel",
    "3377": "Sanitär- und Hygienepapier",
    "3314": "Medizinprodukte und Verbrauchsmaterial",
    "3951": "Textilien und Wäsche",
    "9091": "Reinigungs- und Facility-Services",
    "3929": "Ausstattung und allgemeine Lieferungen",
    "3019": "Büro- und Allgemeinbedarf",
}


class AwardSourceError(RuntimeError):
    """Raised when an award source cannot return notices."""


def _fold(value: str) -> str:
    replacements = {
        "ä": "ae",
        "ö": "oe",
        "ü": "ue",
        "ß": "ss",
        "Ä": "ae",
        "Ö": "oe",
        "Ü": "ue",
    }
    for source, target in replacements.items():
        value = value.replace(source, target)
    return value


def normalize_winner_key(name: str) -> str:
    """Stable company key so legal-form variants aggregate together."""

    folded = _fold(name.casefold())
    tokens = [token for token in re.split(r"[^a-z0-9]+", folded) if token]
    while tokens and tokens[-1] in _LEGAL_FORMS:
        tokens.pop()
    tokens = [token for token in tokens if token not in _LEGAL_FORMS]
    return " ".join(tokens) or folded.strip()


def resolve_bundesland(*, city: str | None = None, postal_code: str | None = None) -> str | None:
    """Resolve a German federal state from city name or postal-code prefix."""

    if city:
        lowered = city.strip().casefold()
        if lowered in _STATE_ALIASES:
            return _STATE_ALIASES[lowered]
        if lowered in _CITY_STATE:
            return _CITY_STATE[lowered]
        for alias, state in _STATE_ALIASES.items():
            if alias and re.search(rf"\b{re.escape(alias)}\b", lowered):
                return state
    if postal_code:
        digits = re.sub(r"\D", "", postal_code)
        if len(digits) >= 2 and digits[:2] in _PLZ_STATE:
            return _PLZ_STATE[digits[:2]]
    return None


def rolling_years(*, current_year: int | None = None, span: int = 5) -> list[int]:
    year = current_year or date.today().year
    return list(range(year - max(span, 1) + 1, year + 1))


def _category_for_cpv(cpv_codes: Sequence[str]) -> str | None:
    for code in cpv_codes:
        digits = re.sub(r"\D", "", code or "")
        for prefix, label in _CATEGORY_BY_CPV.items():
            if digits.startswith(prefix):
                return label
    return None


def _decimal(value: Any) -> Decimal | None:
    if value is None:
        return None
    try:
        return Decimal(str(value).replace(",", ".").replace(" ", ""))
    except (InvalidOperation, ValueError):
        return None


def size_tier_for(
    *,
    wins: int,
    total_value: Decimal,
    states: int,
    settings: Settings,
) -> WinnerSizeTier:
    if (
        wins >= settings.market_intelligence_large_min_wins
        or total_value >= Decimal(str(settings.market_intelligence_large_min_value_eur))
        or states >= settings.market_intelligence_large_min_states
    ):
        return WinnerSizeTier.LARGE
    if wins >= settings.market_intelligence_medium_min_wins or total_value >= Decimal(
        str(settings.market_intelligence_medium_min_value_eur)
    ):
        return WinnerSizeTier.MEDIUM
    return WinnerSizeTier.SMALL


# ---------------------------------------------------------------------------
# TED contract-award notices
# ---------------------------------------------------------------------------


def _ted_scalar(value: Any) -> str | None:
    if value is None:
        return None
    if isinstance(value, str):
        return value.strip() or None
    if isinstance(value, int | float):
        return str(value)
    if isinstance(value, Mapping):
        for key in ("value", "deu", "de", "eng", "en", "mul"):
            found = _ted_scalar(value.get(key))
            if found:
                return found
        for nested in value.values():
            found = _ted_scalar(nested)
            if found:
                return found
    if isinstance(value, list):
        for nested in value:
            found = _ted_scalar(nested)
            if found:
                return found
    return None


def _ted_values(value: Any) -> list[str]:
    if value is None:
        return []
    if isinstance(value, list):
        return [text for item in value if (text := _ted_scalar(item))]
    found = _ted_scalar(value)
    return [found] if found else []


def _ted_date(value: Any) -> date | None:
    text = _ted_scalar(value)
    if not text:
        return None
    match = re.search(r"(\d{4})-(\d{2})-(\d{2})", text)
    if match is None:
        return None
    try:
        return date(int(match.group(1)), int(match.group(2)), int(match.group(3)))
    except ValueError:
        return None


def _ted_country(value: Any) -> str:
    """TED returns ISO-3 country codes; the schema stores ISO-2."""

    text = _ted_scalar(value)
    if not text:
        return "DE"
    code = text.strip().upper()
    mapping = {
        "DEU": "DE",
        "AUT": "AT",
        "CHE": "CH",
        "FRA": "FR",
        "NLD": "NL",
        "BEL": "BE",
        "POL": "PL",
        "CZE": "CZ",
        "DNK": "DK",
        "LUX": "LU",
        "ITA": "IT",
        "ESP": "ES",
        "GBR": "GB",
    }
    return mapping.get(code, code[:2] if len(code) >= 2 else "DE")


def parse_ted_award(notice: Mapping[str, Any]) -> AwardRecord | None:
    """Map one TED CAN search hit to an award record (tolerant field access)."""

    winner_name = _ted_scalar(notice.get("winner-name"))
    if not winner_name:
        return None
    notice_id = _ted_scalar(notice.get("publication-number")) or _ted_scalar(notice.get("notice-id"))
    if not notice_id:
        return None
    award_date = (
        _ted_date(notice.get("winner-decision-date"))
        or _ted_date(notice.get("contract-conclusion-date"))
        or _ted_date(notice.get("award-date"))
        or _ted_date(notice.get("publication-date"))
    )
    cpv_codes = [
        re.sub(r"[^0-9]", "", value)[:8]
        for value in _ted_values(notice.get("classification-cpv"))
        if re.sub(r"[^0-9]", "", value)
    ]
    city = _ted_scalar(notice.get("winner-city"))
    postal = (
        _ted_scalar(notice.get("winner-post-code"))
        or _ted_scalar(notice.get("winner-postcode"))
        or _ted_scalar(notice.get("winner-postal-code"))
    )
    value = None
    for key in (
        "result-value-notice",
        "result-value-lot",
        "award-value",
        "contract-value",
        "total-value",
        "value-amount",
    ):
        value = _decimal(_ted_scalar(notice.get(key)))
        if value is not None:
            break
    buyer_city = _ted_scalar(notice.get("buyer-city"))
    return AwardRecord(
        source_portal=AwardSourcePortal.TED,
        source_notice_id=notice_id,
        tender_reference=(
            _ted_scalar(notice.get("contract-tender-id"))
            or _ted_scalar(notice.get("tender-id"))
            or _ted_scalar(notice.get("procedure-identifier"))
            or _ted_scalar(notice.get("procedure-id"))
            or _ted_scalar(notice.get("contract-identifier"))
        ),
        title=_ted_scalar(notice.get("notice-title")) or _ted_scalar(notice.get("contract-title")),
        description=_ted_scalar(notice.get("description-lot"))
        or _ted_scalar(notice.get("description"))
        or _ted_scalar(notice.get("description-proc")),
        winner_name=winner_name,
        winner_normalized_key=normalize_winner_key(winner_name),
        winner_street=_ted_scalar(notice.get("winner-address")),
        winner_postal_code=postal,
        winner_city=city,
        winner_bundesland=resolve_bundesland(city=city, postal_code=postal),
        winner_country=_ted_country(notice.get("winner-country")),
        winner_website=_ted_scalar(notice.get("winner-internet-address"))
        or _ted_scalar(notice.get("winner-website")),
        winner_email=_ted_scalar(notice.get("winner-email")),
        winner_phone=_ted_scalar(notice.get("winner-phone")),
        contracting_authority=_ted_scalar(notice.get("buyer-name"))
        or _ted_scalar(notice.get("contracting-authority")),
        authority_city=buyer_city,
        authority_bundesland=resolve_bundesland(city=buyer_city),
        cpv_codes=tuple(dict.fromkeys(cpv_codes)),
        category_label=_category_for_cpv(cpv_codes),
        award_date=award_date,
        award_year=award_date.year if award_date else None,
        awarded_value_net=value,
        currency=_ted_scalar(notice.get("result-value-cur-notice"))
        or _ted_scalar(notice.get("result-value-cur-lot"))
        or _ted_scalar(notice.get("award-value-cur"))
        or "EUR",
        notice_url=f"https://ted.europa.eu/de/notice/-/detail/{quote(notice_id)}",
        raw_payload=dict(notice),
    )


_TED_UNSUPPORTED_CPV_RE = re.compile(
    r"value '([^']+)' is not supported for search field 'classification-cpv'",
    re.I,
)


def _clean_cpv_pattern(code: str) -> str | None:
    """Normalize a configured CPV code or prefix (``9091*``) for TED.

    TED's expert search accepts full eight-digit CPV codes and wildcard
    prefixes, but not bare class/group prefixes.  A configured ``1964`` or
    ``184243`` therefore becomes ``1964*`` / ``184243*``.
    """

    return cpv_search_pattern(code)


def _broader_cpv_pattern(value: str) -> str | None:
    """Return the next broader TED-safe CPV pattern for an unsupported value."""

    cleaned = _clean_cpv_pattern(value)
    if cleaned is None:
        return None
    base = cleaned.rstrip("*")
    if len(base) >= 8:
        return f"{base[:6]}*"
    if len(base) >= 5:
        return f"{base[:4]}*"
    return None


def _unsupported_cpv_values(response: httpx.Response) -> set[str]:
    values: set[str] = set()
    try:
        body = response.json()
    except ValueError:
        body = None
    if isinstance(body, dict):
        error = body.get("error")
        if isinstance(error, dict) and error.get("fieldName") == "classification-cpv":
            value = error.get("fieldValue")
            if isinstance(value, str):
                values.add(value)
        message = body.get("message")
        if isinstance(message, str):
            values.update(_TED_UNSUPPORTED_CPV_RE.findall(message))
    if not values:
        values.update(_TED_UNSUPPORTED_CPV_RE.findall(response.text))
    return values


def _dedupe_cpv_patterns(patterns: Sequence[str]) -> list[str]:
    """Drop duplicate and redundant patterns (``1964*`` covers ``19641000``)."""

    unique = list(dict.fromkeys(patterns))
    ordered = sorted(unique, key=len)
    kept: list[str] = []
    for pattern in ordered:
        base = pattern.rstrip("*")
        if any(
            existing.endswith("*") and existing.rstrip("*") != base and base.startswith(existing.rstrip("*"))
            for existing in kept
        ):
            continue
        kept.append(pattern)
    return kept


def _ted_query_for_patterns(
    year: int,
    patterns: Sequence[str],
    keyword: str | None,
) -> str:
    notice_clause = " OR ".join(f"notice-type = {notice_type}" for notice_type in TED_AWARD_NOTICE_TYPES)
    query = (
        f"buyer-country = DEU AND ({notice_clause}) "
        f"AND publication-date >= {year}0101 AND publication-date <= {year}1231"
    )
    if patterns:
        cpv_clause = " OR ".join(f"classification-cpv={pattern}" for pattern in patterns)
        query += f" AND ({cpv_clause})"
    if keyword and keyword.strip():
        escaped = re.sub(r'["\\\\]', "", keyword.strip())
        query += f' AND (notice-title ~ "{escaped}" OR winner-name ~ "{escaped}")'
    return query


def build_ted_query(year: int, cpv_codes: Sequence[str], keyword: str | None = None) -> str:
    cpv_patterns = _dedupe_cpv_patterns(
        [pattern for code in cpv_codes if (pattern := _clean_cpv_pattern(code))]
    )
    return _ted_query_for_patterns(year, cpv_patterns, keyword)


class TedAwardSource:
    """TED Search API v3 client for German contract-award notices."""

    def __init__(self, settings: Settings, *, client: httpx.AsyncClient | None = None) -> None:
        self.settings = settings
        self._client = client
        self.last_diagnostics: dict[str, Any] = {}

    async def fetch_year(
        self,
        year: int,
        *,
        cpv_codes: Sequence[str],
        keyword: str | None = None,
    ) -> list[AwardRecord]:
        owns_client = self._client is None
        client = self._client or httpx.AsyncClient(
            timeout=self.settings.scraper_timeout_seconds,
            follow_redirects=True,
        )
        headers = {"Accept": "application/json", "Content-Type": "application/json"}
        if self.settings.ted_api_key:
            headers["X-API-KEY"] = self.settings.ted_api_key.get_secret_value()
        patterns = _dedupe_cpv_patterns(
            [pattern for code in cpv_codes if (pattern := _clean_cpv_pattern(code))]
        )
        query = _ted_query_for_patterns(year, patterns, keyword)
        diagnostics: dict[str, Any] = {
            "year": year,
            "query": query,
            "pages": 0,
            "notices": 0,
            "parsed": 0,
            "skipped": 0,
            "skipped_missing_winner": 0,
            "skipped_missing_id": 0,
            "total_available": 0,
            "broadened_cpv": [],
            "error": None,
        }
        self.last_diagnostics = diagnostics
        records: list[AwardRecord] = []
        try:
            for page in range(1, max(self.settings.market_intelligence_max_pages, 1) + 1):
                payload = {
                    "query": query,
                    "fields": [
                        "publication-number",
                        "notice-title",
                        "contract-title",
                        "winner-name",
                        "winner-city",
                        "winner-post-code",
                        "winner-country",
                        "winner-email",
                        "winner-internet-address",
                        "winner-identifier",
                        "winner-decision-date",
                        "buyer-name",
                        "buyer-city",
                        "buyer-post-code",
                        "classification-cpv",
                        "publication-date",
                        "result-value-notice",
                        "result-value-cur-notice",
                        "result-value-lot",
                        "result-value-cur-lot",
                        "contract-identifier",
                        "contract-tender-id",
                        "procedure-identifier",
                        "description-lot",
                        "description-proc",
                    ],
                    "page": page,
                    "limit": self.settings.market_intelligence_page_size,
                }
                response: httpx.Response | None = None
                for attempt in range(4):
                    query = _ted_query_for_patterns(year, patterns, keyword)
                    diagnostics["query"] = query
                    payload["query"] = query
                    try:
                        response = await client.post(
                            self.settings.ted_award_api_url,
                            json=payload,
                            headers=headers,
                        )
                    except httpx.HTTPError as exc:
                        diagnostics["error"] = f"request failed: {exc}"
                        raise AwardSourceError(f"TED award API request failed: {exc}") from exc
                    if response.status_code < 400:
                        break
                    replacements: dict[str, str] = {}
                    if response.status_code == 400:
                        for value in _unsupported_cpv_values(response):
                            broader = _broader_cpv_pattern(value)
                            if broader is not None and value in patterns:
                                replacements[value] = broader
                    if replacements and attempt < 3:
                        for value, broader in replacements.items():
                            patterns = [broader if pattern == value else pattern for pattern in patterns]
                            diagnostics["broadened_cpv"].append({"from": value, "to": broader})
                            logger.info(
                                "TED rejected CPV %s for year=%s; retrying with %s",
                                value,
                                year,
                                broader,
                            )
                        patterns = _dedupe_cpv_patterns(patterns)
                        continue
                    detail = response.text[:500]
                    diagnostics["error"] = f"HTTP {response.status_code}: {detail}"
                    raise AwardSourceError(f"TED award API returned {response.status_code}: {detail}")
                else:  # pragma: no cover - defensive: the loop either breaks or raises
                    raise AwardSourceError("TED award API retry budget exhausted")
                assert response is not None
                try:
                    body = response.json()
                except ValueError as exc:
                    diagnostics["error"] = f"invalid JSON: {exc}"
                    raise AwardSourceError(f"TED award API returned invalid JSON: {exc}") from exc
                notices = body.get("notices") if isinstance(body, dict) else None
                total = int(body.get("totalNoticeCount", 0) or 0) if isinstance(body, dict) else 0
                diagnostics["pages"] = page
                diagnostics["total_available"] = total
                if not isinstance(notices, list) or not notices:
                    logger.warning(
                        "TED award search returned no notices year=%s page=%s total=%s query=%s",
                        year,
                        page,
                        total,
                        query,
                    )
                    break
                diagnostics["notices"] += len(notices)
                page_skipped = 0
                for notice in notices:
                    if not isinstance(notice, Mapping):
                        page_skipped += 1
                        diagnostics["skipped_missing_id"] += 1
                        continue
                    if not _ted_scalar(notice.get("winner-name")):
                        # Legacy TED award notices often expose the contractor only
                        # in the notice XML, not in the search index.
                        page_skipped += 1
                        diagnostics["skipped_missing_winner"] += 1
                        continue
                    record = parse_ted_award(notice)
                    if record is None:
                        page_skipped += 1
                        diagnostics["skipped_missing_id"] += 1
                    else:
                        records.append(record)
                diagnostics["skipped"] += page_skipped
                diagnostics["parsed"] = len(records)
                logger.info(
                    "TED award search year=%s page=%s notices=%s parsed=%s skipped=%s total=%s",
                    year,
                    page,
                    len(notices),
                    len(records),
                    diagnostics["skipped"],
                    total,
                )
                if total and page * self.settings.market_intelligence_page_size >= total:
                    break
                if len(notices) < self.settings.market_intelligence_page_size:
                    break
                if page >= max(self.settings.market_intelligence_max_pages, 1):
                    break
                # TED enforces rate limits; pace pages with the shared scraper delay.
                if self.settings.scraper_request_delay_seconds > 0:
                    await asyncio.sleep(self.settings.scraper_request_delay_seconds)
            if not records:
                logger.warning(
                    "TED award search produced no award records year=%s notices=%s skipped=%s total=%s query=%s",
                    year,
                    diagnostics["notices"],
                    diagnostics["skipped"],
                    diagnostics["total_available"],
                    query,
                )
            else:
                logger.info(
                    "TED award search complete year=%s fetched=%s pages=%s total=%s",
                    year,
                    len(records),
                    diagnostics["pages"],
                    diagnostics["total_available"],
                )
            return records
        except Exception as exc:
            diagnostics["error"] = diagnostics["error"] or str(exc)
            logger.warning("TED award search failed year=%s: %s", year, exc)
            raise
        finally:
            if owns_client:
                await client.aclose()


# ---------------------------------------------------------------------------
# Analytics
# ---------------------------------------------------------------------------


def _money_text(value: Decimal) -> str:
    return str(value.quantize(Decimal("0.01")))


def _clip(value: str | None, limit: int) -> str | None:
    """Trim optional TED text to the database column width."""

    return value[:limit] if value else value


@dataclass(slots=True)
class WinnerMetrics:
    key: str
    name: str
    email: str | None = None
    phone: str | None = None
    website: str | None = None
    street: str | None = None
    postal_code: str | None = None
    city: str | None = None
    bundesland: str | None = None
    country: str = "DE"
    wins_count: int = 0
    total_value: Decimal = Decimal("0.00")
    state_counts: Counter[str] = field(default_factory=Counter)
    state_values: defaultdict[str, Decimal] = field(default_factory=lambda: defaultdict(Decimal))
    year_counts: Counter[int] = field(default_factory=Counter)
    year_values: defaultdict[int, Decimal] = field(default_factory=lambda: defaultdict(Decimal))
    authority_counts: Counter[str] = field(default_factory=Counter)
    latest_award_date: date | None = None
    latest_award_id: UUID | None = None
    overall_wins: int = 0
    overall_value: Decimal = Decimal("0.00")
    overall_states: set[str] = field(default_factory=set)
    size_tier: WinnerSizeTier = WinnerSizeTier.SMALL
    win_share_count_pct: float = 0.0
    win_share_value_pct: float = 0.0
    linked_supplier_id: UUID | None = None

    def state_breakdown(self) -> list[dict[str, Any]]:
        total = sum(self.state_counts.values()) or 1
        return [
            {
                "bundesland": state,
                "count": count,
                "share_pct": round(count / total * 100, 1),
                "total_awarded_value_net": _money_text(self.state_values[state]),
            }
            for state, count in sorted(self.state_counts.items(), key=lambda item: (-item[1], item[0]))
        ]

    def yearly_breakdown(self) -> list[dict[str, Any]]:
        years = sorted(set(self.year_counts) | set(rolling_years(span=5)))
        return [
            {
                "year": year,
                "wins_count": self.year_counts.get(year, 0),
                "total_awarded_value_net": _money_text(self.year_values.get(year, Decimal("0.00"))),
            }
            for year in years
        ]

    def top_authorities(self, limit: int = 5) -> list[dict[str, Any]]:
        return [
            {"contracting_authority": authority, "wins_count": count}
            for authority, count in self.authority_counts.most_common(limit)
        ]

    def as_dict(self, *, include_contacts: bool = True) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "winner_normalized_key": self.key,
            "winner_name": self.name,
            "wins_count": self.wins_count,
            "overall_wins_count": self.overall_wins,
            "win_share_count_pct": self.win_share_count_pct,
            "total_awarded_value_net": _money_text(self.total_value),
            "overall_total_awarded_value_net": _money_text(self.overall_value),
            "win_share_value_pct": self.win_share_value_pct,
            "estimated_size_tier": self.size_tier.value,
            "latest_award_date": self.latest_award_date.isoformat() if self.latest_award_date else None,
            "latest_award_id": str(self.latest_award_id) if self.latest_award_id else None,
            "bundesland_breakdown": self.state_breakdown(),
            "yearly_breakdown": self.yearly_breakdown(),
            "top_authorities": self.top_authorities(),
            "linked_supplier_id": str(self.linked_supplier_id) if self.linked_supplier_id else None,
        }
        if include_contacts:
            payload.update(
                {
                    "winner_email": self.email,
                    "winner_phone": self.phone,
                    "winner_website": self.website,
                    "winner_street": self.street,
                    "winner_postal_code": self.postal_code,
                    "winner_city": self.city,
                    "winner_bundesland": self.bundesland,
                    "winner_country": self.country,
                }
            )
        return payload


def _aggregate(rows: Sequence[AwardedContract], settings: Settings) -> dict[str, WinnerMetrics]:
    metrics: dict[str, WinnerMetrics] = {}
    for row in rows:
        key = row.winner_normalized_key or normalize_winner_key(row.winner_name)
        current = metrics.get(key)
        if current is None:
            current = WinnerMetrics(
                key=key,
                name=row.winner_name,
                email=row.winner_email,
                phone=row.winner_phone,
                website=row.winner_website,
                street=row.winner_street,
                postal_code=row.winner_postal_code,
                city=row.winner_city,
                bundesland=row.winner_bundesland,
                country=row.winner_country or "DE",
                linked_supplier_id=row.linked_supplier_id,
            )
            metrics[key] = current
        elif row.linked_supplier_id and current.linked_supplier_id is None:
            current.linked_supplier_id = row.linked_supplier_id
        current.wins_count += 1
        value = row.awarded_value_net or Decimal("0.00")
        current.total_value += value
        state = row.winner_bundesland or "Unbekannt"
        current.state_counts[state] += 1
        current.state_values[state] += value
        if row.award_year is not None:
            current.year_counts[row.award_year] += 1
            current.year_values[row.award_year] += value
        if row.contracting_authority:
            current.authority_counts[row.contracting_authority] += 1
        dated_newer = row.award_date is not None and (
            current.latest_award_date is None or row.award_date >= current.latest_award_date
        )
        if dated_newer or current.latest_award_id is None:
            if row.award_date is not None:
                current.latest_award_date = row.award_date
            current.latest_award_id = row.id
            current.name = row.winner_name
            current.email = row.winner_email or current.email
            current.phone = row.winner_phone or current.phone
            current.website = row.winner_website or current.website
            current.street = row.winner_street or current.street
            current.postal_code = row.winner_postal_code or current.postal_code
            current.city = row.winner_city or current.city
            current.bundesland = row.winner_bundesland or current.bundesland
            current.country = row.winner_country or current.country
    for profile in metrics.values():
        profile.size_tier = size_tier_for(
            wins=profile.wins_count,
            total_value=profile.total_value,
            states=len(profile.state_counts),
            settings=settings,
        )
    return metrics


def _sort_winners(items: list[WinnerMetrics], sort_by: str, sort_dir: str) -> list[WinnerMetrics]:
    reverse = sort_dir.lower() != "asc"
    if sort_by == "winner_name":
        return sorted(items, key=lambda item: (item.name.casefold(), item.key), reverse=reverse)
    if sort_by == "total_awarded_value_net":
        return sorted(
            items,
            key=lambda item: (item.total_value, item.wins_count, item.name.casefold()),
            reverse=reverse,
        )
    if sort_by == "win_share_count_pct":
        return sorted(
            items,
            key=lambda item: (item.win_share_count_pct, item.wins_count, item.name.casefold()),
            reverse=reverse,
        )
    if sort_by == "latest_award_date":
        return sorted(
            items,
            key=lambda item: (
                item.latest_award_date or date.min,
                item.wins_count,
                item.name.casefold(),
            ),
            reverse=reverse,
        )
    return sorted(
        items,
        key=lambda item: (-item.wins_count, -item.total_value, item.name.casefold()),
        reverse=False,
    )


def _award_sort_key(row: AwardedContract, sort_by: str) -> Any:
    if sort_by == "awarded_value_net":
        return (row.awarded_value_net is not None, row.awarded_value_net or Decimal("0"))
    if sort_by == "winner_name":
        return row.winner_name.casefold()
    if sort_by == "winner_bundesland":
        return (row.winner_bundesland or "", row.winner_name.casefold())
    if sort_by == "title":
        return (row.title or "").casefold()
    return row.award_date or date.min


def _award_payload(
    row: AwardedContract,
    *,
    size_tier: WinnerSizeTier,
    overall_wins: int,
) -> dict[str, Any]:
    return {
        "id": str(row.id),
        "source_portal": row.source_portal.value,
        "source_notice_id": row.source_notice_id,
        "tender_reference": row.tender_reference,
        "title": row.title,
        "winner_name": row.winner_name,
        "winner_normalized_key": row.winner_normalized_key,
        "winner_city": row.winner_city,
        "winner_postal_code": row.winner_postal_code,
        "winner_bundesland": row.winner_bundesland,
        "winner_country": row.winner_country,
        "winner_email": row.winner_email,
        "winner_phone": row.winner_phone,
        "winner_website": row.winner_website,
        "winner_street": row.winner_street,
        "contracting_authority": row.contracting_authority,
        "authority_city": row.authority_city,
        "authority_bundesland": row.authority_bundesland,
        "cpv_codes": list(row.cpv_codes or []),
        "category_label": row.category_label,
        "award_date": row.award_date.isoformat() if row.award_date else None,
        "award_year": row.award_year,
        "awarded_value_net": str(row.awarded_value_net) if row.awarded_value_net is not None else None,
        "currency": row.currency,
        "notice_url": row.notice_url,
        "estimated_size_tier": size_tier.value,
        "winner_overall_wins_count": overall_wins,
        "linked_supplier_id": str(row.linked_supplier_id) if row.linked_supplier_id else None,
        "has_outreach_draft": row.outreach_draft_json is not None,
    }


def _german_date(value: date | None) -> str:
    return value.strftime("%d.%m.%Y") if value else ""


def _german_amount(value: Decimal) -> str:
    text = f"{value:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")
    return f"{text} €"


def _language_block(
    *,
    award: AwardedContract,
    settings: Settings,
    language: str,
) -> tuple[str, str]:
    company = settings.company_name or "OneEuro"
    city = settings.company_city or "Wolfsburg"
    street = settings.company_street or "Wohltbergstr. 21"
    postal = settings.company_postal_code or "38440"
    email = settings.company_email or "sales@oneeuro.net"
    phone = settings.company_phone or "+49 177 1815223"
    title = award.title or "die ausgeschriebene Leistung"
    reference = award.tender_reference or award.source_notice_id
    authority = award.contracting_authority or "den Auftraggeber"
    state = award.winner_bundesland or "Deutschland"
    year = award.award_year or (award.award_date.year if award.award_date else None)
    date_text = _german_date(award.award_date) or (str(year) if year else "")
    value_text = _german_amount(award.awarded_value_net) if award.awarded_value_net else ""

    german_subject = f"Herzlichen Glückwunsch zum Zuschlag – {award.title or reference}"
    german_lines = [
        f"Sehr geehrte Damen und Herren von {award.winner_name},",
        "",
        f"herzlichen Glückwunsch zum Zuschlag für die Ausschreibung „{title}“ "
        f"({reference}) der {authority}"
        + (f" am {date_text}" if date_text else "")
        + f". Wir wünschen Ihnen viel Erfolg und eine erfolgreiche Umsetzung in {state}.",
    ]
    if value_text:
        german_lines.append(f"Der vergebene Auftragswert beträgt {value_text} netto.")
    german_lines.extend(
        [
            "",
            f"wir sind {company} aus {city}. Als B2B-Großhändler für Reinigungs-, Hygiene-, "
            "Medizin- und Facility-Bedarfsartikel unterstützen wir Unternehmen und öffentliche "
            "Auftraggeber mit zuverlässiger Beschaffung, regionaler Logistik und flexiblen "
            "Lieferkonditionen.",
            "",
            "Gerne würden wir Sie als Nachunternehmer bzw. Kooperationspartner oder als "
            "Lieferpartner für die laufende Projektabwicklung unterstützen – insbesondere, wenn "
            "Sie kurzfristig zusätzliche Kapazitäten, regionale Lagerlogistik oder eine "
            "verlässliche Versorgung mit Verbrauchsmaterial benötigen.",
            "",
            "Wenn Sie Interesse haben, schlagen wir ein kurzes, unverbindliches Kennenlerngespräch "
            "vor. Wir melden uns selbstverständlich nur, wenn Sie das wünschen.",
            "",
            "Mit freundlichen Grüßen",
            company,
            f"{street}, {postal} {city}",
            f"{email} · {phone}",
        ]
    )
    if language != "de_en":
        return german_subject, "\n".join(german_lines)

    english_lines = [
        f"Dear {award.winner_name} team,",
        "",
        f"Congratulations on winning the contract for “{award.title or reference}” "
        f"({reference}) awarded by {authority}"
        + (f" on {date_text}" if date_text else "")
        + f". We wish you every success with the project in {state}.",
        "",
        f"We are {company} based in {city}, a B2B supplier of cleaning, hygiene, medical and "
        "facility consumables. We support public buyers and businesses with reliable procurement, "
        "regional logistics and flexible delivery terms.",
        "",
        "We would be glad to support you as a regional execution partner, subcontractor or supply "
        "partner – especially if you need short-term additional capacity, regional warehousing or "
        "reliable consumables supply.",
        "",
        "If you are interested, we would be happy to arrange a brief introductory call. We will "
        "only follow up if you wish us to.",
        "",
        "Kind regards",
        company,
        f"{street}, {postal} {city}",
        f"{email} · {phone}",
    ]
    return german_subject, "\n".join(german_lines) + "\n\n--- English version ---\n\n" + "\n".join(
        english_lines
    )


def build_outreach_draft(
    award: AwardedContract,
    settings: Settings,
    *,
    language: str = "de",
) -> dict[str, Any]:
    """Generate a German (optionally bilingual) draft outreach email."""

    if language not in {"de", "de_en"}:
        raise ValueError("language must be 'de' or 'de_en'")
    subject, body = _language_block(award=award, settings=settings, language=language)
    now = datetime.now(UTC).isoformat()
    return {
        "recipient_email": award.winner_email or "",
        "recipient_name": award.winner_name,
        "subject": subject,
        "body": body,
        "language": language,
        "status": OutreachDraftStatus.DRAFT.value,
        "generated_at": now,
        "updated_at": now,
        "award_id": str(award.id),
        "tender_reference": award.tender_reference,
        "notice_url": award.notice_url,
    }


class AwardIntelligenceService:
    """Coordinate award sync, winner analytics, promotion and outreach drafts."""

    def __init__(
        self,
        session: AsyncSession,
        settings: Settings,
        *,
        repository: AwardRepository | None = None,
        source: Any | None = None,
        audit: AuditService | None = None,
        supplier_repository: SupplierRepository | None = None,
    ) -> None:
        self.session = session
        self.settings = settings
        self.repository = repository or AwardRepository(session)
        self.source = source or TedAwardSource(settings)
        self.audit = audit or AuditService(session)
        self.suppliers = supplier_repository or SupplierRepository(session)

    def _cpv_codes(
        self,
        *,
        cpv_categories: Sequence[str] | None = None,
        cpv_codes: Sequence[str] | None = None,
        select_all: bool | None = None,
    ) -> tuple[str, ...]:
        category_tokens = split_cpv_values(cpv_categories)
        code_tokens = split_cpv_values(cpv_codes)
        if category_tokens or code_tokens or select_all is not None:
            selection = resolve_cpv_selection(
                category_tokens,
                code_tokens,
                select_all=bool(select_all),
                explicit=True,
            )
            if selection.is_empty:
                raise ValueError("at least one CPV category or code must be selected")
            return selection.query_prefixes
        raw = self.settings.market_intelligence_cpv_codes
        codes = tuple(code.strip() for code in raw.split(",") if code.strip())
        return codes or DEFAULT_CPV_CODES

    @staticmethod
    def _prepare(record: AwardRecord) -> AwardRecord:
        key = record.winner_normalized_key or normalize_winner_key(record.winner_name)
        bundesland = record.winner_bundesland or resolve_bundesland(
            city=record.winner_city,
            postal_code=record.winner_postal_code,
        )
        award_year = record.award_year or (record.award_date.year if record.award_date else None)
        if award_year is not None and not 2000 <= award_year <= 2100:
            award_year = None
        value = record.awarded_value_net
        if value is not None and value < 0:
            # TED occasionally returns -1/negative placeholders for undisclosed values.
            value = None
        return AwardRecord(
            source_portal=record.source_portal,
            source_notice_id=_clip(record.source_notice_id, 256) or record.source_notice_id,
            title=_clip(record.title, 512),
            tender_reference=_clip(record.tender_reference, 256),
            description=record.description,
            winner_name=_clip(record.winner_name, 256) or record.winner_name[:256],
            winner_normalized_key=_clip(key, 256) or key[:256],
            winner_street=_clip(record.winner_street, 256),
            winner_postal_code=_clip(record.winner_postal_code, 16),
            winner_city=_clip(record.winner_city, 128),
            winner_bundesland=_clip(bundesland, 64),
            winner_country=_clip(record.winner_country, 2) or "DE",
            winner_website=_clip(record.winner_website, 500),
            winner_email=_clip(record.winner_email, 320),
            winner_phone=_clip(record.winner_phone, 64),
            contracting_authority=_clip(record.contracting_authority, 256),
            authority_city=_clip(record.authority_city, 128),
            authority_bundesland=_clip(
                record.authority_bundesland or resolve_bundesland(city=record.authority_city),
                64,
            ),
            cpv_codes=record.cpv_codes,
            category_label=_clip(record.category_label or _category_for_cpv(record.cpv_codes), 128),
            award_date=record.award_date,
            award_year=award_year,
            awarded_value_net=value,
            currency=_clip(record.currency, 3) or "EUR",
            notice_url=_clip(record.notice_url, 1000),
            raw_payload=record.raw_payload,
        )

    async def sync(
        self,
        *,
        year: int | None = None,
        keyword: str | None = None,
        cpv_categories: Sequence[str] | None = None,
        cpv_codes: Sequence[str] | None = None,
        select_all: bool | None = None,
        actor: str,
    ) -> dict[str, Any]:
        years = (
            [year] if year is not None else rolling_years(span=self.settings.market_intelligence_sync_years)
        )
        selected_codes = self._cpv_codes(
            cpv_categories=cpv_categories,
            cpv_codes=cpv_codes,
            select_all=select_all,
        )
        fetched = inserted = updated = 0
        errors: list[str] = []
        warnings: list[str] = []
        per_year: list[dict[str, Any]] = []
        for target_year in years:
            try:
                records = await self.source.fetch_year(
                    target_year,
                    cpv_codes=selected_codes,
                    keyword=keyword,
                )
            except Exception as exc:
                diagnostics = dict(getattr(self.source, "last_diagnostics", {}) or {})
                logger.warning("award sync failed year=%s: %s", target_year, exc)
                errors.append(f"{target_year}: {exc}")
                per_year.append(
                    {
                        "year": target_year,
                        "fetched": 0,
                        "inserted": 0,
                        "updated": 0,
                        "error": str(exc),
                        "total_available": diagnostics.get("total_available"),
                        "pages": diagnostics.get("pages"),
                        "notices": diagnostics.get("notices"),
                        "skipped": diagnostics.get("skipped"),
                        "skipped_missing_winner": diagnostics.get("skipped_missing_winner"),
                        "skipped_missing_id": diagnostics.get("skipped_missing_id"),
                        "broadened_cpv": diagnostics.get("broadened_cpv") or [],
                    }
                )
                continue
            diagnostics = dict(getattr(self.source, "last_diagnostics", {}) or {})
            broadened = diagnostics.get("broadened_cpv") or []
            broadened_warning = None
            if broadened:
                details = ", ".join(f"{item['from']} -> {item['to']}" for item in broadened)
                broadened_warning = (
                    f"{target_year}: TED does not index CPV {details}; "
                    "searched the broader parent code instead"
                )
                warnings.append(broadened_warning)
            prepared = []
            for record in records:
                item = self._prepare(record)
                if item.award_year is None:
                    item = replace(item, award_year=target_year)
                prepared.append(item)
            try:
                year_inserted, year_updated = await self.repository.upsert_many(prepared)
            except IntegrityError as exc:
                await self.session.rollback()
                logger.exception("award upsert failed year=%s", target_year)
                errors.append(f"{target_year}: database upsert failed: {exc}")
                per_year.append(
                    {
                        "year": target_year,
                        "fetched": len(prepared),
                        "inserted": 0,
                        "updated": 0,
                        "error": "database upsert failed",
                        "total_available": diagnostics.get("total_available"),
                        "pages": diagnostics.get("pages"),
                        "notices": diagnostics.get("notices"),
                        "skipped": diagnostics.get("skipped"),
                        "skipped_missing_winner": diagnostics.get("skipped_missing_winner"),
                        "skipped_missing_id": diagnostics.get("skipped_missing_id"),
                    }
                )
                continue
            fetched += len(prepared)
            inserted += year_inserted
            updated += year_updated
            warning = None
            missing_winner = int(diagnostics.get("skipped_missing_winner") or 0)
            if not prepared:
                if missing_winner > 0:
                    warning = (
                        f"{target_year}: no award records; {missing_winner} TED notices did not "
                        "expose a winner in the search index (legacy notices only store it in XML)"
                    )
                else:
                    warning = f"{target_year}: no award notices matched the TED query"
                warnings.append(warning)
            elif missing_winner > len(prepared):
                warning = (
                    f"{target_year}: only {len(prepared)} of {diagnostics.get('notices')} notices "
                    f"exposed a winner; {missing_winner} legacy notices were skipped"
                )
                warnings.append(warning)
            per_year.append(
                {
                    "year": target_year,
                    "fetched": len(prepared),
                    "inserted": year_inserted,
                    "updated": year_updated,
                    "error": None,
                    "warning": warning or broadened_warning,
                    "total_available": diagnostics.get("total_available"),
                    "pages": diagnostics.get("pages"),
                    "notices": diagnostics.get("notices"),
                    "skipped": diagnostics.get("skipped"),
                    "skipped_missing_winner": missing_winner,
                    "skipped_missing_id": diagnostics.get("skipped_missing_id"),
                    "broadened_cpv": broadened,
                }
            )
            logger.info(
                "award sync year=%s fetched=%s inserted=%s updated=%s total_available=%s",
                target_year,
                len(prepared),
                year_inserted,
                year_updated,
                diagnostics.get("total_available"),
            )
        try:
            await self.audit.append(
                event_type=AuditEventType.AWARD_NOTICES_SYNCED,
                actor=actor,
                entity_type="awarded_contract",
                entity_id="market-intelligence",
                payload={
                    "years": years,
                    "keyword": keyword,
                    "fetched": fetched,
                    "inserted": inserted,
                    "updated": updated,
                    "errors": errors[:10],
                    "warnings": warnings[:10],
                },
            )
        except AuditServiceError:
            logger.warning("award sync audit append failed", exc_info=True)
        logger.info(
            "award sync complete years=%s fetched=%s inserted=%s updated=%s errors=%s warnings=%s",
            years,
            fetched,
            inserted,
            updated,
            len(errors),
            len(warnings),
        )
        return {
            "years": years,
            "fetched": fetched,
            "inserted": inserted,
            "updated": updated,
            "errors": errors,
            "warnings": warnings,
            "per_year": per_year,
        }

    async def _profiles(
        self,
        filters: AwardFilter,
        *,
        size_tier: str | None = None,
    ) -> tuple[dict[str, WinnerMetrics], int, Decimal, list[AwardedContract]]:
        rows = await self.repository.all_awards(filters)
        metrics = _aggregate(rows, self.settings)
        overall_rows = await self.repository.rows_for_winner_keys(list(metrics))
        overall = _aggregate(overall_rows, self.settings)
        for key, profile in metrics.items():
            global_profile = overall.get(key)
            if global_profile is not None:
                profile.overall_wins = global_profile.wins_count
                profile.overall_value = global_profile.total_value
                profile.overall_states = set(global_profile.state_counts)
                profile.size_tier = global_profile.size_tier
            else:
                profile.overall_wins = profile.wins_count
                profile.overall_value = profile.total_value
                profile.overall_states = set(profile.state_counts)
        if size_tier:
            metrics = {
                key: profile for key, profile in metrics.items() if profile.size_tier.value == size_tier
            }
        allowed_keys = set(metrics)
        filtered_rows = [
            row
            for row in rows
            if (row.winner_normalized_key or normalize_winner_key(row.winner_name)) in allowed_keys
        ]
        total_tenders = len(filtered_rows)
        total_value = sum(
            (profile.total_value for profile in metrics.values()),
            start=Decimal("0.00"),
        )
        for profile in metrics.values():
            profile.win_share_count_pct = (
                round(profile.wins_count / total_tenders * 100, 1) if total_tenders else 0.0
            )
            profile.win_share_value_pct = (
                round(float(profile.total_value) / float(total_value) * 100, 1) if total_value else 0.0
            )
        return metrics, total_tenders, total_value, filtered_rows

    async def winners(
        self,
        filters: AwardFilter,
        *,
        size_tier: str | None = None,
        sort_by: str = "wins_count",
        sort_dir: str = "desc",
        limit: int = 50,
        offset: int = 0,
    ) -> dict[str, Any]:
        metrics, _, _, _ = await self._profiles(filters, size_tier=size_tier)
        ordered = _sort_winners(list(metrics.values()), sort_by, sort_dir)
        page = ordered[max(0, offset) : max(0, offset) + max(0, limit)]
        return {
            "winners": [profile.as_dict() for profile in page],
            "count": len(ordered),
            "limit": limit,
            "offset": offset,
            "sort_by": sort_by,
            "sort_dir": sort_dir,
        }

    async def analytics(self, filters: AwardFilter, *, size_tier: str | None = None) -> dict[str, Any]:
        metrics, total_tenders, total_value, rows = await self._profiles(filters, size_tier=size_tier)
        ordered = _sort_winners(list(metrics.values()), "wins_count", "desc")
        top = ordered[0] if ordered else None
        state_counts: Counter[str] = Counter()
        state_values: defaultdict[str, Decimal] = defaultdict(Decimal)
        allowed_keys = set(metrics)
        for row in rows:
            if (row.winner_normalized_key or normalize_winner_key(row.winner_name)) not in allowed_keys:
                continue
            state = row.winner_bundesland or "Unbekannt"
            state_counts[state] += 1
            state_values[state] += row.awarded_value_net or Decimal("0.00")
        distribution = [
            {
                "bundesland": state,
                "count": count,
                "share_pct": round(count / total_tenders * 100, 1) if total_tenders else 0.0,
                "total_awarded_value_net": _money_text(state_values[state]),
            }
            for state, count in sorted(state_counts.items(), key=lambda item: (-item[1], item[0]))
        ]
        tiers = Counter(profile.size_tier.value for profile in metrics.values())
        return {
            "summary": {
                "total_awarded_tenders": sum(profile.wins_count for profile in metrics.values()),
                "unique_winners": len(metrics),
                "total_awarded_value_net": _money_text(total_value),
                "top_winner": top.as_dict() if top is not None else None,
            },
            "bundesland_distribution": distribution,
            "size_distribution": [
                {"size_tier": tier, "winners_count": tiers.get(tier, 0)}
                for tier in ("small", "medium", "large")
            ],
            "filters": {
                "year": filters.year,
                "bundesland": filters.bundesland,
                "search": filters.search,
                "size_tier": size_tier,
                "cpv_prefixes": list(filters.cpv_prefixes or ()),
            },
        }

    async def awards(
        self,
        filters: AwardFilter,
        *,
        size_tier: str | None = None,
        sort_by: str = "award_date",
        sort_dir: str = "desc",
        limit: int = 50,
        offset: int = 0,
    ) -> dict[str, Any]:
        if size_tier is None:
            rows = await self.repository.list_awards(
                filters,
                sort_by=sort_by,
                sort_dir=sort_dir,
                limit=limit,
                offset=offset,
            )
            total = await self.repository.count_awards(filters)
            keys = {row.winner_normalized_key or normalize_winner_key(row.winner_name) for row in rows}
            overall = _aggregate(
                await self.repository.rows_for_winner_keys(list(keys)),
                self.settings,
            )
            items = [
                _award_payload(
                    row,
                    size_tier=overall.get(
                        row.winner_normalized_key or normalize_winner_key(row.winner_name),
                        WinnerMetrics(
                            key=row.winner_normalized_key or normalize_winner_key(row.winner_name),
                            name=row.winner_name,
                        ),
                    ).size_tier,
                    overall_wins=overall.get(
                        row.winner_normalized_key or normalize_winner_key(row.winner_name),
                        WinnerMetrics(
                            key=row.winner_normalized_key or normalize_winner_key(row.winner_name),
                            name=row.winner_name,
                        ),
                    ).wins_count,
                )
                for row in rows
            ]
            return {"awards": items, "count": total, "limit": limit, "offset": offset}

        rows = await self.repository.all_awards(filters)
        overall = _aggregate(
            await self.repository.rows_for_winner_keys(
                list({row.winner_normalized_key or normalize_winner_key(row.winner_name) for row in rows})
            ),
            self.settings,
        )
        filtered = [
            row
            for row in rows
            if overall.get(
                row.winner_normalized_key or normalize_winner_key(row.winner_name),
                WinnerMetrics(
                    key=row.winner_normalized_key or normalize_winner_key(row.winner_name),
                    name=row.winner_name,
                ),
            ).size_tier.value
            == size_tier
        ]
        filtered.sort(key=lambda row: _award_sort_key(row, sort_by), reverse=sort_dir.lower() != "asc")
        page = filtered[max(0, offset) : max(0, offset) + max(0, limit)]
        items = [
            _award_payload(
                row,
                size_tier=overall.get(
                    row.winner_normalized_key or normalize_winner_key(row.winner_name),
                    WinnerMetrics(
                        key=row.winner_normalized_key or normalize_winner_key(row.winner_name),
                        name=row.winner_name,
                    ),
                ).size_tier,
                overall_wins=overall.get(
                    row.winner_normalized_key or normalize_winner_key(row.winner_name),
                    WinnerMetrics(
                        key=row.winner_normalized_key or normalize_winner_key(row.winner_name),
                        name=row.winner_name,
                    ),
                ).wins_count,
            )
            for row in page
        ]
        return {"awards": items, "count": len(filtered), "limit": limit, "offset": offset}

    async def promote(
        self,
        award_id: UUID,
        *,
        relationship_type: str,
        actor: str,
    ) -> dict[str, Any]:
        if relationship_type not in {item.value for item in SupplierRelationshipType}:
            raise ValueError("invalid relationship_type")
        relation = SupplierRelationshipType(relationship_type)
        award = await self.repository.get(award_id)
        if award is None:
            raise LookupError("award not found")
        if award.linked_supplier_id is not None:
            supplier = await self.suppliers.get_supplier(award.linked_supplier_id)
            if supplier is not None:
                if supplier.relationship_type != relation:
                    supplier = await self.suppliers.set_supplier_relationship(supplier.id, relation)
                return {
                    "supplier": supplier.as_dict(),
                    "linked_awards": await self.repository.count_awards_for_winner(
                        award.winner_normalized_key
                    ),
                    "winner_normalized_key": award.winner_normalized_key,
                    "created": False,
                }
        existing = await self.suppliers.list_suppliers(search=award.winner_name, limit=5)
        match = next(
            (view for view in existing if normalize_winner_key(view.name) == award.winner_normalized_key),
            None,
        )
        wins = await self.repository.count_awards_for_winner(award.winner_normalized_key)
        winner_rows = await self.repository.rows_for_winner_keys([award.winner_normalized_key])
        winner_profile = _aggregate(winner_rows, self.settings).get(award.winner_normalized_key)
        if winner_profile is not None:
            wins = winner_profile.wins_count
            tier = size_tier_for(
                wins=winner_profile.wins_count,
                total_value=winner_profile.total_value,
                states=len([state for state in winner_profile.state_counts if state != "Unbekannt"]),
                settings=self.settings,
            )
        else:
            tier = size_tier_for(
                wins=wins,
                total_value=award.awarded_value_net or Decimal("0.00"),
                states=1,
                settings=self.settings,
            )
        if match is not None:
            supplier = await self.suppliers.set_supplier_relationship(match.id, relation)
            created = False
        else:
            supplier = await self.suppliers.create_supplier(
                SupplierInput(
                    name=award.winner_name[:256],
                    email=award.winner_email,
                    phone=award.winner_phone,
                    website=award.winner_website,
                    street=award.winner_street,
                    postal_code=award.winner_postal_code,
                    city=award.winner_city,
                    country_code=award.winner_country or "DE",
                    notes=(
                        f"Aus Market Winners übernommen ({relation.value}). "
                        f"{wins} gewonnene Ausschreibung(en), Größe: {tier.value}. "
                        f"Letzte Ausschreibung: {award.title or award.tender_reference or award.source_notice_id}."
                    ),
                    relationship_type=relation,
                )
            )
            created = True
        linked = await self.repository.link_supplier_for_winner(award.winner_normalized_key, supplier.id)
        try:
            await self.audit.append(
                event_type=AuditEventType.WINNER_PROMOTED_TO_SUPPLIER,
                actor=actor,
                entity_type="supplier",
                entity_id=str(supplier.id),
                payload={
                    "winner_name": award.winner_name,
                    "relationship_type": relation.value,
                    "linked_awards": linked,
                    "award_id": str(award.id),
                },
            )
        except AuditServiceError:
            logger.warning("winner promotion audit append failed", exc_info=True)
        return {
            "supplier": supplier.as_dict(),
            "linked_awards": linked,
            "winner_normalized_key": award.winner_normalized_key,
            "created": created,
        }

    async def draft_outreach(
        self,
        award_id: UUID,
        *,
        language: str,
        actor: str,
    ) -> dict[str, Any]:
        award = await self.repository.get(award_id)
        if award is None:
            raise LookupError("award not found")
        draft = build_outreach_draft(award, self.settings, language=language)
        updated = await self.repository.save_outreach_draft(award_id, draft)
        if updated is None:
            raise LookupError("award not found")
        try:
            await self.audit.append(
                event_type=AuditEventType.OUTREACH_DRAFT_CREATED,
                actor=actor,
                entity_type="awarded_contract",
                entity_id=str(award.id),
                payload={
                    "action": "generated",
                    "winner_name": award.winner_name,
                    "language": language,
                    "status": draft["status"],
                },
            )
        except AuditServiceError:
            logger.warning("outreach draft audit append failed", exc_info=True)
        return draft

    async def save_draft(
        self,
        award_id: UUID,
        draft: Mapping[str, Any],
        *,
        actor: str,
        status: str = OutreachDraftStatus.PENDING_REVIEW.value,
    ) -> dict[str, Any]:
        if status not in {OutreachDraftStatus.DRAFT.value, OutreachDraftStatus.PENDING_REVIEW.value}:
            raise ValueError("draft status must be draft or pending_review")
        award = await self.repository.get(award_id)
        if award is None:
            raise LookupError("award not found")
        subject = str(draft.get("subject") or "").strip()
        body = str(draft.get("body") or "").strip()
        recipient = str(draft.get("recipient_email") or "").strip()
        if not subject or not body:
            raise ValueError("subject and body are required")
        language = str(draft.get("language") or "de")
        if language not in {"de", "de_en"}:
            raise ValueError("language must be 'de' or 'de_en'")
        payload = {
            "recipient_email": recipient,
            "recipient_name": award.winner_name,
            "subject": subject,
            "body": body,
            "language": language,
            "status": status,
            "generated_at": (award.outreach_draft_json or {}).get("generated_at")
            or datetime.now(UTC).isoformat(),
            "updated_at": datetime.now(UTC).isoformat(),
            "award_id": str(award.id),
            "tender_reference": award.tender_reference,
            "notice_url": award.notice_url,
        }
        updated = await self.repository.save_outreach_draft(award_id, payload)
        if updated is None:
            raise LookupError("award not found")
        try:
            await self.audit.append(
                event_type=AuditEventType.OUTREACH_DRAFT_CREATED,
                actor=actor,
                entity_type="awarded_contract",
                entity_id=str(award.id),
                payload={"action": "saved", "winner_name": award.winner_name, "status": status},
            )
        except AuditServiceError:
            logger.warning("outreach draft audit append failed", exc_info=True)
        return payload

    async def mark_sent(
        self,
        award_id: UUID,
        *,
        draft: Mapping[str, Any],
        actor: str,
    ) -> dict[str, Any]:
        payload = dict(draft)
        payload["status"] = OutreachDraftStatus.SENT.value
        payload["sent_at"] = datetime.now(UTC).isoformat()
        updated = await self.repository.save_outreach_draft(award_id, payload)
        if updated is None:
            raise LookupError("award not found")
        try:
            await self.audit.append(
                event_type=AuditEventType.OUTREACH_DRAFT_SENT,
                actor=actor,
                entity_type="awarded_contract",
                entity_id=str(award_id),
                payload={
                    "winner_name": updated.winner_name,
                    "recipient_email": payload.get("recipient_email"),
                },
            )
        except AuditServiceError:
            logger.warning("outreach sent audit append failed", exc_info=True)
        return payload
