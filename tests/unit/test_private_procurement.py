"""Private-sector discovery, extraction and draft generation tests."""

from __future__ import annotations

import socket
from datetime import date
from decimal import Decimal
from types import SimpleNamespace
from typing import Any
from uuid import uuid4

import httpx
import pytest

from src.config import Settings
from src.models.enums import PrivateCompanyType, PrivateRecordType
from src.scrapers.base_scraper import BaseScraper, ScraperError
from src.services.cpv_registry import resolve_cpv_selection
from src.services.private_procurement import (
    PrivateFetchedPage,
    PrivateProcurementService,
    PrivateSearchHit,
    WebPrivateDiscoverySource,
    _assert_public_resolution,
    build_private_outreach_draft,
    normalize_source_url,
    resolve_private_bundesland,
)


def make_settings() -> Settings:
    return Settings(
        _env_file=None,
        database_url=None,
        company_name="OneEuro",
        company_street="Wohltbergstr. 21",
        company_postal_code="38440",
        company_city="Wolfsburg",
        company_email="sales@oneeuro.net",
        company_phone="+49 177 1815223",
        private_discovery_max_queries=6,
        private_discovery_max_results_per_query=5,
        private_discovery_max_fetches=10,
    )


class FakeAudit:
    def __init__(self) -> None:
        self.entries: list[dict[str, Any]] = []

    async def append(self, **kwargs: Any) -> None:
        self.entries.append(kwargs)


class FakeRepository:
    def __init__(self) -> None:
        self.records: dict[str, Any] = {}
        self.upsert_calls = 0

    async def upsert_many(self, records: list[Any]) -> tuple[int, int]:
        self.upsert_calls += 1
        inserted = 0
        updated = 0
        for record in records:
            if record.source_url in self.records:
                updated += 1
            else:
                inserted += 1
            self.records[record.source_url] = record
        return inserted, updated

    async def summary(self) -> dict[str, Any]:
        return {
            "total": len(self.records),
            "private_rfp": 0,
            "corporate_buyer_portal": 0,
            "private_supplier": len(self.records),
            "buyer_portals": 0,
            "top_bundeslaender": [],
        }


class FakeSource:
    def __init__(self, hits: list[PrivateSearchHit], pages: dict[str, PrivateFetchedPage]) -> None:
        self.hits = hits
        self.pages = pages
        self.queries: list[str] = []

    async def search(
        self,
        query: str,
        *,
        limit: int,
        record_type: PrivateRecordType,
    ) -> list[PrivateSearchHit]:
        self.queries.append(query)
        return self.hits[:limit]

    async def fetch(self, url: str) -> PrivateFetchedPage:
        return self.pages[url]


def page_for(
    url: str,
    *,
    title: str,
    text: str,
    company: str,
    portal: bool = False,
) -> PrivateFetchedPage:
    portal_link = '<a href="/lieferantenportal/registrieren">Lieferantenportal</a>' if portal else ""
    html = (
        f"<html><head><title>{title}</title>"
        '<meta name="og:site_name" content="' + company + '">'
        '<meta name="description" content="Beschaffung für gewerbliche Kunden">'
        "</head><body>"
        f"<h1>{title}</h1><p>{text}</p>"
        '<a href="mailto:einkauf@example-buyer.de">Einkauf</a>'
        '<a href="tel:+49 30 123456">Telefon</a>'
        f"{portal_link}"
        '<a href="https://www.example-buyer.de/impressum">Impressum</a>'
        "</body></html>"
    )
    return PrivateFetchedPage(
        url=url,
        final_url=url,
        title=title,
        text=text,
        html=html,
        status_code=200,
    )


def test_query_generation_uses_cpv_categories_and_private_terms() -> None:
    service = PrivateProcurementService(
        None,  # type: ignore[arg-type]
        make_settings(),
        repository=FakeRepository(),
        source=FakeSource([], {}),
        audit=FakeAudit(),
    )
    selection = resolve_cpv_selection(["waste_bags"], [], explicit=True)

    queries = service.queries(selection, record_type="all", bundesland="Bayern")

    assert {query.record_type for query in queries} == {
        PrivateRecordType.PRIVATE_RFP,
        PrivateRecordType.PRIVATE_SUPPLIER,
    }
    assert any("Müllsäcke" in query.text for query in queries)
    assert any("Großhandel" in query.text for query in queries)
    assert all("Bayern" in query.text for query in queries)
    assert all("-site:bund.de" in query.text for query in queries)


