"""Custom private source URLs: validation, storage and direct extraction."""

from __future__ import annotations

from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any
from uuid import UUID, uuid4

import pytest

from src.config import Settings
from src.models.enums import AuditEventType, PrivateRecordType
from src.models.orm import PrivateSource
from src.repositories.private_source_repository import PrivateSourceConflict
from src.scrapers.base_scraper import RobotsDeniedError, ScraperError, ScraperHTTPError
from src.services.private_procurement import (
    PrivateFetchedPage,
    PrivateProcurementService,
    PrivateSearchHit,
    validate_private_source_url,
)


def make_settings() -> Settings:
    return Settings(
        _env_file=None,
        database_url=None,
        company_name="OneEuro",
        company_city="Wolfsburg",
        company_street="Wohlbergstr. 21",
        company_postal_code="38440",
        company_email="sales@oneeuro.net",
        company_phone="+49 177 1815223",
        private_discovery_max_queries=2,
        private_discovery_max_results_per_query=2,
        private_discovery_max_fetches=4,
        private_source_max_pages=2,
    )


def page(
    url: str,
    *,
    title: str,
    body: str,
    html: str | None = None,
    status_code: int = 200,
) -> PrivateFetchedPage:
    return PrivateFetchedPage(
        url=url,
        final_url=url,
        title=title,
        text=body,
        html=html or f"<html><body><p>{body}</p></body></html>",
        status_code=status_code,
    )


class FakeSource:
    def __init__(
        self,
        pages: dict[str, PrivateFetchedPage | Exception],
        hits: list[PrivateSearchHit] | None = None,
    ) -> None:
        self.pages = pages
        self.hits = hits or []
        self.fetched: list[str] = []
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
        self.fetched.append(url)
        value = self.pages.get(url)
        if value is None:
            raise ScraperHTTPError(f"portal returned 404 for {url}", status_code=404)
        if isinstance(value, BaseException):
            raise value
        return value


class FakeAudit:
    def __init__(self) -> None:
        self.entries: list[dict[str, Any]] = []

    async def append(self, **kwargs: Any) -> None:
        self.entries.append(kwargs)


class FakeOpportunityRepository:
    def __init__(self) -> None:
        self.records: dict[str, Any] = {}
        self.batches: list[list[Any]] = []

    async def upsert_many(self, records: Any) -> tuple[int, int]:
        batch = list(records)
        self.batches.append(batch)
        inserted = updated = 0
        for record in batch:
            if record.source_url in self.records:
                updated += 1
            else:
                inserted += 1
            self.records[record.source_url] = record
        return inserted, updated


class FakeSourceRepository:
    def __init__(self, rows: list[PrivateSource] | None = None) -> None:
        self.rows: dict[UUID, PrivateSource] = {row.id: row for row in rows or []}
        self.runs: list[dict[str, Any]] = []
        self.counts: dict[UUID, int] = {}

    async def list_sources(self, *, enabled_only: bool = False) -> list[PrivateSource]:
        rows = list(self.rows.values())
        if enabled_only:
            rows = [row for row in rows if row.enabled]
        return rows

    async def get(self, source_id: UUID) -> PrivateSource | None:
        return self.rows.get(source_id)

    async def get_by_url(self, url: str) -> PrivateSource | None:
        return next((row for row in self.rows.values() if row.url == url), None)

    async def create(self, source: Any) -> PrivateSource:
        if any(row.url == source.url for row in self.rows.values()):
            raise PrivateSourceConflict(f"a private source for {source.url} already exists")
        row = make_source_row(
            url=source.url,
            name=source.name,
            record_type=source.record_type,
            cpv_categories=list(source.cpv_categories),
            cpv_codes=list(source.cpv_codes),
            bundesland=source.bundesland,
            notes=source.notes,
        )
        self.rows[row.id] = row
        return row

    async def set_enabled(self, source_id: UUID, enabled: bool) -> PrivateSource | None:
        row = self.rows.get(source_id)
        if row is None:
            return None
        row.enabled = enabled
        return row

    async def delete(self, source_id: UUID) -> bool:
        return self.rows.pop(source_id, None) is not None

    async def record_run(
        self,
        source_id: UUID,
        *,
        status: str,
        error: str | None,
        fetched: int,
        inserted: int,
        updated: int,
    ) -> None:
        self.runs.append(
            {
                "source_id": source_id,
                "status": status,
                "error": error,
                "fetched": fetched,
                "inserted": inserted,
                "updated": updated,
            }
        )
        row = self.rows.get(source_id)
        if row is not None:
            row.status = status
            row.last_error = error
            row.fetched_count = fetched
            row.inserted_count = inserted
            row.updated_count = updated
            row.last_fetched_at = datetime.now(UTC)

    async def opportunity_counts(self) -> dict[UUID, int]:
        return dict(self.counts)


