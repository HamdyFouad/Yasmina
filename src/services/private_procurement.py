"""Private-sector B2B opportunity and supplier discovery.

This service is intentionally separate from the public-tender ingestion path:
private RFPs, corporate buyer portals and supplier leads live in
``private_opportunities`` and are never mixed into ``tenders`` or
``awarded_contracts``.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import UTC, date, datetime
from decimal import Decimal, InvalidOperation
from typing import Any, Protocol
from urllib.parse import parse_qs, quote_plus, urljoin, urlsplit, urlunsplit
from uuid import UUID

from bs4 import BeautifulSoup

from src.config import Settings
from src.models.enums import (
    AuditEventType,
    PrivateCompanyType,
    PrivateOpportunityStatus,
    PrivateRecordType,
    SupplierRelationshipType,
)
from src.models.orm import PrivateOpportunity, PrivateSource
from src.repositories.master_data_repository import (
    CustomerInput,
    CustomerRepository,
    MasterDataConflict,
    SupplierContactInput,
    SupplierInput,
    SupplierRepository,
)
from src.repositories.private_purchase_repository import (
    PrivateOpportunityFilter,
    PrivateOpportunityInput,
    PrivateOpportunityRepository,
)
from src.repositories.private_source_repository import (
    PrivateSourceConflict,
    PrivateSourceInput,
    PrivateSourceRepository,
)
from src.repositories.tender_qualification_repository import CompanyProfileRepository
from src.repositories.tender_repository import TenderRepository, build_manual_tender
from src.scrapers.base_scraper import (
    BaseScraper,
    RobotsDeniedError,
    ScraperError,
    ScraperHTTPError,
    ScraperRobotsError,
    assert_public_url,
    is_public_host,
)
from src.scrapers.models import extract_cpv_codes
from src.services.audit_service import AuditService, AuditServiceError
from src.services.award_intelligence import normalize_winner_key, resolve_bundesland
from src.services.cpv_registry import (
    CPV_CATEGORY_BY_SLUG,
    CpvSelection,
    category_for_cpv,
    default_cpv_selection,
    resolve_cpv_selection,
    split_cpv_values,
)
from src.services.data_exports import ExportColumn, ExportDataset, ExportTable
from src.services.private_purchase_import import parse_private_purchase_csv
from src.services.private_qualification import (
    PrivateFitEvaluation,
    PrivateFitSignals,
    evaluate_private_fit,
)

__all__ = [
    "PrivateDiscoverySource",
    "PrivateFetchedPage",
    "PrivateProcurementService",
    "PrivateQuery",
    "PrivateSearchHit",
    "PrivateSourceLink",
    "WebPrivateDiscoverySource",
    "build_private_outreach_draft",
    "build_private_dataset",
    "normalize_source_url",
    "private_opportunity_payload",
    "private_source_payload",
    "resolve_private_bundesland",
    "validate_private_source_url",
]

logger = logging.getLogger("yasmina.private_procurement")

_RFP_TERMS = (
    '"Ausschreibung" OR "Lieferantenportal" OR "Bedarfsanfrage" OR "Einkauf" OR "RFP" OR "Procurement"'
)
_SUPPLIER_TERMS = '"Großhandel" OR "Hersteller" OR "B2B Lieferant" OR "Wholesaler" OR "Manufacturer"'
_EXCLUSIONS = " -site:bund.de -site:ted.europa.eu -site:europa.eu -site:evergabe-online.de"
_EMAIL_RE = re.compile(r"\b[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}\b", re.I)
_PHONE_RE = re.compile(r"(?:\+49|0)\s?(?:\(?[1-9]\d{1,4}\)?[\s/-]?)[\d][\d\s/-]{5,}[\d]")
_POSTAL_CITY_RE = re.compile(
    r"\b(?P<postal>\d{5})\s+(?P<city>[A-ZÄÖÜ][A-Za-zÄÖÜäöüß\-]+(?:\s+[A-ZÄÖÜ][A-Za-zÄÖÜäöüß\-]+){0,2})"
)
_STREET_RE = re.compile(
    r"\b(?P<street>[A-ZÄÖÜ][A-Za-zÄÖÜäöüß.\-]+(?:straße|strasse|str\.|weg|allee|platz|ring|gasse|ufer)"
    r"\s+\d+[a-zA-Z]?)\b",
    re.I,
)
_DEADLINE_RE = re.compile(
    r"(?:frist|deadline|bewerbung(?:sschluss)?|einreichung|angebotsabgabe)[^\n]{0,40}?"
    r"(\d{1,2})[.\-/](\d{1,2})[.\-/](\d{2,4})",
    re.I,
)
_VOLUME_RE = re.compile(
    r"(?:volumen|budget|auftragswert|value|rahmenvertrag)[^\n]{0,40}?"
    r"(?:€|EUR)?\s*([\d.,]+)\s*(mio\.?|million(?:en)?|k|tsd\.?)?",
    re.I,
)
_PORTAL_HINTS = (
    "lieferantenportal",
    "supplier portal",
    "supplier registration",
    "lieferantenregistrierung",
    "einkaufsportal",
    "procurement portal",
    "registrieren",
    "register as supplier",
)
_SUPPLIER_HINTS = ("hersteller", "großhandel", "wholesale", "manufacturer", "b2b", "lieferant")
_SERVICE_HINTS = ("facility", "gebäudereinigung", "reinigung", "cleaning service")
_CARE_HINTS = ("klinik", "krankenhaus", "pflege", "hotel", "hospitality", "healthcare")


@dataclass(frozen=True, slots=True)
class PrivateSearchHit:
    url: str
    title: str
    snippet: str
    query: str
    record_type: PrivateRecordType
    category_slug: str | None = None


@dataclass(frozen=True, slots=True)
class PrivateFetchedPage:
    url: str
    final_url: str
    title: str
    text: str
    html: str
    status_code: int


@dataclass(frozen=True, slots=True)
class PrivateQuery:
    text: str
    record_type: PrivateRecordType
    category_slug: str | None = None
    keyword: str | None = None


class PrivateDiscoverySource(Protocol):
    async def search(
        self,
        query: str,
        *,
        limit: int,
        record_type: PrivateRecordType,
    ) -> list[PrivateSearchHit]: ...

    async def fetch(self, url: str) -> PrivateFetchedPage: ...


def _decode_search_href(href: str) -> str:
    if "duckduckgo.com/l/" not in href:
        return href
    parsed = urlsplit(href)
    values = parse_qs(parsed.query).get("uddg")
    return values[0] if values else href


def normalize_source_url(url: str) -> str:
    """Normalize a result URL for the unique source_url dedupe key."""

    parts = urlsplit(url.strip())
    host = (parts.hostname or "").lower().removeprefix("www.")
    if not host:
        return ""
    path = parts.path or "/"
    if path != "/":
        path = path.rstrip("/")
    query = [
        item
        for item in parts.query.split("&")
        if item and not item.lower().startswith(("utm_", "gclid=", "fbclid=", "pk_", "mc_", "ref="))
    ]
    scheme = "https" if parts.scheme in {"http", "https"} else "https"
    return urlunsplit((scheme, host, path, "&".join(query), ""))


class WebPrivateDiscoverySource:
    """Robots-aware search-engine and page fetcher for private-sector discovery."""

    def __init__(
        self,
        settings: Settings,
        *,
        scraper: BaseScraper | None = None,
    ) -> None:
        self.settings = settings
        self.scraper = scraper or BaseScraper(
            settings,
            request_delay_seconds=settings.private_discovery_request_delay_seconds,
            user_agents=(
                (settings.private_discovery_user_agent,)
                if settings.private_discovery_user_agent.strip()
                else None
            ),
        )
        self._last_search_url: str | None = None

    async def search(
        self,
        query: str,
        *,
        limit: int,
        record_type: PrivateRecordType,
    ) -> list[PrivateSearchHit]:
        base = self.settings.private_discovery_search_url.strip()
        separator = "&" if "?" in base else "?"
        url = (
            f"{base}{separator}{quote_plus(self.settings.private_discovery_search_param)}={quote_plus(query)}"
        )
        self._last_search_url = url
        page = await self.scraper.fetch(url, archive=False)
        if page.status_code == 202 and "verifying your browser" in page.text.casefold():
            raise ScraperError(
                "private discovery search provider returned an anti-bot challenge; "
                "configure PRIVATE_DISCOVERY_SEARCH_URL with a licensed or self-hosted "
                "search endpoint"
            )
        soup = BeautifulSoup(page.text, "html.parser")
        hits: list[PrivateSearchHit] = []
        seen: set[str] = set()
        for anchor in soup.select("a.result__a"):
            href = _decode_search_href(str(anchor.get("href") or ""))
            normalized = normalize_source_url(href)
            if not normalized or normalized in seen:
                continue
            seen.add(normalized)
            result = anchor.find_parent(class_="result")
            snippet_tag = result.select_one(".result__snippet") if result is not None else None
            hits.append(
                PrivateSearchHit(
                    url=normalized,
                    title=anchor.get_text(" ", strip=True),
                    snippet=snippet_tag.get_text(" ", strip=True) if snippet_tag is not None else "",
                    query=query,
                    record_type=record_type,
                )
            )
            if len(hits) >= limit:
                return hits
        for anchor in soup.select("a[href]"):
            href = _decode_search_href(str(anchor.get("href") or ""))
            normalized = normalize_source_url(href)
            if (
                not normalized
                or normalized in seen
                or urlsplit(normalized).hostname == urlsplit(url).hostname
            ):
                continue
            seen.add(normalized)
            hits.append(
                PrivateSearchHit(
                    url=normalized,
                    title=anchor.get_text(" ", strip=True),
                    snippet="",
                    query=query,
                    record_type=record_type,
                )
            )
            if len(hits) >= limit:
                break
        return hits

    async def fetch(self, url: str) -> PrivateFetchedPage:
        await _assert_public_resolution(url)
        page = await self.scraper.fetch(url, archive=False)
        await _assert_public_resolution(page.final_url)
        soup = BeautifulSoup(page.text, "html.parser")
        title = soup.title.get_text(" ", strip=True) if soup.title is not None else ""
        text = soup.get_text("\n", strip=True)
        return PrivateFetchedPage(
            url=url,
            final_url=page.final_url,
            title=title,
            text=text,
            html=page.text,
            status_code=page.status_code,
        )


def _discovery_selection(
    categories: Sequence[str] | None,
    codes: Sequence[str] | None,
    select_all: bool | None,
) -> CpvSelection:
    category_tokens = split_cpv_values(categories)
    code_tokens = split_cpv_values(codes)
    if category_tokens or code_tokens:
        selection = resolve_cpv_selection(category_tokens, code_tokens, explicit=True)
    else:
        selection = resolve_cpv_selection(select_all=select_all is not False, explicit=True)
    if selection.is_empty:
        raise ValueError("at least one CPV category or code must be selected")
    return selection


def _filter_selection(
    categories: Sequence[str] | None,
    codes: Sequence[str] | None,
    select_all: bool | None,
) -> CpvSelection | None:
    if split_cpv_values(categories) or split_cpv_values(codes):
        return resolve_cpv_selection(
            split_cpv_values(categories),
            split_cpv_values(codes),
            explicit=True,
        )
    if select_all is False:
        return resolve_cpv_selection((), (), explicit=True)
    return None


def _query_value(value: str) -> str:
    cleaned = re.sub(r'["\\\\\n\r]', " ", value).strip()
    return re.sub(r"\s+", " ", cleaned)[:80]


def _record_types(value: str | None) -> tuple[str, ...]:
    if value in (None, "", "all"):
        return ()
    if value == "buyer":
        return (PrivateRecordType.PRIVATE_RFP.value, PrivateRecordType.CORPORATE_BUYER_PORTAL.value)
    return (value,)


def _is_public_host(host: str) -> bool:
    """Reject loopback/private/reserved hosts before fetching a search result."""

    return is_public_host(host)


def _is_excluded_domain(host: str, settings: Settings) -> bool:
    host = host.lower().removeprefix("www.")
    suffixes = {
        item.strip().lower().removeprefix(".")
        for item in settings.private_discovery_excluded_domains.split(",")
        if item.strip()
    }
    suffixes.update({"bund.de", "europa.eu", "gov", "gv.at", "admin.ch"})
    return any(host == suffix or host.endswith(f".{suffix}") for suffix in suffixes)


async def _assert_public_resolution(url: str) -> None:
    """Resolve a URL host and reject any private/reserved address before fetching.

    Checking only the literal hostname is not enough: an attacker-controlled
    domain can resolve to ``127.0.0.1`` or an internal RFC1918 address. Resolve
    every A/AAAA record and reject the URL when *any* answer is non-public.
    """

    await assert_public_url(url)


def _company_type(text: str, record_type: PrivateRecordType) -> PrivateCompanyType:
    lowered = text.casefold()
    if record_type == PrivateRecordType.PRIVATE_SUPPLIER:
        if "hersteller" in lowered or "manufacturer" in lowered:
            return PrivateCompanyType.MANUFACTURER
        if "großhandel" in lowered or "wholesale" in lowered:
            return PrivateCompanyType.WHOLESALER
    if any(term in lowered for term in _SERVICE_HINTS):
        return PrivateCompanyType.FACILITY_SERVICE
    if any(term in lowered for term in _CARE_HINTS):
        return PrivateCompanyType.HOSPITALITY_HEALTHCARE
    return PrivateCompanyType.PRIVATE_ENTERPRISE


def _company_name(soup: BeautifulSoup, title: str, domain: str) -> str:
    for attribute in ("og:site_name", "application-name"):
        tag = soup.find("meta", attrs={"property": attribute}) or soup.find("meta", attrs={"name": attribute})
        value = tag.get("content") if tag is not None else None
        if isinstance(value, str) and value.strip():
            return value.strip()[:256]
    for separator in (" | ", " – ", " — ", " - ", ":"):
        if separator in title:
            candidate = title.split(separator, 1)[0].strip()
            if candidate and candidate.casefold() not in {"startseite", "home", "homepage"}:
                return candidate[:256]
    return domain.split(".")[0].replace("-", " ").title()[:256]


def _first_email(text: str, html: str) -> str | None:
    soup = BeautifulSoup(html, "html.parser")
    for anchor in soup.select('a[href^="mailto:"]'):
        value = str(anchor.get("href") or "").removeprefix("mailto:").split("?", 1)[0].strip()
        if value and not value.lower().endswith((".png", ".jpg", ".svg")):
            return value[:320]
    match = _EMAIL_RE.search(text)
    return match.group(0)[:320] if match else None


def _first_phone(text: str, html: str) -> str | None:
    soup = BeautifulSoup(html, "html.parser")
    for anchor in soup.select('a[href^="tel:"]'):
        value = str(anchor.get("href") or "").removeprefix("tel:").strip()
        if value:
            return value[:64]
    match = _PHONE_RE.search(text)
    return re.sub(r"\s+", " ", match.group(0)).strip()[:64] if match else None


def _portal_link(soup: BeautifulSoup, base_url: str) -> str | None:
    for anchor in soup.select("a[href]"):
        text = anchor.get_text(" ", strip=True).casefold()
        href = str(anchor.get("href") or "")
        combined = f"{text} {href.casefold()}"
        if any(hint in combined for hint in _PORTAL_HINTS):
            resolved = urljoin(base_url, href)
            if resolved.startswith(("http://", "https://")):
                return resolved[:1000]
    return None


def _deadline(text: str) -> date | None:
    match = _DEADLINE_RE.search(text)
    if match is None:
        return None
    day, month, year = (int(part) for part in match.groups())
    if year < 100:
        year += 2000
    try:
        return date(year, month, day)
    except ValueError:
        return None


def _volume(text: str) -> Decimal | None:
    match = _VOLUME_RE.search(text)
    if match is None:
        return None
    raw, suffix = match.groups()
    cleaned = raw.replace(".", "").replace(",", ".")
    try:
        value = Decimal(cleaned)
    except InvalidOperation:
        return None
    if suffix and suffix.casefold().startswith(("mio", "million")):
        value *= Decimal("1000000")
    elif suffix and suffix.casefold() in {"k", "tsd.", "tsd"}:
        value *= Decimal("1000")
    return value.quantize(Decimal("0.01")) if value >= 0 else None


def _address(text: str) -> tuple[str | None, str | None, str | None]:
    street_match = _STREET_RE.search(text)
    city_match = _POSTAL_CITY_RE.search(text)
    street = street_match.group("street") if street_match else None
    postal = city_match.group("postal") if city_match else None
    city = city_match.group("city") if city_match else None
    return street, postal, city


def _cpv_for_page(
    text: str,
    selection: CpvSelection,
    category_slug: str | None,
) -> tuple[tuple[str, ...], tuple[str, ...]]:
    extracted = [base for value in extract_cpv_codes(text) if (base := re.sub(r"[^0-9]", "", value)[:8])]
    categories: list[str] = []
    for value in extracted:
        category = category_for_cpv(value)
        if category is not None and category.slug not in categories:
            categories.append(category.slug)
    if category_slug is not None and category_slug in CPV_CATEGORY_BY_SLUG:
        if category_slug not in categories:
            categories.append(category_slug)
        if not extracted:
            extracted = [code.base for code in CPV_CATEGORY_BY_SLUG[category_slug].codes]
    return tuple(dict.fromkeys(categories)), tuple(dict.fromkeys(extracted))


def _matched_keywords(text: str, selection: CpvSelection) -> tuple[str, ...]:
    lowered = text.casefold()
    matches = [keyword for keyword in selection.keywords if keyword in lowered]
    return tuple(dict.fromkeys(matches))[:20]


def _description(text: str) -> str | None:
    cleaned = re.sub(r"\s+", " ", text).strip()
    return cleaned[:1500] or None


def _prepare_record(
    hit: PrivateSearchHit,
    page: PrivateFetchedPage,
    selection: CpvSelection,
    *,
    requested_type: PrivateRecordType,
) -> PrivateOpportunityInput | None:
    if len(page.text.strip()) < 40:
        return None
    soup = BeautifulSoup(page.html, "html.parser")
    meta = soup.find("meta", attrs={"name": "description"})
    description = str(meta.get("content") or "") if meta is not None else ""
    title = page.title or hit.title or hit.url
    domain = urlsplit(page.final_url or hit.url).hostname or urlsplit(hit.url).hostname or ""
    domain = domain.lower().removeprefix("www.")
    if not domain:
        return None
    company = _company_name(soup, title, domain)
    street, postal, city = _address(page.text)
    portal_link = _portal_link(soup, page.final_url)
    deadline = _deadline(page.text)
    record_type = requested_type
    if (
        requested_type in {PrivateRecordType.PRIVATE_RFP, PrivateRecordType.CORPORATE_BUYER_PORTAL}
        and portal_link is not None
        and deadline is None
    ):
        record_type = PrivateRecordType.CORPORATE_BUYER_PORTAL
    categories, cpv_codes = _cpv_for_page(page.text, selection, hit.category_slug)
    matched = _matched_keywords(page.text, selection)
    country = "DE"
    tld = domain.rsplit(".", 1)[-1]
    if tld == "at":
        country = "AT"
    elif tld == "ch":
        country = "CH"
    search_query = str(hit.query)
    return PrivateOpportunityInput(
        record_type=record_type,
        source_domain=domain,
        source_url=normalize_source_url(page.final_url or hit.url),
        source_label=domain[:256],
        company_name=company,
        company_type=_company_type(page.text, record_type),
        title=(title or hit.title)[:512],
        description=(description or _description(page.text) or "")[:1500] or None,
        street=street,
        postal_code=postal,
        city=city,
        bundesland=resolve_private_bundesland(city=city, postal_code=postal),
        country=country,
        contact_email=_first_email(page.text, page.html),
        contact_phone=_first_phone(page.text, page.html),
        website=normalize_source_url(page.final_url or hit.url),
        portal_registration_url=portal_link,
        cpv_categories=categories,
        cpv_codes=cpv_codes,
        matched_keywords=matched,
        deadline_date=deadline,
        estimated_volume_net=_volume(page.text),
        raw_metadata={
            "query": search_query,
            "provider": "private-web-search",
            "record_type_hint": requested_type.value,
            "snippet": hit.snippet,
            "html_title": title,
            "matched_keywords": list(matched),
        },
    )


@dataclass(frozen=True, slots=True)
class PrivateSourceLink:
    """One same-host page that looks like an RFQ/tender detail page."""

    url: str
    title: str


_OPPORTUNITY_LINK_RE = re.compile(
    r"ausschreib|rfq|rfp|anfrage|bedarf|tender|procure|einkauf|lieferant|"
    r"opportunit|auftrag|sourcing|registrier|vergabe|bid\b",
    re.IGNORECASE,
)
_SOURCE_SKIP_SUFFIXES = (
    ".pdf",
    ".zip",
    ".doc",
    ".docx",
    ".xls",
    ".xlsx",
    ".ppt",
    ".pptx",
    ".jpg",
    ".jpeg",
    ".png",
    ".gif",
    ".svg",
    ".webp",
    ".mp4",
    ".mp3",
)


def validate_private_source_url(url: str, settings: Settings) -> tuple[str, str]:
    """Normalize and SSRF-check one operator-supplied custom source URL."""

    raw = (url or "").strip()
    if not raw:
        raise ValueError("source URL is required")
    if len(raw) > 1000:
        raise ValueError("source URL exceeds 1000 characters")
    if "://" not in raw:
        raw = f"https://{raw}"
    parts = urlsplit(raw)
    if parts.scheme not in {"http", "https"}:
        raise ValueError("source URL must use http or https")
    if parts.username or parts.password:
        raise ValueError("source URL must not embed credentials")
    host = (parts.hostname or "").lower()
    if not host or "." not in host:
        raise ValueError("source URL must contain a public domain name")
    if not _is_public_host(host):
        raise ValueError("source URL must point at a public internet host")
    if _is_excluded_domain(host, settings):
        raise ValueError(
            "public-sector procurement portals belong to Tenders; add a private "
            "buyer, supplier or B2B marketplace URL instead"
        )
    normalized = normalize_source_url(raw)
    if not normalized:
        raise ValueError("source URL could not be normalized")
    return normalized, host.removeprefix("www.")


def _source_tag_selection(
    categories: Sequence[str] | None,
    codes: Sequence[str] | None,
) -> CpvSelection | None:
    category_tokens = split_cpv_values(categories)
    code_tokens = split_cpv_values(codes)
    if not category_tokens and not code_tokens:
        return None
    selection = resolve_cpv_selection(category_tokens, code_tokens, explicit=True)
    return None if selection.is_empty else selection


def _source_tags(
    categories: Sequence[str] | None,
    codes: Sequence[str] | None,
) -> tuple[tuple[str, ...], tuple[str, ...]]:
    """Validate the operator's CPV tags without expanding them to a bundle."""

    slugs: list[str] = []
    for slug in split_cpv_values(categories):
        normalized = slug.strip().lower()
        if normalized not in CPV_CATEGORY_BY_SLUG:
            allowed = ", ".join(sorted(CPV_CATEGORY_BY_SLUG))
            raise ValueError(f"unknown CPV category {slug!r}; expected one of {allowed}")
        if normalized not in slugs:
            slugs.append(normalized)
    code_tokens = split_cpv_values(codes)
    normalized_codes: tuple[str, ...] = ()
    if code_tokens:
        normalized_codes = resolve_cpv_selection((), code_tokens, explicit=True).codes
    return tuple(slugs), normalized_codes