def test_normalize_source_url_removes_tracking_and_fragment() -> None:
    assert (
        normalize_source_url("http://www.Example.com/einkauf/?utm_source=x&foo=1#top")
        == "https://example.com/einkauf?foo=1"
    )
    assert normalize_source_url("https://example.com/") == "https://example.com/"


async def test_private_source_resolution_rejects_private_dns_answers(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def fake_getaddrinfo(*args: Any, **kwargs: Any) -> list[Any]:
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("10.0.0.7", 0))]

    monkeypatch.setattr(socket, "getaddrinfo", fake_getaddrinfo)
    with pytest.raises(ScraperError, match="non-public address"):
        await _assert_public_resolution("https://attacker-controlled.example/rfq")


async def test_private_source_resolution_allows_public_dns_answers(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def fake_getaddrinfo(*args: Any, **kwargs: Any) -> list[Any]:
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 0))]

    monkeypatch.setattr(socket, "getaddrinfo", fake_getaddrinfo)
    await _assert_public_resolution("https://buyer.example/rfq")


async def test_public_only_scraper_rejects_private_dns_before_request(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(200, text="internal")

    def fake_getaddrinfo(*args: Any, **kwargs: Any) -> list[Any]:
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("10.0.0.7", 0))]

    monkeypatch.setattr(socket, "getaddrinfo", fake_getaddrinfo)
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        scraper = BaseScraper(
            make_settings(),
            client=client,
            public_only=True,
            request_delay_seconds=0,
        )
        with pytest.raises(ScraperError, match="non-public"):
            await scraper.fetch("https://attacker-controlled.example/rfq")

    assert calls == 0


def test_postal_code_resolves_to_bundesland() -> None:
    assert resolve_private_bundesland(postal_code="80331") == "Bayern"
    assert resolve_private_bundesland(city="Hamburg") == "Hamburg"


async def test_discovery_extracts_and_persists_additively() -> None:
    purchase_url = "https://example-buyer.de/einkauf/hygiene"
    supplier_url = "https://example-supplier.de/grosshandel"
    pages = {
        purchase_url: page_for(
            purchase_url,
            title="Hygiene Einkauf",
            company="Hygiene Einkauf",
            text=(
                "Ausschreibung Hygieneartikel und Müllsäcke. Frist 15.03.2026. "
                "Budget 250.000 EUR. Adresse Musterstraße 12, 80331 München. "
                "CPV 39830000."
            ),
            portal=True,
        ),
        supplier_url: page_for(
            supplier_url,
            title="Example Supplier GmbH",
            company="Example Supplier GmbH",
            text=(
                "Großhandel und Hersteller für Reinigungsmittel und Einweghandschuhe. "
                "Adresse Lieferweg 7, 20095 Hamburg. CPV 39830000."
            ),
        ),
    }
    hits = [
        PrivateSearchHit(
            url=purchase_url,
            title="Hygiene Einkauf",
            snippet="Ausschreibung",
            query="test",
            record_type=PrivateRecordType.PRIVATE_RFP,
            category_slug="waste_bags",
        ),
        PrivateSearchHit(
            url=supplier_url,
            title="Example Supplier GmbH",
            snippet="Großhandel",
            query="test",
            record_type=PrivateRecordType.PRIVATE_SUPPLIER,
            category_slug="waste_bags",
        ),
        PrivateSearchHit(
            url="https://www.bund.de/ausschreibung",
            title="Public notice",
            snippet="",
            query="test",
            record_type=PrivateRecordType.PRIVATE_RFP,
            category_slug="waste_bags",
        ),
        PrivateSearchHit(
            url="http://127.0.0.1/secret",
            title="Local page",
            snippet="",
            query="test",
            record_type=PrivateRecordType.PRIVATE_RFP,
            category_slug="waste_bags",
        ),
    ]
    repository = FakeRepository()
    audit = FakeAudit()
    source = FakeSource(hits, pages)
    service = PrivateProcurementService(
        None,  # type: ignore[arg-type]
        make_settings(),
        repository=repository,
        source=source,
        audit=audit,
        suppliers=SimpleNamespace(),
        customers=SimpleNamespace(),
    )

    first = await service.discover(
        cpv_categories=["waste_bags"],
        record_type="all",
        actor="tester",
    )
    second = await service.discover(
        cpv_categories=["waste_bags"],
        record_type="all",
        actor="tester",
    )

    assert first["stored"] == 2
    assert first["results"] == 4
    assert first["inserted"] == 2
    assert second["stored"] == 2
    assert second["inserted"] == 0
    assert second["updated"] == 2
    assert len(repository.records) == 2
    buyer = repository.records[purchase_url]
    assert buyer.company_name == "Hygiene Einkauf"
    assert buyer.portal_registration_url == "https://example-buyer.de/lieferantenportal/registrieren"
    assert buyer.postal_code == "80331"
    assert buyer.city == "München"
    assert buyer.bundesland == "Bayern"
    assert buyer.deadline_date == date(2026, 3, 15)
    assert buyer.estimated_volume_net == Decimal("250000.00")
    assert "waste_bags" in buyer.cpv_categories
    assert "39830000" in buyer.cpv_codes
    supplier = repository.records[supplier_url]
    assert supplier.record_type is PrivateRecordType.PRIVATE_SUPPLIER
    assert supplier.company_type in {
        PrivateCompanyType.MANUFACTURER,
        PrivateCompanyType.WHOLESALER,
    }
    assert audit.entries


