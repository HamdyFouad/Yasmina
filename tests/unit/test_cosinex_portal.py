"""Cosinex VMPSatellite tab, Wicket-link and response-header helpers."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import httpx

from src.config import Settings
from src.models.enums import DocumentGroup
from src.services.portal_fetcher import (
    CosinexVmpSatelliteAdapter,
    _cosinex_header_filename,
    _cosinex_tab_url,
    _CosinexLink,
    _extract_cosinex_links,
    _is_cosinex_url,
    _is_zip_download,
)

BASE = "https://www.vmp-rheinland.de/VMPSatellite/public/company/project/CXPTY6DDG2C/de"


def test_detects_only_vmpsatellite_project_urls() -> None:
    assert _is_cosinex_url(f"{BASE}/overview?0")
    assert _is_cosinex_url(f"{BASE}/documents")
    assert not _is_cosinex_url("https://www.evergabe.nrw.de/VMPCenter/public/company/projectForwarding.do")


def test_follows_vergabeunterlagen_tab_and_strips_jsessionid() -> None:
    html = """
    <html><body>
      <a href="./overview;jsessionid=ABC">Übersicht</a>
      <a href="./documents;jsessionid=ABC">Vergabeunterlagen</a>
    </body></html>
    """
    assert _cosinex_tab_url(html, f"{BASE}/overview?0") == f"{BASE}/documents"


def test_extracts_direct_and_wicket_downloads_without_extension_filtering() -> None:
    html = """
    <html><body>
      <a href="./documents;jsessionid=ABC">Vergabeunterlagen</a>
      <a href="./documents/address/01+Aufforderung+zur+Angebotsabgabe+%2528V1%2529.pdf;jsessionid=ABC">
        <img src="pdf.png" alt="">
      </a>
      <a href="./documents/address/02+Bewerbungsbedingungen+%2528V1%2529.pdf;jsessionid=ABC"
         title="Die Datei herunterladen"></a>
      <a href="?wicket:interface=:1:documents:2:ILinkListener::">Alle Dokumente als ZIP-Datei herunterladen</a>
      <a href="?wicket:interface=:2:documents:3:IResourceListener::">Anlage 3</a>
      <a href="?wicket:interface=:3:documents:4:IResourceListener::"></a>
    </body></html>
    """
    links = _extract_cosinex_links(html, f"{BASE}/documents?1")
    direct = [link for link in links if link.relative_path is not None]
    by_name = {link.filename_hint: link for link in direct}
    assert set(by_name) == {
        "01 Aufforderung zur Angebotsabgabe (V1).pdf",
        "02 Bewerbungsbedingungen (V1).pdf",
    }
    direct = by_name["01 Aufforderung zur Angebotsabgabe (V1).pdf"]
    assert direct.relative_path == "address/01 Aufforderung zur Angebotsabgabe (V1).pdf"
    assert direct.document_group is DocumentGroup.FURTHER_DOCUMENTS
    assert not direct.is_archive
    wicket = [link for link in links if link.relative_path is None]
    assert len(wicket) == 3
    archive = next(link for link in wicket if link.is_archive)
    assert archive.label == "Alle Dokumente als ZIP-Datei herunterladen"
    assert any(not link.is_archive and link.label == "Anlage 3" for link in wicket)
    assert any(not link.is_archive and not link.label for link in wicket)


def test_reads_filename_from_content_disposition_and_content_type() -> None:
    headers = httpx.Headers(
        {
            "content-type": "application/pdf; charset=ISO-8859-1",
            "content-disposition": (
                'attachment; filename="01%20Aufforderung%20zur%20Angebotsabgabe%20%28V1%29.pdf"; '
                "filename*=UTF-8''01%20Aufforderung%20zur%20Angebotsabgabe%20%28V1%29.pdf"
            ),
        }
    )
    assert _cosinex_header_filename(headers, "fallback.pdf") == "01 Aufforderung zur Angebotsabgabe (V1).pdf"

    link = _CosinexLink(
        url=f"{BASE}/documents",
        label="",
        filename_hint=None,
        relative_path=None,
        document_group=DocumentGroup.FURTHER_DOCUMENTS,
        is_archive=False,
    )
    response = httpx.Response(
        200,
        headers={
            "content-type": "application/pdf",
            "content-disposition": 'attachment; filename="download"',
        },
        content=b"%PDF",
        request=httpx.Request("GET", link.url),
    )
    from src.services.portal_fetcher import _cosinex_filename_for_response

    assert _cosinex_filename_for_response(response, link) == "download.pdf"
    assert _is_zip_download("Vergabeunterlagen.zip", "application/zip", link)
    assert not _is_zip_download("01 Aufforderung.pdf", "application/pdf", link)


def test_tab_detection_handles_language_specific_overview() -> None:
    html = '<a href="./documents;jsessionid=ABC">Documents</a>'
    base_en = BASE.replace("/de", "/en")
    assert _cosinex_tab_url(html, f"{base_en}/overview") == f"{base_en}/documents"
    assert Path(_cosinex_tab_url(html, f"{base_en}/overview") or "").name == "documents"


async def test_adapter_keeps_session_and_prefers_zip_download() -> None:
    class FakeIngestor:
        def __init__(self) -> None:
            self.calls: list[dict[str, object]] = []

        async def ingest(self, **kwargs: object) -> list[SimpleNamespace]:
            self.calls.append(kwargs)
            return [SimpleNamespace(extracted_text=None)]

    class FakeOwner:
        def __init__(self) -> None:
            self.settings = Settings(
                _env_file=None,
                database_url=None,
                scraper_request_delay_seconds=0,
                scraper_max_retries=0,
            )
            self.storage = SimpleNamespace()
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

    request_cookies: list[str | None] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/robots.txt"):
            return httpx.Response(404)
        if request.url.path.endswith("/overview"):
            return httpx.Response(
                200,
                headers={
                    "content-type": "text/html; charset=ISO-8859-1",
                    "set-cookie": "JSESSIONID=session-1; Path=/",
                },
                text='<a href="./documents;jsessionid=temporary">Vergabeunterlagen</a>',
            )
        request_cookies.append(request.headers.get("cookie"))
        if request.url.path.endswith("/documents"):
            return httpx.Response(
                200,
                headers={"content-type": "text/html; charset=ISO-8859-1"},
                text=(
                    '<a href="./documents/archive/bundle.zip;jsessionid=temporary">'
                    "Alle Dokumente als ZIP-Datei herunterladen</a>"
                    '<a href="./documents/address/individual.pdf;jsessionid=temporary">'
                    "Einzeldokument</a>"
                ),
            )
        if request.url.path.endswith("/bundle.zip"):
            return httpx.Response(
                200,
                headers={
                    "content-type": "application/zip",
                    "content-disposition": 'attachment; filename="bundle.zip"',
                },
                content=b"PK\x03\x04",
            )
        return httpx.Response(404)

    owner = FakeOwner()
    tender = SimpleNamespace(
        id=uuid4(),
        metadata={},
        source_reference=f"{BASE}/overview?0",
        documents_url=None,
        publication_date=None,
        documents=[],
    )
    stored = SimpleNamespace(tender=tender, documents=[])
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        adapter = CosinexVmpSatelliteAdapter(
            owner,  # type: ignore[arg-type]
            stored,  # type: ignore[arg-type]
            tender.source_reference,
            client=client,
            actor="test",
        )
        result = await adapter.fetch()

    assert owner.ingestor.calls[0]["filename"] == "bundle.zip"
    assert owner.ingestor.calls[0]["document_group"] is DocumentGroup.FURTHER_DOCUMENTS
    assert owner.ingestor.calls[0]["mime_type"] == "application/zip"
    assert owner.ingestor.calls[0]["relative_path"] is None
    assert owner.ingestor.calls[0]["data"] == b"PK\x03\x04"
    assert request_cookies and all("JSESSIONID=session-1" in (cookie or "") for cookie in request_cookies)
    assert result.documents_url == f"{BASE}/documents"
    assert result.documents_fetched == 1
    assert owner.persisted is not None
    assert owner.persisted["actor"] == "test"
