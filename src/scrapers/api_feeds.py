"""Open-data feed scrapers and the API-first portal preference.

TED, XVergabe and many state portals expose JSON/XML feeds. When a target has an
``api`` block, the worker builds one of these adapters first and falls back to
the HTML engine only when the feed fails and ``fallback_to_html`` is enabled.
"""

from __future__ import annotations

import copy
import hashlib
import json
import re
import xml.etree.ElementTree as ET
from collections.abc import Mapping
from dataclasses import dataclass, replace
from datetime import UTC, date, datetime, time, timedelta, timezone
from typing import Any, ClassVar, cast
from urllib.parse import urljoin

import httpx
from defusedxml import ElementTree as SafeET

from src.config import Settings
from src.models.enums import ProcurementProcedure
from src.scrapers.base_scraper import (
    BaseScraper,
    ObjectWriter,
    ScrapeReport,
    ScraperHTTPError,
)
from src.scrapers.domain_limits import DomainRateLimiter
from src.scrapers.models import (
    DiscoveredTender,
    PortalAttachment,
    extract_cpv_codes,
    parse_portal_date,
    parse_portal_datetime,
)
from src.scrapers.portal_config import PortalApiConfig, PortalTarget
from src.services.cpv_registry import CpvSelection, cpv_search_pattern, selection_from_metadata

__all__ = [
    "ApiFeedScraper",
    "HamburgApiScraper",
    "TEDApiScraper",
    "XVergabeApiScraper",
    "build_api_scraper",
    "parse_ted_notice_xml",
]

_DEFAULT_MAPPING = {
    "items": "notices",
    "id": "id",
    "title": "title",
    "client": "client",
    "deadline": "deadline",
    "cpv": "cpv_codes",
    "url": "url",
    "publication_date": "publication_date",
    "documents_url": "documents_url",
    "published_at": "published_at",
    "questions_deadline_at": "questions_deadline_at",
    "bid_opening_at": "bid_opening_at",
    "contract_start_at": "contract_start_at",
    "contract_end_at": "contract_end_at",
}

_TED_MAPPING = {
    "items": "notices",
    "id": "publication-number",
    "title": "notice-title",
    "client": "buyer-name",
    "deadline": "deadline.0",
    "cpv": "classification-cpv",
    "url": "links.html.ENG",
    "publication_date": "publication-date",
}

_XVERGABE_MAPPING = {
    "items": "notice",
    "id": "id",
    "title": "title",
    "client": "client",
    "deadline": "deadline",
    "cpv": "cpv",
    "url": "url",
    "publication_date": "publication_date",
}


def _lookup(payload: Any, path: str | None) -> Any:
    if not path:
        return None
    current = payload
    for part in path.split("."):
        if isinstance(current, Mapping):
            current = current.get(part)
        elif isinstance(current, list) and part.isdigit():
            index = int(part)
            current = current[index] if 0 <= index < len(current) else None
        else:
            return None
    return current


def _text(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, str):
        return value.strip()
    if isinstance(value, (int, float)):
        return str(value)
    if isinstance(value, Mapping):
        for key in ("deu", "eng", "de", "en", "text", "value", "name"):
            candidate = value.get(key)
            if isinstance(candidate, str) and candidate.strip():
                return candidate.strip()
        for candidate in value.values():
            text = _text(candidate)
            if text:
                return text
        return ""
    if isinstance(value, (list, tuple)):
        return " ".join(part for part in (_text(item) for item in value) if part)
    return str(value).strip()


def _as_list(value: Any) -> list[Any]:
    if value is None:
        return []
    if isinstance(value, (list, tuple)):
        return list(value)
    return [value]


def _xml_to_dict(element: ET.Element) -> dict[str, Any]:
    children = list(element)
    if not children:
        return {"text": (element.text or "").strip()}
    result: dict[str, Any] = {}
    for child in children:
        tag = child.tag.rsplit("}", 1)[-1]
        if list(child):
            result[tag] = _xml_to_dict(child)
        else:
            result[tag] = (child.text or "").strip()
    return result