def make_source_row(
    *,
    url: str = "https://buyer-portal.example/",
    name: str = "Buyer Portal GmbH",
    record_type: PrivateRecordType = PrivateRecordType.CORPORATE_BUYER_PORTAL,
    cpv_categories: list[str] | None = None,
    cpv_codes: list[str] | None = None,
    bundesland: str | None = None,
    notes: str | None = None,
    enabled: bool = True,
) -> PrivateSource:
    now = datetime.now(UTC)
    return PrivateSource(
        id=uuid4(),
        name=name,
        url=url,
        source_domain=url.split("://", 1)[-1].split("/", 1)[0],
        record_type=record_type,
        cpv_categories=cpv_categories or [],
        cpv_codes=cpv_codes or [],
        bundesland=bundesland,
        notes=notes,
        enabled=enabled,
        status="new",
        last_error=None,
        last_fetched_at=None,
        fetched_count=0,
        inserted_count=0,
        updated_count=0,
        created_by="tester",
        created_at=now,
        updated_at=now,
    )


def make_service(
    *,
    pages: dict[str, PrivateFetchedPage | Exception] | None = None,
    rows: list[PrivateSource] | None = None,
    hits: list[PrivateSearchHit] | None = None,
) -> tuple[
    PrivateProcurementService,
    FakeOpportunityRepository,
    FakeSourceRepository,
    FakeAudit,
    FakeSource,
]:
    repository = FakeOpportunityRepository()
    sources = FakeSourceRepository(rows)
    audit = FakeAudit()
    source = FakeSource(pages or {}, hits)
    service = PrivateProcurementService(
        SimpleNamespace(),
        make_settings(),
        repository=repository,  # type: ignore[arg-type]
        source=source,
        audit=audit,  # type: ignore[arg-type]
        suppliers=SimpleNamespace(),  # type: ignore[arg-type]
        customers=SimpleNamespace(),  # type: ignore[arg-type]
        sources=sources,  # type: ignore[arg-type]
    )
    return service, repository, sources, audit, source


def listing_page(
    url: str, *, links: list[tuple[str, str]], title: str = "Lieferantenportal"
) -> PrivateFetchedPage:
    anchors = "".join(f'<a href="{href}">{text}</a>' for href, text in links)
    body = (
        "Lieferantenportal des Unternehmens. Registrieren Sie sich, um Ausschreibungen "
        "und Bedarfsanfragen einzusehen."
    )
    return page(url, title=title, body=body, html=f"<html><body><p>{body}</p>{anchors}</body></html>")


def rfq_page(
    url: str, *, title: str = "Ausschreibung Reinigung 2026", body: str | None = None
) -> PrivateFetchedPage:
    text = body or (
        "Ausschreibung Reinigungsmittel und Müllsäcke für zwölf Standorte. "
        "Abgabefrist: 15.03.2026. Lieferung an Musterstraße 12, 80331 München. "
        "CPV 19640000."
    )
    return page(url, title=title, body=text)