async def test_discovery_rejects_empty_selection_when_select_all_is_false() -> None:
    service = PrivateProcurementService(
        None,  # type: ignore[arg-type]
        make_settings(),
        repository=FakeRepository(),
        source=FakeSource([], {}),
        audit=FakeAudit(),
        suppliers=SimpleNamespace(),
        customers=SimpleNamespace(),
    )

    with pytest.raises(ValueError, match="at least one CPV category or code must be selected"):
        await service.discover(
            cpv_categories=[],
            cpv_codes=[],
            select_all=False,
            actor="tester",
        )


async def test_web_search_source_parses_duckduckgo_results() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/robots.txt":
            return httpx.Response(200, text="User-agent: *\nAllow: /")
        return httpx.Response(
            200,
            text=(
                '<div class="result">'
                '<a class="result__a" '
                'href="//duckduckgo.com/l/?uddg=https%3A%2F%2Fexample-buyer.de%2Feinkauf">'
                "Example Buyer</a>"
                '<a class="result__snippet">Private Hygiene RFP</a>'
                "</div>"
            ),
        )

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    try:
        settings = make_settings()
        scraper = BaseScraper(settings, client=client, request_delay_seconds=0)
        source = WebPrivateDiscoverySource(settings, scraper=scraper)
        hits = await source.search("Hygiene", limit=1, record_type=PrivateRecordType.PRIVATE_RFP)
    finally:
        await client.aclose()

    assert len(hits) == 1
    assert hits[0].url == "https://example-buyer.de/einkauf"
    assert hits[0].title == "Example Buyer"
    assert hits[0].snippet == "Private Hygiene RFP"


async def test_web_search_source_reports_anti_bot_challenge() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/robots.txt":
            return httpx.Response(200, text="User-agent: *\nAllow: /")
        return httpx.Response(202, text="Verifying your browser…")

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    try:
        settings = make_settings()
        source = WebPrivateDiscoverySource(
            settings,
            scraper=BaseScraper(settings, client=client, request_delay_seconds=0),
        )
        with pytest.raises(ScraperError, match="anti-bot"):
            await source.search("Hygiene", limit=1, record_type=PrivateRecordType.PRIVATE_RFP)
    finally:
        await client.aclose()


def test_draft_is_buyer_offer_or_supplier_rfq_and_never_sent() -> None:
    settings = make_settings()
    opportunity_id = uuid4()
    buyer = SimpleNamespace(
        id=opportunity_id,
        company_name="Klinik Beispiel",
        record_type=PrivateRecordType.PRIVATE_RFP,
        contact_email="einkauf@klinik.example",
        source_url="https://klinik.example/einkauf",
    )
    supplier = SimpleNamespace(
        id=opportunity_id,
        company_name="Supplier GmbH",
        record_type=PrivateRecordType.PRIVATE_SUPPLIER,
        contact_email="sales@supplier.example",
        source_url="https://supplier.example",
    )

    buyer_draft = build_private_outreach_draft(buyer, settings, language="de_en")  # type: ignore[arg-type]
    supplier_draft = build_private_outreach_draft(supplier, settings, language="de")  # type: ignore[arg-type]

    assert buyer_draft["status"] == "draft"
    assert "Angebot" in buyer_draft["subject"]
    assert "Dear Sir or Madam" in buyer_draft["body"]
    assert "Kind regards" in buyer_draft["body"]
    assert "Klinik Beispiel" in buyer_draft["body"]
    assert supplier_draft["status"] == "draft"
    assert "Lieferantenanfrage" in supplier_draft["subject"]
    assert "Supplier GmbH" in supplier_draft["body"]
    assert "send" not in buyer_draft
