"""On-demand portal document and milestone fetching.

This is the interactive counterpart to the periodic scraper: it follows the
notice's public documents link at most once, downloads public files through the
ClamAV/ZIP pipeline and fills missing timeline milestones from notice text.
"""

from __future__ import annotations

import json
import mimetypes
import re
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import cast
from urllib.parse import parse_qs, unquote, urljoin, urlsplit
from uuid import UUID
from zoneinfo import ZoneInfo

import httpx
from bs4 import BeautifulSoup
from sqlalchemy.ext.asyncio import AsyncSession

from src.config import Settings
from src.integrations.clamav_client import ClamAVScanner
from src.integrations.minio_client import MinioObjectStorage
from src.models.enums import (
    AuditEventType,
    ClamAVStatus,
    DocumentAccessStatus,
    DocumentGroup,
    DocumentSource,
)
from src.models.orm import TenderDocument
from src.repositories.tender_repository import StoredTender, TenderRepository
from src.scrapers.api_feeds import TEDNoticeData, parse_ted_notice_xml
from src.scrapers.base_scraper import (
    BaseScraper,
    RobotsDeniedError,
    ScraperError,
    ScraperHTTPError,
    ScraperRobotsError,
)
from src.services.audit_service import AuditService, AuditServiceError
from src.services.hamburg_evergabe import (
    EvaAttachment,
    canonical_hamburg_details_url,
    collect_public_attachments,
    details_api_url,
    extract_antiforgery_token,
    is_hamburg_evergabe_url,
    parse_hamburg_subproject,
)
from src.services.portal_documents import (
    DocumentCandidate,
    extract_document_candidates,
    extract_documents_url,
    extract_external_document_pages,
    is_login_wall,
    strip_session_id,
)
from src.services.tender_documents import (
    SUPPORTED_SUFFIXES,
    DocumentIngestor,
    classify_document_group,
)
from src.services.tender_timeline import (
    merge_missing_milestones,
    timeline_from_documents,
)

