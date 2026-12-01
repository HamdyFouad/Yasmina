"""Hamburg eVergabe subproject discovery and public attachment harvesting."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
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
from src.services.hamburg_evergabe import (
    canonical_hamburg_details_url,
    collect_public_attachments,
    contract_notice_url,
    details_api_url,
    extract_antiforgery_token,
    is_hamburg_evergabe_url,
    parse_hamburg_subproject,
)
from src.services.portal_fetcher import HamburgEvergabeAdapter, PortalDocumentFetcher

SUBPROJECT_ID = "08de713c-1651-4faa-97d2-4a645da19f64"
DETAILS_URL = (
    "https://fbhh-evergabe.web.hamburg.de/evergabe.bieter/eva/supplierportal/fhh/"
    f"subproject/{SUBPROJECT_ID}/details"
)
API_URL = (
    "https://fbhh-evergabe.web.hamburg.de/evergabe.bieter/api/supplier/subproject/"
    f"{SUBPROJECT_ID}/details/fhh"
)
DEEPLINK_URL = (
    "https://fbhh-evergabe.web.hamburg.de/evergabe.bieter/api/supplier/external/"
    f"deeplink/subproject/{SUBPROJECT_ID}"
)
CONTRACT_NOTICE = (
    "https://fbhh-evergabe.web.hamburg.de/evergabe.bieter/api/supplier/subproject/"
    f"{SUBPROJECT_ID}/attachment/contractnotice"
)
SAMPLE_TOKEN = "token-value:signature-value"
DETAILS_HTML = f"""
<!DOCTYPE html><html><head><title>eVergabe</title></head><body>
<app>loading</app>
<script>
  var auth_token = '{SAMPLE_TOKEN}';
  var baseAppPath = '/evergabe.bieter';