def _xml_items(text: str, item_tag: str) -> list[Mapping[str, Any]]:
    root = SafeET.fromstring(text)
    wanted = item_tag.rsplit("}", 1)[-1].lower()
    items: list[Mapping[str, Any]] = []
    for element in root.iter():
        tag = element.tag.rsplit("}", 1)[-1].lower()
        if tag == wanted:
            items.append(_xml_to_dict(element))
    return items


class ApiFeedScraper(BaseScraper):
    """Parse a configured open JSON/XML feed into ``DiscoveredTender`` rows."""

    default_mapping: ClassVar[Mapping[str, str]] = _DEFAULT_MAPPING
    default_detail_template: ClassVar[str | None] = None
    start_url: str = ""

    def __init__(
        self,
        settings: Settings,
        storage: ObjectWriter | None = None,
        *,
        api_config: PortalApiConfig,
        **kwargs: Any,
    ) -> None:
        super().__init__(settings, storage, **kwargs)
        self.api_config = api_config

    @property
    def mapping(self) -> Mapping[str, str]:
        return {**self.default_mapping, **self.api_config.mapping}

    def _detail_url(self, payload: Mapping[str, Any], portal_id: str) -> str:
        mapping = self.mapping
        raw = _text(_lookup(payload, mapping.get("url")))
        if not raw:
            template = self.api_config.detail_url_template or self.default_detail_template
            if template:
                raw = template.format(id=portal_id)
        if not raw:
            raw = f"{self.start_url.rstrip('/')}/{portal_id}"
        return str(urljoin(self.start_url, raw))

    def _parse_deadline(self, payload: Mapping[str, Any]) -> datetime | None:
        raw = _text(_lookup(payload, self.mapping.get("deadline")))
        return parse_portal_datetime(raw) if raw else None

    def _parse_publication(self, payload: Mapping[str, Any]) -> date | None:
        raw = _text(_lookup(payload, self.mapping.get("publication_date")))
        return parse_portal_date(raw) if raw else None

    def _parse_datetime_field(self, payload: Mapping[str, Any], key: str) -> datetime | None:
        raw = _text(_lookup(payload, self.mapping.get(key)) or _lookup(payload, key))
        return parse_portal_datetime(raw) if raw else None

    def _documents_url(self, payload: Mapping[str, Any]) -> str | None:
        raw = _text(
            _lookup(payload, self.mapping.get("documents_url"))
            or _lookup(payload, "documents_url")
            or _lookup(payload, "documents-url")
            or _lookup(payload, "document_url")
        )
        return urljoin(self.start_url, raw) if raw else None

    def _cpv_codes(self, payload: Mapping[str, Any]) -> tuple[str, ...]:
        raw = _lookup(payload, self.mapping.get("cpv"))
        values: list[str] = []
        for item in _as_list(raw):
            values.extend(extract_cpv_codes(_text(item)))
        return self.filter_cpv_codes(tuple(values))

    def _items(self, payload: Any) -> list[Mapping[str, Any]]:
        if isinstance(payload, list):
            return [item for item in payload if isinstance(item, Mapping)]
        raw_items = _lookup(payload, self.mapping.get("items"))
        if not isinstance(raw_items, list):
            return []
        return [item for item in raw_items if isinstance(item, Mapping)]

    async def _post_query(self, payload: Mapping[str, Any]) -> Any:
        """POST a JSON query to a search API and return the decoded body."""

        headers = {"Accept": "application/json", **dict(self.api_config.headers)}
        client = self._client
        owns_client = client is None
        if client is None:
            client = httpx.AsyncClient(
                timeout=self.settings.scraper_timeout_seconds,
                follow_redirects=True,
            )
        try:
            try:
                response = await client.post(
                    self.api_config.url,
                    json=dict(payload),
                    headers=headers,
                )
            except httpx.HTTPError as exc:
                raise ScraperHTTPError(f"API search request failed: {exc}") from exc
            if not 200 <= response.status_code < 300:
                raise ScraperHTTPError(
                    f"API search returned {response.status_code} for {self.api_config.url}",
                    status_code=response.status_code,
                )
            try:
                return response.json()
            except ValueError as exc:
                raise ScraperHTTPError(f"API search returned invalid JSON for {self.api_config.url}") from exc
        finally:
            if owns_client:
                await client.aclose()

    async def _query_items(self, max_pages: int | None) -> tuple[list[Mapping[str, Any]], int]:
        """Run a paginated POST search and concatenate its result rows."""

        base = copy.deepcopy(dict(self.api_config.query))
        page_config = base.get("PAGE")
        page_data: Mapping[str, Any] = page_config if isinstance(page_config, Mapping) else {}
        has_page = bool(page_data)
        page_size = int(page_data.get("size", 0)) if has_page else 0
        start_page = int(page_data.get("number", 0)) if has_page else 0
        limit = max_pages or self.settings.scraper_max_pages
        items: list[Mapping[str, Any]] = []
        pages_fetched = 0
        for offset in range(limit):
            payload = copy.deepcopy(base)
            if has_page:
                page = dict(payload.get("PAGE", {}))
                page["number"] = start_page + offset
                payload["PAGE"] = page
            body = await self._post_query(payload)
            pages_fetched += 1
            batch = self._items(body)
            items.extend(batch)
            if not has_page or page_size <= 0 or len(batch) < page_size:
                break
        return items, pages_fetched

    def _build_discovered(
        self,
        items: list[Mapping[str, Any]],
        *,
        since: datetime | None,
        pages_fetched: int,
        raw_object: str | None,
    ) -> list[DiscoveredTender]:
        since_date = since.date() if since is not None else None
        discovered: list[DiscoveredTender] = []
        skipped_cpv = 0
        skipped_invalid = 0
        errors: list[str] = []
        seen_portal_ids: set[str] = set()
        for item in items:
            portal_id = (
                _text(_lookup(item, self.mapping.get("id")))
                or hashlib.sha256(json.dumps(item, sort_keys=True, default=str).encode("utf-8")).hexdigest()[
                    :16
                ]
            )
            if portal_id in seen_portal_ids:
                continue
            title = _text(_lookup(item, self.mapping.get("title")))
            description = _text(_lookup(item, self.mapping.get("description")))
            client = _text(_lookup(item, self.mapping.get("client"))) or "Unbekannter Auftraggeber"
            deadline = self._parse_deadline(item)
            cpv_codes = self._cpv_codes(item)
            publication_date = self._parse_publication(item)
            documents_url = self._documents_url(item)
            published_at = self._parse_datetime_field(item, "published_at")
            questions_deadline_at = self._parse_datetime_field(item, "questions_deadline_at")
            bid_opening_at = self._parse_datetime_field(item, "bid_opening_at")
            contract_start_at = self._parse_datetime_field(item, "contract_start_at")
            contract_end_at = self._parse_datetime_field(item, "contract_end_at")
            if since_date is not None and publication_date is not None and publication_date < since_date:
                continue
            if not cpv_codes and not self.matches_selection((), title, description):
                skipped_cpv += 1
                continue
            if not title or deadline is None:
                errors.append(f"{portal_id}: missing title or deadline")
                skipped_invalid += 1
                continue
            if publication_date is not None and deadline.astimezone(UTC).date() < publication_date:
                errors.append(f"{portal_id}: deadline precedes publication date")
                skipped_invalid += 1
                continue
            seen_portal_ids.add(portal_id)
            try:
                discovered.append(
                    DiscoveredTender(
                        portal=self.portal_name,
                        portal_code=self.portal_code,
                        portal_id=portal_id[:64],
                        title=title[:512],
                        client_name=client[:256],
                        detail_url=self._detail_url(item, portal_id),
                        submission_deadline=deadline.astimezone(UTC),
                        cpv_codes=cpv_codes,
                        publication_date=publication_date,
                        description=description[:8000] or None,
                        procedure=ProcurementProcedure.OPEN_PROCEDURE,
                        raw_object=raw_object,
                        documents_url=documents_url,
                        published_at=published_at,
                        questions_deadline_at=questions_deadline_at,
                        bid_opening_at=bid_opening_at,
                        contract_start_at=contract_start_at,
                        contract_end_at=contract_end_at,
                        cpv_selection=self.cpv_selection,
                        metadata={
                            "listing": self.api_config.type,
                            "api_url": self.api_config.url,
                            "api_query": bool(self.api_config.query),
                            "documents_url": documents_url,
                        },
                    )
                )
            except Exception as exc:
                errors.append(f"{portal_id}: {exc}")
                skipped_invalid += 1

        self.last_report = ScrapeReport(
            portal=self.portal_name,
            discovered=tuple(discovered),
            pages_fetched=pages_fetched,
            skipped_cpv=skipped_cpv,
            skipped_invalid=skipped_invalid,
            errors=tuple(errors),
        )
        return discovered

    async def discover(
        self,
        *,
        max_pages: int | None = None,
        since: datetime | None = None,
    ) -> list[DiscoveredTender]:
        if self.api_config.query:
            items, pages_fetched = await self._query_items(max_pages)
            return self._build_discovered(
                items,
                since=since,
                pages_fetched=pages_fetched,
                raw_object=None,
            )

        page = await self.fetch(self.api_config.url)
        if self.api_config.format == "json":
            payload = json.loads(page.text)
        else:
            item_tag = self.mapping.get("items", "notice")
            payload = _xml_items(page.text, item_tag)
            if isinstance(payload, list):
                payload = {self.mapping.get("items", "notice"): payload}

        return self._build_discovered(
            self._items(payload),
            since=since,
            pages_fetched=1,
            raw_object=page.archived_object,
        )