@pytest.mark.parametrize(
    "url",
    [
        "",
        "   ",
        "127.0.0.1/rfq",
        "http://10.0.0.5/rfq",
        "http://192.168.1.20/rfq",
        "localhost/rfq",
        "ftp://example-buyer.de/rfq",
        "https://user:secret@example-buyer.de/rfq",
        "https://bund.de/ausschreibung",
        "https://ted.europa.eu/notice",
        "https://service.bund.de/vergabe",
    ],
)
def test_validate_source_url_rejects_unsafe_or_public_portal_urls(url: str) -> None:
    with pytest.raises(ValueError):
        validate_private_source_url(url, make_settings())


def test_validate_source_url_normalizes_host_and_path() -> None:
    normalized, domain = validate_private_source_url(
        "Example-Buyer.de/RFQ/?utm_source=mail",
        make_settings(),
    )

    assert normalized == "https://example-buyer.de/RFQ"
    assert domain == "example-buyer.de"


async def test_add_source_persists_tags_and_audits() -> None:
    service, _, sources, audit, _ = make_service()

    created = await service.add_source(
        url="buyer-portal.example",
        record_type="corporate_buyer_portal",
        name="  ",
        cpv_categories=["waste_bags"],
        cpv_codes=["19640000"],
        bundesland="Bayern",
        notes="  RFQ portal  ",
        actor="tester",
    )

    assert created["url"] == "https://buyer-portal.example/"
    assert created["name"] == "buyer-portal.example"
    assert created["record_type"] == "corporate_buyer_portal"
    assert created["cpv_categories"] == ["waste_bags"]
    assert created["cpv_codes"] == ["19640000-4"]
    assert created["bundesland"] == "Bayern"
    assert created["notes"] == "RFQ portal"
    assert created["enabled"] is True
    assert created["status"] == "new"
    assert len(sources.rows) == 1
    assert audit.entries[-1]["event_type"] is AuditEventType.PRIVATE_SOURCE_CREATED

    with pytest.raises(ValueError, match="already exists"):
        await service.add_source(url="https://buyer-portal.example/", actor="tester")


async def test_add_source_rejects_unknown_category() -> None:
    service, _, sources, _, _ = make_service()

    with pytest.raises(ValueError, match="unknown CPV category"):
        await service.add_source(
            url="https://buyer-portal.example/",
            cpv_categories=["not_a_category"],
            actor="tester",
        )
    assert sources.rows == {}


async def test_toggle_and_delete_source() -> None:
    row = make_source_row()
    service, _, sources, audit, _ = make_service(rows=[row])
    sources.counts[row.id] = 3

    disabled = await service.set_source_enabled(row.id, False, actor="tester")
    assert disabled["enabled"] is False
    assert disabled["opportunity_count"] == 3
    assert audit.entries[-1]["event_type"] is AuditEventType.PRIVATE_SOURCE_UPDATED

    deleted = await service.delete_source(row.id, actor="tester")
    assert deleted["deleted"] is True
    assert sources.rows == {}
    assert audit.entries[-1]["event_type"] is AuditEventType.PRIVATE_SOURCE_DELETED

    with pytest.raises(LookupError):
        await service.set_source_enabled(row.id, True, actor="tester")


