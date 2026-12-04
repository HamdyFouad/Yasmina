"""Open-data API/feed adapters and API-first factory tests."""

from __future__ import annotations

import json
from datetime import UTC

import httpx

from src.config import Settings
from src.scrapers.api_feeds import (
    ApiFeedScraper,
    TEDApiScraper,
    XVergabeApiScraper,
    build_api_scraper,
)
from src.scrapers.portal_config import PortalApiConfig, PortalTarget
from src.services.cpv_registry import resolve_cpv_selection, selection_to_metadata


class FakeStorage:
    async def put_bytes(self, object_name: str, data: bytes, content_type: str) -> str:
        return object_name


def make_settings() -> Settings:
    return Settings(
        _env_file=None,
        database_url=None,
        scraper_request_delay_seconds=0,
        scraper_user_agents=["YasminaTest/1.0"],
        scraper_harvest_attachments=False,
    )


def make_target(
    *,
    api_type: str = "ted",
    fmt: str = "json",
    mapping: dict[str, str] | None = None,
) -> PortalTarget:
    return PortalTarget(
        id="ted",
        name="TED",
        start_url="https://ted.europa.eu/en/",
        engine="standard",
        portal_name="ted",
        portal_code="TED",
        country="EU",
        enabled=True,
        api=PortalApiConfig(
            type=api_type,
            url="https://api.example.test/notices",
            format="json" if fmt == "json" else "xml",
            mapping=mapping or {},
        ),
    )


def json_transport(payload: str) -> httpx.MockTransport:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/robots.txt"):
            return httpx.Response(200, text="User-agent: *\nAllow: /\n")
        return httpx.Response(200, text=payload, headers={"Content-Type": "application/json"})

    return httpx.MockTransport(handler)


def test_api_factory_prefers_ted_adapter() -> None:
    target = make_target()
    scraper = build_api_scraper(target, make_settings())
    assert isinstance(scraper, TEDApiScraper)
    assert scraper.portal_name == "ted"
    assert scraper.portal_code == "TED"

    xvergabe = make_target(api_type="xvergabe", fmt="xml")
    xml_scraper = build_api_scraper(xvergabe, make_settings())
    assert isinstance(xml_scraper, XVergabeApiScraper)

    generic = make_target(api_type="feed", fmt="json")
    assert isinstance(build_api_scraper(generic, make_settings()), ApiFeedScraper)


async def test_ted_json_feed_extracts_hygiene_notices() -> None:
    payload = """
    {
      "notices": [
        {
          "publication-number": "123456-2026",
          "notice-title": {"eng": "Cleaning services for municipal buildings"},
          "buyer-name": {"eng": "Stadt München"},
          "deadline": ["2026-04-30"],
          "classification-cpv": ["33760000-5", "39830000-9"],
          "notice-url": "https://ted.europa.eu/en/notice/-/detail/123456-2026"
        },
        {
          "publication-number": "999999-2026",
          "notice-title": {"eng": "Road construction"},
          "buyer-name": {"eng": "Stadt München"},
          "deadline": ["2026-04-30"],
          "classification-cpv": ["45233120-6"]
        }
      ]
    }
    """
    target = make_target()
    async with httpx.AsyncClient(transport=json_transport(payload)) as http:
        scraper = build_api_scraper(
            target,
            make_settings(),
            storage=FakeStorage(),
            client=http,
        )
        discovered = await scraper.discover()

    assert len(discovered) == 1
    notice = discovered[0]
    assert notice.portal_code == "TED"
    assert notice.portal_id == "123456-2026"
    assert notice.cpv_codes == ("33760000-5", "39830000-9")
    assert notice.submission_deadline.astimezone(UTC).date().isoformat() == "2026-04-30"
    assert notice.detail_url.endswith("123456-2026")
    assert scraper.last_report is not None
    assert scraper.last_report.skipped_cpv == 1