@dataclass(frozen=True, slots=True)
class TEDNoticeData:
    documents_url: str | None
    published_at: datetime | None
    questions_deadline_at: datetime | None
    submission_deadline: datetime | None
    bid_opening_at: datetime | None
    contract_start_at: datetime | None
    contract_end_at: datetime | None


def _local_name(element: ET.Element) -> str:
    return element.tag.rsplit("}", 1)[-1]


def _first_element(root: ET.Element, name: str) -> ET.Element | None:
    return next((element for element in root.iter() if _local_name(element) == name), None)


def _first_text(root: ET.Element, name: str) -> str:
    element = _first_element(root, name)
    return (element.text or "").strip() if element is not None else ""


def _ted_datetime(date_value: str, time_value: str | None = None) -> datetime | None:
    if not date_value:
        return None
    try:
        raw_date = date_value[:10]
        base = date.fromisoformat(raw_date)
    except ValueError:
        return None
    hour = minute = second = 0
    tzinfo: timezone | None = None
    if time_value:
        match = re.match(
            r"(?P<hour>\d{2}):(?P<minute>\d{2})(?::(?P<second>\d{2}))?(?P<offset>[+-]\d{2}:\d{2})?",
            time_value.strip(),
        )
        if match is not None:
            hour = int(match.group("hour"))
            minute = int(match.group("minute"))
            second = int(match.group("second") or 0)
            offset = match.group("offset")
            if offset:
                sign = 1 if offset[0] == "+" else -1
                tzinfo = timezone(sign * timedelta(hours=int(offset[1:3]), minutes=int(offset[4:6])))
    if tzinfo is None:
        match = re.search(r"([+-])(\d{2}):(\d{2})$", date_value)
        if match is not None:
            sign = 1 if match.group(1) == "+" else -1
            tzinfo = timezone(sign * timedelta(hours=int(match.group(2)), minutes=int(match.group(3))))
    if tzinfo is None:
        tzinfo = UTC
    return datetime.combine(base, time(hour, minute, second), tzinfo=tzinfo).astimezone(UTC)


