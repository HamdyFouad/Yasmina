"""Engine-based scrapers for the portal software families in the German market.

Most public procurement portals run one of a handful of products. Instead of
maintaining one class per municipality, the engine classes below encode the
common listing/detail HTML behaviour and take the portal URL from
``PortalTarget`` configuration.
"""

from __future__ import annotations

import re
from dataclasses import replace
from datetime import datetime
from typing import Any, ClassVar, cast
from urllib.parse import parse_qsl, urlencode, urljoin, urlsplit, urlunsplit

import httpx
from bs4 import BeautifulSoup

from src.config import Settings
from src.scrapers.base_scraper import BaseScraper, ObjectWriter, ScrapeReport
from src.scrapers.domain_limits import DomainRateLimiter
from src.scrapers.html_portal import HTMLPortalScraper, _cpvs, _ParsedCard, _procedure, _text
from src.scrapers.models import (
    DiscoveredTender,
    filter_hygiene_cpv,
    match_target_keywords,
    parse_portal_date,
    parse_portal_datetime,
)
from src.scrapers.portal_config import PortalTarget

__all__ = [
    "ENGINE_REGISTRY",
    "CosinexEngineScraper",
    "EngineScraperError",
    "NetServerScraper",
    "RibEngineScraper",
    "ShEngineScraper",
    "StandardEVergabeScraper",
    "ThueringenEngineScraper",
    "build_engine_scraper",
    "engine_class_for",
]


class EngineScraperError(ValueError):
    """Raised when a target names an unknown engine."""