async def test_post_query_feed_extracts_hygiene_notices() -> None:
    payload = {
        "elements": [
            {
                "noticeIdentifier": "notice-1",
                "noticeTitle": [{"value": "Reinigungsmittel für Verwaltungsgebäude"}],
                "buyers": [{"name": "Stadt Beispiel"}],
                "mainCpvCode": "39830000",
                "deadlineReceiptTenders": "2026-12-08T12:00:00+01:00",
                "publicationDate": "2026-11-19T20:00:00+01:00",
            },
            {
                "noticeIdentifier": "notice-1",
                "noticeTitle": [{"value": "Duplicate lot"}],
                "buyers": [{"name": "Stadt Beispiel"}],
                "mainCpvCode": "39830000",
                "deadlineReceiptTenders": "2026-12-08T12:00:00+01:00",
            },
            {
                "noticeIdentifier": "notice-2",
                "noticeTitle": [{"value": "Straßenbau"}],
                "buyers": [{"name": "Stadt Beispiel"}],
                "mainCpvCode": "45233120",
                "deadlineReceiptTenders": "2026-12-08T12:00:00+01:00",
            },
        ]
    }
    target = PortalTarget(
        id="bund",
        name="Bund",
        start_url="https://oeffentlichevergabe.de/ui/search",
        engine="standard",
        portal_name="bund",
        portal_code="OV",
        enabled=True,
        api=PortalApiConfig(
            type="feed",
            url="https://oeffentlichevergabe.de/bkmk/searches",
            format="json",
            fallback_to_html=False,
            mapping={
                "items": "elements",
                "id": "noticeIdentifier",
                "title": "noticeTitle.0.value",
                "client": "buyers.0.name",
                "deadline": "deadlineReceiptTenders",
                "cpv": "mainCpvCode",
                "publication_date": "publicationDate",
            },
            detail_url_template=("https://oeffentlichevergabe.de/ui/de/search/details?noticeId={id}"),
            query={
                "SELECT": "ALL",
                "FROM": "lots",
                "PAGE": {"number": 0, "size": 10},
            },
        ),
    )
    seen_bodies: list[dict[str, object]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.method == "POST"
        seen_bodies.append(json.loads(request.content))
        return httpx.Response(200, json=payload)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        scraper = build_api_scraper(
            target,
            make_settings(),
            storage=FakeStorage(),
            client=http,
        )
        discovered = await scraper.discover()

    assert len(discovered) == 1
    assert discovered[0].portal_id == "notice-1"
    assert discovered[0].cpv_codes == ("39830000",)
    assert discovered[0].submission_deadline.isoformat().startswith("2026-12-08T11:00")
    assert discovered[0].detail_url.endswith("noticeId=notice-1")
    assert seen_bodies[0]["PAGE"] == {"number": 0, "size": 10}
    assert scraper.last_report is not None
    assert scraper.last_report.pages_fetched == 1
    assert scraper.last_report.skipped_cpv == 1


async def test_ted_post_query_extracts_current_notices() -> None:
    payload = {
        "notices": [
            {
                "publication-number": "802720-2026",
                "notice-title": {"deu": "Deutschland – Reinigungsmittel – Lieferung"},
                "buyer-name": {"deu": ["Regierung von Niederbayern"]},
                "deadline": ["2026-12-08T10:00:00+01:00"],
                "classification-cpv": ["39830000", "19640000"],
                "publication-date": "2026-11-18+01:00",
            },
            {
                "publication-number": "000000-2026",
                "notice-title": {"deu": "Straßenbau"},
                "buyer-name": {"deu": ["Stadt Beispiel"]},
                "deadline": ["2026-12-08T10:00:00+01:00"],
                "classification-cpv": ["45233120"],
                "publication-date": "2026-11-18+01:00",
            },
        ]
    }
    target = PortalTarget(
        id="ted",
        name="TED",
        start_url="https://ted.europa.eu/en/",
        engine="standard",
        portal_name="ted",
        portal_code="TED",
        country="EU",
        enabled=True,
        api=PortalApiConfig(
            type="ted",
            url="https://api.ted.europa.eu/v3/notices/search",
            format="json",
            fallback_to_html=False,
            detail_url_template="https://ted.europa.eu/en/notice/-/detail/{id}",
            mapping={
                "items": "notices",
                "id": "publication-number",
                "title": "notice-title",
                "client": "buyer-name",
                "deadline": "deadline.0",
                "cpv": "classification-cpv",
                "publication_date": "publication-date",
            },
            query={"query": "buyer-country=DEU", "page": 1, "limit": 10},
        ),
    )
    seen_bodies: list[dict[str, object]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.method == "POST"
        seen_bodies.append(json.loads(request.content))
        return httpx.Response(200, json=payload)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        scraper = build_api_scraper(
            target,
            make_settings(),
            storage=FakeStorage(),
            client=http,
        )
        discovered = await scraper.discover(max_pages=1)

    assert len(discovered) == 1
    assert discovered[0].portal_code == "TED"
    assert discovered[0].title == "Deutschland – Reinigungsmittel – Lieferung"
    assert discovered[0].cpv_codes == ("39830000", "19640000")
    assert discovered[0].submission_deadline.isoformat().startswith("2026-12-08T09:00")
    assert discovered[0].detail_url.endswith("802720-2026")
    assert seen_bodies[0]["page"] == 1
    assert scraper.last_report is not None
    assert scraper.last_report.skipped_cpv == 1


async def test_hamburg_public_api_bootstraps_token_and_pages() -> None:
    home_html = "<script>var auth_token = 'session-token';</script>"
    payload = {
        "totalCount": 1,
        "results": [
            {
                "identifier": "hh-1",
                "title": "Lieferung von Reinigungsmitteln",
                "contractingAuthority": "Bezirksamt Hamburg-Mitte",
                "biddingPeriod": "2026-12-21T11:00:00",
                "publicationDate": "2026-11-20T00:00:08.107",
                "info": "Reinigungsmittel und Hygienepapier",
                "deepLink": "https://fbhh-evergabe.web.hamburg.de/deeplink/hh-1",
            }
        ],
    }
    target = PortalTarget(
        id="hamburg",
        name="Hamburg",
        start_url="https://fbhh-evergabe.web.hamburg.de/home",
        engine="standard",
        portal_name="hamburg",
        portal_code="HH",
        enabled=True,
        api=PortalApiConfig(
            type="hamburg",
            url="https://fbhh-evergabe.web.hamburg.de/api/projects",
            format="json",
            fallback_to_html=False,
            mapping={
                "items": "results",
                "id": "identifier",
                "title": "title",
                "client": "contractingAuthority",
                "deadline": "biddingPeriod",
                "url": "deepLink",
                "description": "info",
                "publication_date": "publicationDate",
            },
            query={"cultureName": "de-DE", "pageSize": 50},
        ),
    )
    seen_tokens: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/home":
            return httpx.Response(200, text=home_html)
        assert request.url.path == "/api/projects"
        seen_tokens.append(request.headers.get("__requestverificationtoken", ""))
        assert request.url.params["pageIndex"] == "0"
        return httpx.Response(200, json=payload)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        scraper = build_api_scraper(
            target,
            make_settings(),
            storage=FakeStorage(),
            client=http,
        )
        discovered = await scraper.discover(max_pages=1)

    assert len(discovered) == 1
    assert discovered[0].portal_id == "hh-1"
    assert discovered[0].title == "Lieferung von Reinigungsmitteln"
    assert discovered[0].submission_deadline.isoformat().startswith("2026-12-21T10:00")
    assert seen_tokens == ["session-token"]


async def test_xvergabe_xml_feed_extracts_notices() -> None:
    payload = """
    <notices>
      <notice>
        <id>OV-2026-77</id>
        <title>Papierhandtücher für Verwaltungsgebäude</title>
        <client>Stadt Beispiel</client>
        <deadline>31.03.2026 12:00</deadline>
        <cpv>33760000-5</cpv>
        <url>https://example.test/notice/OV-2026-77</url>
      </notice>
    </notices>
    """
    target = make_target(api_type="xvergabe", fmt="xml")
    transport = httpx.MockTransport(
        lambda request: (
            httpx.Response(200, text="User-agent: *\nAllow: /\n")
            if request.url.path.endswith("/robots.txt")
            else httpx.Response(200, text=payload, headers={"Content-Type": "application/xml"})
        )
    )
    async with httpx.AsyncClient(transport=transport) as http:
        scraper = build_api_scraper(
            target,
            make_settings(),
            storage=FakeStorage(),
            client=http,
        )
        discovered = await scraper.discover()

    assert len(discovered) == 1
    assert discovered[0].portal_id == "OV-2026-77"
    assert discovered[0].title.startswith("Papierhandtücher")
    assert discovered[0].submission_deadline.isoformat().startswith("2026-03-31T10:00")
    assert discovered[0].detail_url == "https://example.test/notice/OV-2026-77"
    assert discovered[0].publication_date is None


def test_api_factory_rejects_target_without_api() -> None:
    target = PortalTarget(
        id="plain",
        name="Plain",
        start_url="https://plain.example/",
        engine="standard",
        portal_name="plain",
        portal_code="PL",
    )
    try:
        build_api_scraper(target, make_settings())
    except ValueError as exc:
        assert "has no API configuration" in str(exc)
    else:  # pragma: no cover
        raise AssertionError("expected ValueError")


def test_api_config_defaults_are_sane() -> None:
    target = make_target()
    assert target.api is not None
    assert target.api.fallback_to_html is True
    assert target.api.format == "json"
    assert target.start_url.startswith("https://")


def test_api_factory_rewrites_ted_and_bkms_cpv_queries_from_selection() -> None:
    selection = resolve_cpv_selection(["ppe_safety"])
    metadata = selection_to_metadata(selection)
    ted_target = PortalTarget(
        id="ted",
        name="TED",
        start_url="https://ted.europa.eu/en/",
        engine="standard",
        portal_name="ted",
        portal_code="TED",
        country="EU",
        enabled=True,
        metadata=metadata,
        api=PortalApiConfig(
            type="ted",
            url="https://api.ted.europa.eu/v3/notices/search",
            format="json",
            fallback_to_html=False,
            query={
                "query": (
                    "buyer-country=DEU AND "
                    "(classification-cpv=39830000 OR classification-cpv=19640000) "
                    "SORT BY publication-date DESC"
                ),
                "limit": 100,
            },
        ),
    )
    ted_scraper = build_api_scraper(ted_target, make_settings())
    ted_query = str(ted_scraper.api_config.query["query"])
    assert "classification-cpv=181430*" in ted_query
    assert "classification-cpv=181410*" in ted_query
    assert "39830000" not in ted_query
    assert "19640000" not in ted_query

    bkms_target = PortalTarget(
        id="bund",
        name="Bund",
        start_url="https://oeffentlichevergabe.de/ui/search",
        engine="standard",
        portal_name="bund",
        portal_code="OV",
        enabled=True,
        metadata=metadata,
        api=PortalApiConfig(
            type="feed",
            url="https://oeffentlichevergabe.de/bkmk/searches",
            format="json",
            query={
                "WHERE": [
                    {
                        "fields": ["allCpvCodes"],
                        "operator": "STARTS_WITH",
                        "operands": ["3376", "3983"],
                    }
                ]
            },
        ),
    )
    bkms_scraper = build_api_scraper(bkms_target, make_settings())
    where = bkms_scraper.api_config.query["WHERE"]
    assert isinstance(where, list)
    assert where[0]["operands"] == ["18143000", "18113000", "18141000"]
    assert where[0]["operator"] == "STARTS_WITH"