__all__ = [
    "CosinexVmpSatelliteAdapter",
    "HamburgEvergabeAdapter",
    "OeffentlicheVergabeAdapter",
    "PortalDocumentFetcher",
    "PortalFetchResult",
]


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
    document_access_reason: str | None = None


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
        self.fetcher = cast(BaseScraper, scraper_cls(self.settings, self.storage, public_only=True))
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

    async def _cosinex_or_error(
        self,
        stored: StoredTender,
        portal_url: str,
        *,
        actor: str,
    ) -> PortalFetchResult:
        """Keep an existing tender usable when a Cosinex hop fails."""

        try:
            return await CosinexVmpSatelliteAdapter(self, stored, portal_url, actor=actor).fetch()
        except Exception as exc:
            errors = [f"external Cosinex documents portal failed: {exc}"]
            return await self._persist_result(
                stored.tender.id,
                stored,
                documents_url=_clean_url(portal_url),
                timeline=self._timeline_values(stored),
                fetched_rows=[],
                skipped=1,
                login_required=False,
                errors=errors,
                actor=actor,
            )

    async def _persist_result(
        self,
        tender_id: UUID,
        stored: StoredTender,
        *,
        documents_url: str | None,
        timeline: dict[str, datetime | None],
        fetched_rows: list[TenderDocument],
        skipped: int,
        login_required: bool,
        errors: list[str],
        actor: str,
    ) -> PortalFetchResult:
        if login_required:
            access_status = DocumentAccessStatus.PORTAL_LOGIN_REQUIRED
        elif fetched_rows:
            access_status = DocumentAccessStatus.DOWNLOADED
        elif errors:
            access_status = DocumentAccessStatus.ERROR
        else:
            access_status = DocumentAccessStatus.NO_ATTACHMENTS

        access_reason: str | None = None
        if access_status in {
            DocumentAccessStatus.PORTAL_LOGIN_REQUIRED,
            DocumentAccessStatus.ERROR,
        }:
            access_reason = (errors[0] if errors else "no public documents were found")[:500]

        await self.tender_repository.update_tender_fields(
            tender_id,
            {
                "documents_url": documents_url,
                "document_access_status": access_status,
                "document_access_reason": access_reason,
                **timeline,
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
                    "document_access_status": access_status.value,
                    "document_access_reason": access_reason,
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
            document_access_reason=access_reason,
        )

    async def fetch(self, tender_id: UUID, *, actor: str) -> PortalFetchResult:
        stored = await self.tender_repository.get(tender_id)
        if stored is None:
            raise ValueError(f"tender {tender_id} does not exist")
        portal_url = self._portal_url(stored)
        if portal_url is None:
            raise ValueError("tender has no portal URL to fetch documents from")
        if is_hamburg_evergabe_url(portal_url):
            return await HamburgEvergabeAdapter(self, stored, portal_url, actor=actor).fetch()
        hamburg_documents_url = stored.tender.documents_url
        if is_hamburg_evergabe_url(hamburg_documents_url):
            assert hamburg_documents_url is not None
            return await HamburgEvergabeAdapter(self, stored, hamburg_documents_url, actor=actor).fetch()
        if (
            _is_oeffentlichevergabe_url(portal_url)
            or str((stored.tender.metadata or {}).get("portal_code") or "").casefold() == "ov"
        ):
            return await OeffentlicheVergabeAdapter(self, stored, portal_url, actor=actor).fetch()
        if _is_cosinex_url(portal_url):
            return await self._cosinex_or_error(stored, portal_url, actor=actor)
        if stored.tender.documents_url and _is_cosinex_url(stored.tender.documents_url):
            return await self._cosinex_or_error(stored, stored.tender.documents_url, actor=actor)

        errors: list[str] = []
        scraper = self._portal_fetcher(stored)
        documents_url = stored.tender.documents_url
        login_required = False
        timeline = self._timeline_values(stored)
        text_chunks: list[str] = []
        candidates: dict[str, DocumentCandidate] = {}
        external_pages: list[str] = []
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
            except ScraperRobotsError as exc:
                errors.append(f"portal notice blocked by robots.txt: {exc}")
            except ScraperHTTPError as exc:
                if exc.status_code in {401, 403}:
                    login_required = True
                    errors.append("portal notice requires login")
                else:
                    errors.append(f"portal notice failed: HTTP {exc.status_code}")
            except Exception as exc:
                errors.append(f"portal notice could not be fetched: {exc}")
            else:
                visited_urls.add(notice_page.final_url)
                text_chunks.append(notice_page.text)
                external_pages.extend(
                    extract_external_document_pages(notice_page.text, notice_page.final_url)
                )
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
                    documents_url = documents_url or extract_documents_url(
                        documents_page.text, documents_page.final_url
                    )
                    external_pages.extend(
                        extract_external_document_pages(documents_page.text, documents_page.final_url)
                    )
            except ScraperRobotsError as exc:
                errors.append(f"procurement documents page blocked by robots.txt: {exc}")
            except ScraperHTTPError as exc:
                if exc.status_code in {401, 403}:
                    login_required = True
                    errors.append("procurement documents page requires login")
                else:
                    errors.append(f"procurement documents page failed: HTTP {exc.status_code}")
            except Exception as exc:
                errors.append(f"procurement documents page failed: {exc}")

        for external_url in dict.fromkeys(external_pages):
            if external_url in visited_urls:
                continue
            try:
                external_page = await scraper.fetch(external_url)
            except ScraperRobotsError as exc:
                errors.append(f"external document page blocked by robots.txt: {exc}")
                continue
            except ScraperHTTPError as exc:
                if exc.status_code in {401, 403}:
                    login_required = True
                    errors.append("external document page requires login")
                else:
                    errors.append(f"external document page failed: HTTP {exc.status_code}")
                continue
            except Exception as exc:
                errors.append(f"external document page failed: {exc}")
                continue
            visited_urls.add(external_page.final_url)
            text_chunks.append(external_page.text)
            if is_login_wall(
                external_page.text,
                status_code=external_page.status_code,
                final_url=external_page.final_url,
            ):
                login_required = True
                errors.append("external document page requires login")
                continue
            for candidate in extract_document_candidates(external_page.text, external_page.final_url):
                candidates[candidate.url] = candidate
            documents_url = documents_url or extract_documents_url(
                external_page.text, external_page.final_url
            )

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

        timeline = timeline_from_documents(
            timeline,
            text_chunks,
            publication_date=stored.tender.publication_date,
        )
        return await self._persist_result(
            tender_id,
            stored,
            documents_url=documents_url,
            timeline=timeline,
            fetched_rows=fetched_rows,
            skipped=skipped,
            login_required=login_required,
            errors=errors,
            actor=actor,
        )


_EVA_MIME_SUFFIX = {
    "application/pdf": ".pdf",
    "application/zip": ".zip",
    "application/x-zip-compressed": ".zip",
    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet": ".xlsx",
    "application/vnd.ms-excel": ".xls",
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document": ".docx",
    "text/csv": ".csv",
    "application/xml": ".x84",
}


class _EvaLoginRequired(RuntimeError):
    """Raised when an eVergabe attachment/share needs an authenticated session."""


class HamburgEvergabeAdapter:
    """Harvest public documents from a Hamburg eVergabe supplier subproject.

    The detail page is a JS app, but it exposes the anonymous anti-forgery token
    that unlocks its public details JSON. Public file IDs then download through
    the same subproject attachment endpoint; NDA-gated entries and login walls
    are reported, never bypassed.
    """

    def __init__(
        self,
        owner: PortalDocumentFetcher,
        stored: StoredTender,
        portal_url: str,
        *,
        actor: str = "system:evergabe",
        scraper: BaseScraper | None = None,
    ) -> None:
        self.owner = owner
        self.stored = stored
        self.portal_url = portal_url
        self.actor = actor
        if scraper is not None:
            self.scraper = scraper
            self._client: httpx.AsyncClient | None = None
            self._owns_client = False
            return
        self._client = httpx.AsyncClient(
            timeout=owner.settings.scraper_timeout_seconds,
            follow_redirects=True,
            cookies=httpx.Cookies(),
        )
        self._owns_client = True
        scraper_cls = type(
            "HamburgEvergabeScraper",
            (BaseScraper,),
            {"portal_name": "Hamburg eVergabe", "portal_code": "EVERGABE"},
        )
        self.scraper = scraper_cls(owner.settings, owner.storage, client=self._client)

    async def fetch(self) -> PortalFetchResult:
        try:
            return await self._fetch()
        finally:
            if self._owns_client and self._client is not None:
                await self._client.aclose()

    async def _fetch(self) -> PortalFetchResult:
        stored = self.stored
        canonical = canonical_hamburg_details_url(self.portal_url)
        details_url = canonical or self.portal_url
        documents_url = canonical or stored.tender.documents_url or details_url
        timeline = self.owner._timeline_values(stored)
        scraper = self.scraper
        parsed = parse_hamburg_subproject(details_url)
        if parsed is None:
            raise ValueError(f"unsupported eVergabe subproject URL: {details_url}")
        tenant, identifier = parsed

        errors: list[str] = []
        login_signal = False
        page = None
        try:
            page = await scraper.fetch(details_url)
        except RobotsDeniedError as exc:
            errors.append(f"eVergabe details page blocked by robots.txt: {exc}")
        except ScraperHTTPError as exc:
            if exc.status_code in {401, 403}:
                login_signal = True
                errors.append("eVergabe subproject requires login")
            else:
                errors.append(f"eVergabe details page failed: HTTP {exc.status_code}")
        except ScraperError as exc:
            errors.append(f"eVergabe details page failed: {exc}")

        payload: object | None = None
        if page is not None:
            if is_login_wall(
                page.text,
                status_code=page.status_code,
                final_url=page.final_url,
            ):
                login_signal = True
                errors.append("eVergabe subproject requires login")
            else:
                token = extract_antiforgery_token(page.text)
                if token is None:
                    errors.append("eVergabe public page exposed no anti-forgery token")
                else:
                    api_url = details_api_url(page.final_url, tenant, identifier)
                    try:
                        response = await scraper.fetch_response(
                            api_url,
                            headers={
                                "__RequestVerificationToken": token,
                                "Accept": "application/json",
                            },
                        )
                    except RobotsDeniedError as exc:
                        errors.append(f"eVergabe details API blocked by robots.txt: {exc}")
                    except ScraperHTTPError as exc:
                        if exc.status_code in {401, 403}:
                            login_signal = True
                            errors.append("eVergabe details API requires login")
                        else:
                            errors.append(f"eVergabe details API failed: HTTP {exc.status_code}")
                    except ScraperError as exc:
                        errors.append(f"eVergabe details API failed: {exc}")
                    else:
                        try:
                            payload = response.json()
                        except ValueError:
                            errors.append("eVergabe details API returned invalid JSON")

        attachments = (
            collect_public_attachments(
                payload,
                page_url=details_url,
                identifier=identifier,
                reference=stored.tender.tender_number,
            )
            if payload is not None
            else []
        )
        public = [item for item in attachments if not item.requires_nda]
        skipped = len(attachments) - len(public)
        if attachments and not public:
            login_signal = True
            errors.append("eVergabe attachments require NDA acceptance / login")

        limit = self.owner.settings.scraper_max_attachments
        if len(public) > limit:
            skipped += len(public) - limit

        fetched_rows: list[TenderDocument] = []
        text_chunks: list[str] = []
        for attachment in public[:limit]:
            try:
                if attachment.external:
                    rows = await self._external_rows(scraper, attachment)
                else:
                    rows = await self._ingest(
                        scraper,
                        url=attachment.url,
                        filename=attachment.filename,
                        group=attachment.document_group,
                    )
            except _EvaLoginRequired:
                login_signal = True
                skipped += 1
                errors.append(f"{attachment.filename}: requires login / NDA acceptance")
                continue
            except RobotsDeniedError:
                skipped += 1
                errors.append(f"{attachment.filename}: blocked by robots.txt")
                continue
            except ScraperHTTPError as exc:
                skipped += 1
                if exc.status_code in {401, 403}:
                    login_signal = True
                    errors.append(f"{attachment.filename}: requires login / NDA acceptance")
                else:
                    errors.append(f"{attachment.filename}: download failed: HTTP {exc.status_code}")
                continue
            except ScraperError as exc:
                skipped += 1
                errors.append(f"{attachment.filename}: {exc}")
                continue
            except Exception as exc:
                skipped += 1
                errors.append(f"{attachment.filename}: document ingestion failed: {exc}")
                continue
            for row in rows:
                if row not in fetched_rows:
                    fetched_rows.append(row)
                if row.extracted_text:
                    text_chunks.append(row.extracted_text)

        timeline = timeline_from_documents(
            timeline,
            text_chunks,
            publication_date=stored.tender.publication_date,
        )
        deadline = stored.tender.submission_deadline
        if (
            login_signal
            and not fetched_rows
            and isinstance(deadline, datetime)
            and deadline.tzinfo is not None
            and deadline < datetime.now(UTC)
        ):
            errors.insert(
                0,
                "Hamburg eVergabe requires a logged-in bidder after the submission deadline "
                f"({deadline.astimezone(ZoneInfo('Europe/Berlin')):%d.%m.%Y %H:%M} Europe/Berlin); "
                "open the portal, download the documents and upload them here manually.",
            )
        return await self.owner._persist_result(
            stored.tender.id,
            stored,
            documents_url=documents_url,
            timeline=timeline,
            fetched_rows=fetched_rows,
            skipped=skipped,
            login_required=login_signal and not fetched_rows,
            errors=errors,
            actor=self.actor,
        )

    async def _ingest(
        self,
        scraper: BaseScraper,
        *,
        url: str,
        filename: str,
        group: DocumentGroup,
    ) -> list[TenderDocument]:
        artifact = await scraper.download_attachment(url, filename=filename)
        return await self.owner.ingestor.ingest(
            tender_id=self.stored.tender.id,
            filename=artifact.filename,
            data=artifact.content,
            source=DocumentSource.PORTAL_AUTO,
            document_group=group,
            relative_path=None,
        )

    async def _external_rows(
        self,
        scraper: BaseScraper,
        attachment: EvaAttachment,
    ) -> list[TenderDocument]:
        if Path(urlsplit(attachment.url).path).suffix.casefold() in SUPPORTED_SUFFIXES:
            return await self._ingest(
                scraper,
                url=attachment.url,
                filename=attachment.filename,
                group=attachment.document_group,
            )
        page = await scraper.fetch(attachment.url)
        if is_login_wall(
            page.text,
            status_code=page.status_code,
            final_url=page.final_url,
        ):
            raise _EvaLoginRequired
        content_type = page.content_type.split(";", 1)[0].strip().casefold()
        mime_suffix = _EVA_MIME_SUFFIX.get(content_type)
        if mime_suffix is not None:
            filename = attachment.filename
            if Path(filename).suffix.casefold() not in SUPPORTED_SUFFIXES:
                filename = f"{filename}{mime_suffix}"
            return await self.owner.ingestor.ingest(
                tender_id=self.stored.tender.id,
                filename=filename,
                data=page.content,
                source=DocumentSource.PORTAL_AUTO,
                document_group=attachment.document_group,
                relative_path=None,
            )
        rows: list[TenderDocument] = []
        for candidate in extract_document_candidates(page.text, page.final_url)[:3]:
            rows.extend(
                await self._ingest(
                    scraper,
                    url=candidate.url,
                    filename=candidate.filename,
                    group=candidate.document_group,
                )
            )
        return rows


_COSINEX_PROJECT_RE = re.compile(
    r"/(?:VMP)?Satellite/(?:public/company/project|public/company/notice|notice)/",
    re.IGNORECASE,
)
_COSINEX_DOC_HINTS = (
    "dokument",
    "unterlage",
    "anlage",
    "download",
    "herunterladen",
    "attachment",
    "datei",
    "zip",
    ".pdf",
    ".docx",
    ".xlsx",
    ".xls",
    ".csv",
    ".x83",
    ".d83",
    ".x84",
)
_COSINEX_TAB_LABELS = ("vergabeunterlagen", "unterlagen", "dokumente", "documents")
_MIME_SUFFIXES = {
    "application/pdf": ".pdf",
    "application/zip": ".zip",
    "application/x-zip-compressed": ".zip",
    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet": ".xlsx",
    "application/vnd.ms-excel": ".xls",
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document": ".docx",
    "text/csv": ".csv",
    "text/comma-separated-values": ".csv",
    "application/xml": ".xml",
    "text/xml": ".xml",
}
_CONTENT_DISPOSITION_STAR_RE = re.compile(
    r"filename\*\s*=\s*(?:UTF-8|utf-8)?''?([^;]+)",
    re.IGNORECASE,
)
_CONTENT_DISPOSITION_RE = re.compile(r'filename\s*=\s*"?([^";]+)"?', re.IGNORECASE)


class _CosinexLoginRequired(RuntimeError):
    """Raised when a Cosinex document endpoint redirects to a login wall."""


def _is_cosinex_url(url: str) -> bool:
    return _COSINEX_PROJECT_RE.search(url) is not None


def _clean_url(url: str) -> str:
    return strip_session_id(url)


def _decode_url_text(value: str) -> str:
    decoded = unquote(value)
    if "%" in decoded:
        decoded = unquote(decoded)
    return decoded.replace("+", " ")


def _cosinex_url_filename(url: str) -> str | None:
    path = urlsplit(_clean_url(url)).path
    name = _decode_url_text(Path(path).name)
    return name or None


def _cosinex_relative_path(url: str) -> str | None:
    path = _decode_url_text(urlsplit(_clean_url(url)).path)
    marker = "/documents/"
    index = path.casefold().find(marker)
    if index < 0:
        return None
    relative = path[index + len(marker) :].strip("/")
    return relative or None


def _cosinex_filename_from_label(label: str) -> str | None:
    text = _decode_url_text(label).strip()
    if not text:
        return None
    name = Path(text).name
    return name if Path(name).suffix.casefold() in SUPPORTED_SUFFIXES else None


def _cosinex_tab_url(html: str, page_url: str) -> str | None:
    soup = BeautifulSoup(html, "html.parser")
    current = urlsplit(_clean_url(page_url)).path.rstrip("/")
    for anchor in soup.select("a[href], [data-href], [data-url]"):
        raw = str(anchor.get("href") or anchor.get("data-href") or anchor.get("data-url") or "").strip()
        if not raw or raw.startswith(("#", "javascript:", "mailto:")):
            continue
        absolute = _clean_url(urljoin(page_url, raw))
        path = urlsplit(absolute).path.rstrip("/")
        if path == current:
            continue
        label = " ".join(anchor.get_text(" ", strip=True).split()).casefold()
        if path.casefold().endswith("/documents") and any(hint in label for hint in _COSINEX_TAB_LABELS):
            return absolute
    fallback = extract_documents_url(html, page_url)
    return _clean_url(fallback) if fallback else None


def _is_documents_page(url: str) -> bool:
    return urlsplit(_clean_url(url)).path.rstrip("/").casefold().endswith("/documents")


@dataclass(frozen=True, slots=True)
class _CosinexLink:
    url: str
    label: str
    filename_hint: str | None
    relative_path: str | None
    document_group: DocumentGroup
    is_archive: bool


def _extract_cosinex_links(html: str, page_url: str) -> list[_CosinexLink]:
    """Extract direct and Wicket document links without requiring a suffix."""

    soup = BeautifulSoup(html, "html.parser")
    found: dict[str, _CosinexLink] = {}
    current = urlsplit(_clean_url(page_url)).path.rstrip("/")
    for anchor in soup.select("a[href], [data-href], [data-url]"):
        raw = str(anchor.get("href") or anchor.get("data-href") or anchor.get("data-url") or "").strip()
        if not raw or raw.startswith(("#", "javascript:", "mailto:")):
            continue
        absolute = _clean_url(urljoin(page_url, raw))
        if not absolute.startswith(("http://", "https://")):
            continue
        path = urlsplit(absolute).path
        query = urlsplit(absolute).query.casefold()
        label = " ".join(
            filter(
                None,
                (
                    " ".join(anchor.get_text(" ", strip=True).split()),
                    str(anchor.get("title") or "").strip(),
                    str(anchor.get("aria-label") or "").strip(),
                ),
            )
        )
        label_folded = label.casefold()
        path_folded = path.casefold()
        filename_hint = _cosinex_url_filename(absolute) or _cosinex_filename_from_label(label)
        relative_path = _cosinex_relative_path(absolute)
        has_wicket = "wicket:interface" in query
        is_wicket_download = has_wicket and ("iresourcelistener" in query or "ilinklistener" in query)
        is_archive = (
            "archive" in path_folded
            or path_folded.endswith(".zip")
            or "alle dokumente" in label_folded
            or "download all" in label_folded
            or "als zip" in label_folded
        )
        is_nav_tab = path_folded.rstrip("/") == current.casefold() or path_folded.rstrip("/").endswith(
            ("/overview", "/processdata", "/communication/anonym")
        )
        label_hit = any(hint in f"{absolute} {label_folded}".casefold() for hint in _COSINEX_DOC_HINTS)
        is_document_link = (
            "/documents/address/" in path_folded
            or "/documents/archive/" in path_folded
            or "/documents/download" in path_folded
            or "iresourcelistener" in query
            or (is_wicket_download and bool(label or filename_hint))
            or label_hit
        )
        if not (is_archive or is_document_link):
            continue
        if is_nav_tab and not is_wicket_download and not is_archive:
            continue
        group = classify_document_group(
            filename_hint or label or "document",
            relative_path=relative_path,
        )
        found.setdefault(
            absolute,
            _CosinexLink(
                url=absolute,
                label=label,
                filename_hint=filename_hint,
                relative_path=relative_path,
                document_group=group,
                is_archive=is_archive,
            ),
        )
    return list(found.values())


def _cosinex_header_filename(headers: httpx.Headers, fallback: str) -> str:
    disposition = headers.get("content-disposition", "")
    for pattern in (_CONTENT_DISPOSITION_STAR_RE, _CONTENT_DISPOSITION_RE):
        match = pattern.search(disposition)
        if match is None:
            continue
        value = unquote(match.group(1).strip().strip('"'))
        name = Path(value.replace("\\", "/")).name
        if name:
            return name
    return fallback


def _cosinex_content_suffix(content_type: str) -> str:
    base = content_type.split(";", 1)[0].strip().casefold()
    if base in _MIME_SUFFIXES:
        return _MIME_SUFFIXES[base]
    return (mimetypes.guess_extension(base) or "").casefold()


def _cosinex_filename_for_response(
    response: httpx.Response,
    link: _CosinexLink,
) -> str:
    content_type = response.headers.get("Content-Type", "application/octet-stream")
    fallback = (
        link.filename_hint
        or _cosinex_filename_from_label(link.label)
        or _cosinex_url_filename(link.url)
        or "document"
    )
    name = _cosinex_header_filename(response.headers, fallback)
    suffix = Path(name).suffix.casefold()
    if suffix not in SUPPORTED_SUFFIXES:
        mapped = _cosinex_content_suffix(content_type)
        if mapped:
            name = f"{Path(name).stem if suffix else name}{mapped}"
    if link.is_archive and Path(name).suffix.casefold() not in SUPPORTED_SUFFIXES:
        name = f"{name}.zip"
    return name[:512] or "document"


def _is_zip_download(filename: str, content_type: str, link: _CosinexLink) -> bool:
    return link.is_archive or filename.casefold().endswith(".zip") or "zip" in content_type.casefold()


class CosinexVmpSatelliteAdapter:
    """Cosinex VMPSatellite adapter using one cookie-backed session per tender.

    The adapter follows the public ``Vergabeunterlagen`` tab, accepts Wicket
    ``ILinkListener``/``IResourceListener`` download URLs without extension
    filtering, reads the real filename/MIME from response headers, and prefers
    the portal's "all documents" ZIP (ClamAV-scanned and safely expanded by the
    shared document ingestor).
    """

    def __init__(
        self,
        owner: PortalDocumentFetcher,
        stored: StoredTender,
        portal_url: str,
        *,
        client: httpx.AsyncClient | None = None,
        actor: str = "system:cosinex",
        timeline_seed: dict[str, datetime | None] | None = None,
        errors_seed: list[str] | None = None,
        documents_url: str | None = None,
    ) -> None:
        self.owner = owner
        self.stored = stored
        self.portal_url = portal_url
        self.actor = actor
        self.timeline_seed = dict(timeline_seed or owner._timeline_values(stored))
        self.errors_seed = list(errors_seed or [])
        self._owns_client = client is None
        self._client = client or httpx.AsyncClient(
            timeout=owner.settings.scraper_timeout_seconds,
            follow_redirects=True,
            cookies=httpx.Cookies(),
        )
        metadata = stored.tender.metadata or {}
        scraper_cls = type(
            "CosinexVmpSatelliteScraper",
            (BaseScraper,),
            {
                "portal_name": str(metadata.get("portal") or "cosinex"),
                "portal_code": str(metadata.get("portal_code") or "COSINEX"),
            },
        )
        self.scraper = scraper_cls(owner.settings, owner.storage, client=self._client)
        self.documents_url = (
            _clean_url(documents_url)
            if documents_url
            else _clean_url(stored.tender.documents_url)
            if stored.tender.documents_url
            else None
        )

    async def fetch(self) -> PortalFetchResult:
        try:
            return await self._fetch()
        finally:
            if self._owns_client:
                await self._client.aclose()

    async def _fetch(self) -> PortalFetchResult:
        errors: list[str] = list(self.errors_seed)
        text_chunks: list[str] = [row.extracted_text for row in self.stored.documents if row.extracted_text]
        fetched_rows: list[TenderDocument] = []
        skipped = 0
        login_required = False
        timeline = dict(self.timeline_seed)

        try:
            overview = await self.scraper.fetch(self.portal_url, archive=False)
        except Exception as exc:
            raise ValueError(f"portal notice could not be fetched: {exc}") from exc
        text_chunks.append(overview.text)
        if is_login_wall(
            overview.text,
            status_code=overview.status_code,
            final_url=overview.final_url,
        ):
            login_required = True
            errors.append("portal notice requires login")
        else:
            tab_url = _cosinex_tab_url(overview.text, overview.final_url)
            if tab_url:
                self.documents_url = tab_url

        documents_page = None
        if not login_required and _is_documents_page(overview.final_url):
            documents_page = overview
        elif not login_required and self.documents_url:
            try:
                documents_page = await self.scraper.fetch(self.documents_url, archive=False)
            except ScraperHTTPError as exc:
                if exc.status_code in {401, 403}:
                    login_required = True
                    errors.append("procurement documents page requires login")
                else:
                    errors.append(f"procurement documents page failed: {exc}")
            except Exception as exc:
                errors.append(f"procurement documents page failed: {exc}")

        if documents_page is not None:
            text_chunks.append(documents_page.text)
            if is_login_wall(
                documents_page.text,
                status_code=documents_page.status_code,
                final_url=documents_page.final_url,
            ):
                login_required = True
                errors.append("procurement documents page requires login")
            elif not login_required:
                links = _extract_cosinex_links(documents_page.text, documents_page.final_url)
                archive_ok = False
                archives = [link for link in links if link.is_archive]
                files = [link for link in links if not link.is_archive]
                for link in archives[:1]:
                    existing_archive = self._existing_archive(link)
                    if existing_archive is not None:
                        fetched_rows.append(existing_archive)
                        for child in self.stored.documents:
                            if child.parent_document_id == existing_archive.id and child.extracted_text:
                                text_chunks.append(child.extracted_text)
                        archive_ok = True
                        break
                    try:
                        rows = await self._download_and_ingest(link)
                    except _CosinexLoginRequired:
                        login_required = True
                        errors.append("Cosinex download requires login")
                        break
                    except Exception as exc:
                        errors.append(f"{link.label or link.url}: ZIP download failed: {exc}")
                        skipped += 1
                        continue
                    fetched_rows.extend(rows)
                    for row in rows:
                        if row.extracted_text:
                            text_chunks.append(row.extracted_text)
                    archive_ok = len(rows) > 1
                    if archive_ok:
                        break
                if not archive_ok and not login_required:
                    for link in files[: self.owner.settings.scraper_max_attachments]:
                        try:
                            rows = await self._download_and_ingest(link)
                        except _CosinexLoginRequired:
                            login_required = True
                            errors.append("Cosinex download requires login")
                            break
                        except Exception as exc:
                            errors.append(
                                f"{link.filename_hint or link.label or link.url}: "
                                f"document download failed: {exc}"
                            )
                            skipped += 1
                            continue
                        fetched_rows.extend(rows)
                        for row in rows:
                            if row.extracted_text:
                                text_chunks.append(row.extracted_text)

        timeline = timeline_from_documents(
            timeline,
            text_chunks,
            publication_date=self.stored.tender.publication_date,
        )
        return await self.owner._persist_result(
            self.stored.tender.id,
            self.stored,
            documents_url=self.documents_url,
            timeline=timeline,
            fetched_rows=fetched_rows,
            skipped=skipped,
            login_required=login_required,
            errors=errors,
            actor=self.actor,
        )

    def _existing_archive(self, link: _CosinexLink) -> TenderDocument | None:
        """Reuse a clean previously expanded ZIP instead of adding a duplicate parent."""

        expected = (link.filename_hint or "").casefold()
        documents: tuple[TenderDocument, ...] = self.stored.documents
        children = {row.parent_document_id for row in documents if row.parent_document_id}
        for row in documents:
            if (
                row.filename.casefold().endswith(".zip")
                and (not expected or row.filename.casefold() == expected)
                and row.clamav_status is ClamAVStatus.CLEAN
                and row.id in children
            ):
                return row
        return None

    async def _download(
        self,
        link: _CosinexLink,
    ) -> tuple[bytes, str, str]:
        response = await self.scraper.fetch_response(link.url)
        content_type = (
            response.headers.get("Content-Type", "application/octet-stream").split(";", 1)[0].strip()
        )
        if "text/html" in content_type or "application/xhtml" in content_type:
            if is_login_wall(
                response.text,
                status_code=response.status_code,
                final_url=str(response.url),
            ):
                raise _CosinexLoginRequired("Cosinex download redirected to login")
            raise ValueError("Cosinex document URL returned HTML instead of a file")
        content = response.content
        if not content:
            raise ValueError("Cosinex document URL returned an empty response")
        if len(content) > self.owner.settings.document_max_download_mb * 1024 * 1024:
            raise ValueError(f"Cosinex document exceeds {self.owner.settings.document_max_download_mb} MB")
        filename = _cosinex_filename_for_response(response, link)
        return content, filename, content_type or "application/octet-stream"

    async def _download_and_ingest(self, link: _CosinexLink) -> list[TenderDocument]:
        data, filename, content_type = await self._download(link)
        is_zip = _is_zip_download(filename, content_type, link)
        rows = await self.owner.ingestor.ingest(
            tender_id=self.stored.tender.id,
            filename=filename,
            data=data,
            source=DocumentSource.PORTAL_AUTO,
            document_group=(DocumentGroup.FURTHER_DOCUMENTS if is_zip else link.document_group),
            relative_path=None if is_zip else link.relative_path,
            mime_type=content_type,
        )
        return rows


_OV_HOST = "oeffentlichevergabe.de"
_OV_NOTICE_ID_RE = re.compile(
    r"[0-9a-f]{8}-[0-9a-f]{4}-[1-5][0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}",
    re.IGNORECASE,
)


def _is_oeffentlichevergabe_url(url: str) -> bool:
    host = urlsplit(url).netloc.casefold().split(":", 1)[0]
    return host == _OV_HOST or host.endswith(f".{_OV_HOST}")


def _ov_notice_id(stored: StoredTender, portal_url: str) -> str | None:
    query = parse_qs(urlsplit(portal_url).query)
    candidates = [
        *(query.get("noticeId") or []),
        str((stored.tender.metadata or {}).get("portal_id") or ""),
        str(getattr(stored.tender, "tender_number", "") or "").removeprefix("OV-"),
        portal_url,
    ]
    for candidate in candidates:
        match = _OV_NOTICE_ID_RE.search(str(candidate))
        if match is not None:
            return match.group(0).casefold()
    return None


def _ov_datetime(value: object) -> datetime | None:
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        return datetime.fromisoformat(value.strip().replace("Z", "+00:00")).astimezone(UTC)
    except ValueError:
        return None


def _ov_ocds_payload(payload: object) -> tuple[dict[str, datetime | None], str | None]:
    """Read milestones and the external documents link from an OCDS release."""

    timeline: dict[str, datetime | None] = {}
    documents_url: str | None = None
    if not isinstance(payload, dict):
        return timeline, documents_url
    published = _ov_datetime(payload.get("publishedDate"))
    if published is not None:
        timeline["published_at"] = published
    releases = payload.get("releases")
    release = releases[0] if isinstance(releases, list) and releases else {}
    if not isinstance(release, dict):
        return timeline, documents_url
    release_date = _ov_datetime(release.get("date"))
    if release_date is not None:
        timeline.setdefault("published_at", release_date)
    tender = release.get("tender")
    if not isinstance(tender, dict):
        return timeline, documents_url
    documents = tender.get("documents")
    if isinstance(documents, list):
        for document in documents:
            if not isinstance(document, dict):
                continue
            raw_url = document.get("url")
            if isinstance(raw_url, str) and raw_url.strip():
                documents_url = urljoin("https://oeffentlichevergabe.de/", raw_url.strip())
                break
    lots = tender.get("lots")
    if isinstance(lots, list):
        for lot in lots:
            if not isinstance(lot, dict):
                continue
            period = lot.get("contractPeriod")
            if not isinstance(period, dict):
                continue
            start = _ov_datetime(period.get("startDate"))
            end = _ov_datetime(period.get("endDate"))
            if start is not None:
                timeline.setdefault("contract_start_at", start)
            if end is not None:
                timeline.setdefault("contract_end_at", end)
            if start is not None or end is not None:
                break
    return timeline, documents_url


def _sessionless_path(url: str) -> str:
    return strip_session_id(urlsplit(url).path)


def _is_direct_file_url(url: str) -> bool:
    suffix = Path(_sessionless_path(url)).suffix.casefold()
    return suffix in SUPPORTED_SUFFIXES


class OeffentlicheVergabeAdapter:
    """Resolve the public BKMS notice payload before touching its document page."""

    def __init__(
        self,
        owner: PortalDocumentFetcher,
        stored: StoredTender,
        portal_url: str,
        *,
        client: httpx.AsyncClient | None = None,
        actor: str = "system:oeffentlichevergabe",
    ) -> None:
        self.owner = owner
        self.stored = stored
        self.portal_url = portal_url
        self.actor = actor
        self._owns_client = client is None
        self._client = client or httpx.AsyncClient(
            timeout=owner.settings.scraper_timeout_seconds,
            follow_redirects=True,
            cookies=httpx.Cookies(),
        )
        scraper_cls = type(
            "OeffentlicheVergabeScraper",
            (BaseScraper,),
            {"portal_name": "oeffentlichevergabe.de", "portal_code": "OV"},
        )
        self.scraper = scraper_cls(owner.settings, owner.storage, client=self._client)
        self.notice_id = _ov_notice_id(stored, portal_url)

    async def fetch(self) -> PortalFetchResult:
        try:
            return await self._fetch()
        finally:
            if self._owns_client:
                await self._client.aclose()

    async def _fetch(self) -> PortalFetchResult:
        errors: list[str] = []
        text_chunks: list[str] = [row.extracted_text for row in self.stored.documents if row.extracted_text]
        fetched_rows: list[TenderDocument] = []
        skipped = 0
        login_required = False
        timeline = self.owner._timeline_values(self.stored)
        documents_url = (
            _clean_url(self.stored.tender.documents_url) if self.stored.tender.documents_url else None
        )
        api_base = f"https://oeffentlichevergabe.de/api/notices/{self.notice_id}" if self.notice_id else None

        if self.notice_id is None:
            errors.append("oeffentlichevergabe noticeId could not be determined")
        else:
            assert api_base is not None
            eforms: TEDNoticeData | None = None
            ocds: object | None = None
            try:
                page = await self.scraper.fetch(f"{api_base}?format=eforms", archive=False)
                eforms = parse_ted_notice_xml(page.content)
            except Exception as exc:
                errors.append(f"oeffentlichevergabe eForms API failed: {exc}")
            try:
                page = await self.scraper.fetch(f"{api_base}?format=ocds", archive=False)
                ocds = json.loads(page.content)
            except Exception as exc:
                errors.append(f"oeffentlichevergabe OCDS API failed: {exc}")

            if eforms is not None:
                timeline = merge_missing_milestones(
                    timeline,
                    {
                        key: value
                        for key, value in {
                            "published_at": eforms.published_at,
                            "questions_deadline_at": eforms.questions_deadline_at,
                            "submission_deadline": eforms.submission_deadline,
                            "bid_opening_at": eforms.bid_opening_at,
                            "contract_start_at": eforms.contract_start_at,
                            "contract_end_at": eforms.contract_end_at,
                        }.items()
                        if value is not None
                    },
                )
                documents_url = eforms.documents_url or documents_url
            ocds_timeline, ocds_documents_url = _ov_ocds_payload(ocds)
            timeline = merge_missing_milestones(timeline, ocds_timeline)
            documents_url = ocds_documents_url or documents_url

        if api_base is not None:
            try:
                artifact = await self.scraper.download_attachment(
                    f"{api_base}?format=pdf",
                    filename=f"Bekanntmachung-{self.notice_id}.pdf",
                )
                rows = await self.owner.ingestor.ingest(
                    tender_id=self.stored.tender.id,
                    filename=artifact.filename,
                    data=artifact.content,
                    source=DocumentSource.PORTAL_AUTO,
                    document_group=DocumentGroup.ANNOUNCEMENT,
                    relative_path=None,
                    mime_type=artifact.content_type,
                )
                fetched_rows.extend(rows)
                for row in rows:
                    if row.extracted_text:
                        text_chunks.append(row.extracted_text)
            except Exception as exc:
                errors.append(f"oeffentlichevergabe notice PDF failed: {exc}")

        cosinex_unavailable = False
        if documents_url and _is_cosinex_url(documents_url):
            try:
                result = await CosinexVmpSatelliteAdapter(
                    self.owner,
                    self.stored,
                    documents_url,
                    client=self._client,
                    actor=self.actor,
                    timeline_seed=timeline,
                    errors_seed=errors,
                    documents_url=documents_url,
                ).fetch()
            except Exception as exc:
                cosinex_unavailable = True
                errors.append(f"external Cosinex documents portal failed: {exc}")
            else:
                result.documents_fetched += len(fetched_rows)
                result.document_rows = [*result.document_rows, *fetched_rows]
                return result

        if documents_url and not cosinex_unavailable:
            try:
                if _is_direct_file_url(documents_url):
                    artifact = await self.scraper.download_attachment(documents_url)
                    rows = await self.owner.ingestor.ingest(
                        tender_id=self.stored.tender.id,
                        filename=artifact.filename,
                        data=artifact.content,
                        source=DocumentSource.PORTAL_AUTO,
                        document_group=classify_document_group(artifact.filename),
                        relative_path=None,
                        mime_type=artifact.content_type,
                    )
                    fetched_rows.extend(rows)
                else:
                    page = await self.scraper.fetch(documents_url, archive=False)
                    text_chunks.append(page.text)
                    if is_login_wall(
                        page.text,
                        status_code=page.status_code,
                        final_url=page.final_url,
                    ):
                        login_required = True
                        errors.append("procurement documents page requires login")
                    else:
                        candidates = extract_document_candidates(page.text, page.final_url)
                        archives = [
                            candidate
                            for candidate in candidates
                            if candidate.filename.casefold().endswith(".zip")
                        ]
                        files = [
                            candidate
                            for candidate in candidates
                            if not candidate.filename.casefold().endswith(".zip")
                        ]
                        archive_ok = False
                        for candidate in archives[:1]:
                            try:
                                artifact = await self.scraper.download_attachment(
                                    candidate.url,
                                    filename=candidate.filename,
                                )
                                rows = await self.owner.ingestor.ingest(
                                    tender_id=self.stored.tender.id,
                                    filename=artifact.filename,
                                    data=artifact.content,
                                    source=DocumentSource.PORTAL_AUTO,
                                    document_group=DocumentGroup.FURTHER_DOCUMENTS,
                                    relative_path=None,
                                    mime_type=artifact.content_type,
                                )
                            except Exception as exc:
                                errors.append(f"{candidate.filename}: ZIP download failed: {exc}")
                                skipped += 1
                                continue
                            fetched_rows.extend(rows)
                            for row in rows:
                                if row.extracted_text:
                                    text_chunks.append(row.extracted_text)
                            archive_ok = len(rows) > 1
                            if archive_ok:
                                break
                        if not archive_ok:
                            for candidate in files[: self.owner.settings.scraper_max_attachments]:
                                try:
                                    artifact = await self.scraper.download_attachment(
                                        candidate.url,
                                        filename=candidate.filename,
                                    )
                                    rows = await self.owner.ingestor.ingest(
                                        tender_id=self.stored.tender.id,
                                        filename=artifact.filename,
                                        data=artifact.content,
                                        source=DocumentSource.PORTAL_AUTO,
                                        document_group=candidate.document_group,
                                        relative_path=None,
                                        mime_type=artifact.content_type,
                                    )
                                except Exception as exc:
                                    errors.append(f"{candidate.filename}: document download failed: {exc}")
                                    skipped += 1
                                    continue
                                fetched_rows.extend(rows)
                                for row in rows:
                                    if row.extracted_text:
                                        text_chunks.append(row.extracted_text)
                        if not candidates:
                            errors.append(
                                f"procurement documents page exposed no public file links: {documents_url}"
                            )
            except ScraperHTTPError as exc:
                if exc.status_code in {401, 403}:
                    login_required = True
                    errors.append("procurement documents page requires login")
                else:
                    errors.append(f"procurement documents page failed: {exc}")
            except Exception as exc:
                errors.append(f"procurement documents page failed: {exc}")

        timeline = timeline_from_documents(
            timeline,
            text_chunks,
            publication_date=self.stored.tender.publication_date,
        )
        return await self.owner._persist_result(
            self.stored.tender.id,
            self.stored,
            documents_url=documents_url,
            timeline=timeline,
            fetched_rows=fetched_rows,
            skipped=skipped,
            login_required=login_required,
            errors=errors,
            actor=self.actor,
        )