class CosinexEngineScraper(HTMLPortalScraper):
    """Cosinex portals: table/list cards with a separate detail page."""

    engine_name: ClassVar[str] = "cosinex"
    follow_iframe = False
    fetch_details = True
    search_cpv_codes: ClassVar[tuple[str, ...]] = ()
    card_selectors: ClassVar[tuple[str, ...]] = (
        "table tbody tr",
        ".vergabe",
        ".tender-card",
        ".search-result",
        ".result",
        "article",
    )
    detail_hints: ClassVar[tuple[str, ...]] = (
        "/vergabe/",
        "/bekanntmachung",
        "/ausschreibung",
        "/notice",
        "/details",
        "/detail/",
        "/publication/",
    )

    @classmethod
    def _select_cards(cls, soup: BeautifulSoup) -> list[Any]:
        direct = [
            row for row in soup.select("table tbody tr") if row.select_one("a[href*='projectForwarding']")
        ]
        if direct:
            return direct
        return super()._select_cards(soup)

    @classmethod
    def parse_cards(
        cls,
        html: str,
        page_url: str,
        *,
        raw_object: str | None = None,
    ) -> list[_ParsedCard]:
        soup = BeautifulSoup(html, "html.parser")
        rows = cls._select_cards(soup)
        if not any(row.select_one("a[href*='projectForwarding']") for row in rows):
            return super().parse_cards(html, page_url, raw_object=raw_object)
        cards: dict[str, _ParsedCard] = {}
        for row in rows:
            link = row.select_one("a[href*='projectForwarding']")
            if link is None:
                continue
            href = str(link.get("href", "")).strip()
            if not href:
                continue
            url = urljoin(page_url, href)
            cells = row.find_all("td", recursive=False)
            if len(cells) < 5:
                continue
            title = _text(cells[2])
            if not title:
                continue
            deadline_node = cells[1].select_one("abbr")
            deadline_text = (
                str(deadline_node.get("title", "")) if deadline_node is not None else _text(cells[1])
            )
            deadline = parse_portal_datetime(deadline_text.replace("24:00", "23:59"))
            publication = parse_portal_date(_text(cells[0]))
            query = dict(parse_qsl(urlsplit(url).query))
            portal_id = str(query.get("pid") or url.rsplit("/", 1)[-1])[:64]
            text = " ".join(row.get_text(" ", strip=True).split())
            card = _ParsedCard(
                url=url,
                title=title[:512],
                client=_text(cells[4]) or None,
                deadline=deadline,
                cpv_codes=_cpvs(row, text),
                publication_date=publication,
                procedure=_procedure(_text(cells[3])),
                portal_id=portal_id,
                text=text,
                raw_object=raw_object,
            )
            cards.setdefault(card.url, card)
        return list(cards.values())

    def _needs_detail(self, card: _ParsedCard) -> bool:
        return not card.cpv_codes and bool(match_target_keywords(card.title, card.text))

    async def discover(
        self,
        *,
        max_pages: int | None = None,
        since: datetime | None = None,
    ) -> list[DiscoveredTender]:
        """Query each configured product CPV through Cosinex's CPV table."""

        if not self.search_cpv_codes:
            return await super().discover(max_pages=max_pages, since=since)

        parts = urlsplit(self.start_url)
        prefix = parts.path.rsplit("/", 1)[0]
        endpoint = f"{parts.scheme}://{parts.netloc}{prefix}/announcements/categoryOverview.do"
        discovered: dict[str, DiscoveredTender] = {}
        errors: list[str] = []
        skipped_cpv = 0
        skipped_invalid = 0
        skipped_stale = 0
        pages_fetched = 0
        since_date = since.date() if since is not None else None
        now = datetime.now().astimezone()
        for cpv in self.search_cpv_codes:
            accepted = filter_hygiene_cpv((cpv,))
            if not accepted:
                continue
            url = f"{endpoint}?{urlencode({'method': 'showTable', 'cpvCode': cpv})}"
            try:
                page = await self.fetch(url)
                pages_fetched += 1
                cards = self.parse_cards(
                    page.text,
                    page.final_url,
                    raw_object=page.archived_object,
                )
            except Exception as exc:
                errors.append(f"{cpv}: {exc}")
                continue
            for card in cards:
                if (
                    since_date is not None
                    and card.publication_date is not None
                    and card.publication_date < since_date
                ):
                    continue
                if card.deadline is None:
                    skipped_invalid += 1
                    continue
                if card.deadline < now:
                    skipped_stale += 1
                    continue
                candidate = replace(card, cpv_codes=accepted) if not card.cpv_codes else card
                tender = self._to_discovered(candidate)
                if tender is None:
                    skipped_cpv += 1
                    continue
                discovered.setdefault(tender.portal_id, tender)

        self.last_report = ScrapeReport(
            portal=self.portal_name,
            discovered=tuple(discovered.values()),
            pages_fetched=pages_fetched,
            skipped_cpv=skipped_cpv,
            skipped_invalid=skipped_invalid,
            skipped_stale=skipped_stale,
            errors=tuple(errors),
        )
        return list(discovered.values())