def _source_status_for_error(exc: BaseException) -> str:
    if isinstance(exc, RobotsDeniedError):
        return "robots_denied"
    if isinstance(exc, ScraperRobotsError):
        return "robots_denied"
    if isinstance(exc, ScraperHTTPError):
        if exc.status_code in {401, 403, 429}:
            return "blocked"
        return "unreachable"
    if isinstance(exc, ScraperError):
        return "unreachable"
    return "error"


def _prepare_source_record(
    source: PrivateSource,
    page: PrivateFetchedPage,
    selection: CpvSelection,
    *,
    link_title: str = "",
) -> PrivateOpportunityInput | None:
    """Build one opportunity row from a page fetched for a custom source."""

    if len(page.text.strip()) < 40:
        return None
    soup = BeautifulSoup(page.html, "html.parser")
    meta = soup.find("meta", attrs={"name": "description"})
    description = str(meta.get("content") or "") if meta is not None else ""
    title = (page.title or link_title or source.name)[:512]
    url = normalize_source_url(page.final_url or page.url)
    domain = (urlsplit(url).hostname or "").lower().removeprefix("www.")
    if not domain:
        return None
    record_type = PrivateRecordType(source.record_type)
    street, postal, city = _address(page.text)
    category_slug = next(iter(source.cpv_categories or ()), None)
    extracted_categories, extracted_codes = _cpv_for_page(page.text, selection, category_slug)
    categories = tuple(dict.fromkeys((*tuple(source.cpv_categories or ()), *extracted_categories)))
    cpv_codes = tuple(dict.fromkeys((*tuple(source.cpv_codes or ()), *extracted_codes)))
    matched = _matched_keywords(page.text, selection)
    country = "DE"
    tld = domain.rsplit(".", 1)[-1]
    if tld == "at":
        country = "AT"
    elif tld == "ch":
        country = "CH"
    same_host = domain == source.source_domain
    return PrivateOpportunityInput(
        record_type=record_type,
        source_domain=domain,
        source_url=url,
        source_label=source.name[:256],
        company_name=(source.name if same_host else _company_name(soup, title, domain))[:256],
        company_type=_company_type(page.text, record_type),
        title=title,
        description=(description or _description(page.text) or "")[:1500] or None,
        street=street,
        postal_code=postal,
        city=city,
        bundesland=source.bundesland or resolve_private_bundesland(city=city, postal_code=postal),
        country=country,
        contact_email=_first_email(page.text, page.html),
        contact_phone=_first_phone(page.text, page.html),
        website=url,
        portal_registration_url=_portal_link(soup, url),
        cpv_categories=categories,
        cpv_codes=cpv_codes,
        matched_keywords=matched,
        deadline_date=_deadline(page.text),
        estimated_volume_net=_volume(page.text),
        raw_metadata={
            "provider": "custom-source",
            "source_id": str(source.id),
            "source_name": source.name,
            "source_url": source.url,
            "notes": source.notes,
            "record_type": record_type.value,
            "html_title": page.title,
            "link_title": link_title,
        },
        private_source_id=source.id,
    )