async def test_fetch_sources_extracts_portal_and_linked_rfq_pages() -> None:
    source_row = make_source_row(url="https://buyer-portal.example/")
    child_url = "https://buyer-portal.example/ausschreibungen/reinigung-2026"
    pages = {
        source_row.url: listing_page(
            source_row.url,
            links=[
                ("/ausschreibungen/reinigung-2026", "Ausschreibung Reinigung 2026"),
                ("/impressum", "Impressum"),
                ("https://other.example/rfq", "Externes RFQ"),
            ],
        ),
        child_url: rfq_page(child_url),
    }
    service, repository, sources, audit, source = make_service(pages=pages, rows=[source_row])

    result = await service.fetch_sources(actor="tester")

    assert result["count"] == 1
    assert result["fetched"] == 2
    assert result["inserted"] == 2
    assert result["updated"] == 0
    assert result["errors"] == []
    assert result["sources"][0]["status"] == "ok"
    assert set(source.fetched) == {source_row.url, child_url}
    assert set(repository.records) == {source_row.url, child_url}

    portal = repository.records[source_row.url]
    assert portal.record_type is PrivateRecordType.CORPORATE_BUYER_PORTAL
    assert portal.company_name == "Buyer Portal GmbH"
    assert portal.private_source_id == source_row.id
    assert portal.raw_metadata["provider"] == "custom-source"

    rfq = repository.records[child_url]
    assert rfq.title == "Ausschreibung Reinigung 2026"
    assert rfq.deadline_date is not None
    assert rfq.postal_code == "80331"
    assert rfq.city == "München"
    assert rfq.bundesland == "Bayern"
    assert "waste_bags" in rfq.cpv_categories
    assert "19640000" in rfq.cpv_codes

    assert sources.runs[-1]["status"] == "ok"
    assert sources.runs[-1]["fetched"] == 2
    assert audit.entries[-1]["event_type"] is AuditEventType.PRIVATE_SOURCES_FETCHED


async def test_fetch_sources_applies_tags_and_bundesland_overrides() -> None:
    source_row = make_source_row(
        url="https://marketplace.example/rfq",
        name="B2B Marktplatz",
        record_type=PrivateRecordType.PRIVATE_RFP,
        cpv_categories=["cleaning_reinigung"],
        cpv_codes=["90910000-9"],
        bundesland="Hamburg",
    )
    body = "Anfrage für Reinigungsdienstleistungen. Frist: 2026-04-01. Standort Hamburg."
    pages = {source_row.url: page(source_row.url, title="RFQ Reinigung", body=body)}
    service, repository, _, _, _ = make_service(pages=pages, rows=[source_row])

    await service.fetch_sources(actor="tester")

    record = repository.records[source_row.url]
    assert record.record_type is PrivateRecordType.PRIVATE_RFP
    assert record.bundesland == "Hamburg"
    assert "cleaning_reinigung" in record.cpv_categories
    assert "90910000-9" in record.cpv_codes
    assert record.private_source_id == source_row.id


async def test_fetch_sources_isolates_robots_blocked_and_unreachable_sources() -> None:
    robots = make_source_row(url="https://blocked-robots.example/", name="Robots")
    forbidden = make_source_row(url="https://forbidden.example/", name="Forbidden")
    unreachable = make_source_row(url="https://offline.example/", name="Offline")
    healthy = make_source_row(url="https://healthy.example/", name="Healthy")
    pages: dict[str, PrivateFetchedPage | Exception] = {
        robots.url: RobotsDeniedError("robots.txt disallows https://blocked-robots.example/"),
        forbidden.url: ScraperHTTPError("portal returned 403", status_code=403),
        unreachable.url: ScraperError("cannot resolve host"),
        healthy.url: rfq_page(healthy.url, title="RFQ Hygiene"),
    }
    service, repository, sources, audit, _ = make_service(
        pages=pages,
        rows=[robots, forbidden, unreachable, healthy],
    )

    result = await service.fetch_sources(actor="tester")

    statuses = {run["source_id"]: run["status"] for run in result["sources"]}
    assert statuses[str(robots.id)] == "robots_denied"
    assert statuses[str(forbidden.id)] == "blocked"
    assert statuses[str(unreachable.id)] == "unreachable"
    assert statuses[str(healthy.id)] == "ok"
    assert result["inserted"] == 1
    assert result["errors"]
    assert sources.rows[robots.id].status == "robots_denied"
    assert sources.rows[forbidden.id].last_error is not None
    assert sources.rows[healthy.id].fetched_count == 1
    assert audit.entries[-1]["event_type"] is AuditEventType.PRIVATE_SOURCES_FETCHED
    assert len(repository.records) == 1


