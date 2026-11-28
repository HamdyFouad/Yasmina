"""OeffentlicheVergabe BKMS notice, document and timeline extraction."""

from __future__ import annotations

import json
from types import SimpleNamespace
from uuid import uuid4

import httpx

from src.config import Settings
from src.models.enums import DocumentGroup
from src.services.portal_fetcher import (
    OeffentlicheVergabeAdapter,
    _is_oeffentlichevergabe_url,
    _ov_notice_id,
    _ov_ocds_payload,
)

NOTICE_ID = "0a47b14f-9a6d-416d-8142-600bed302d05"
SOURCE_URL = f"https://oeffentlichevergabe.de/ui/de/search/details?noticeId={NOTICE_ID}"

EFORMS = """<?xml version="1.0" encoding="UTF-8"?>
<ContractNotice xmlns="urn:oasis:names:specification:ubl:schema:xsd:ContractNotice-2"
  xmlns:cac="urn:oasis:names:specification:ubl:schema:xsd:CommonAggregateComponents-2"
  xmlns:cbc="urn:oasis:names:specification:ubl:schema:xsd:CommonBasicComponents-2">
  <cbc:IssueDate>2026-11-17+01:00</cbc:IssueDate>
  <cbc:IssueTime>03:08:17+01:00</cbc:IssueTime>
  <cac:TenderingTerms>
    <cac:CallForTendersDocumentReference>
      <cbc:ID>DOC-1</cbc:ID>
    </cac:CallForTendersDocumentReference>
    <cac:TenderingProcess>
      <cbc:AccessToolsURI>https://portal.example/documents</cbc:AccessToolsURI>
      <cac:TenderSubmissionDeadlinePeriod>
        <cbc:EndDate>2026-12-21+01:00</cbc:EndDate>
        <cbc:EndTime>10:00:00+01:00</cbc:EndTime>
      </cac:TenderSubmissionDeadlinePeriod>
      <cac:AdditionalInformationRequestPeriod>
        <cbc:EndDate>2026-12-14+01:00</cbc:EndDate>
        <cbc:EndTime>23:59:59+01:00</cbc:EndTime>
      </cac:AdditionalInformationRequestPeriod>
    </cac:TenderingProcess>
  </cac:TenderingTerms>
  <cac:ProcurementProject>
    <cac:PlannedPeriod>
      <cbc:StartDate>2027-03-01+01:00</cbc:StartDate>
      <cbc:EndDate>2029-02-28+01:00</cbc:EndDate>
    </cac:PlannedPeriod>
  </cac:ProcurementProject>
</ContractNotice>
"""

OCDS = {
    "publishedDate": "2026-11-17T03:08:17Z",
    "releases": [
        {
            "date": "2026-11-17T03:08:17Z",
            "tender": {
                "documents": [{"url": "https://portal.example/documents"}],
                "lots": [
                    {
                        "contractPeriod": {
                            "startDate": "2027-03-01T00:00:00+01:00",
                            "endDate": "2029-02-28T00:00:00+01:00",
                        }
                    }
                ],
            },
        }
    ],
}


def test_ov_detection_and_notice_id() -> None:
    assert _is_oeffentlichevergabe_url(SOURCE_URL)
    assert not _is_oeffentlichevergabe_url("https://example.test/notice")
    stored = SimpleNamespace(
        tender=SimpleNamespace(
            metadata={"portal_id": NOTICE_ID},
            tender_number=f"OV-{NOTICE_ID}",
        )
    )
    assert _ov_notice_id(stored, SOURCE_URL) == NOTICE_ID


def test_ocds_payload_extracts_documents_and_contract_period() -> None:
    timeline, documents_url = _ov_ocds_payload(OCDS)
    assert documents_url == "https://portal.example/documents"
    assert timeline["published_at"].isoformat() == "2026-11-17T03:08:17+00:00"
    assert timeline["contract_start_at"].isoformat() == "2027-02-28T23:00:00+00:00"
    assert timeline["contract_end_at"].isoformat() == "2029-02-27T23:00:00+00:00"