def _source_opportunity_links(
    page: PrivateFetchedPage,
    source: PrivateSource,
    *,
    limit: int,
) -> list[PrivateSourceLink]:
    """Collect same-host links that most likely point at concrete RFQ pages."""

    if limit <= 0:
        return []
    soup = BeautifulSoup(page.html, "html.parser")
    base = page.final_url or source.url
    host = (urlsplit(source.url).hostname or "").lower()
    seen: set[str] = {normalize_source_url(source.url)}
    links: list[PrivateSourceLink] = []
    for anchor in soup.select("a[href]"):
        href = str(anchor.get("href") or "").strip()
        if not href or href.startswith(("#", "mailto:", "tel:", "javascript:")):
            continue
        absolute = urljoin(base, href)
        parts = urlsplit(absolute)
        if parts.scheme not in {"http", "https"}:
            continue
        if (parts.hostname or "").lower() != host:
            continue
        if (parts.path or "").lower().endswith(_SOURCE_SKIP_SUFFIXES):
            continue
        text = anchor.get_text(" ", strip=True)
        if len(text) < 6 and len(href) < 12:
            continue
        if not _OPPORTUNITY_LINK_RE.search(f"{text} {href}"):
            continue
        normalized = normalize_source_url(absolute)
        if not normalized or normalized in seen:
            continue
        seen.add(normalized)
        links.append(PrivateSourceLink(url=normalized, title=(text or normalized)[:512]))
        if len(links) >= limit:
            break
    return links


def resolve_private_bundesland(*, city: str | None = None, postal_code: str | None = None) -> str | None:
    return resolve_bundesland(city=city, postal_code=postal_code)