class RibEngineScraper(HTMLPortalScraper):
    """RIB iTWO portals, including the iframe-based Bayern publication list."""

    engine_name: ClassVar[str] = "rib"
    follow_iframe = True
    fetch_details = True
    search_terms: ClassVar[tuple[str, ...]] = ()
    card_selectors: ClassVar[tuple[str, ...]] = (
        "li[id^='tender-']",
        ".item",
        "article",
        ".tender",
        ".search-result",
        ".result",
        ".bekanntmachung",
        "table tbody tr",
    )
    detail_hints: ClassVar[tuple[str, ...]] = (
        "/publicationsframe/",
        "/bekanntmachung",
        "/ausschreibung",
        "/notice",
        "/notices/",
        "/tender/details",
        "/details",
        "/detail/",
        "/publication/",
    )

    async def discover(
        self,
        *,
        max_pages: int | None = None,
        since: datetime | None = None,
    ) -> list[DiscoveredTender]:
        terms = tuple(term for term in self.search_terms if term.strip())
        if not terms:
            return await super().discover(max_pages=max_pages, since=since)

        listing = await self._first_listing_page(self.start_url)
        soup = BeautifulSoup(listing.text, "html.parser")
        form = soup.select_one("form")
        if form is None:
            return await super().discover(max_pages=max_pages, since=since)
        action = urljoin(listing.final_url, str(form.get("action", "")))
        data: dict[str, str] = {}
        for field in form.select("input[name]"):
            kind = str(field.get("type", "text")).lower()
            if kind in {"submit", "button", "reset"}:
                continue
            if kind in {"checkbox", "radio"} and not field.has_attr("checked"):
                continue
            data[str(field.get("name"))] = str(field.get("value", ""))

        client = self._client
        owns_client = client is None
        if client is None:
            client = httpx.AsyncClient(
                timeout=self.settings.scraper_timeout_seconds,
                follow_redirects=True,
            )
        discovered: dict[str, DiscoveredTender] = {}
        errors: list[str] = []
        skipped_cpv = 0
        skipped_invalid = 0
        skipped_stale = 0
        now = datetime.now().astimezone()
        try:
            for term in terms:
                payload = dict(data)
                payload["TenderSearchForm[keyword]"] = term
                response = await client.post(
                    action,
                    data=payload,
                    headers={"User-Agent": self.next_user_agent()},
                )
                if not 200 <= response.status_code < 300:
                    errors.append(f"{term}: search returned {response.status_code}")
                    continue
                for card in self.parse_cards(
                    response.text,
                    str(response.url),
                    raw_object=listing.archived_object,
                ):
                    if card.portal_id in discovered:
                        continue
                    if card.deadline is None:
                        skipped_invalid += 1
                        continue
                    if card.deadline < now:
                        skipped_stale += 1
                        continue
                    tender = self._to_discovered(card)
                    if tender is None:
                        skipped_cpv += 1
                        continue
                    discovered[tender.portal_id] = tender
        finally:
            if owns_client:
                await client.aclose()

        self.last_report = ScrapeReport(
            portal=self.portal_name,
            discovered=tuple(discovered.values()),
            pages_fetched=1 + len(terms),
            skipped_cpv=skipped_cpv,
            skipped_invalid=skipped_invalid,
            skipped_stale=skipped_stale,
            errors=tuple(errors),
        )
        return list(discovered.values())