def _period(root: ET.Element, period_name: str) -> tuple[datetime | None, datetime | None]:
    section = _first_element(root, period_name)
    if section is None:
        return None, None
    return (
        _ted_datetime(_first_text(section, "StartDate"), _first_text(section, "StartTime") or None),
        _ted_datetime(_first_text(section, "EndDate"), _first_text(section, "EndTime") or None),
    )


def parse_ted_notice_xml(xml: str | bytes) -> TEDNoticeData:
    """Parse TED/eForms UBL XML for the documents URL and milestone dates."""

    root = SafeET.fromstring(xml)
    documents_url: str | None = None
    for element in root.iter():
        if _local_name(element) != "CallForTendersDocumentReference":
            continue
        for child in element.iter():
            text = (child.text or "").strip()
            if _local_name(child) == "URI" and text:
                documents_url = text
                break
        if documents_url:
            break
    if documents_url is None:
        access_tools = _first_text(root, "AccessToolsURI")
        documents_url = access_tools or None

    questions_start, questions_end = _period(root, "AdditionalInformationRequestPeriod")
    submission_start, submission_end = _period(root, "TenderSubmissionDeadlinePeriod")
    contract_start, contract_end = _period(root, "PlannedPeriod")
    opening_start, opening_end = _period(root, "TenderOpeningPeriod")
    published_at = _ted_datetime(_first_text(root, "IssueDate"), _first_text(root, "IssueTime") or None)
    return TEDNoticeData(
        documents_url=documents_url,
        published_at=published_at,
        questions_deadline_at=questions_end or questions_start,
        submission_deadline=submission_end or submission_start,
        bid_opening_at=opening_end or opening_start,
        contract_start_at=contract_start,
        contract_end_at=contract_end,
    )