def _language_block(
    opportunity: PrivateOpportunity,
    settings: Settings,
    *,
    language: str,
) -> tuple[str, str]:
    company = opportunity.company_name
    buyer_context = opportunity.record_type in {
        PrivateRecordType.PRIVATE_RFP,
        PrivateRecordType.CORPORATE_BUYER_PORTAL,
    }
    if buyer_context:
        subject = f"Angebot / Supply offer: {company}"
        de = (
            f"Sehr geehrte Damen und Herren,\n\n"
            f"wir sind {settings.company_name} aus {settings.company_city or ''} und liefern "
            "Hygiene- und Reinigungslösungen für gewerbliche Kunden. Gerne unterstützen wir "
            f"{company} bei der Beschaffung von Verbrauchsmaterialien und Reinigungsprodukten.\n\n"
            "Unser Sortiment umfasst unter anderem Hygiene- und Reinigungspapiere, "
            "Müllsäcke, Einweghandschuhe, Reinigungsmittel, Verpackungsmaterialien und "
            "Schutzausrüstung. Wir erstellen Ihnen gerne ein passendes Angebot oder einen "
            "Rahmenvertrag.\n\n"
            "Bitte teilen Sie uns Ihre Bedarfe oder die relevanten Positionen mit. "
            "Wir antworten in der Regel innerhalb eines Werktags.\n\n"
            f"Freundliche Grüße\n{settings.company_name}\n"
            f"{settings.company_street or ''}, {settings.company_postal_code or ''} "
            f"{settings.company_city or ''}\n"
            f"{settings.company_email or ''} · {settings.company_phone or ''}"
        )
        en = (
            f"Dear Sir or Madam,\n\n"
            f"We are {settings.company_name}, a B2B hygiene and cleaning supplier based in "
            f"{settings.company_city or ''}. We would be pleased to support {company} with "
            "consumables, cleaning products and protective equipment.\n\n"
            "Our range includes hygiene paper, refuse bags, disposable gloves, cleaning "
            "agents, packaging materials and PPE. We can provide a tailored quotation or "
            "framework agreement.\n\n"
            f"Kind regards,\n{settings.company_name}\n"
            f"{settings.company_email or ''} · {settings.company_phone or ''}"
        )
    else:
        subject = f"Lieferantenanfrage / Supplier inquiry: {settings.company_name}"
        de = (
            f"Sehr geehrte Damen und Herren,\n\n"
            f"wir sind {settings.company_name} aus {settings.company_city or ''} und suchen "
            "zuverlässige Hersteller und Großhändler für Hygiene-, Reinigungs- und "
            "Verpackungsprodukte.\n\n"
            f"Gerne würden wir {company} als Lieferanten prüfen. Bitte senden Sie uns Ihren "
            "Katalog, Ihre Preisliste und Ihre Lieferbedingungen für gewerbliche Kunden.\n\n"
            "Besonders interessant sind Hygiene- und Reinigungspapiere, Müllsäcke, "
            "Einweghandschuhe, Reinigungsmittel, Verpackungsmaterialien und Schutzausrüstung.\n\n"
            f"Freundliche Grüße\n{settings.company_name}\n"
            f"{settings.company_street or ''}, {settings.company_postal_code or ''} "
            f"{settings.company_city or ''}\n"
            f"{settings.company_email or ''} · {settings.company_phone or ''}"
        )
        en = (
            f"Dear Sir or Madam,\n\n"
            f"We are {settings.company_name}, a B2B hygiene and cleaning supplier based in "
            f"{settings.company_city or ''}, and we are looking for reliable manufacturers "
            "and wholesalers for hygiene, cleaning and packaging products.\n\n"
            f"We would like to evaluate {company} as a supplier. Please send us your catalogue, "
            "price list and commercial delivery terms.\n\n"
            f"Kind regards,\n{settings.company_name}\n"
            f"{settings.company_email or ''} · {settings.company_phone or ''}"
        )
    body = de if language == "de" else f"{de}\n\n---\n\n{en}"
    return subject, body


def build_private_outreach_draft(
    opportunity: PrivateOpportunity,
    settings: Settings,
    *,
    language: str = "de",
) -> dict[str, Any]:
    """Build a draft-only bilingual B2B introduction or RFQ email."""

    if language not in {"de", "de_en"}:
        raise ValueError("language must be 'de' or 'de_en'")
    subject, body = _language_block(opportunity, settings, language=language)
    now = datetime.now(UTC).isoformat()
    return {
        "recipient_email": opportunity.contact_email or "",
        "recipient_name": opportunity.company_name,
        "subject": subject,
        "body": body,
        "language": language,
        "status": "draft",
        "generated_at": now,
        "updated_at": now,
        "opportunity_id": str(opportunity.id),
        "source_url": opportunity.source_url,
    }


def _fit_signals(row: PrivateOpportunity) -> PrivateFitSignals:
    return PrivateFitSignals(
        record_type=_enum_value(row.record_type),
        company_type=_enum_value(row.company_type),
        cpv_categories=tuple(str(value) for value in row.cpv_categories or ()),
        cpv_codes=tuple(str(value) for value in row.cpv_codes or ()),
        matched_keywords=tuple(str(value) for value in row.matched_keywords or ()),
        title=row.title,
        description=row.description,
        bundesland=row.bundesland,
        country=row.country or "DE",
        contact_email=row.contact_email,
        contact_phone=row.contact_phone,
        portal_registration_url=row.portal_registration_url,
        website=row.website,
        deadline_date=row.deadline_date,
        estimated_volume_net=row.estimated_volume_net,
    )