class NetServerScraper(HTMLPortalScraper):
    """Vergabe@Net ``NetServer`` portals (BW, Bremen, Hessen, MV, Saarland)."""

    engine_name: ClassVar[str] = "netserver"
    follow_iframe = False
    fetch_details = True
    card_selectors: ClassVar[tuple[str, ...]] = ("tr.publicationDetail",)
    search_terms: ClassVar[tuple[str, ...]] = ()

    @classmethod
    def _select_cards(cls, soup: BeautifulSoup) -> list[Any]:
        return [row for row in soup.select("tr.publicationDetail") if str(row.get("data-oid", "")).strip()]

    def _needs_detail(self, card: _ParsedCard) -> bool:
        """Only enrich likely product matches; the listing has no CPV codes."""

        return not card.cpv_codes and bool(match_target_keywords(card.title, card.text))

    @staticmethod
    def _search_url(url: str, term: str) -> str:
        parts = urlsplit(url)
        query = dict(parse_qsl(parts.query, keep_blank_values=True))
        query["function"] = "Search"
        query["Searchkey"] = term
        return urlunsplit((parts.scheme, parts.netloc, parts.path, urlencode(query), parts.fragment))

    async def discover(
        self,
        *,
        max_pages: int | None = None,
        since: datetime | None = None,
    ) -> list[DiscoveredTender]:
        """Search each configured product term and merge the result sets."""

        terms = tuple(term for term in self.search_terms if term.strip())
        if not terms:
            return await super().discover(max_pages=max_pages, since=since)

        original_url = self.start_url
        discovered: dict[str, DiscoveredTender] = {}
        pages_fetched = 0
        skipped_cpv = 0
        skipped_invalid = 0
        skipped_stale = 0
        errors: list[str] = []
        try:
            for term in terms:
                self.start_url = self._search_url(original_url, term)
                batch = await super().discover(max_pages=max_pages, since=since)
                report = self.last_report
                if report is not None:
                    pages_fetched += report.pages_fetched
                    skipped_cpv += report.skipped_cpv
                    skipped_invalid += report.skipped_invalid
                    skipped_stale += report.skipped_stale
                    errors.extend(report.errors)
                for tender in batch:
                    discovered.setdefault(tender.portal_id, tender)
        finally:
            self.start_url = original_url

        self.last_report = ScrapeReport(
            portal=self.portal_name,
            discovered=tuple(discovered.values()),
            pages_fetched=pages_fetched,
            skipped_cpv=skipped_cpv,
            skipped_invalid=skipped_invalid,
            skipped_stale=skipped_stale,
            errors=tuple(errors),
        )
        return list(discovered.values())

    @staticmethod
    def _row_text(row: Any, selector: str) -> str:
        cell = row.select_one(selector)
        return _text(cell) if cell is not None else ""

    @staticmethod
    def _detail_url(page_url: str, oid: str, category: str) -> str:
        parts = urlsplit(page_url)
        base = f"{parts.scheme}://{parts.netloc}{parts.path.rsplit('/', 1)[0]}/"
        query = urlencode(
            {
                "function": "Detail",
                "TOID": oid,
                "Category": category or "InvitationToTender",
            }
        )
        return urljoin(base, f"PublicationControllerServlet?{query}")

    @classmethod
    def parse_cards(
        cls,
        html: str,
        page_url: str,
        *,
        raw_object: str | None = None,
    ) -> list[_ParsedCard]:
        soup = BeautifulSoup(html, "html.parser")
        cards: dict[str, _ParsedCard] = {}
        for row in cls._select_cards(soup):
            oid = str(row.get("data-oid", "")).strip()
            category = str(row.get("data-category", "")).strip() or "InvitationToTender"
            title = cls._row_text(row, "td.tender")
            if not title:
                continue
            text = " ".join(row.get_text(" ", strip=True).split())
            deadline_text = cls._row_text(row, "td.tenderDeadline").replace("24:00", "23:59")
            deadline = parse_portal_datetime(deadline_text) if deadline_text else None
            publication = None
            date_cell = row.select_one("td")
            if date_cell is not None:
                publication = parse_portal_date(_text(date_cell))
            card = _ParsedCard(
                url=cls._detail_url(page_url, oid, category),
                title=title[:512],
                client=cls._row_text(row, "td.tenderAuthority") or None,
                deadline=deadline,
                cpv_codes=_cpvs(row, text),
                publication_date=publication,
                procedure=_procedure(cls._row_text(row, "td.tenderType")),
                portal_id=oid[:64],
                text=text,
                raw_object=raw_object,
            )
            cards.setdefault(card.url, card)
        return list(cards.values())


