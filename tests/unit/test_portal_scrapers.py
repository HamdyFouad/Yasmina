"""Portal HTML extraction, CPV filtering and detail enrichment tests."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx

from src.config import Settings
from src.models.enums import ProcurementProcedure, TenderSourceFormat, TenderStatus
from src.scrapers.bayern_vergabe import BayernVergabeScraper
from src.scrapers.engines import (
    CosinexEngineScraper,
    NetServerScraper,
    RibEngineScraper,
    ShEngineScraper,
    StandardEVergabeScraper,
    ThueringenEngineScraper,
)
from src.scrapers.models import (
    filter_hygiene_cpv,
    is_hygiene_cpv,
    match_target_keywords,
    matches_target,
    parse_portal_datetime,
)
from src.scrapers.oeffentlichevergabe import OeffentlicheVergabeScraper
from src.services.cpv_registry import resolve_cpv_selection

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "portals"


class FakeStorage:
    def __init__(self) -> None:
        self.objects: dict[str, tuple[bytes, str]] = {}

    async def put_bytes(self, object_name: str, data: bytes, content_type: str) -> str:
        self.objects[object_name] = (data, content_type)
        return object_name


def make_settings(**overrides: Any) -> Settings:
    data: dict[str, Any] = {
        "_env_file": None,
        "database_url": None,
        "scraper_request_delay_seconds": 0,
        "scraper_retry_backoff_seconds": 0,
        "scraper_user_agents": [],
        "scraper_harvest_attachments": False,
    }
    data.update(overrides)
    return Settings(**data)


def make_transport(routes: dict[str, str]) -> tuple[httpx.MockTransport, list[httpx.Request]]:
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        path = request.url.path
        if path.endswith("/robots.txt"):
            return httpx.Response(200, text="User-agent: *\nAllow: /\n")
        for needle, body in routes.items():
            if needle in str(request.url):
                return httpx.Response(200, text=body, headers={"Content-Type": "text/html; charset=utf-8"})
        return httpx.Response(404, text="missing fixture")

    return httpx.MockTransport(handler), requests


def test_cpv_filter_covers_cleaning_and_hygiene_families() -> None:
    assert is_hygiene_cpv("33760000-5")
    assert is_hygiene_cpv("33761000-2")
    assert is_hygiene_cpv("33760000")
    assert is_hygiene_cpv("19640000-2")
    assert is_hygiene_cpv("18424300-0")
    assert is_hygiene_cpv("39525800-6")
    assert not is_hygiene_cpv("45442100-8")
    assert filter_hygiene_cpv(("33760000-5", "39830000-9", "45442100-8", "19640000-2", "33760000-5")) == (
        "33760000-5",
        "39830000-9",
        "19640000-2",
    )


def test_scraper_cpv_selection_narrows_ingestion_to_selected_family() -> None:
    scraper = StandardEVergabeScraper(
        make_settings(),
        FakeStorage(),
        cpv_selection=resolve_cpv_selection(["waste_bags"]),
    )

    assert scraper.filter_cpv_codes(("19640000-2", "39830000-9")) == ("19640000-2",)
    assert scraper.matches_selection(("19641000-1",), "Müllbeutel")
    assert not scraper.matches_selection(("39830000-9",), "Reinigungsmittel")


def test_keyword_filter_catches_notices_without_cpv_codes() -> None:
    assert set(match_target_keywords("Rahmenvertrag Hygienepapier und Hygienematerial")) == {
        "hygienepapier",
        "hygienematerial",
    }
    assert matches_target((), "Lieferung von Reinigungsmitteln und Müllsäcken")
    assert matches_target((), "Einweghandschuhe für den Rettungsdienst")
    assert not matches_target((), "Erneuerung der Straßenbeleuchtung")


def test_netserver_rows_become_cards_without_anchors() -> None:
    html = """
    <table><tbody>
      <tr class="publicationDetail" data-oid="54321-NetTender-abc" data-category="InvitationToTender">
        <td>20.11.2026</td>
        <td class="tender">Rahmenvertrag Reinigungsmittel und Hygienepapier</td>
        <td class="tenderAuthority">Stadt Beispiel</td>
        <td class="tenderType">Offenes Verfahren</td>
        <td class="tenderType">UVgO/VgV</td>
        <td class="tenderDeadline">17.12.2026 24:00</td>
      </tr>
    </tbody></table>