async def test_fetch_sources_marks_partial_when_a_child_page_fails() -> None:
    source_row = make_source_row(url="https://buyer-portal.example/")
    child_url = "https://buyer-portal.example/rfq/one"
    pages: dict[str, PrivateFetchedPage | Exception] = {
        source_row.url: listing_page(
            source_row.url,
            links=[("/rfq/one", "RFQ Verpackungen")],
        ),
        child_url: ScraperHTTPError("portal returned 429", status_code=429),
    }
    service, repository, sources, _, _ = make_service(pages=pages, rows=[source_row])

    result = await service.fetch_sources(actor="tester")

    assert result["sources"][0]["status"] == "partial"
    assert result["fetched"] == 1
    assert result["errors"]
    assert set(repository.records) == {source_row.url}
    assert sources.runs[-1]["status"] == "partial"


async def test_fetch_sources_skips_disabled_rows() -> None:
    enabled = make_source_row(url="https://enabled.example/")
    disabled = make_source_row(url="https://disabled.example/", enabled=False)
    pages = {
        enabled.url: rfq_page(enabled.url, title="RFQ aktiv"),
        disabled.url: rfq_page(disabled.url, title="RFQ inaktiv"),
    }
    service, _, _, _, source = make_service(pages=pages, rows=[enabled, disabled])

    result = await service.fetch_sources(actor="tester")

    assert result["count"] == 1
    assert source.fetched == [enabled.url]


async def test_fetch_sources_limits_to_requested_ids() -> None:
    first = make_source_row(url="https://first.example/")
    second = make_source_row(url="https://second.example/")
    pages = {
        first.url: rfq_page(first.url, title="RFQ first"),
        second.url: rfq_page(second.url, title="RFQ second"),
    }
    service, _, _, _, source = make_service(pages=pages, rows=[first, second])

    result = await service.fetch_sources(source_ids=[second.id], actor="tester")

    assert result["count"] == 1
    assert source.fetched == [second.url]


async def test_discover_includes_custom_sources() -> None:
    source_row = make_source_row(url="https://buyer-portal.example/")
    hit_url = "https://search-result.example/einkauf"
    hits = [
        PrivateSearchHit(
            url=hit_url,
            title="Hygiene Ausschreibung",
            snippet="RFQ",
            query="test",
            record_type=PrivateRecordType.PRIVATE_RFP,
            category_slug="waste_bags",
        )
    ]
    pages = {
        hit_url: rfq_page(hit_url, title="Hygiene Ausschreibung"),
        source_row.url: rfq_page(source_row.url, title="RFQ aus Portal"),
    }
    service, repository, _, audit, _ = make_service(
        pages=pages,
        rows=[source_row],
        hits=hits,
    )

    result = await service.discover(cpv_categories=["waste_bags"], actor="tester")

    assert result["sources"] is not None
    assert result["sources"]["count"] == 1
    assert result["stored"] == 2
    assert result["inserted"] == 2
    assert set(repository.records) == {hit_url, source_row.url}
    assert [entry["event_type"] for entry in audit.entries] == [
        AuditEventType.PRIVATE_SOURCES_FETCHED,
        AuditEventType.PRIVATE_DISCOVERY_RUN,
    ]


async def test_discover_can_skip_custom_sources() -> None:
    source_row = make_source_row(url="https://buyer-portal.example/")
    service, _, _, _, source = make_service(
        pages={source_row.url: rfq_page(source_row.url, title="RFQ")},
        rows=[source_row],
    )

    result = await service.discover(
        cpv_categories=["waste_bags"],
        include_sources=False,
        actor="tester",
    )

    assert result["sources"] is None
    assert source.fetched == []