class PrivateProcurementService:
    """Coordinate private discovery, lead persistence, promotion and drafts."""

    def __init__(
        self,
        session: Any,
        settings: Settings,
        *,
        repository: PrivateOpportunityRepository | None = None,
        source: PrivateDiscoverySource | None = None,
        audit: AuditService | None = None,
        suppliers: SupplierRepository | None = None,
        customers: CustomerRepository | None = None,
        sources: PrivateSourceRepository | None = None,
    ) -> None:
        self.session = session
        self.settings = settings
        self.repository = repository or PrivateOpportunityRepository(session)
        self.source = source or WebPrivateDiscoverySource(settings)
        self.audit = audit or AuditService(session)
        self.suppliers = suppliers or SupplierRepository(session)
        self.customers = customers or CustomerRepository(session)
        self.sources = sources or PrivateSourceRepository(session)

    @property
    def selection(self) -> CpvSelection:
        return _discovery_selection(None, None, True)

    def queries(
        self,
        selection: CpvSelection,
        *,
        record_type: str = "all",
        bundesland: str | None = None,
        keyword: str | None = None,
    ) -> list[PrivateQuery]:
        requested = _record_types(record_type)
        types: list[PrivateRecordType] = []
        if not requested:
            types = [PrivateRecordType.PRIVATE_RFP, PrivateRecordType.PRIVATE_SUPPLIER]
        else:
            for value in requested:
                if value == PrivateRecordType.PRIVATE_RFP.value:
                    types.extend([PrivateRecordType.PRIVATE_RFP, PrivateRecordType.CORPORATE_BUYER_PORTAL])
                else:
                    types.append(PrivateRecordType(value))
        category_slugs = [slug for slug in selection.categories if slug in CPV_CATEGORY_BY_SLUG] or [
            "waste_bags"
        ]
        queries: list[PrivateQuery] = []
        region = f' "{_query_value(bundesland)}"' if bundesland else " Deutschland"
        for index, slug in enumerate(category_slugs):
            category = CPV_CATEGORY_BY_SLUG[slug]
            terms = category.search_terms[:3] or category.keywords[:3] or (category.label_de,)
            quoted = " OR ".join(f'"{_query_value(term)}"' for term in terms)
            if keyword and keyword.strip():
                quoted += f' "{_query_value(keyword)}"'
            for value in types:
                if len(queries) >= self.settings.private_discovery_max_queries:
                    return queries
                prefix = _RFP_TERMS if value != PrivateRecordType.PRIVATE_SUPPLIER else _SUPPLIER_TERMS
                text = f"({prefix}) ({quoted}){region}{_EXCLUSIONS}"
                queries.append(
                    PrivateQuery(
                        text=text,
                        record_type=value,
                        category_slug=slug,
                        keyword=keyword,
                    )
                )
            if index >= 0 and len(queries) >= self.settings.private_discovery_max_queries:
                break
        return queries

    async def discover(
        self,
        *,
        cpv_categories: Sequence[str] | None = None,
        cpv_codes: Sequence[str] | None = None,
        select_all: bool | None = True,
        record_type: str = "all",
        bundesland: str | None = None,
        keyword: str | None = None,
        max_results: int | None = None,
        include_sources: bool = True,
        actor: str,
    ) -> dict[str, Any]:
        selection = _discovery_selection(cpv_categories, cpv_codes, select_all)
        queries = self.queries(
            selection,
            record_type=record_type,
            bundesland=bundesland,
            keyword=keyword,
        )
        limit = max_results or self.settings.private_discovery_max_results_per_query
        errors: list[str] = []
        source_result: dict[str, Any] | None = None
        if include_sources:
            try:
                source_result = await self.fetch_sources(
                    cpv_categories=cpv_categories,
                    cpv_codes=cpv_codes,
                    select_all=select_all,
                    actor=actor,
                    qualify=False,
                )
                errors.extend(source_result["errors"])
            except Exception as exc:  # custom sources never break discovery
                errors.append(f"custom sources: {type(exc).__name__}: {exc}"[:500])
                source_result = None
        hits: list[PrivateSearchHit] = []
        for query in queries:
            try:
                found = await self.source.search(
                    query.text,
                    limit=min(limit, self.settings.private_discovery_max_results_per_query),
                    record_type=query.record_type,
                )
            except Exception as exc:
                errors.append(f"{query.record_type.value}: {type(exc).__name__}: {exc}"[:500])
                continue
            for hit in found:
                hit = replace(hit, category_slug=query.category_slug)
                host = (urlsplit(hit.url).hostname or "").lower()
                if not host or not _is_public_host(host) or _is_excluded_domain(host, self.settings):
                    continue
                hits.append(hit)
        deduped: dict[str, PrivateSearchHit] = {}
        company_keys: set[tuple[str, str, str]] = set()
        for hit in hits:
            url = normalize_source_url(hit.url)
            if not url or url in deduped:
                continue
            host = urlsplit(url).hostname or ""
            company = host.removeprefix("www.")
            key = (host, company.casefold(), hit.record_type.value)
            if key in company_keys:
                continue
            company_keys.add(key)
            deduped[url] = replace(hit, url=url)
        chosen = list(deduped.values())[: self.settings.private_discovery_max_fetches]
        records: list[PrivateOpportunityInput] = []
        for hit in chosen:
            try:
                page = await self.source.fetch(hit.url)
            except ScraperError as exc:
                errors.append(f"{hit.url}: {type(exc).__name__}: {exc}"[:500])
                continue
            except Exception as exc:
                errors.append(f"{hit.url}: {type(exc).__name__}: {exc}"[:500])
                continue
            try:
                record = _prepare_record(
                    hit,
                    page,
                    selection,
                    requested_type=hit.record_type,
                )
            except Exception as exc:  # extraction must never break the run
                errors.append(f"{hit.url}: extraction failed: {exc}"[:500])
                continue
            if record is not None:
                records.append(record)
        inserted, updated = await self.repository.upsert_many(records)
        if source_result is not None:
            inserted += int(source_result["inserted"])
            updated += int(source_result["updated"])
        try:
            qualification = await self.qualify_pending(
                actor=actor,
                limit=self.settings.private_qualification_batch_limit,
            )
        except Exception:  # scoring must never break discovery
            logger.warning("private qualification refresh failed", exc_info=True)
            qualification = None
        try:
            await self.audit.append(
                event_type=AuditEventType.PRIVATE_DISCOVERY_RUN,
                actor=actor,
                entity_type="private_opportunity",
                entity_id="private-purchases",
                payload={
                    "queries": len(queries),
                    "results": len(hits),
                    "stored": len(records),
                    "inserted": inserted,
                    "updated": updated,
                    "errors": errors[:10],
                    "record_type": record_type,
                    "cpv_categories": list(selection.categories),
                    "sources": None
                    if source_result is None
                    else {
                        "count": source_result["count"],
                        "fetched": source_result["fetched"],
                        "inserted": source_result["inserted"],
                        "updated": source_result["updated"],
                    },
                },
            )
        except AuditServiceError:
            logger.warning("private discovery audit append failed", exc_info=True)
        return {
            "queries": [query.text for query in queries],
            "results": len(hits),
            "stored": len(records) + (0 if source_result is None else int(source_result["fetched"])),
            "inserted": inserted,
            "updated": updated,
            "skipped": (len(hits) - len(records))
            + (0 if source_result is None else int(source_result["skipped"])),
            "errors": errors,
            "sources": source_result,
            "qualification": qualification,
        }

    async def list_sources(self) -> dict[str, Any]:
        rows = await self.sources.list_sources()
        counts = await self.sources.opportunity_counts()
        return {
            "sources": [private_source_payload(row, counts.get(row.id, 0)) for row in rows],
            "count": len(rows),
            "enabled": sum(1 for row in rows if row.enabled),
        }

    async def add_source(
        self,
        *,
        url: str,
        record_type: str = PrivateRecordType.CORPORATE_BUYER_PORTAL.value,
        name: str | None = None,
        cpv_categories: Sequence[str] | None = None,
        cpv_codes: Sequence[str] | None = None,
        bundesland: str | None = None,
        notes: str | None = None,
        actor: str,
    ) -> dict[str, Any]:
        normalized, domain = validate_private_source_url(url, self.settings)
        try:
            resolved_type = PrivateRecordType(record_type)
        except ValueError as exc:
            raise ValueError(f"unknown record_type {record_type!r}") from exc
        category_tags, code_tags = _source_tags(cpv_categories, cpv_codes)
        label = (name or "").strip()[:256] or domain
        try:
            row = await self.sources.create(
                PrivateSourceInput(
                    name=label,
                    url=normalized,
                    source_domain=domain,
                    record_type=resolved_type,
                    cpv_categories=category_tags,
                    cpv_codes=code_tags,
                    bundesland=(bundesland or "").strip()[:64] or None,
                    notes=(notes or "").strip()[:2000] or None,
                    created_by=actor[:128],
                )
            )
        except PrivateSourceConflict as exc:
            raise ValueError(str(exc)) from exc
        try:
            await self.audit.append(
                event_type=AuditEventType.PRIVATE_SOURCE_CREATED,
                actor=actor,
                entity_type="private_source",
                entity_id=str(row.id),
                payload={
                    "url": row.url,
                    "record_type": _enum_value(row.record_type),
                    "cpv_categories": list(row.cpv_categories or []),
                    "bundesland": row.bundesland,
                },
            )
        except AuditServiceError:
            logger.warning("private source audit append failed", exc_info=True)
        return private_source_payload(row)

    async def set_source_enabled(
        self,
        source_id: UUID,
        enabled: bool,
        *,
        actor: str,
    ) -> dict[str, Any]:
        row = await self.sources.set_enabled(source_id, enabled)
        if row is None:
            raise LookupError("private source not found")
        try:
            await self.audit.append(
                event_type=AuditEventType.PRIVATE_SOURCE_UPDATED,
                actor=actor,
                entity_type="private_source",
                entity_id=str(row.id),
                payload={"url": row.url, "enabled": bool(row.enabled)},
            )
        except AuditServiceError:
            logger.warning("private source audit append failed", exc_info=True)
        counts = await self.sources.opportunity_counts()
        return private_source_payload(row, counts.get(row.id, 0))

    async def delete_source(self, source_id: UUID, *, actor: str) -> dict[str, Any]:
        row = await self.sources.get(source_id)
        if row is None:
            raise LookupError("private source not found")
        deleted = await self.sources.delete(source_id)
        try:
            await self.audit.append(
                event_type=AuditEventType.PRIVATE_SOURCE_DELETED,
                actor=actor,
                entity_type="private_source",
                entity_id=str(source_id),
                payload={"url": row.url, "name": row.name},
            )
        except AuditServiceError:
            logger.warning("private source audit append failed", exc_info=True)
        return {"deleted": deleted, "source_id": str(source_id)}

    async def fetch_sources(
        self,
        *,
        source_ids: Sequence[UUID] | None = None,
        cpv_categories: Sequence[str] | None = None,
        cpv_codes: Sequence[str] | None = None,
        select_all: bool | None = None,
        qualify: bool = True,
        actor: str,
    ) -> dict[str, Any]:
        """Fetch every enabled custom source, isolating each source's failures."""

        caller_selection = _source_tag_selection(cpv_categories, cpv_codes)
        if caller_selection is None and select_all is not False:
            caller_selection = default_cpv_selection()
        rows = await self.sources.list_sources(enabled_only=True)
        if source_ids:
            wanted = {str(value) for value in source_ids}
            rows = [row for row in rows if str(row.id) in wanted]
        rows = rows[: self.settings.private_source_max_sources]
        runs: list[dict[str, Any]] = []
        errors: list[str] = []
        totals = {"fetched": 0, "inserted": 0, "updated": 0}
        for row in rows:
            selection = _source_tag_selection(
                tuple(row.cpv_categories or ()),
                tuple(row.cpv_codes or ()),
            )
            if selection is None:
                selection = caller_selection or default_cpv_selection()
            run = await self._fetch_one_source(row, selection, actor=actor)
            runs.append(run)
            for key in totals:
                totals[key] += int(run[key])
            errors.extend(run["errors"])
        if runs:
            try:
                await self.audit.append(
                    event_type=AuditEventType.PRIVATE_SOURCES_FETCHED,
                    actor=actor,
                    entity_type="private_source",
                    entity_id="private-sources",
                    payload={
                        "sources": len(runs),
                        "fetched": totals["fetched"],
                        "inserted": totals["inserted"],
                        "updated": totals["updated"],
                        "errors": errors[:10],
                    },
                )
            except AuditServiceError:
                logger.warning("private source fetch audit append failed", exc_info=True)
        qualification: dict[str, Any] | None = None
        if qualify and runs:
            try:
                qualification = await self.qualify_pending(
                    actor=actor,
                    limit=self.settings.private_qualification_batch_limit,
                )
            except Exception:  # scoring must never break source fetching
                logger.warning("private qualification refresh failed", exc_info=True)
        return {
            "sources": runs,
            "count": len(runs),
            "fetched": totals["fetched"],
            "inserted": totals["inserted"],
            "updated": totals["updated"],
            "skipped": sum(1 for run in runs if run["status"] not in {"ok", "partial"}),
            "errors": errors,
            "qualification": qualification,
        }

    async def _fetch_one_source(
        self,
        source: PrivateSource,
        selection: CpvSelection,
        *,
        actor: str,
    ) -> dict[str, Any]:
        errors: list[str] = []
        records: list[PrivateOpportunityInput] = []
        status = "ok"
        try:
            page = await self.source.fetch(source.url)
            record = _prepare_source_record(source, page, selection)
            if record is not None:
                records.append(record)
            for link in _source_opportunity_links(
                page,
                source,
                limit=self.settings.private_source_max_pages,
            ):
                try:
                    child_page = await self.source.fetch(link.url)
                    child_record = _prepare_source_record(
                        source,
                        child_page,
                        selection,
                        link_title=link.title,
                    )
                except Exception as exc:  # one blocked page must not stop the source
                    errors.append(f"{link.url}: {type(exc).__name__}: {exc}"[:300])
                    continue
                if child_record is not None:
                    records.append(child_record)
        except Exception as exc:
            status = _source_status_for_error(exc)
            errors.append(f"{source.url}: {type(exc).__name__}: {exc}"[:300])

        inserted = updated = 0
        if records:
            try:
                inserted, updated = await self.repository.upsert_many(records)
            except Exception as exc:  # persistence failures stay source-local
                status = "error"
                errors.append(f"{source.url}: persist failed: {exc}"[:300])
                inserted = updated = 0
        if errors and status == "ok":
            status = "partial"
        await self.sources.record_run(
            source.id,
            status=status,
            error="; ".join(errors) if errors else None,
            fetched=len(records),
            inserted=inserted,
            updated=updated,
        )
        return {
            "source_id": str(source.id),
            "name": source.name,
            "url": source.url,
            "status": status,
            "fetched": len(records),
            "inserted": inserted,
            "updated": updated,
            "errors": errors[:5],
        }

    async def import_csv(
        self,
        data: bytes,
        *,
        filename: str = "upload.csv",
        actor: str,
    ) -> dict[str, Any]:
        """Upsert private leads from a validated CSV file.

        Existing rows are matched on the normalized ``source_url`` (and the
        company/domain canonicalization of the repository), so workflow status,
        customer/supplier links and saved drafts survive a re-import.
        """

        parsed = parse_private_purchase_csv(data, filename=filename)
        if not parsed.rows:
            detail = "; ".join(parsed.errors[:5]) or "no importable rows"
            raise ValueError(f"no valid rows in {filename}: {detail}")
        inserted, updated = await self.repository.upsert_many(parsed.records)
        try:
            qualification = await self.qualify_pending(
                actor=actor,
                limit=self.settings.private_qualification_batch_limit,
            )
        except Exception:  # scoring must never break the import
            logger.warning("private qualification refresh failed", exc_info=True)
            qualification = None
        try:
            await self.audit.append(
                event_type=AuditEventType.PRIVATE_OPPORTUNITIES_IMPORTED,
                actor=actor,
                entity_type="private_opportunity",
                entity_id="private-purchases",
                payload={
                    "filename": filename,
                    "rows": parsed.data_rows,
                    "stored": len(parsed.rows),
                    "inserted": inserted,
                    "updated": updated,
                    "skipped": parsed.skipped,
                    "errors": list(parsed.errors[:10]),
                },
            )
        except AuditServiceError:
            logger.warning("private import audit append failed", exc_info=True)
        return {
            "filename": filename,
            "rows": parsed.data_rows,
            "stored": len(parsed.rows),
            "imported": inserted,
            "updated": updated,
            "skipped": parsed.skipped,
            "errors": list(parsed.errors),
            "record_types": parsed.record_types,
            "cpv_categories": parsed.cpv_categories,
            "qualification": qualification,
        }

    def build_filter(
        self,
        *,
        record_type: str | None = None,
        bundesland: str | None = None,
        status: str | None = None,
        search: str | None = None,
        cpv_categories: Sequence[str] | None = None,
        cpv_codes: Sequence[str] | None = None,
        select_all: bool | None = None,
        fit_verdict: str | None = None,
        min_score: int | None = None,
        max_score: int | None = None,
    ) -> PrivateOpportunityFilter:
        selection = _filter_selection(cpv_categories, cpv_codes, select_all)
        return PrivateOpportunityFilter(
            record_types=_record_types(record_type),
            bundesland=bundesland or None,
            status=status or None,
            search=search or None,
            cpv_prefixes=None if selection is None else tuple(selection.prefixes),
            fit_verdicts=(fit_verdict,) if fit_verdict and fit_verdict != "all" else (),
            min_score=min_score,
            max_score=max_score,
        )

    async def list_opportunities(
        self,
        *,
        record_type: str | None = None,
        bundesland: str | None = None,
        status: str | None = None,
        search: str | None = None,
        cpv_categories: Sequence[str] | None = None,
        cpv_codes: Sequence[str] | None = None,
        select_all: bool | None = None,
        fit_verdict: str | None = None,
        min_score: int | None = None,
        max_score: int | None = None,
        sort_by: str = "discovered_at",
        sort_dir: str = "desc",
        limit: int = 50,
        offset: int = 0,
    ) -> dict[str, Any]:
        filters = self.build_filter(
            record_type=record_type,
            bundesland=bundesland,
            status=status,
            search=search,
            cpv_categories=cpv_categories,
            cpv_codes=cpv_codes,
            select_all=select_all,
            fit_verdict=fit_verdict,
            min_score=min_score,
            max_score=max_score,
        )
        rows = await self.repository.list_opportunities(
            filters,
            sort_by=sort_by,
            sort_dir=sort_dir,
            limit=limit,
            offset=offset,
        )
        count = await self.repository.count_opportunities(filters)
        return {
            "opportunities": [private_opportunity_payload(row) for row in rows],
            "count": count,
            "limit": limit,
            "offset": offset,
            "stats": await self.repository.summary(),
        }

    async def all(self, filters: PrivateOpportunityFilter) -> list[PrivateOpportunity]:
        return await self.repository.all_opportunities(filters)

    async def get(self, opportunity_id: UUID) -> PrivateOpportunity | None:
        return await self.repository.get(opportunity_id)

    def _apply_qualification(
        self,
        row: PrivateOpportunity,
        evaluation: PrivateFitEvaluation,
    ) -> None:
        row.qualification_score = evaluation.score
        row.fit_verdict = evaluation.verdict
        row.fit_reasons = [dict(item) for item in evaluation.fit_reasons]
        row.risk_flags = [dict(item) for item in evaluation.risk_flags]
        row.qualification_summary = evaluation.summary[:2000]
        row.qualification_json = evaluation.as_json()
        row.qualification_profile_version = evaluation.profile_version
        row.qualified_at = evaluation.evaluated_at

    def _qualification_is_current(
        self,
        row: PrivateOpportunity,
        evaluation: PrivateFitEvaluation,
    ) -> bool:
        stored = row.qualification_json or {}
        return (
            row.fit_verdict is not None
            and row.qualification_profile_version == evaluation.profile_version
            and stored.get("fingerprint") == evaluation.fingerprint
        )

    async def _audit_qualification(
        self,
        actor: str,
        rows: Sequence[PrivateOpportunity],
        *,
        batch: bool,
    ) -> None:
        counts = {"pursue": 0, "review": 0, "skip": 0}
        for row in rows:
            verdict = _enum_value(row.fit_verdict)
            if verdict in counts:
                counts[verdict] += 1
        try:
            await self.audit.append(
                event_type=AuditEventType.PRIVATE_QUALIFICATION_EVALUATED,
                actor=actor,
                entity_type="private_opportunity",
                entity_id="private-qualification" if batch else str(rows[0].id),
                payload={
                    "batch": batch,
                    "evaluated": len(rows),
                    **counts,
                    "profile_version": rows[0].qualification_profile_version if rows else None,
                    "opportunity_ids": [str(row.id) for row in rows[:50]],
                },
            )
        except AuditServiceError:
            logger.warning("private qualification audit append failed", exc_info=True)

    async def qualify_opportunity(
        self,
        opportunity_id: UUID,
        *,
        actor: str,
        force: bool = False,
    ) -> dict[str, Any]:
        """Evaluate one lead against the current company profile."""

        row = await self.repository.get(opportunity_id)
        if row is None:
            raise LookupError("private opportunity not found")
        profile = await CompanyProfileRepository(self.session).get()
        evaluation = evaluate_private_fit(_fit_signals(row), profile)
        if not force and self._qualification_is_current(row, evaluation):
            return private_opportunity_payload(row)
        self._apply_qualification(row, evaluation)
        await self.session.commit()
        await self.session.refresh(row)
        await self._audit_qualification(actor, [row], batch=False)
        return private_opportunity_payload(row)

    async def qualify_batch(
        self,
        *,
        actor: str,
        opportunity_ids: Sequence[UUID] | None = None,
        force: bool = False,
        limit: int | None = None,
    ) -> dict[str, Any]:
        """Re-evaluate a bounded batch, skipping leads whose fingerprint is current."""

        maximum = limit or self.settings.private_qualification_batch_limit
        profile = await CompanyProfileRepository(self.session).get()
        errors: list[dict[str, str]] = []
        rows: list[PrivateOpportunity] = []
        if opportunity_ids:
            seen: set[UUID] = set()
            for opportunity_id in list(opportunity_ids)[:maximum]:
                if opportunity_id in seen:
                    continue
                seen.add(opportunity_id)
                row = await self.repository.get(opportunity_id)
                if row is None:
                    errors.append({"opportunity_id": str(opportunity_id), "error": "not found"})
                    continue
                rows.append(row)
        else:
            rows = await self.repository.list_opportunities(
                PrivateOpportunityFilter(),
                sort_by="updated_at",
                sort_dir="desc",
                limit=maximum,
            )
        evaluated: list[PrivateOpportunity] = []
        skipped = 0
        for row in rows:
            try:
                evaluation = evaluate_private_fit(_fit_signals(row), profile)
            except Exception as exc:  # one malformed lead must not stop the batch
                errors.append({"opportunity_id": str(row.id), "error": str(exc)[:300]})
                continue
            if not force and self._qualification_is_current(row, evaluation):
                skipped += 1
                continue
            self._apply_qualification(row, evaluation)
            evaluated.append(row)
        if evaluated:
            await self.session.commit()
            for row in evaluated:
                await self.session.refresh(row)
            await self._audit_qualification(actor, evaluated, batch=True)
        counts = {"pursue": 0, "review": 0, "skip": 0}
        for row in evaluated:
            counts[_enum_value(row.fit_verdict)] += 1
        return {
            "evaluated": len(evaluated),
            "skipped": skipped,
            "errors": errors,
            **counts,
            "profile_version": profile.version,
        }

    async def qualify_pending(
        self,
        *,
        actor: str,
        limit: int | None = None,
    ) -> dict[str, Any]:
        """Refresh stale/unqualified leads so every fetch/import ends scored."""

        return await self.qualify_batch(actor=actor, limit=limit)

    async def promote_customer(self, opportunity_id: UUID, *, actor: str) -> dict[str, Any]:
        row = await self.repository.get(opportunity_id)
        if row is None:
            raise LookupError("private opportunity not found")
        if row.linked_customer_id is not None:
            customer = await self.customers.get_customer(row.linked_customer_id)
            if customer is not None:
                return {"customer": customer.as_dict(), "created": False}
        existing = await self.customers.list_customers(search=row.company_name, limit=10)
        match = next(
            (
                view
                for view in existing
                if normalize_winner_key(view.name) == normalize_winner_key(row.company_name)
            ),
            None,
        )
        if match is not None:
            customer = match
            created = False
        else:
            try:
                customer = await self.customers.create_customer(
                    CustomerInput(
                        name=row.company_name[:256],
                        street=(row.street or "Unbekannt")[:256],
                        postal_code=(row.postal_code or "00000")[:32],
                        city=(row.city or row.bundesland or "Unbekannt")[:128],
                        country_code=row.country or "DE",
                        contact_name=row.company_name[:256],
                        contact_email=row.contact_email,
                        phone=row.contact_phone,
                        notes=(
                            "Aus Private Purchases übernommen. "
                            f"Quelle: {row.source_url}. Adresse ggf. prüfen."
                        ),
                    )
                )
                created = True
            except MasterDataConflict:
                existing = await self.customers.list_customers(search=row.company_name, limit=10)
                match = next(
                    (
                        view
                        for view in existing
                        if normalize_winner_key(view.name) == normalize_winner_key(row.company_name)
                    ),
                    None,
                )
                if match is None:
                    raise
                customer = match
                created = False
        await self.repository.link_customer(row.id, customer.id)
        try:
            await self.audit.append(
                event_type=AuditEventType.PRIVATE_OPPORTUNITY_PROMOTED,
                actor=actor,
                entity_type="customer",
                entity_id=str(customer.id),
                payload={"opportunity_id": str(row.id), "company_name": row.company_name, "created": created},
            )
        except AuditServiceError:
            logger.warning("private customer promotion audit failed", exc_info=True)
        return {"customer": customer.as_dict(), "created": created}

    async def promote_supplier(self, opportunity_id: UUID, *, actor: str) -> dict[str, Any]:
        row = await self.repository.get(opportunity_id)
        if row is None:
            raise LookupError("private opportunity not found")
        if row.linked_supplier_id is not None:
            supplier = await self.suppliers.get_supplier(row.linked_supplier_id)
            if supplier is not None:
                return {"supplier": supplier.as_dict(), "created": False}
        existing = await self.suppliers.list_suppliers(search=row.company_name, limit=10)
        match = next(
            (
                view
                for view in existing
                if normalize_winner_key(view.name) == normalize_winner_key(row.company_name)
            ),
            None,
        )
        if match is not None:
            supplier = await self.suppliers.set_supplier_relationship(
                match.id, SupplierRelationshipType.SUPPLIER
            )
            created = False
        else:
            try:
                supplier = await self.suppliers.create_supplier(
                    SupplierInput(
                        name=row.company_name[:256],
                        email=row.contact_email,
                        phone=row.contact_phone,
                        website=row.website,
                        product_categories=tuple(row.cpv_categories or ()),
                        street=row.street,
                        postal_code=row.postal_code,
                        city=row.city,
                        country_code=row.country or "DE",
                        notes=(f"Aus Private Purchases übernommen. Quelle: {row.source_url}."),
                        relationship_type=SupplierRelationshipType.SUPPLIER,
                        relationship_type_provided=True,
                        contacts=(
                            (
                                SupplierContactInput(
                                    name=row.company_name[:256],
                                    email=row.contact_email,
                                    phone=row.contact_phone,
                                    is_primary=True,
                                ),
                            )
                            if row.contact_email
                            else ()
                        ),
                    )
                )
                created = True
            except MasterDataConflict:
                existing = await self.suppliers.list_suppliers(search=row.company_name, limit=10)
                match = next(
                    (
                        view
                        for view in existing
                        if normalize_winner_key(view.name) == normalize_winner_key(row.company_name)
                    ),
                    None,
                )
                if match is None:
                    raise
                supplier = await self.suppliers.set_supplier_relationship(
                    match.id, SupplierRelationshipType.SUPPLIER
                )
                created = False
        await self.repository.link_supplier(row.id, supplier.id)
        try:
            await self.audit.append(
                event_type=AuditEventType.PRIVATE_OPPORTUNITY_PROMOTED,
                actor=actor,
                entity_type="supplier",
                entity_id=str(supplier.id),
                payload={"opportunity_id": str(row.id), "company_name": row.company_name, "created": created},
            )
        except AuditServiceError:
            logger.warning("private supplier promotion audit failed", exc_info=True)
        return {"supplier": supplier.as_dict(), "created": created}

    async def draft_outreach(
        self,
        opportunity_id: UUID,
        *,
        language: str,
        actor: str,
    ) -> dict[str, Any]:
        row = await self.repository.get(opportunity_id)
        if row is None:
            raise LookupError("private opportunity not found")
        draft = build_private_outreach_draft(row, self.settings, language=language)
        updated = await self.repository.save_outreach_draft(row.id, draft)
        if updated is None:
            raise LookupError("private opportunity not found")
        try:
            await self.audit.append(
                event_type=AuditEventType.PRIVATE_OUTREACH_DRAFT_CREATED,
                actor=actor,
                entity_type="private_opportunity",
                entity_id=str(row.id),
                payload={"action": "generated", "company_name": row.company_name, "language": language},
            )
        except AuditServiceError:
            logger.warning("private outreach audit failed", exc_info=True)
        return draft

    async def save_draft(
        self,
        opportunity_id: UUID,
        draft: Mapping[str, Any],
        *,
        actor: str,
        status: str = "pending_review",
    ) -> dict[str, Any]:
        if status not in {"draft", "pending_review"}:
            raise ValueError("draft status must be draft or pending_review")
        row = await self.repository.get(opportunity_id)
        if row is None:
            raise LookupError("private opportunity not found")
        subject = str(draft.get("subject") or "").strip()
        body = str(draft.get("body") or "").strip()
        if not subject or not body:
            raise ValueError("subject and body are required")
        language = str(draft.get("language") or "de")
        if language not in {"de", "de_en"}:
            raise ValueError("language must be 'de' or 'de_en'")
        payload = {
            "recipient_email": str(draft.get("recipient_email") or "").strip(),
            "recipient_name": row.company_name,
            "subject": subject,
            "body": body,
            "language": language,
            "status": status,
            "generated_at": (row.outreach_draft_json or {}).get("generated_at")
            or datetime.now(UTC).isoformat(),
            "updated_at": datetime.now(UTC).isoformat(),
            "opportunity_id": str(row.id),
            "source_url": row.source_url,
        }
        updated = await self.repository.save_outreach_draft(row.id, payload)
        if updated is None:
            raise LookupError("private opportunity not found")
        try:
            await self.audit.append(
                event_type=AuditEventType.PRIVATE_OUTREACH_DRAFT_CREATED,
                actor=actor,
                entity_type="private_opportunity",
                entity_id=str(row.id),
                payload={"action": "saved", "company_name": row.company_name, "status": status},
            )
        except AuditServiceError:
            logger.warning("private outreach audit failed", exc_info=True)
        return payload

    async def change_status(self, opportunity_id: UUID, status: str, *, actor: str) -> dict[str, Any]:
        try:
            parsed = PrivateOpportunityStatus(status)
        except ValueError as exc:
            raise ValueError(f"invalid status {status!r}") from exc
        row = await self.repository.set_status(opportunity_id, parsed)
        if row is None:
            raise LookupError("private opportunity not found")
        try:
            await self.audit.append(
                event_type=AuditEventType.PRIVATE_STATUS_CHANGED,
                actor=actor,
                entity_type="private_opportunity",
                entity_id=str(row.id),
                payload={"status": parsed.value},
            )
        except AuditServiceError:
            logger.warning("private status audit failed", exc_info=True)
        return private_opportunity_payload(row)

    async def rfq_tender(
        self,
        opportunity_id: UUID,
        *,
        actor: str,
        owner: str | None = None,
    ) -> Any:
        """Build an ephemeral Tender context for a direct private-sector RFQ."""

        row = await self.repository.get(opportunity_id)
        if row is None:
            raise LookupError("private opportunity not found")
        resolved_title = (row.title or f"{row.company_name} – Private RFQ").strip()[:512]
        resolved_buyer = row.company_name
        resolved_description = row.description
        resolved_cpvs = list(row.cpv_codes or [])
        resolved_deadline = None
        if row.deadline_date is not None:
            resolved_deadline = datetime(
                row.deadline_date.year,
                row.deadline_date.month,
                row.deadline_date.day,
                23,
                59,
                tzinfo=UTC,
            )
        default_short = (
            resolved_title or ", ".join(row.matched_keywords or []) or f"Supply inquiry – {resolved_buyer}"
        )[:512]
        return build_manual_tender(
            title=resolved_title,
            description=resolved_description,
            buyer_name=resolved_buyer,
            buyer_email=row.contact_email,
            source_portal="PRIVATE_SECTOR",
            source_reference=row.source_url[:256] if row.source_url else "PRIVATE_SECTOR",
            deadline_at=resolved_deadline,
            cpv_codes=resolved_cpvs,
            bundesland=row.bundesland,
            owner=owner or actor,
            positions=[
                {
                    "pos_nr": "1",
                    "short_text": default_short,
                    "long_text": resolved_description,
                    "quantity": Decimal("1"),
                    "unit": "STUECK",
                    "cpv_code": resolved_cpvs[0] if resolved_cpvs else None,
                }
            ],
            extra_metadata={
                "private_opportunity_id": str(row.id),
                "private_record_type": _enum_value(row.record_type),
                "detail_url": row.source_url,
                "ephemeral_rfq_context": True,
            },
        )

    async def convert_to_tender(
        self,
        opportunity_id: UUID,
        *,
        actor: str,
        owner: str | None = "__actor_owner__",
        title: str | None = None,
        description: str | None = None,
        buyer_name: str | None = None,
        buyer_email: str | None = None,
        deadline_at: datetime | None = None,
        cpv_codes: Sequence[str] | None = None,
        bundesland: str | None = None,
        positions: Sequence[Mapping[str, Any]] | None = None,
    ) -> dict[str, Any]:
        """Convert a private-sector lead into a formal MANUAL Tender ready for RFQ & pricing."""

        row = await self.repository.get(opportunity_id)
        if row is None:
            raise LookupError("private opportunity not found")
        tenders = TenderRepository(self.session)
        if row.linked_tender_id is not None:
            existing = await tenders.get(row.linked_tender_id)
            if existing is not None:
                return {
                    "tender_id": str(existing.tender.id),
                    "tender": existing.tender.model_dump(mode="json"),
                    "opportunity": private_opportunity_payload(row),
                    "created": False,
                }

        resolved_title = (title or row.title or f"{row.company_name} – Private RFQ").strip()[:512]
        resolved_buyer = (buyer_name or row.company_name).strip()[:256]
        resolved_description = description if description is not None else row.description
        resolved_bundesland = bundesland if bundesland is not None else row.bundesland
        resolved_cpvs = list(cpv_codes) if cpv_codes is not None else list(row.cpv_codes or [])
        resolved_deadline = deadline_at
        if resolved_deadline is None and row.deadline_date is not None:
            resolved_deadline = datetime(
                row.deadline_date.year,
                row.deadline_date.month,
                row.deadline_date.day,
                23,
                59,
                tzinfo=UTC,
            )

        resolved_positions: list[dict[str, Any]]
        if positions:
            resolved_positions = [dict(pos) for pos in positions]
        else:
            default_short = (
                resolved_title
                or ", ".join(row.matched_keywords or [])
                or f"Supply inquiry – {resolved_buyer}"
            )[:512]
            resolved_positions = [
                {
                    "pos_nr": "1",
                    "short_text": default_short,
                    "long_text": resolved_description,
                    "quantity": Decimal("1"),
                    "unit": "STUECK",
                    "cpv_code": resolved_cpvs[0] if resolved_cpvs else None,
                }
            ]

        tender = build_manual_tender(
            title=resolved_title,
            description=resolved_description,
            buyer_name=resolved_buyer,
            buyer_email=buyer_email if buyer_email is not None else row.contact_email,
            source_portal="PRIVATE_SECTOR",
            source_reference=row.source_url[:256] if row.source_url else "PRIVATE_SECTOR",
            deadline_at=resolved_deadline,
            cpv_codes=resolved_cpvs,
            bundesland=resolved_bundesland,
            owner=actor if owner == "__actor_owner__" else owner,
            positions=resolved_positions,
            extra_metadata={
                "private_opportunity_id": str(row.id),
                "private_record_type": _enum_value(row.record_type),
                "detail_url": row.source_url,
            },
        )
        stored = await tenders.save(tender)
        updated = await self.repository.link_tender(row.id, stored.tender.id)
        try:
            await self.audit.append(
                event_type=AuditEventType.PRIVATE_OPPORTUNITY_CONVERTED,
                actor=actor,
                entity_type="private_opportunity",
                entity_id=str(row.id),
                payload={
                    "tender_id": str(stored.tender.id),
                    "tender_number": stored.tender.tender_number,
                    "company_name": row.company_name,
                    "owner": stored.tender.owner,
                    "position_count": len(stored.tender.items),
                },
            )
            await self.audit.append(
                event_type=AuditEventType.TENDER_INGESTED,
                actor=actor,
                entity_type="tender",
                entity_id=str(stored.tender.id),
                payload={
                    "source_portal": "PRIVATE_SECTOR",
                    "source_format": stored.tender.source_format.value,
                    "tender_number": stored.tender.tender_number,
                    "private_opportunity_id": str(row.id),
                    "owner": stored.tender.owner,
                    "position_count": len(stored.tender.items),
                },
            )
        except AuditServiceError:
            logger.warning("private tender conversion audit failed", exc_info=True)
        return {
            "tender_id": str(stored.tender.id),
            "tender": stored.tender.model_dump(mode="json"),
            "opportunity": private_opportunity_payload(updated or row),
            "created": True,
        }