"""
    cards = NetServerScraper.parse_cards(
        html,
        "https://vergabe.landbw.de/NetServer/PublicationSearchControllerServlet?function=Search",
    )

    assert len(cards) == 1
    card = cards[0]
    assert card.portal_id == "54321-NetTender-abc"
    assert card.title == "Rahmenvertrag Reinigungsmittel und Hygienepapier"
    assert card.client == "Stadt Beispiel"
    assert card.deadline is not None and card.deadline.isoformat().startswith("2026-12-17T23:59")
    assert "PublicationControllerServlet?function=Detail" in card.url
    assert "TOID=54321-NetTender-abc" in card.url


def test_cosinex_project_table_rows_parse_columns() -> None:
    html = """
    <table><tbody><tr>
      <td><abbr title="20.11.2026 um 00:00 Uhr">20.11.2026</abbr></td>
      <td><abbr title="17.12.2026 um 09:30 Uhr">17.12.2026</abbr></td>
      <td class="word-break">Lieferung von Einweghandschuhen</td>
      <td>UVgO<br>Ausschreibung</td>
      <td>Stadt Beispiel</td>
      <td><a href="https://portal.example/VMPCenter/public/company/projectForwarding.do?pid=12345">open</a></td>
    </tr></tbody></table>
"""
    cards = CosinexEngineScraper.parse_cards(html, "https://portal.example/VMPCenter/company/welcome.do")

    assert len(cards) == 1
    card = cards[0]
    assert card.portal_id == "12345"
    assert card.title == "Lieferung von Einweghandschuhen"
    assert card.client == "Stadt Beispiel"
    assert card.deadline is not None and card.deadline.isoformat().startswith("2026-12-17T09:30")
    assert card.url.endswith("projectForwarding.do?pid=12345")


def test_cosinex_falls_back_to_generic_article_cards() -> None:
    html = """
    <article>
      <h2><a href="/vergabe/notice/1">Lieferung von Hygienepapier</a></h2>
      <p class="client">Stadt Beispiel</p>
      <p class="deadline">Abgabefrist: 17.12.2026 09:30</p>
      <p>CPV: 33760000-5</p>
    </article>
"""
    cards = CosinexEngineScraper.parse_cards(html, "https://portal.example/vergabe")
    assert len(cards) == 1
    assert cards[0].title == "Lieferung von Hygienepapier"
    assert cards[0].cpv_codes == ("33760000-5",)


def test_schleswig_holstein_row_parses_dates_and_item_id() -> None:
    html = """
    <article class="data-table__row">
      <div data-item-id="121017044">
        <div class="data-table__cell data-table__cell--title">
          <div class="title">Unterhaltsreinigung Verwaltungsgebäude</div>
        </div>
        <div class="data-table__cell data-table__cell--date">
          <span>Online seit:</span><span>19.11.2026</span>
          <span>Frist:</span><span>21.12.2026</span>
        </div>
      </div>
    </article>
"""
    cards = ShEngineScraper.parse_cards(
        html,
        "https://www.e-vergabe-sh.de/vergabeverfahren/aktuelle-vergabeverfahren",
    )
    assert len(cards) == 1
    assert cards[0].portal_id == "121017044"
    assert cards[0].deadline is not None and cards[0].deadline.isoformat().startswith("2026-12-21")
    assert cards[0].publication_date is not None
    assert cards[0].url.endswith("#121017044")


def test_thuringia_table_row_parses_tender_link() -> None:
    html = """
    <table class="table table-bordered"><tbody>
      <tr>
        <td>19.11.2026</td>
        <td><a href="https://www.evergabe-online.de/tenderdetails.html?id=905836">
          Rahmenvertrag Reinigungsmittel
        </a></td>
        <td>UVgO</td>
        <td>12.01.2027 Angebotsfrist</td>
        <td>Lieferauftrag</td>
        <td>Thüringen</td>
      </tr>
    </tbody></table>