</script></body></html>
"""


def payload(*, publication: bool = True, tender_document: bool = True) -> dict[str, Any]:
    project_attachments: dict[str, Any] = {
        "publication": [],
        "tenderDocuments": [],
        "attachmentToSpecificationOfServices": [],
        "furtherDocuments": [
            {
                "fileName": "02.01_Fabrikatsabfrage.xlsx",
                "fileId": "xlsx-file-id",
                "fileSize": 25328,
                "isNDARequired": False,
                "children": [],
            },
            {
                "fileName": "HHSH Anlagen.zip",
                "fileId": "external-file-id",
                "fileSize": 601,
                "externalLink": "https://sbhcloud4.hamburg.de/s/Ci99akMWBnFPc6c",
                "isExternalLink": True,
                "children": [],
            },
        ],
        "openingLog": [],
        "messages": [],
        "formsAndAttachments": None,
    }
    if publication:
        project_attachments["publication"] = [
            {
                "fileName": "Core.ContractNoticeFileName",
                "fileId": "notice-file-id",
                "fileSize": 239523,
                "isNDARequired": False,
                "children": [],
            }
        ]
    if tender_document:
        project_attachments["tenderDocuments"] = [
            {
                "fileName": "Vergabeunterlagen.pdf",
                "fileId": "tender-file-id",
                "fileSize": 34178111,
                "isNDARequired": False,
                "children": [],
            }
        ]
    return {
        "projectInfo": {"projectNumber": "SBH VOB OV 512-26 IE", "title": "Zubaumaßnahme"},
        "projectAttachments": project_attachments,
        "supplierOffers": [],
        "supplierSubProjectPhases": [],
    }


def make_page(url: str, text: str, *, status_code: int = 200) -> ScrapedPage:
    return ScrapedPage(
        url=url,
        final_url=url,
        status_code=status_code,
        text=text,
        content=text.encode(),
        content_type="text/html",
        user_agent="YasminaTest/1.0",
    )


class FakeJsonResponse:
    def __init__(self, payload: object) -> None:
        self._payload = payload

    def json(self) -> object:
        return self._payload


class FakeEvaScraper:
    def __init__(
        self,
        *,
        pages: dict[str, Any] | None = None,
        api_payload: object | None = None,
        api_error: Exception | None = None,
        artifacts: dict[str, bytes] | None = None,
        headers_seen: dict[str, str] | None = None,
    ) -> None:
        self.pages = pages or {DETAILS_URL: make_page(DETAILS_URL, DETAILS_HTML)}
        self.api_payload = api_payload
        self.api_error = api_error
        self.artifacts = artifacts or {}
        self.headers_seen = headers_seen if headers_seen is not None else {}
        self.fetched: list[str] = []
        self.downloaded: list[str] = []

    async def fetch(self, url: str, **kwargs: Any) -> ScrapedPage:
        self.fetched.append(url)
        result = self.pages.get(url)
        if isinstance(result, Exception):
            raise result
        if result is None:
            raise ScraperHTTPError(f"HTTP 404 for {url}", status_code=404)
        return result

    async def fetch_response(self, url: str, *, headers: dict[str, str] | None = None) -> FakeJsonResponse:
        self.fetched.append(url)
        self.headers_seen.update(headers or {})
        if self.api_error is not None:
            raise self.api_error
        return FakeJsonResponse(self.api_payload)

    async def download_attachment(self, url: str, **kwargs: Any) -> ScrapedArtifact:
        self.downloaded.append(url)
        filename = str(kwargs.get("filename") or "document.pdf")
        data = self.artifacts.get(url, b"%PDF-1.7 attachment")
        return ScrapedArtifact(
            url=url,
            filename=filename,
            content_type="application/pdf",
            content=data,
            object_name="evergabe/attachment",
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
        self.ingested: list[dict[str, Any]] = []

    async def ingest(self, **kwargs: Any) -> list[SimpleNamespace]:
        self.ingested.append(kwargs)
        return [
            SimpleNamespace(
                filename=kwargs["filename"],
                extracted_text=None,
                document_group=kwargs.get("document_group"),
            )
        ]


class FakeAudit:
    def __init__(self) -> None:
        self.entries: list[dict[str, Any]] = []

    async def append(self, **kwargs: Any) -> None:
        self.entries.append(kwargs)


def make_stored(
    *,
    documents_url: str | None = None,
    deadline: datetime | None = None,
) -> SimpleNamespace:
    tender = SimpleNamespace(
        id=uuid4(),
        tender_number="SBH VOB OV 512-26 IE",
        documents_url=documents_url,
        publication_date=None,
        published_at=None,
        questions_deadline_at=None,
        submission_deadline=deadline,
        bid_opening_at=None,
        contract_start_at=None,
        contract_end_at=None,
        metadata={"portal_code": "EVERGABE", "portal": "Hamburg eVergabe"},
    )
    return SimpleNamespace(tender=tender, document_access_status=None, document_access_reason=None)


def make_adapter(
    scraper: FakeEvaScraper,
    *,
    documents_url: str | None = None,
    portal_url: str = DETAILS_URL,
    deadline: datetime | None = None,
) -> tuple[
    HamburgEvergabeAdapter,
    FakeTenderRepository,
    FakeIngestor,
    FakeAudit,
    SimpleNamespace,
]:
    settings = Settings(
        _env_file=None,
        database_url=None,
        scraper_max_attachments=10,
        scraper_request_delay_seconds=0,
        scraper_max_retries=0,
    )
    owner = PortalDocumentFetcher(
        None,  # type: ignore[arg-type]
        settings,
        None,  # type: ignore[arg-type]
        None,  # type: ignore[arg-type]
        fetcher=scraper,  # type: ignore[arg-type]
    )
    stored = make_stored(documents_url=documents_url, deadline=deadline)
    repository = FakeTenderRepository(stored)
    ingestor = FakeIngestor()
    audit = FakeAudit()
    owner.tender_repository = repository  # type: ignore[assignment]
    owner.ingestor = ingestor  # type: ignore[assignment]
    owner.audit = audit  # type: ignore[assignment]
    adapter = HamburgEvergabeAdapter(
        owner,
        stored,
        portal_url,
        actor="tester",
        scraper=scraper,  # type: ignore[arg-type]
    )
    return adapter, repository, ingestor, audit, stored


def test_detects_hamburg_evergabe_details_urls() -> None:
    assert is_hamburg_evergabe_url(DETAILS_URL) is True
    assert is_hamburg_evergabe_url(
        "https://fbhh-evergabe.web.hamburg.de/evergabe.bieter/eva/supplierportal/fhh/"
        f"subproject/{SUBPROJECT_ID}"
    )
    assert is_hamburg_evergabe_url(DEEPLINK_URL) is True
    assert is_hamburg_evergabe_url("https://example.com/evergabe/details") is False
    assert parse_hamburg_subproject(DETAILS_URL) == ("fhh", SUBPROJECT_ID)
    assert parse_hamburg_subproject(DEEPLINK_URL) == ("fhh", SUBPROJECT_ID)
    assert parse_hamburg_subproject("https://example.com/details") is None
    assert details_api_url(DETAILS_URL, "fhh", SUBPROJECT_ID) == API_URL
    assert canonical_hamburg_details_url(DEEPLINK_URL) == DETAILS_URL
    assert canonical_hamburg_details_url(DETAILS_URL) == DETAILS_URL


def test_extracts_the_antiforgery_token_and_public_attachments() -> None:
    assert extract_antiforgery_token(DETAILS_HTML) == SAMPLE_TOKEN
    attachments = collect_public_attachments(
        payload(),
        page_url=DETAILS_URL,
        identifier=SUBPROJECT_ID,
        reference="SBH VOB OV 512-26 IE",
    )
    by_name = {item.filename: item for item in attachments}
    assert set(by_name) == {
        "Bekanntmachung-SBH VOB OV 512-26 IE.pdf",
        "Vergabeunterlagen.pdf",
        "02.01_Fabrikatsabfrage.xlsx",
        "HHSH Anlagen.zip",
    }
    notice = by_name["Bekanntmachung-SBH VOB OV 512-26 IE.pdf"]
    assert notice.url == CONTRACT_NOTICE
    assert notice.document_group is DocumentGroup.ANNOUNCEMENT
    assert by_name["Vergabeunterlagen.pdf"].document_group is DocumentGroup.FURTHER_DOCUMENTS
    external = by_name["HHSH Anlagen.zip"]
    assert external.external is True
    assert external.url == "https://sbhcloud4.hamburg.de/s/Ci99akMWBnFPc6c"


def test_nda_only_attachments_are_never_downloaded() -> None:
    data = payload()
    data["projectAttachments"]["furtherDocuments"][0]["isNDARequired"] = True
    attachments = collect_public_attachments(
        data,
        page_url=DETAILS_URL,
        identifier=SUBPROJECT_ID,
        reference="REF",
    )
    assert any(item.requires_nda for item in attachments)


async def test_public_subproject_downloads_notice_tender_and_further_documents() -> None:
    scraper = FakeEvaScraper(api_payload=payload())
    adapter, repository, ingestor, audit, stored = make_adapter(scraper)

    result = await adapter.fetch()

    assert scraper.headers_seen["__RequestVerificationToken"] == SAMPLE_TOKEN
    assert API_URL in scraper.fetched
    assert CONTRACT_NOTICE in scraper.downloaded
    assert (
        "https://fbhh-evergabe.web.hamburg.de/evergabe.bieter/api/supplier/subproject/"
        f"{SUBPROJECT_ID}/attachment/tender-file-id" in scraper.downloaded
    )
    names = [call["filename"] for call in ingestor.ingested]
    assert "Bekanntmachung-SBH VOB OV 512-26 IE.pdf" in names
    assert "Vergabeunterlagen.pdf" in names
    groups = {call["filename"]: call["document_group"] for call in ingestor.ingested}
    assert groups["Bekanntmachung-SBH VOB OV 512-26 IE.pdf"] is DocumentGroup.ANNOUNCEMENT
    assert groups["Vergabeunterlagen.pdf"] is DocumentGroup.FURTHER_DOCUMENTS
    assert result.login_required is False
    assert repository.updated is not None
    assert repository.updated["documents_url"] == DETAILS_URL
    assert repository.updated["document_access_status"] is DocumentAccessStatus.DOWNLOADED
    assert audit.entries[-1]["event_type"].value == "TENDER_DOCUMENTS_FETCHED"


async def test_deeplink_portal_url_is_resolved_to_the_public_details_page() -> None:
    scraper = FakeEvaScraper(api_payload=payload())
    adapter, repository, ingestor, _, _ = make_adapter(scraper, portal_url=DEEPLINK_URL)

    result = await adapter.fetch()

    assert DETAILS_URL in scraper.fetched
    assert DEEPLINK_URL not in scraper.fetched
    assert result.documents_fetched > 0
    assert repository.updated is not None
    assert repository.updated["documents_url"] == DETAILS_URL
    assert repository.updated["document_access_status"] is DocumentAccessStatus.DOWNLOADED
    assert ingestor.ingested


async def test_login_walled_subproject_keeps_documents_url_and_marks_login_required() -> None:
    login_page = make_page(
        DETAILS_URL,
        '<html><body><form><input type="password" name="pw"></form>Bitte anmelden</body></html>',
    )
    scraper = FakeEvaScraper(pages={DETAILS_URL: login_page})
    adapter, repository, _, _, _ = make_adapter(scraper, documents_url=DETAILS_URL)

    result = await adapter.fetch()

    assert result.login_required is True
    assert scraper.api_payload is None
    assert repository.updated is not None
    assert repository.updated["documents_url"] == DETAILS_URL
    assert repository.updated["document_access_status"] is DocumentAccessStatus.PORTAL_LOGIN_REQUIRED
    assert "login" in (result.document_access_reason or "").casefold()


async def test_public_page_without_files_reports_no_attachments() -> None:
    empty = payload(publication=False, tender_document=False)
    empty["projectAttachments"]["furtherDocuments"] = []
    scraper = FakeEvaScraper(api_payload=empty)
    adapter, repository, ingestor, _, _ = make_adapter(scraper)

    result = await adapter.fetch()

    assert result.documents_fetched == 0
    assert ingestor.ingested == []
    assert repository.updated is not None
    assert repository.updated["document_access_status"] is DocumentAccessStatus.NO_ATTACHMENTS
    assert result.document_access_reason is None


async def test_json_api_401_is_reported_as_login_required() -> None:
    scraper = FakeEvaScraper(
        api_error=ScraperHTTPError("unauthorized", status_code=401),
    )
    adapter, repository, _, _, _ = make_adapter(scraper, documents_url=DETAILS_URL)

    result = await adapter.fetch()

    assert result.login_required is True
    assert repository.updated is not None
    assert repository.updated["document_access_status"] is DocumentAccessStatus.PORTAL_LOGIN_REQUIRED


async def test_login_required_after_deadline_explains_manual_upload() -> None:
    scraper = FakeEvaScraper(
        api_error=ScraperHTTPError("unauthorized", status_code=401),
    )
    adapter, repository, _, _, _ = make_adapter(
        scraper,
        documents_url=DETAILS_URL,
        deadline=datetime.now(UTC) - timedelta(hours=2),
    )

    result = await adapter.fetch()

    assert result.login_required is True
    assert repository.updated is not None
    assert repository.updated["document_access_status"] is DocumentAccessStatus.PORTAL_LOGIN_REQUIRED
    assert "after the submission deadline" in (result.document_access_reason or "")
    assert "Europe/Berlin" in (result.document_access_reason or "")
    assert "upload them here manually" in (result.document_access_reason or "")


async def test_robots_denied_details_page_reports_error_and_keeps_url() -> None:
    scraper = FakeEvaScraper(pages={DETAILS_URL: RobotsDeniedError("robots.txt disallows /details")})
    adapter, repository, _, _, _ = make_adapter(scraper, documents_url=DETAILS_URL)

    result = await adapter.fetch()

    assert result.login_required is False
    assert repository.updated is not None
    assert repository.updated["documents_url"] == DETAILS_URL
    assert repository.updated["document_access_status"] is DocumentAccessStatus.ERROR
    assert "robots" in (result.document_access_reason or "").casefold()


def test_contract_notice_url_is_derived_from_the_details_url() -> None:
    assert contract_notice_url(DETAILS_URL, SUBPROJECT_ID) == CONTRACT_NOTICE
