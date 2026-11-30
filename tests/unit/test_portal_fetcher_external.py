"""External document-page discovery and resilient on-demand portal fetching."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any
from uuid import uuid4

from src.config import Settings
from src.models.enums import DocumentAccessStatus, DocumentGroup
from src.scrapers.base_scraper import (
    RobotsDeniedError,
    ScrapedArtifact,
    ScrapedPage,
    ScraperHTTPError,
)
from src.services.portal_documents import extract_external_document_pages
from src.services.portal_fetcher import PortalDocumentFetcher


def make_settings() -> Settings:
    return Settings(
        _env_file=None,
        database_url=None,
        scraper_max_attachments=10,
        scraper_request_delay_seconds=0,
        scraper_max_retries=0,
    )


def make_page(url: str, text: str, *, status_code: int = 200, final_url: str | None = None) -> ScrapedPage:
    return ScrapedPage(
        url=url,
        final_url=final_url or url,
        status_code=status_code,
        text=text,
        content=text.encode(),
        content_type="text/html",
        user_agent="YasminaTest/1.0",
    )


def make_tender(*, documents_url: str | None = None) -> SimpleNamespace:
    tender = SimpleNamespace(
        source_reference="https://portal.example/notice/1",
        documents_url=documents_url,
        metadata={"portal_code": "PORTAL", "portal": "portal"},
        tender_number="T-2026-001",
        publication_date=None,
        published_at=None,
        questions_deadline_at=None,
        submission_deadline=None,
        bid_opening_at=None,
        contract_start_at=None,
        contract_end_at=None,
    )
    return SimpleNamespace(
        tender=tender,
        document_access_status=None,
        document_access_reason=None,
        documents=(),
    )


class FakeScraper:
    def __init__(
        self,
        pages: dict[str, Any],
        artifacts: dict[str, bytes] | None = None,
    ) -> None:
        self.pages = pages
        self.artifacts = artifacts or {}
        self.fetched: list[str] = []

    async def fetch(self, url: str, **kwargs: Any) -> ScrapedPage:
        self.fetched.append(url)
        result = self.pages.get(url)
        if isinstance(result, Exception):
            raise result
        if result is None:
            raise ScraperHTTPError(f"HTTP 404 for {url}", status_code=404)
        return result

    async def download_attachment(self, url: str, **kwargs: Any) -> ScrapedArtifact:
        self.fetched.append(url)
        return ScrapedArtifact(
            url=url,
            filename=str(kwargs.get("filename") or "document.pdf"),
            content_type="application/pdf",
            content=self.artifacts.get(url, b"%PDF-1.7"),
            object_name="portal/attachment",
        )


class FakeTenderRepository:
    def __init__(self, stored: SimpleNamespace) -> None:
        self.stored = stored
        self.updated: dict[str, Any] | None = None

    async def get(self, tender_id: Any) -> SimpleNamespace:
        return self.stored

    async def update_tender_fields(self, tender_id: Any, values: dict[str, Any]) -> SimpleNamespace:
        self.updated = values
        return self.stored


class FakeIngestor:
    def __init__(self) -> None:
        self.filenames: list[str] = []

    async def ingest(self, **kwargs: Any) -> list[SimpleNamespace]:
        self.filenames.append(str(kwargs["filename"]))
        return [
            SimpleNamespace(
                filename=kwargs["filename"],
                extracted_text=None,
                document_group=kwargs.get("document_group", DocumentGroup.FURTHER_DOCUMENTS),
            )
        ]


class FakeAudit:
    def __init__(self) -> None:
        self.entries: list[dict[str, Any]] = []

    async def append(self, **kwargs: Any) -> None:
        self.entries.append(kwargs)


def make_fetcher(
    stored: SimpleNamespace,
    scraper: FakeScraper,
) -> tuple[PortalDocumentFetcher, FakeTenderRepository, FakeIngestor, FakeAudit]:
    fetcher = PortalDocumentFetcher(
        None,  # type: ignore[arg-type]
        make_settings(),
        None,  # type: ignore[arg-type]
        None,  # type: ignore[arg-type]
        fetcher=scraper,  # type: ignore[arg-type]
    )
    repository = FakeTenderRepository(stored)
    ingestor = FakeIngestor()
    audit = FakeAudit()
    fetcher.tender_repository = repository  # type: ignore[assignment]
    fetcher.ingestor = ingestor  # type: ignore[assignment]
    fetcher.audit = audit  # type: ignore[assignment]
    return fetcher, repository, ingestor, audit


def test_external_page_discovery_excludes_same_host_files_and_logins() -> None:
    html = """
    <html><body>
      <a href="/documents/1">Vergabeunterlagen</a>
      <a href="https://buyer.example/procurement/77">Ausschreibung ansehen</a>
      <a href="https://buyer.example/files/plan.pdf">Plan als PDF</a>
      <a href="https://buyer.example/login">Anmelden</a>
      <a href="https://other.example/impressum">Impressum</a>
    </body></html>
    """
    pages = extract_external_document_pages(html, "https://portal.example/notice/1")
    assert pages == ["https://buyer.example/procurement/77"]


async def test_follows_external_buyer_page_and_ingests_zip_and_pdf() -> None:
    notice = make_page(
        "https://portal.example/notice/1",
        """
        <html><body>
          <h1>Hygienepapier</h1>
          <a href="https://buyer.example/procurement/77">Ausschreibung ansehen</a>
        </body></html>
        """,
    )
    external = make_page(
        "https://buyer.example/procurement/77",
        """
        <html><body>
          <a href="/files/Gesamtpaket.zip">Gesamtpaket</a>
          <a href="/files/Bekanntmachung.pdf">Bekanntmachung</a>
        </body></html>
        """,
    )
    stored = make_tender()
    scraper = FakeScraper(
        {notice.url: notice, external.url: external},
        artifacts={
            "https://buyer.example/files/Gesamtpaket.zip": b"PK\x03\x04zip",
            "https://buyer.example/files/Bekanntmachung.pdf": b"%PDF-1.7 notice",
        },
    )
    fetcher, repository, ingestor, audit = make_fetcher(stored, scraper)

    result = await fetcher.fetch(uuid4(), actor="tester")

    assert external.url in scraper.fetched
    assert set(ingestor.filenames) == {"Gesamtpaket.zip", "Bekanntmachung.pdf"}
    assert result.documents_fetched == 2
    assert result.login_required is False
    assert repository.updated is not None
    assert repository.updated["document_access_status"] is DocumentAccessStatus.DOWNLOADED
    assert audit.entries[-1]["payload"]["documents_fetched"] == 2


async def test_login_walled_external_page_keeps_documents_url_and_marks_login_required() -> None:
    notice = make_page(
        "https://portal.example/notice/1",
        '<html><body><a href="https://buyer.example/procurement/77">Ausschreibung</a></body></html>',
    )
    gate = make_page(
        "https://buyer.example/procurement/77",
        '<html><body><form><input type="password" name="pw"></form>Bitte anmelden</body></html>',
    )
    stored = make_tender(documents_url="https://buyer.example/procurement/77")
    scraper = FakeScraper({notice.url: notice, gate.url: gate})
    fetcher, repository, _, _ = make_fetcher(stored, scraper)

    result = await fetcher.fetch(uuid4(), actor="tester")

    assert result.login_required is True
    assert repository.updated is not None
    assert repository.updated["documents_url"] == "https://buyer.example/procurement/77"
    assert repository.updated["document_access_status"] is DocumentAccessStatus.PORTAL_LOGIN_REQUIRED
    assert "login" in (result.document_access_reason or "").casefold()


async def test_missing_external_documents_page_records_error_and_keeps_url() -> None:
    notice = make_page("https://portal.example/notice/1", "<html><body>public notice</body></html>")
    stored = make_tender(documents_url="https://portal.example/documents/missing")
    scraper = FakeScraper(
        {
            notice.url: notice,
            "https://portal.example/documents/missing": ScraperHTTPError("HTTP 404", status_code=404),
        }
    )
    fetcher, repository, _, _ = make_fetcher(stored, scraper)

    result = await fetcher.fetch(uuid4(), actor="tester")

    assert result.documents_fetched == 0
    assert repository.updated is not None
    assert repository.updated["documents_url"] == "https://portal.example/documents/missing"
    assert repository.updated["document_access_status"] is DocumentAccessStatus.ERROR
    assert "404" in (result.document_access_reason or "")


async def test_robots_denied_notice_keeps_url_and_persists_error_reason() -> None:
    stored = make_tender(documents_url="https://portal.example/documents/1")
    scraper = FakeScraper(
        {"https://portal.example/notice/1": RobotsDeniedError("robots.txt disallows /notice/1")}
    )
    fetcher, repository, _, _ = make_fetcher(stored, scraper)

    result = await fetcher.fetch(uuid4(), actor="tester")

    assert repository.updated is not None
    assert repository.updated["documents_url"] == "https://portal.example/documents/1"
    assert repository.updated["document_access_status"] is DocumentAccessStatus.ERROR
    assert "robots" in (result.document_access_reason or "").casefold()