class TEDApiScraper(ApiFeedScraper):
    """TED/open notice feed adapter (JSON feed or API export URL)."""

    default_mapping: ClassVar[Mapping[str, str]] = _TED_MAPPING
    default_detail_template = "https://ted.europa.eu/en/notice/-/detail/{id}"

    async def _enrich_with_notice_xml(
        self,
        discovered: list[DiscoveredTender],
        items: list[Mapping[str, Any]],
    ) -> list[DiscoveredTender]:
        if not self.settings.scraper_harvest_attachments:
            return discovered
        by_id = {
            _text(_lookup(item, self.mapping.get("id"))): item
            for item in items
            if _text(_lookup(item, self.mapping.get("id")))
        }
        enriched: list[DiscoveredTender] = []
        errors = list(self.last_report.errors) if self.last_report is not None else []
        for tender in discovered:
            item = by_id.get(tender.portal_id)
            if item is None:
                enriched.append(tender)
                continue
            xml_url = _text(
                _lookup(item, "links.xml.MUL")
                or _lookup(item, "links.xml.ENG")
                or _lookup(item, "links.xml.DEU")
            )
            if not xml_url:
                enriched.append(tender)
                continue
            raw_objects = list(tender.raw_objects)
            attachments = list(tender.attachments)
            metadata = dict(tender.metadata)
            data: TEDNoticeData | None = None
            try:
                page = await self.fetch(xml_url)
                if page.archived_object:
                    raw_objects.append(page.archived_object)
                data = parse_ted_notice_xml(page.content)
            except Exception as exc:
                errors.append(f"{xml_url}: TED notice XML failed: {exc}")
            if data is not None:
                metadata.update(
                    {
                        "documents_url": data.documents_url,
                        "ted_notice_xml_url": xml_url,
                        "documents_login_required": False,
                    }
                )
            pdf_url = _text(_lookup(item, "links.pdf.DEU") or _lookup(item, "links.pdf.ENG"))
            if pdf_url:
                metadata["ted_pdf_url"] = pdf_url
                try:
                    artifact = await self.download_attachment(pdf_url, filename="Bekanntmachung.pdf")
                    attachments.append(
                        PortalAttachment(
                            url=artifact.url,
                            filename=artifact.filename,
                            object_name=artifact.object_name,
                            content_type=artifact.content_type,
                            kind="pdf",
                            document_group="announcement",
                        )
                    )
                except Exception as exc:
                    errors.append(f"{pdf_url}: TED notice PDF failed: {exc}")
            enriched.append(
                replace(
                    tender,
                    documents_url=(data.documents_url if data is not None else None) or tender.documents_url,
                    published_at=(data.published_at if data is not None else None) or tender.published_at,
                    questions_deadline_at=(data.questions_deadline_at if data is not None else None)
                    or tender.questions_deadline_at,
                    submission_deadline=(data.submission_deadline if data is not None else None)
                    or tender.submission_deadline,
                    bid_opening_at=(data.bid_opening_at if data is not None else None)
                    or tender.bid_opening_at,
                    contract_start_at=(data.contract_start_at if data is not None else None)
                    or tender.contract_start_at,
                    contract_end_at=(data.contract_end_at if data is not None else None)
                    or tender.contract_end_at,
                    attachments=tuple(attachments),
                    raw_objects=tuple(raw_objects),
                    metadata=metadata,
                )
            )
        if self.last_report is not None:
            self.last_report = replace(
                self.last_report,
                discovered=tuple(enriched),
                errors=tuple(errors),
            )
        return enriched

    async def discover(
        self,
        *,
        max_pages: int | None = None,
        since: datetime | None = None,
    ) -> list[DiscoveredTender]:
        """Page through TED's POST search using its ``page`` cursor."""

        if not self.api_config.query:
            discovered = await super().discover(max_pages=max_pages, since=since)
            return discovered

        base = copy.deepcopy(dict(self.api_config.query))
        page = int(base.get("page", 1))
        limit = int(base.get("limit", 100))
        pages = max_pages or self.settings.scraper_max_pages
        items: list[Mapping[str, Any]] = []
        pages_fetched = 0
        for offset in range(pages):
            payload = copy.deepcopy(base)
            payload["page"] = page + offset
            body = await self._post_query(payload)
            pages_fetched += 1
            batch = self._items(body)
            items.extend(batch)
            if limit <= 0 or len(batch) < limit:
                break
        discovered = self._build_discovered(
            items,
            since=since,
            pages_fetched=pages_fetched,
            raw_object=None,
        )
        return await self._enrich_with_notice_xml(discovered, items)