def _enum_value(value: Any) -> str:
    return str(getattr(value, "value", value))


def private_opportunity_payload(row: PrivateOpportunity) -> dict[str, Any]:
    return {
        "id": str(row.id),
        "record_type": _enum_value(row.record_type),
        "source_domain": row.source_domain,
        "source_url": row.source_url,
        "source_label": row.source_label,
        "company_name": row.company_name,
        "company_type": _enum_value(row.company_type),
        "title": row.title,
        "description": row.description,
        "street": row.street,
        "postal_code": row.postal_code,
        "city": row.city,
        "bundesland": row.bundesland,
        "country": row.country,
        "contact_email": row.contact_email,
        "contact_phone": row.contact_phone,
        "website": row.website,
        "portal_registration_url": row.portal_registration_url,
        "cpv_categories": list(row.cpv_categories or []),
        "cpv_codes": list(row.cpv_codes or []),
        "matched_keywords": list(row.matched_keywords or []),
        "deadline_date": row.deadline_date.isoformat() if row.deadline_date else None,
        "estimated_volume_net": str(row.estimated_volume_net)
        if row.estimated_volume_net is not None
        else None,
        "currency": row.currency,
        "status": _enum_value(row.status),
        "qualification_score": row.qualification_score,
        "fit_verdict": _enum_value(row.fit_verdict) if row.fit_verdict is not None else None,
        "fit_reasons": list(row.fit_reasons or []),
        "risk_flags": list(row.risk_flags or []),
        "qualification_summary": row.qualification_summary,
        "qualified_at": row.qualified_at.isoformat() if row.qualified_at else None,
        "qualification_profile_version": row.qualification_profile_version,
        "linked_supplier_id": str(row.linked_supplier_id) if row.linked_supplier_id else None,
        "linked_customer_id": str(row.linked_customer_id) if row.linked_customer_id else None,
        "linked_tender_id": str(row.linked_tender_id) if row.linked_tender_id else None,
        "outreach_draft_json": row.outreach_draft_json,
        "raw_metadata": row.raw_metadata or {},
        "discovered_at": row.discovered_at.isoformat() if row.discovered_at else None,
        "created_at": row.created_at.isoformat() if row.created_at else None,
        "updated_at": row.updated_at.isoformat() if row.updated_at else None,
    }