class ShEngineScraper(HTMLPortalScraper):
    """e-vergabe.Schleswig-Holstein (TYPO3 NcEvergabe) search form."""

    engine_name: ClassVar[str] = "sh"
    follow_iframe = False
    fetch_details = False
    card_selectors: ClassVar[tuple[str, ...]] = ("article.data-table__row",)
    search_terms: ClassVar[tuple[str, ...]] = ()

    @classmethod
    def parse_cards(
        cls,
        html: str,
        page_url: str,
        *,
        raw_object: str | None = None,
    ) -> list[_ParsedCard]:
        soup = BeautifulSoup(html, "html.parser")
        cards: dict[str, _ParsedCard] = {}
        for article in soup.select("article.data-table__row"):
            trigger = article.select_one("[data-item-id]")
            if trigger is None:
                continue
            item_id = str(trigger.get("data-item-id", "")).strip()
            title = _text(article.select_one(".data-table__cell--title .title"))
            if not item_id or not title:
                continue
            text = " ".join(article.get_text(" ", strip=True).split())
            date_text = _text(article.select_one(".data-table__cell--date"))
            deadline_match = re.search(r"Frist:\s*(\d{2}\.\d{2}\.\d{4})", date_text)
            publication_match = re.search(r"Online seit:\s*(\d{2}\.\d{2}\.\d{4})", date_text)
            deadline = parse_portal_datetime(deadline_match.group(1)) if deadline_match is not None else None
            publication = (
                parse_portal_date(publication_match.group(1)) if publication_match is not None else None
            )
            url = f"{page_url.split('#', 1)[0]}#{item_id}"
            card = _ParsedCard(
                url=url,
                title=title[:512],
                client=None,
                deadline=deadline,
                cpv_codes=_cpvs(article, text),
                publication_date=publication,
                procedure=_procedure(text),
                portal_id=item_id[:64],
                text=text,
                raw_object=raw_object,
            )
            cards.setdefault(card.portal_id, card)
        return list(cards.values())

    async def discover(
        self,
        *,
        max_pages: int | None = None,
        since: datetime | None = None,
    ) -> list[DiscoveredTender]:
        listing = await self.fetch(self.start_url)
        soup = BeautifulSoup(listing.text, "html.parser")
        form = soup.select_one("form#searchForm")
        if form is None:
            return await super().discover(max_pages=max_pages, since=since)

        action = urljoin(listing.final_url, str(form.get("action", "")))
        data: dict[str, str] = {}
        for field in form.select("input[name]"):
            kind = str(field.get("type", "text")).lower()
            if kind in {"submit", "button", "reset"}:
                continue
            if kind in {"checkbox", "radio"} and not field.has_attr("checked"):
                continue
            data[str(field.get("name"))] = str(field.get("value", ""))

        terms = tuple(term for term in self.search_terms if term.strip()) or ("",)
        client = self._client
        owns_client = client is None
        if client is None:
            client = httpx.AsyncClient(
                timeout=self.settings.scraper_timeout_seconds,
                follow_redirects=True,
            )
        discovered: dict[str, DiscoveredTender] = {}
        errors: list[str] = []
        skipped_cpv = 0
        skipped_invalid = 0
        try:
            for term in terms:
                payload = dict(data)
                if term:
                    payload["tx_ncevergabe_pi1[searchDemand][searchTerm]"] = term
                response = await client.post(
                    action,
                    data=payload,
                    headers={"User-Agent": self.next_user_agent()},
                )
                if not 200 <= response.status_code < 300:
                    errors.append(f"{term or 'all'}: search returned {response.status_code}")
                    continue
                for card in self.parse_cards(
                    response.text,
                    str(response.url),
                    raw_object=listing.archived_object,
                ):
                    if card.portal_id in discovered:
                        continue
                    if card.deadline is None:
                        skipped_invalid += 1
                        continue
                    tender = self._to_discovered(card)
                    if tender is None:
                        skipped_cpv += 1
                        continue
                    discovered[tender.portal_id] = tender
        finally:
            if owns_client:
                await client.aclose()

        self.last_report = ScrapeReport(
            portal=self.portal_name,
            discovered=tuple(discovered.values()),
            pages_fetched=1 + len(terms),
            skipped_cpv=skipped_cpv,
            skipped_invalid=skipped_invalid,
            errors=tuple(errors),
        )
        return list(discovered.values())