"""
    cards = ThueringenEngineScraper.parse_cards(
        html,
        "https://verwaltung.thueringen.de/de/evergabe",
    )
    assert len(cards) == 1
    assert cards[0].portal_id == "905836"
    assert cards[0].title == "Rahmenvertrag Reinigungsmittel"
    assert cards[0].deadline is not None and cards[0].deadline.isoformat().startswith("2027-01-12")
    assert cards[0].url.endswith("id=905836")


async def test_cosinex_cpv_search_returns_product_notices() -> None:
    html = """
    <table><tbody><tr>
      <td>20.11.2026</td>
      <td><abbr title="17.12.2030 um 09:30 Uhr">17.12.2030</abbr></td>
      <td>Rahmenvertrag Reinigungs- und Hygieneartikel</td>
      <td>UVgO<br>Ausschreibung</td>
      <td>Stadt Beispiel</td>
      <td><a href="https://portal.example/VMPCenter/public/company/projectForwarding.do?pid=12345">open</a></td>
    </tr></tbody></table>
"""
    transport, requests = make_transport({"categoryOverview": html})
    async with httpx.AsyncClient(transport=transport) as http:
        scraper = CosinexEngineScraper(
            make_settings(),
            FakeStorage(),
            client=http,
            start_url="https://portal.example/VMPCenter/company/welcome.do",
        )
        scraper.search_cpv_codes = ("39830000-9",)
        discovered = await scraper.discover(max_pages=1)

    assert len(discovered) == 1
    assert discovered[0].cpv_codes == ("39830000-9",)
    assert discovered[0].title == "Rahmenvertrag Reinigungs- und Hygieneartikel"
    assert any("method=showTable" in str(request.url) for request in requests)


async def test_rib_keyword_search_posts_form_and_parses_cards() -> None:
    shell = '<html><body><iframe src="/public/publicationsFrame?filter=1"></iframe></body></html>'
    iframe = """
    <html><body>
      <form action="/public/publicationsFrame?filter=1" method="post">
        <input type="hidden" name="YII_CSRF_TOKEN" value="test-token" />
        <input name="TenderSearchForm[keyword]" value="" />
      </form>
    </body></html>
"""
    results = """
    <html><body><div class="item">
      <strong>Hygienepapier Rahmenvertrag</strong>
      <div class="text-muted">Stadt Beispiel</div>
      <div class="date">19</div><div class="month">November 2026</div>
      <span>Expiration time</span><div>17.12.2030, 10:00 AM</div>
      <a href="/public/publicationsFrame/2026-003">Details</a>
    </div></body></html>