def private_source_payload(row: PrivateSource, opportunity_count: int = 0) -> dict[str, Any]:
    return {
        "id": str(row.id),
        "name": row.name,
        "url": row.url,
        "source_domain": row.source_domain,
        "record_type": _enum_value(row.record_type),
        "cpv_categories": list(row.cpv_categories or []),
        "cpv_codes": list(row.cpv_codes or []),
        "bundesland": row.bundesland,
        "notes": row.notes,
        "enabled": bool(row.enabled),
        "status": row.status,
        "last_error": row.last_error,
        "last_fetched_at": row.last_fetched_at.isoformat() if row.last_fetched_at else None,
        "fetched_count": int(row.fetched_count or 0),
        "inserted_count": int(row.inserted_count or 0),
        "updated_count": int(row.updated_count or 0),
        "opportunity_count": int(opportunity_count),
        "created_at": row.created_at.isoformat() if row.created_at else None,
        "updated_at": row.updated_at.isoformat() if row.updated_at else None,
    }


def _join(values: Sequence[Any], separator: str = " · ") -> str:
    return separator.join(str(value) for value in values if value)


def _filter_labels(selection: CpvSelection | None, **extra: Any) -> dict[str, str]:
    labels: dict[str, str] = {}
    if selection is not None:
        labels["CPV categories"] = ", ".join(selection.categories)
        labels["CPV codes"] = ", ".join(selection.codes[:12])
    labels.update({key: str(value) for key, value in extra.items() if value not in (None, "")})
    return labels