class HamburgApiScraper(ApiFeedScraper):
    """Hamburg's public supplier-portal project search.

    The API is anonymous but requires the per-session ``auth_token`` embedded in
    the supplier-portal home page and the corresponding ASP.NET session cookie.
    """

    default_detail_template = None

    async def discover(
        self,
        *,
        max_pages: int | None = None,
        since: datetime | None = None,
    ) -> list[DiscoveredTender]:
        client = self._client
        owns_client = client is None
        if client is None:
            client = httpx.AsyncClient(
                timeout=self.settings.scraper_timeout_seconds,
                follow_redirects=True,
            )
        try:
            home = await client.get(
                self.start_url,
                headers={"User-Agent": self.next_user_agent()},
            )
            if not 200 <= home.status_code < 300:
                raise ScraperHTTPError(
                    f"Hamburg supplier portal returned {home.status_code}",
                    status_code=home.status_code,
                )
            match = re.search(r"var auth_token = '([^']+)'", home.text)
            if match is None:
                raise ScraperHTTPError("Hamburg supplier portal did not expose auth_token")
            token = match.group(1)
            query = copy.deepcopy(dict(self.api_config.query))
            page_index = int(query.pop("pageIndex", 0))
            page_size = int(query.pop("pageSize", 50))
            pages = max_pages or self.settings.scraper_max_pages
            headers = {
                "User-Agent": self.next_user_agent(),
                "Accept": "application/json",
                "Referer": "https://fbhh-evergabe.web.hamburg.de/",
                "__requestverificationtoken": token,
                **dict(self.api_config.headers),
            }
            items: list[Mapping[str, Any]] = []
            pages_fetched = 0
            for offset in range(pages):
                params = {
                    **query,
                    "pageIndex": page_index + offset,
                    "pageSize": page_size,
                }
                response = await client.get(
                    self.api_config.url,
                    params=params,
                    headers=headers,
                )
                if not 200 <= response.status_code < 300:
                    raise ScraperHTTPError(
                        f"Hamburg project API returned {response.status_code}",
                        status_code=response.status_code,
                    )
                body = response.json()
                batch = self._items(body)
                pages_fetched += 1
                items.extend(batch)
                total = int(body.get("totalCount", 0) or 0)
                if len(batch) < page_size or len(items) >= total:
                    break
            return self._build_discovered(
                items,
                since=since,
                pages_fetched=pages_fetched,
                raw_object=None,
            )
        finally:
            if owns_client:
                await client.aclose()