class ThueringenEngineScraper(HTMLPortalScraper):
    """Thuringia's Liferay eVergabe publication table."""

    engine_name: ClassVar[str] = "thueringen"
    follow_iframe = False
    fetch_details = False
    harvest_attachments = False
    card_selectors: ClassVar[tuple[str, ...]] = ("table.table tbody tr",)

    @classmethod
    def parse_cards(
        cls,
        html: str,
        page_url: str,
        *,
        raw_object: str | None = None,
    ) -> list[_ParsedCard]:
        soup = BeautifulSoup(html, "html.parser")
        cards: dict[str, _ParsedCard] = {}
        for row in soup.select("table.table tbody tr"):
            cells = row.find_all("td", recursive=False)
            if len(cells) < 4:
                continue
            link = cells[1].select_one("a[href]")
            if link is None:
                continue
            title = _text(link)
            if not title:
                continue
            text = " ".join(row.get_text(" ", strip=True).split())
            publication = parse_portal_date(_text(cells[0]))
            deadline_text = _text(cells[3])
            deadline = parse_portal_datetime(deadline_text)
            href = str(link.get("href", "")).strip()
            url = urljoin(page_url, href)
            query = dict(parse_qsl(urlsplit(url).query))
            portal_id = str(query.get("id") or url.rsplit("/", 1)[-1])[:64]
            card = _ParsedCard(
                url=url,
                title=title[:512],
                client="Freistaat Thüringen",
                deadline=deadline,
                cpv_codes=_cpvs(row, text),
                publication_date=publication,
                procedure=_procedure(text),
                portal_id=portal_id,
                text=text,
                raw_object=raw_object,
            )
            cards.setdefault(card.portal_id, card)
        return list(cards.values())


class StandardEVergabeScraper(HTMLPortalScraper):
    """Standard e-Vergabe/DTVP-style HTML listings used by federal portals."""

    engine_name: ClassVar[str] = "standard"
    follow_iframe = False
    fetch_details = True
    card_selectors: ClassVar[tuple[str, ...]] = (
        ".tender-card",
        ".search-result",
        ".result",
        ".list-item",
        "article",
        "table tbody tr",
    )
    detail_hints: ClassVar[tuple[str, ...]] = (
        "/notice",
        "/notices/",
        "/tender/details",
        "/details",
        "/detail/",
        "/publication/",
        "/bekanntmachung",
        "/ausschreibung",
    )


ENGINE_REGISTRY: dict[str, type[HTMLPortalScraper]] = {
    "cosinex": CosinexEngineScraper,
    "netserver": NetServerScraper,
    "rib": RibEngineScraper,
    "sh": ShEngineScraper,
    "standard": StandardEVergabeScraper,
    "thueringen": ThueringenEngineScraper,
    # The XVergabe/DTVP standard uses the same generic HTML listing contract.
    "xvergabe": StandardEVergabeScraper,
    "dtvp": StandardEVergabeScraper,
}


def engine_class_for(engine: str) -> type[HTMLPortalScraper]:
    try:
        return ENGINE_REGISTRY[engine.strip().lower()]
    except KeyError as exc:
        raise EngineScraperError(
            f"unknown portal engine {engine!r}; expected one of {sorted(ENGINE_REGISTRY)}"
        ) from exc


def build_engine_scraper(
    target: PortalTarget,
    settings: Settings,
    storage: ObjectWriter | None = None,
    *,
    rate_limiter: DomainRateLimiter | None = None,
    **scraper_kwargs: Any,
) -> BaseScraper:
    """Instantiate the configured engine with a portal-specific class identity."""

    engine_cls = engine_class_for(target.engine)
    portal_cls = type(
        f"{target.id.title().replace('-', '')}Scraper",
        (engine_cls,),
        {
            "portal_name": target.portal_name,
            "portal_code": target.portal_code,
            "start_url": target.start_url,
            "search_terms": tuple(
                str(term).strip() for term in target.metadata.get("search_terms", ()) if str(term).strip()
            ),
            "search_cpv_codes": tuple(
                str(code).strip() for code in target.metadata.get("search_cpv_codes", ()) if str(code).strip()
            ),
        },
    )
    return cast(
        BaseScraper,
        portal_cls(
            settings,
            storage,
            request_delay_seconds=target.request_delay_seconds,
            rate_limiter=rate_limiter,
            **scraper_kwargs,
        ),
    )