def build_private_dataset(
    rows: Sequence[PrivateOpportunity],
    *,
    filter_labels: Mapping[str, str],
) -> ExportDataset:
    type_labels = {
        "private_rfp": "Private RFP",
        "private_supplier": "Private Supplier",
        "corporate_buyer_portal": "Corporate Buyer Portal",
    }
    company_labels = {
        "private_enterprise": "Private enterprise",
        "manufacturer": "Manufacturer",
        "wholesaler": "Wholesaler",
        "hospitality_healthcare": "Hospitality / Healthcare",
        "facility_service": "Facility service",
        "other": "Other",
    }
    data = [
        {
            "record_type": type_labels.get(_enum_value(row.record_type), _enum_value(row.record_type)),
            "company_name": row.company_name,
            "company_type": company_labels.get(_enum_value(row.company_type), _enum_value(row.company_type)),
            "title": row.title,
            "city": row.city,
            "bundesland": row.bundesland,
            "contact": _join((row.contact_email, row.contact_phone)),
            "website": row.website or row.portal_registration_url,
            "cpv_categories": ", ".join(row.cpv_categories or []),
            "cpv_codes": ", ".join(row.cpv_codes or []),
            "keywords": ", ".join(row.matched_keywords or []),
            "deadline_date": row.deadline_date,
            "estimated_volume_net": row.estimated_volume_net,
            "status": _enum_value(row.status),
            "qualification_score": row.qualification_score,
            "fit_verdict": _enum_value(row.fit_verdict) if row.fit_verdict is not None else "",
            "why_pursue": " | ".join(str(item.get("detail", "")) for item in (row.fit_reasons or [])),
            "risks": " | ".join(str(item.get("detail", "")) for item in (row.risk_flags or [])),
            "source": row.source_domain,
        }
        for row in rows
    ]
    columns = (
        ExportColumn("record_type", "Type", weight=1.2),
        ExportColumn("company_name", "Company", weight=2.8, wrap=True),
        ExportColumn("company_type", "Company type", weight=1.3),
        ExportColumn("title", "Title / opportunity", weight=3.0, wrap=True),
        ExportColumn("city", "City", weight=1.0),
        ExportColumn("bundesland", "Bundesland", weight=1.1),
        ExportColumn("contact", "Contact", weight=2.0, wrap=True),
        ExportColumn("website", "Website / portal", weight=2.5, wrap=True),
        ExportColumn("cpv_categories", "CPV categories", weight=2.0, wrap=True),
        ExportColumn("cpv_codes", "CPV codes", weight=2.0, wrap=True),
        ExportColumn("keywords", "Matched keywords", weight=2.0, wrap=True),
        ExportColumn("deadline_date", "Deadline", kind="date", weight=1.0),
        ExportColumn("estimated_volume_net", "Volume", kind="currency", weight=1.2),
        ExportColumn("status", "Status", weight=1.0),
        ExportColumn("qualification_score", "Fit score", weight=1.0),
        ExportColumn("fit_verdict", "Fit verdict", weight=1.1),
        ExportColumn("why_pursue", "Why pursue", weight=3.0, wrap=True),
        ExportColumn("risks", "Risk flags", weight=3.0, wrap=True),
        ExportColumn("source", "Source", weight=1.5),
    )
    return ExportDataset(
        filename_base="private-purchases",
        title="Private Purchases",
        tables=(
            ExportTable(
                name="Private Opportunities",
                title="Private-sector RFPs, buyer portals and suppliers",
                columns=columns,
                rows=data,
            ),
        ),
        filters=dict(filter_labels),
    )