async def test_adapter_extracts_documents_url_timeline_and_public_files() -> None:
    class FakeIngestor:
        def __init__(self) -> None:
            self.calls: list[dict[str, object]] = []

        async def ingest(self, **kwargs: object) -> list[SimpleNamespace]:
            self.calls.append(kwargs)
            return [SimpleNamespace(extracted_text=None)]

    class FakeStorage:
        async def put_bytes(self, object_name: str, data: bytes, content_type: str) -> str:
            return object_name

    class FakeOwner:
        def __init__(self) -> None:
            self.settings = Settings(
                _env_file=None,
                database_url=None,
                scraper_request_delay_seconds=0,
                scraper_max_retries=0,
            )
            self.storage = FakeStorage()
            self.ingestor = FakeIngestor()
            self.persisted: dict[str, object] | None = None

        @staticmethod
        def _timeline_values(stored: object) -> dict[str, None]:
            return {
                "published_at": None,
                "questions_deadline_at": None,
                "submission_deadline": None,
                "bid_opening_at": None,
                "contract_start_at": None,
                "contract_end_at": None,
            }

        async def _persist_result(
            self,
            tender_id: object,
            stored: object,
            **kwargs: object,
        ) -> SimpleNamespace:
            self.persisted = kwargs
            return SimpleNamespace(
                documents_url=kwargs["documents_url"],
                documents_fetched=len(kwargs["fetched_rows"]),  # type: ignore[arg-type]
                errors=kwargs["errors"],
            )

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/robots.txt"):
            return httpx.Response(404)
        if request.url.path == f"/api/notices/{NOTICE_ID}":
            fmt = request.url.params.get("format")
            if fmt == "eforms":
                return httpx.Response(200, headers={"content-type": "application/xml"}, text=EFORMS)
            if fmt == "ocds":
                return httpx.Response(
                    200,
                    headers={"content-type": "application/json"},
                    text=json.dumps(OCDS),
                )
            if fmt == "pdf":
                return httpx.Response(
                    200,
                    headers={
                        "content-type": "application/pdf",
                        "content-disposition": 'attachment; filename="notice.pdf"',
                    },
                    content=b"%PDF-1.7 notice",
                )
            return httpx.Response(404)
        if request.url.path == "/documents":
            return httpx.Response(
                200,
                headers={"content-type": "text/html"},
                text='<a href="/files/Leistungsverzeichnis.pdf">Leistungsverzeichnis</a>',
            )
        if request.url.path == "/files/Leistungsverzeichnis.pdf":
            return httpx.Response(
                200,
                headers={
                    "content-type": "application/pdf",
                    "content-disposition": 'attachment; filename="Leistungsverzeichnis.pdf"',
                },
                content=b"%PDF-1.7 spec",
            )
        return httpx.Response(404)

    owner = FakeOwner()
    tender = SimpleNamespace(
        id=uuid4(),
        metadata={"portal_code": "OV"},
        source_reference=SOURCE_URL,
        documents_url=None,
        publication_date=None,
        documents=[],
    )
    stored = SimpleNamespace(tender=tender, documents=[])
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        adapter = OeffentlicheVergabeAdapter(
            owner,  # type: ignore[arg-type]
            stored,  # type: ignore[arg-type]
            SOURCE_URL,
            client=client,
            actor="test",
        )
        result = await adapter.fetch()

    assert owner.persisted is not None
    assert owner.persisted["documents_url"] == "https://portal.example/documents"
    timeline = owner.persisted["timeline"]
    assert isinstance(timeline, dict)
    assert timeline["questions_deadline_at"].isoformat() == "2026-12-14T22:59:59+00:00"
    assert timeline["submission_deadline"].isoformat() == "2026-12-21T09:00:00+00:00"
    assert timeline["contract_start_at"].isoformat() == "2027-02-28T23:00:00+00:00"
    assert timeline["contract_end_at"].isoformat() == "2029-02-27T23:00:00+00:00"

    assert [call["filename"] for call in owner.ingestor.calls] == [
        f"Bekanntmachung-{NOTICE_ID}.pdf",
        "Leistungsverzeichnis.pdf",
    ]
    assert owner.ingestor.calls[0]["document_group"] is DocumentGroup.ANNOUNCEMENT
    assert owner.ingestor.calls[1]["document_group"] is DocumentGroup.FURTHER_DOCUMENTS
    assert result.documents_fetched == 2