class XVergabeApiScraper(ApiFeedScraper):
    """XVergabe/DTVP XML feed adapter."""

    default_mapping: ClassVar[Mapping[str, str]] = _XVERGABE_MAPPING


_API_TYPES: dict[str, type[ApiFeedScraper]] = {
    "hamburg": HamburgApiScraper,
    "ted": TEDApiScraper,
    "xvergabe": XVergabeApiScraper,
    "dtvp": XVergabeApiScraper,
    "feed": ApiFeedScraper,
    "json": ApiFeedScraper,
    "xml": ApiFeedScraper,
}


_CLASSIFICATION_GROUP_RE = re.compile(r"\([^()]*classification-cpv[^()]*\)", re.DOTALL)
_CLASSIFICATION_SEQUENCE_RE = re.compile(
    r"classification-cpv\s*=\s*\d+(?:\s+OR\s+classification-cpv\s*=\s*\d+)*"
)


def _cpv_clause(selection: CpvSelection) -> str:
    # TED's expert search rejects bare prefixes and some exact child codes, so
    # partial values get a wildcard and exact codes use a narrow six-digit one.
    prefixes = selection.query_prefixes or selection.prefixes
    patterns = [pattern for prefix in prefixes if (pattern := cpv_search_pattern(prefix, broaden_exact=True))]
    return "(" + " OR ".join(f"classification-cpv={pattern}" for pattern in patterns) + ")"


def _selection_query(query: Mapping[str, Any], selection: CpvSelection) -> dict[str, Any]:
    """Replace hard-coded CPV operands with the active selection.

    The BKMS feeds use a ``WHERE`` list with an ``allCpvCodes`` operand; TED uses
    a textual query.  Both are rewritten in one place so adding a category needs
    no YAML edit.
    """

    payload = copy.deepcopy(dict(query))
    where = payload.get("WHERE")
    if isinstance(where, list):
        for group in where:
            if not isinstance(group, dict):
                continue
            fields = group.get("fields")
            if fields == ["allCpvCodes"] or fields == "allCpvCodes":
                group["operands"] = list(selection.query_prefixes)
                group["operator"] = "STARTS_WITH"
    textual = payload.get("query")
    if isinstance(textual, str) and "classification-cpv" in textual:
        clause = _cpv_clause(selection)
        if _CLASSIFICATION_GROUP_RE.search(textual):
            payload["query"] = _CLASSIFICATION_GROUP_RE.sub(clause, textual, count=1)
        else:
            payload["query"] = _CLASSIFICATION_SEQUENCE_RE.sub(clause, textual, count=1)
    return payload


def build_api_scraper(
    target: PortalTarget,
    settings: Settings,
    storage: ObjectWriter | None = None,
    *,
    rate_limiter: DomainRateLimiter | None = None,
    **scraper_kwargs: Any,
) -> ApiFeedScraper:
    if target.api is None:
        raise ValueError(f"portal {target.id!r} has no API configuration")
    base = _API_TYPES.get(target.api.type.lower(), ApiFeedScraper)
    selection = selection_from_metadata(target.metadata)
    api_config = replace(
        target.api,
        query=_selection_query(target.api.query, selection),
    )
    portal_cls = type(
        f"{target.id.title().replace('-', '')}ApiScraper",
        (base,),
        {
            "portal_name": target.portal_name,
            "portal_code": target.portal_code,
            "start_url": target.start_url,
        },
    )
    return cast(
        ApiFeedScraper,
        portal_cls(
            settings,
            storage,
            api_config=api_config,
            rate_limiter=rate_limiter,
            request_delay_seconds=target.request_delay_seconds,
            cpv_selection=selection,
            **scraper_kwargs,
        ),
    )
