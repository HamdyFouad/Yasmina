"""On-demand portal document and milestone fetching.

This is the interactive counterpart to the periodic scraper: it follows the
notice's public documents link at most once, downloads public files through the
ClamAV/ZIP pipeline and fills missing timeline milestones from notice text.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import UTC, datetime
from uuid import UUID
from zoneinfo import ZoneInfo

from sqlalchemy.ext.asyncio import AsyncSession

from src.config import Settings
from src.integrations.clamav_client import ClamAVScanner
from src.integrations.minio_client import MinioObjectStorage
from src.models.enums import (
    AuditEventType,
    DocumentAccessStatus,
    DocumentGroup,
    DocumentSource,
)
from src.models.orm import TenderDocument
from src.repositories.tender_repository import StoredTender, TenderRepository
from src.scrapers.api_feeds import parse_ted_notice_xml
from src.scrapers.base_scraper import BaseScraper, ScraperHTTPError
from src.services.audit_service import AuditService, AuditServiceError
from src.services.portal_documents import (
    DocumentCandidate,
    extract_document_candidates,
    extract_documents_url,
    is_login_wall,
)
from src.services.tender_documents import DocumentIngestor
from src.services.tender_timeline import (
    extract_milestones_from_text,
    merge_missing_milestones,
)

__all__ = ["PortalDocumentFetcher", "PortalFetchResult"]


@dataclass(slots=True)
class PortalFetchResult:
    tender_id: UUID
    documents_url: str | None
    documents_fetched: int
    documents_skipped: int
    login_required: bool
    milestones_filled: int
    errors: list[str] = field(default_factory=list)
    document_rows: list[TenderDocument] = field(default_factory=list)


class PortalDocumentFetcher:
    def __init__(
        self,
        session: AsyncSession,
        settings: Settings,
        storage: MinioObjectStorage,
        scanner: ClamAVScanner,
        *,
        audit: AuditService | None = None,
        fetcher: BaseScraper | None = None,
    ) -> None:
        self.session = session
        self.settings = settings
        self.storage = storage
        self.scanner = scanner
        self.audit = audit or AuditService(session)
        self.tender_repository = TenderRepository(session)
        self.ingestor = DocumentIngestor(session, storage, scanner, settings)
        self.fetcher = fetcher

    def _portal_fetcher(self, stored: StoredTender) -> BaseScraper:
        if self.fetcher is not None:
            return self.fetcher
        metadata = stored.tender.metadata or {}
        portal_name = str(metadata.get("portal") or "portal")
        portal_code = str(metadata.get("portal_code") or "PORTAL")
        scraper_cls = type(
            "OnDemandPortalScraper",
            (BaseScraper,),
            {"portal_name": portal_name, "portal_code": portal_code},
        )
        self.fetcher = scraper_cls(self.settings, self.storage)
        return self.fetcher

    @staticmethod
    def _portal_url(stored: StoredTender) -> str | None:
        source = stored.tender.source_reference
        if source and source.startswith(("http://", "https://")):
            return source
        candidate = (stored.tender.metadata or {}).get("detail_url")
        if isinstance(candidate, str) and candidate.startswith(("http://", "https://")):
            return candidate
        return None

    @staticmethod
    def _ted_notice_id(stored: StoredTender, portal_url: str) -> str | None:
        metadata = stored.tender.metadata or {}
        is_ted = str(
            metadata.get("portal_code") or ""
        ).casefold() == "ted" or stored.tender.tender_number.startswith("TED-")
        if not is_ted:
            return None
        candidate = str(metadata.get("portal_id") or "").strip()
        if candidate:
            return candidate
        match = re.search(r"/notice/(?:-/detail/)?([^/?#]+)", portal_url)
        if match is not None:
            return match.group(1)
        return stored.tender.tender_number.removeprefix("TED-") or None

    async def _ted_enrichment(
        self,
        stored: StoredTender,
        portal_url: str,
        scraper: BaseScraper,
    ) -> tuple[dict[str, datetime | None], str | None, list[DocumentCandidate], list[str]]:
        """Use TED's public eForms XML instead of its JavaScript-only detail page."""

        errors: list[str] = []
        notice_id = self._ted_notice_id(stored, portal_url)
        if notice_id is None:
            return {}, None, [], errors
        timeline: dict[str, datetime | None] = {}
        documents_url: str | None = None
        candidates: list[DocumentCandidate] = []
        xml_url = f"https://ted.europa.eu/en/notice/{notice_id}/xml"
        try:
            page = await scraper.fetch(xml_url)
            data = parse_ted_notice_xml(page.content)
        except Exception as exc:
            errors.append(f"TED notice XML failed: {exc}")
            return timeline, documents_url, candidates, errors
        timeline = {
            "published_at": data.published_at,
            "questions_deadline_at": data.questions_deadline_at,
            "bid_opening_at": data.bid_opening_at,
            "contract_start_at": data.contract_start_at,
            "contract_end_at": data.contract_end_at,
        }
        if data.submission_deadline is not None:
            timeline["submission_deadline"] = data.submission_deadline
        documents_url = data.documents_url
        candidates.append(
            DocumentCandidate(
                url=f"https://ted.europa.eu/en/notice/{notice_id}/pdf",
                filename=f"Bekanntmachung-{notice_id}.pdf",
                document_group=DocumentGroup.ANNOUNCEMENT,
            )
        )
        return timeline, documents_url, candidates, errors

    @staticmethod
    def _timeline_values(stored: StoredTender) -> dict[str, datetime | None]:
        return {
            "published_at": stored.tender.published_at,
            "questions_deadline_at": stored.tender.questions_deadline_at,
            "submission_deadline": stored.tender.submission_deadline,
            "bid_opening_at": stored.tender.bid_opening_at,
            "contract_start_at": stored.tender.contract_start_at,
            "contract_end_at": stored.tender.contract_end_at,
        }

    async def fetch(self, tender_id: UUID, *, actor: str) -> PortalFetchResult:
        stored = await self.tender_repository.get(tender_id)
        if stored is None:
            raise ValueError(f"tender {tender_id} does not exist")
        portal_url = self._portal_url(stored)
        if portal_url is None:
            raise ValueError("tender has no portal URL to fetch documents from")

        errors: list[str] = []
        scraper = self._portal_fetcher(stored)
        documents_url = stored.tender.documents_url
        login_required = False
        timeline = self._timeline_values(stored)
        text_chunks: list[str] = []
        candidates: dict[str, DocumentCandidate] = {}

        visited_urls = {portal_url}
        ted_id = self._ted_notice_id(stored, portal_url)
        if ted_id is not None:
            ted_timeline, ted_documents_url, ted_candidates, ted_errors = await self._ted_enrichment(
                stored, portal_url, scraper
            )
            timeline = (
                merge_missing_milestones(
                    timeline,
                    {key: value for key, value in ted_timeline.items() if value is not None},
                )
                if ted_timeline
                else timeline
            )
            documents_url = ted_documents_url or documents_url
            for candidate in ted_candidates:
                candidates[candidate.url] = candidate
            errors.extend(ted_errors)
        else:
            try:
                notice_page = await scraper.fetch(portal_url)
            except Exception as exc:
                raise ValueError(f"portal notice could not be fetched: {exc}") from exc
            visited_urls.add(notice_page.final_url)
            text_chunks.append(notice_page.text)
            if is_login_wall(
                notice_page.text,
                status_code=notice_page.status_code,
                final_url=notice_page.final_url,
            ):
                login_required = True
                errors.append("portal notice requires login")
            else:
                documents_url = documents_url or extract_documents_url(
                    notice_page.text, notice_page.final_url
                )
                for candidate in extract_document_candidates(notice_page.text, notice_page.final_url):
                    candidates[candidate.url] = candidate

        if documents_url and documents_url not in visited_urls:
            try:
                documents_page = await scraper.fetch(documents_url)
                text_chunks.append(documents_page.text)
                visited_urls.add(documents_page.final_url)
                if is_login_wall(
                    documents_page.text,
                    status_code=documents_page.status_code,
                    final_url=documents_page.final_url,
                ):
                    login_required = True
                    errors.append("procurement documents page requires login")
                else:
                    for candidate in extract_document_candidates(
                        documents_page.text, documents_page.final_url
                    ):
                        candidates[candidate.url] = candidate
            except ScraperHTTPError as exc:
                if exc.status_code in {401, 403}:
                    login_required = True
                    errors.append("procurement documents page requires login")
                else:
                    errors.append(f"procurement documents page failed: {exc}")
            except Exception as exc:
                errors.append(f"procurement documents page failed: {exc}")

        fetched_rows: list[TenderDocument] = []
        skipped = 0
        for candidate in list(candidates.values())[: self.settings.scraper_max_attachments]:
            try:
                artifact = await scraper.download_attachment(
                    candidate.url,
                    filename=candidate.filename,
                )
                rows = await self.ingestor.ingest(
                    tender_id=tender_id,
                    filename=artifact.filename,
                    data=artifact.content,
                    source=DocumentSource.PORTAL_AUTO,
                    document_group=candidate.document_group,
                    relative_path=None,
                )
            except Exception as exc:
                errors.append(f"{candidate.filename}: document download failed: {exc}")
                skipped += 1
                continue
            for row in rows:
                if row not in fetched_rows:
                    fetched_rows.append(row)
                if row.extracted_text:
                    text_chunks.append(row.extracted_text)

        for text in text_chunks:
            extracted = extract_milestones_from_text(text)
            timeline = merge_missing_milestones(timeline, extracted)

        if timeline["published_at"] is None and stored.tender.publication_date is not None:
            timeline["published_at"] = datetime.combine(
                stored.tender.publication_date,
                datetime.min.time(),
                tzinfo=ZoneInfo("Europe/Berlin"),
            ).astimezone(UTC)

        if login_required:
            access_status = DocumentAccessStatus.PORTAL_LOGIN_REQUIRED
        elif fetched_rows:
            access_status = DocumentAccessStatus.DOWNLOADED
        elif documents_url is None:
            access_status = DocumentAccessStatus.NO_ATTACHMENTS
        else:
            access_status = DocumentAccessStatus.ERROR

        await self.tender_repository.update_tender_fields(
            tender_id,
            {
                "documents_url": documents_url,
                **timeline,
                "document_access_status": access_status,
            },
        )
        filled = sum(
            1
            for key in (
                "published_at",
                "questions_deadline_at",
                "bid_opening_at",
                "contract_start_at",
                "contract_end_at",
            )
            if self._timeline_values(stored)[key] is None and timeline[key] is not None
        )
        try:
            await self.audit.append(
                event_type=AuditEventType.TENDER_DOCUMENTS_FETCHED,
                actor=actor,
                entity_type="tender",
                entity_id=str(tender_id),
                payload={
                    "documents_url": documents_url,
                    "documents_fetched": len(fetched_rows),
                    "documents_skipped": skipped,
                    "login_required": login_required,
                    "milestones_filled": filled,
                    "errors": errors[:20],
                },
            )
        except AuditServiceError as exc:
            errors.append(f"audit log unavailable: {exc}")
        return PortalFetchResult(
            tender_id=tender_id,
            documents_url=documents_url,
            documents_fetched=len(fetched_rows),
            documents_skipped=skipped,
            login_required=login_required,
            milestones_filled=filled,
            errors=errors,
            document_rows=fetched_rows,
        )
