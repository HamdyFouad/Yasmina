"""Portal document-link discovery and TED XML parsing."""

from __future__ import annotations

from types import SimpleNamespace

from src.models.enums import DocumentGroup
from src.scrapers.api_feeds import parse_ted_notice_xml
from src.services.portal_documents import (
    extract_document_candidates,
    extract_documents_url,
    is_login_wall,
)
from src.services.portal_fetcher import PortalDocumentFetcher


def test_extracts_documents_portal_and_classifies_files() -> None:
    html = """
    <html><body>
      <a href="/notice/42">Bekanntmachung</a>
      <a href="/notice/42/documents">Vergabeunterlagen herunterladen</a>
      <a href="/files/Bekanntmachung.pdf">Bekanntmachung als PDF</a>
      <a href="/files/Leistungsverzeichnis.xlsx">Leistungsverzeichnis</a>
      <a href="/files/plaene.zip">Pläne</a>
    </body></html>
    """
    base = "https://portal.example/notice/42"
    assert extract_documents_url(html, base) == "https://portal.example/notice/42/documents"

    candidates = extract_document_candidates(html, base)
    by_name = {candidate.filename: candidate for candidate in candidates}
    assert by_name["Bekanntmachung.pdf"].document_group is DocumentGroup.ANNOUNCEMENT
    assert by_name["Leistungsverzeichnis.xlsx"].document_group is DocumentGroup.FURTHER_DOCUMENTS
    assert by_name["plaene.zip"].document_group is DocumentGroup.FURTHER_DOCUMENTS


def test_extracts_links_with_servlet_session_path_parameters() -> None:
    html = """
    <html><body>
      <a href="/documents/address/01+Aufforderung+%2528V1%2529.pdf;jsessionid=ABC">
        <img src="pdf.png" alt="">
      </a>
      <a href="/documents/archive/bundle.zip;jsessionid=ABC">Alle Dokumente</a>
    </body></html>
    """
    candidates = extract_document_candidates(html, "https://portal.example/de/documents")
    assert {candidate.filename for candidate in candidates} == {
        "01+Aufforderung+%28V1%29.pdf",
        "bundle.zip",
    }


def test_login_wall_detection() -> None:
    html = '<html><body><form><input type="password" name="pw"></form>Bitte anmelden</body></html>'
    assert is_login_wall(html, status_code=200, final_url="https://portal.example/login")
    assert is_login_wall("<html>public notice</html>", status_code=403)
    assert not is_login_wall(
        '<html><body><a href="/login">Login</a>Bekanntmachung</body></html>',
        status_code=200,
        final_url="https://portal.example/notice/42",
    )
    assert not is_login_wall(
        '<html><body><a href="/eu-login">Log in</a>Public TED notice</body></html>',
        status_code=200,
        final_url="https://ted.europa.eu/en/notice/-/detail/291853-2026",
    )


def test_parses_ted_call_for_tenders_documents_and_milestones() -> None:
    xml = """
    <ContractNotice xmlns="urn:oasis:names:specification:ubl:schema:xsd:ContractNotice-2"
      xmlns:cac="urn:oasis:names:specification:ubl:schema:xsd:CommonAggregateComponents-2"
      xmlns:cbc="urn:oasis:names:specification:ubl:schema:xsd:CommonBasicComponents-2">
      <cbc:IssueDate>2026-04-27+02:00</cbc:IssueDate>
      <cbc:IssueTime>13:17:28+02:00</cbc:IssueTime>
      <cac:TenderingTerms>
        <cac:CallForTendersDocumentReference>
          <cbc:ID>SomeTenderDocID1</cbc:ID>
          <cac:Attachment><cac:ExternalReference>
            <cbc:URI>https://www.dtvp.de/Satellite/notice/CXS0YHFYTPNG6MUQ/documents</cbc:URI>
          </cac:ExternalReference></cac:Attachment>
        </cac:CallForTendersDocumentReference>
        <cac:TenderingProcess>
          <cbc:AccessToolsURI>https://www.dtvp.de/Satellite/notice/CXS0YHFYTPNG6MUQ</cbc:AccessToolsURI>
          <cac:TenderSubmissionDeadlinePeriod>
            <cbc:EndDate>2026-06-02+02:00</cbc:EndDate>
            <cbc:EndTime>10:00:00+02:00</cbc:EndTime>
          </cac:TenderSubmissionDeadlinePeriod>
          <cac:AdditionalInformationRequestPeriod>
            <cbc:EndDate>2026-05-15+02:00</cbc:EndDate>
            <cbc:EndTime>23:59:59+02:00</cbc:EndTime>
          </cac:AdditionalInformationRequestPeriod>
        </cac:TenderingProcess>
      </cac:TenderingTerms>
      <cac:ProcurementProject>
        <cac:PlannedPeriod>
          <cbc:StartDate>2026-08-01+02:00</cbc:StartDate>
          <cbc:EndDate>2028-07-31+02:00</cbc:EndDate>
        </cac:PlannedPeriod>
      </cac:ProcurementProject>
    </ContractNotice>
    """
    parsed = parse_ted_notice_xml(xml)
    assert parsed.documents_url == "https://www.dtvp.de/Satellite/notice/CXS0YHFYTPNG6MUQ/documents"
    assert parsed.published_at is not None
    assert parsed.questions_deadline_at is not None
    assert parsed.submission_deadline is not None
    assert parsed.contract_start_at is not None
    assert parsed.contract_end_at is not None


async def test_ted_on_demand_enrichment_uses_xml_and_official_pdf() -> None:
    xml = b"""
    <ContractNotice xmlns="urn:oasis:names:specification:ubl:schema:xsd:ContractNotice-2"
      xmlns:cac="urn:oasis:names:specification:ubl:schema:xsd:CommonAggregateComponents-2"
      xmlns:cbc="urn:oasis:names:specification:ubl:schema:xsd:CommonBasicComponents-2">
      <cbc:IssueDate>2026-04-27+02:00</cbc:IssueDate>
      <cac:TenderingProcess>
        <cac:TenderSubmissionDeadlinePeriod>
          <cbc:EndDate>2026-06-02+02:00</cbc:EndDate>
          <cbc:EndTime>10:00:00+02:00</cbc:EndTime>
        </cac:TenderSubmissionDeadlinePeriod>
      </cac:TenderingProcess>
    </ContractNotice>
    """

    class FakeScraper:
        async def fetch(self, url: str) -> SimpleNamespace:
            assert url == "https://ted.europa.eu/en/notice/291853-2026/xml"
            return SimpleNamespace(content=xml)

    stored = SimpleNamespace(
        tender=SimpleNamespace(
            source_reference="https://ted.europa.eu/en/notice/-/detail/291853-2026",
            metadata={"portal_code": "TED", "portal_id": "291853-2026"},
            tender_number="TED-291853-2026",
        )
    )
    fetcher = PortalDocumentFetcher.__new__(PortalDocumentFetcher)
    timeline, documents_url, candidates, errors = await fetcher._ted_enrichment(
        stored,
        stored.tender.source_reference,
        FakeScraper(),  # type: ignore[arg-type]
    )
    assert errors == []
    assert documents_url is None
    assert timeline["submission_deadline"] is not None
    assert timeline["published_at"] is not None
    assert [candidate.filename for candidate in candidates] == ["Bekanntmachung-291853-2026.pdf"]
    assert candidates[0].document_group is DocumentGroup.ANNOUNCEMENT