"""
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        if request.url.path.endswith("/robots.txt"):
            return httpx.Response(200, text="User-agent: *\nAllow: /\n")
        if request.method == "POST":
            assert b"Hygienepapier" not in request.content
            assert b"Hygiene" in request.content
            return httpx.Response(200, text=results)
        if request.url.path.endswith("/publicationsFrame"):
            return httpx.Response(200, text=iframe)
        return httpx.Response(200, text=shell)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        scraper = RibEngineScraper(
            make_settings(),
            FakeStorage(),
            client=http,
            start_url="https://portal.example/veroeffentlichungen",
        )
        scraper.search_terms = ("Hygiene",)
        discovered = await scraper.discover(max_pages=1)

    assert len(discovered) == 1
    assert discovered[0].title == "Hygienepapier Rahmenvertrag"
    assert discovered[0].detail_url.endswith("/public/publicationsFrame/2026-003")
    assert any(request.method == "POST" for request in requests)


def test_german_and_english_deadline_formats() -> None:
    german = parse_portal_datetime("Abgabefrist: 31.03.2026 12:00 Uhr")
    english = parse_portal_datetime("Expiration time Nov 24, 2026, 9:00 AM")
    iso = parse_portal_datetime("2026-04-20 09:30")

    assert german is not None and german.isoformat().startswith("2026-03-31T12:00")
    assert english is not None and english.isoformat().startswith("2026-11-24T09:00")
    assert iso is not None and iso.isoformat().startswith("2026-04-20T09:30")


async def test_bayern_scraper_extracts_matches_and_enriches_detail() -> None:
    listing = (FIXTURES / "bayern_listing.html").read_text(encoding="utf-8")
    detail = (FIXTURES / "bayern_detail.html").read_text(encoding="utf-8")
    transport, requests = make_transport(
        {
            "2026-003": detail,
            "auftragsbekanntmachungen": listing,
        }
    )
    storage = FakeStorage()
    async with httpx.AsyncClient(transport=transport) as http:
        scraper = BayernVergabeScraper(
            make_settings(),
            storage,
            client=http,
            user_agents=["YasminaTest/1.0"],
            start_url="https://portal.example/auftragsbekanntmachungen",
        )
        discovered = await scraper.discover(max_pages=1)

    assert [item.portal_id for item in discovered] == ["2026-001", "2026-003"]
    assert discovered[0].cpv_codes == ("33760000-5", "39830000-9")
    assert discovered[1].cpv_codes == ("19520000-7",)
    assert scraper.last_report is not None
    assert scraper.last_report.skipped_cpv == 1
    assert scraper.last_report.pages_fetched == 1
    assert any("2026-003" in str(request.url) for request in requests)
    assert len(storage.objects) == 2  # listing + detail page

    tender = discovered[0].to_tender()
    assert tender.source_format is TenderSourceFormat.PORTAL
    assert tender.status is TenderStatus.PUBLISHED
    assert tender.tender_number == "BY-2026-001"
    assert (
        tender.source_reference
        == "https://portal.example/veroeffentlichungen/auftragsbekanntmachungen/ausschreibung/2026-001"
    )
    assert tender.metadata["portal"] == "vergabe.bayern"


async def test_federal_scraper_keeps_only_hygiene_cpvs() -> None:
    listing = (FIXTURES / "oeffentlichevergabe_listing.html").read_text(encoding="utf-8")
    transport, _ = make_transport({"search": listing})
    storage = FakeStorage()
    async with httpx.AsyncClient(transport=transport) as http:
        scraper = OeffentlicheVergabeScraper(
            make_settings(),
            storage,
            client=http,
            user_agents=["YasminaTest/1.0"],
            start_url="https://oeffentlichevergabe.de/ui/search",
        )
        discovered = await scraper.discover(max_pages=1)

    assert [item.portal_id for item in discovered] == ["notice-1001", "notice-1003"]
    assert discovered[1].procedure is ProcurementProcedure.OPEN_PROCEDURE
    assert discovered[1].publication_date is None
    assert scraper.last_report is not None
    assert scraper.last_report.skipped_cpv == 1
    assert len(storage.objects) == 1  # complete listing cards need no detail fetch


async def test_federal_scraper_returns_nothing_without_hygiene_cpv() -> None:
    listing = (FIXTURES / "oeffentlichevergabe_no_hygiene.html").read_text(encoding="utf-8")
    transport, _ = make_transport({"search": listing})
    async with httpx.AsyncClient(transport=transport) as http:
        scraper = OeffentlicheVergabeScraper(
            make_settings(),
            FakeStorage(),
            client=http,
            user_agents=["YasminaTest/1.0"],
            start_url="https://oeffentlichevergabe.de/ui/search",
        )
        discovered = await scraper.discover(max_pages=1)

    assert discovered == []
    assert scraper.last_report is not None
    assert scraper.last_report.skipped_cpv == 1
    assert scraper.last_report.skipped_invalid == 0


async def test_incremental_scrape_skips_old_publication_dates() -> None:
    listing = (FIXTURES / "bayern_listing.html").read_text(encoding="utf-8")
    detail = (FIXTURES / "bayern_detail.html").read_text(encoding="utf-8")
    transport, _ = make_transport(
        {
            "2026-003": detail,
            "auftragsbekanntmachungen": listing,
        }
    )
    async with httpx.AsyncClient(transport=transport) as http:
        scraper = BayernVergabeScraper(
            make_settings(),
            FakeStorage(),
            client=http,
            user_agents=["YasminaTest/1.0"],
            start_url="https://portal.example/auftragsbekanntmachungen",
        )
        discovered = await scraper.discover(
            max_pages=1,
            since=datetime(2026, 1, 16, tzinfo=UTC),
        )

    assert [item.portal_id for item in discovered] == ["2026-003"]
    assert scraper.last_report is not None
    assert scraper.last_report.skipped_stale == 1


async def test_bayern_scraper_harvests_pdf_and_gaeb_attachments() -> None:
    listing = (
        "<html><body><article class='tender-card'>"
        "<h2><a href='/detail/2026-att'>Reinigung von Verwaltungsgebäuden</a></h2>"
        "<p class='client'>Auftraggeber: Stadt München</p>"
        "<p class='deadline'>Abgabefrist: 31.03.2026 12:00 Uhr</p>"
        "<p class='cpv'>CPV: 33760000-5</p>"
        "</article></body></html>"
    )
    detail = (FIXTURES / "bayern_detail_with_attachments.html").read_text(encoding="utf-8")
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        path = request.url.path
        if path.endswith("/robots.txt"):
            return httpx.Response(200, text="User-agent: *\nAllow: /\n")
        if path.endswith(".pdf"):
            return httpx.Response(
                200, content=b"%PDF-1.7 attachment", headers={"Content-Type": "application/pdf"}
            )
        if path.endswith(".x83"):
            return httpx.Response(
                200, content=b"<GAEB>attachment</GAEB>", headers={"Content-Type": "application/xml"}
            )
        if path.endswith("/2026-att"):
            return httpx.Response(200, text=detail, headers={"Content-Type": "text/html"})
        return httpx.Response(200, text=listing, headers={"Content-Type": "text/html"})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        scraper = BayernVergabeScraper(
            make_settings(scraper_harvest_attachments=True),
            FakeStorage(),
            client=http,
            user_agents=["YasminaTest/1.0"],
            start_url="https://portal.example/bayern-list",
        )
        discovered = await scraper.discover(max_pages=1)

    assert len(discovered) == 1
    attachments = discovered[0].attachments
    assert [attachment.kind for attachment in attachments] == ["pdf", "gaeb"]
    assert attachments[0].filename == "leistungsverzeichnis.pdf"
    assert attachments[1].filename == "leistungsverzeichnis.x83"
    assert all(
        attachment.object_name.startswith("scrapers/vergabe.bayern/attachments/")
        for attachment in attachments
    )
    tender = discovered[0].to_tender()
    assert tender.metadata["attachment_objects"] == [attachment.object_name for attachment in attachments]
    assert sum(1 for request in requests if request.url.path.endswith((".pdf", ".x83"))) == 2


async def test_bayern_scraper_follows_publication_iframe() -> None:
    iframe = (FIXTURES / "bayern_listing.html").read_text(encoding="utf-8")
    shell = (
        "<html><body><main><h1>Auftragsbekanntmachungen</h1>"
        '<iframe src="https://portal.example/public/publicationsFrame?filter=1"></iframe>'
        "</main></body></html>"
    )
    detail = (FIXTURES / "bayern_detail.html").read_text(encoding="utf-8")
    transport, requests = make_transport(
        {
            "2026-003": detail,
            "publicationsFrame": iframe,
            "index.html": shell,
        }
    )
    async with httpx.AsyncClient(transport=transport) as http:
        scraper = BayernVergabeScraper(
            make_settings(),
            FakeStorage(),
            client=http,
            user_agents=["YasminaTest/1.0"],
            start_url="https://portal.example/index.html",
        )
        discovered = await scraper.discover(max_pages=1)

    assert [item.portal_id for item in discovered] == ["2026-001", "2026-003"]
    assert any("publicationsFrame" in str(request.url) for request in requests)
