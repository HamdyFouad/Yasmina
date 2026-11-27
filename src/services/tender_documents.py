"""Safe tender-document acquisition, extraction and persistence."""

from __future__ import annotations

import csv
import hashlib
import io
import mimetypes
import re
import tempfile
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

import xlrd
from defusedxml import ElementTree
from openpyxl import load_workbook
from pypdf import PdfReader
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.concurrency import run_in_threadpool

from src.config import Settings
from src.integrations.clamav_client import ClamAVError, ClamAVScanner
from src.integrations.minio_client import MinioObjectStorage, ObjectStorageError
from src.models.enums import (
    ClamAVStatus,
    DocumentAccessStatus,
    DocumentExtractionStatus,
    DocumentGroup,
    DocumentSource,
)
from src.models.orm import Tender as TenderORM
from src.models.orm import TenderDocument
from src.parsers.gaeb_parser import parse_gaeb
from src.repositories.tender_repository import StoredTender

__all__ = [
    "DocumentIngestionError",
    "DocumentRejectedError",
    "DocumentIngestor",
    "ExtractedFile",
    "ExtractionResult",
    "ZipEntry",
    "ZipSafetyError",
    "classify_document_group",
    "detect_mime_type",
    "documents_hash",
    "extract_document_text",
    "load_tender_document",
    "safe_unpack_zip",
    "supported_document_suffixes",
    "SUPPORTED_SUFFIXES",
]


class TenderDocumentError(RuntimeError):
    """Raised when the stored source cannot be read or parsed."""


class DocumentIngestionError(RuntimeError):
    """Raised when a tender document cannot be stored or extracted."""


class DocumentRejectedError(DocumentIngestionError):
    """Raised when ClamAV quarantines a document."""


class ZipSafetyError(ValueError):
    """Raised when an archive violates the ZIP safety policy."""


SUPPORTED_SUFFIXES = frozenset({".zip", ".pdf", ".xlsx", ".xls", ".csv", ".docx", ".x83", ".d83", ".x84"})
_REQUIREMENT_SHEET_WORDS = (
    "eignung",
    "ausschluss",
    "bewerb",
    "leistungs",
    "verzeichnis",
    "preis",
    "position",
    "anforder",
    "requirement",
    "criteria",
)


def supported_document_suffixes() -> frozenset[str]:
    return SUPPORTED_SUFFIXES


def detect_mime_type(filename: str) -> str:
    suffix = Path(filename).suffix.casefold()
    explicit = {
        ".x83": "application/xml",
        ".d83": "application/xml",
        ".x84": "application/xml",
        ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        ".xls": "application/vnd.ms-excel",
        ".zip": "application/zip",
    }
    return explicit.get(suffix) or mimetypes.guess_type(filename)[0] or "application/octet-stream"


@dataclass(frozen=True, slots=True)
class ExtractionResult:
    text: str | None
    metadata: dict[str, Any]
    status: DocumentExtractionStatus
    error: str | None = None


@dataclass(frozen=True, slots=True)
class ExtractedFile:
    filename: str
    data: bytes
    mime_type: str


@dataclass(frozen=True, slots=True)
class ZipEntry:
    filename: str
    data: bytes
    parent_archive: str | None
    depth: int
    relative_path: str | None = None


_ANNOUNCEMENT_HINTS = (
    "bekanntmachung",
    "bekanntmachungstext",
    "notice",
    "veroeffentlichung",
    "veröffentlichung",
    "announcement",
)


def classify_document_group(
    filename: str,
    *,
    relative_path: str | None = None,
    explicit: DocumentGroup | None = None,
) -> DocumentGroup:
    """Classify a tender file as the official notice or further documents."""

    if explicit is not None:
        return explicit
    haystack = f"{relative_path or ''}/{filename}".casefold()
    if any(hint in haystack for hint in _ANNOUNCEMENT_HINTS):
        return DocumentGroup.ANNOUNCEMENT
    return DocumentGroup.FURTHER_DOCUMENTS


def _bounded(text: str, limit: int) -> tuple[str, bool]:
    if len(text) <= limit:
        return text, False
    return text[:limit], True


def _clean_name(value: str) -> str:
    return Path(value.replace("\\", "/")).name.replace("\x00", "") or "document"


def _bounded_filename(value: str) -> str:
    """Keep a filename inside the DB/minio key limits without losing its suffix."""

    name = _clean_name(value)
    if len(name) <= 512:
        return name
    suffix = Path(name).suffix[:32]
    return f"{name[: 512 - len(suffix)]}{suffix}"


def _bounded_relative_path(value: str | None) -> str | None:
    if not value:
        return None
    return value.replace("\\", "/")[:500]


def _zip_member_name(info: zipfile.ZipInfo) -> str:
    raw = info.filename.replace("\\", "/")
    if not raw or "\x00" in raw:
        raise ZipSafetyError("archive contains an invalid empty filename")
    if raw.startswith("/") or re.match(r"^[A-Za-z]:", raw):
        raise ZipSafetyError(f"zip-slip absolute path rejected: {raw}")
    parts = [part for part in raw.split("/") if part not in {"", "."}]
    if any(part == ".." for part in parts):
        raise ZipSafetyError(f"zip-slip traversal rejected: {raw}")
    if not parts:
        raise ZipSafetyError("archive contains an invalid empty filename")
    return "/".join(parts)


def safe_unpack_zip(
    data: bytes,
    *,
    max_depth: int = 2,
    max_files: int = 100,
    max_uncompressed_bytes: int = 100 * 1024 * 1024,
    max_ratio: float = 200.0,
) -> list[ZipEntry]:
    """Return safely extracted archive entries, rejecting traversal and zip bombs.

    Entries are returned in archive order and include nested ZIP contents up to
    ``max_depth``. A nested ZIP itself is also returned so it can be persisted as
    a child document.
    """

    found: list[ZipEntry] = []
    total = 0

    def walk(payload: bytes, *, depth: int, parent: str | None) -> None:
        nonlocal total
        try:
            archive = zipfile.ZipFile(io.BytesIO(payload))
        except (zipfile.BadZipFile, OSError) as exc:
            raise ZipSafetyError("invalid ZIP archive") from exc
        with archive:
            for info in archive.infolist():
                if info.is_dir():
                    continue
                if len(found) >= max_files:
                    raise ZipSafetyError(f"archive exceeds {max_files} files")
                if (info.external_attr >> 16) & 0o170000 == 0o120000:
                    raise ZipSafetyError("archive contains a symbolic link")
                name = _zip_member_name(info)
                if info.file_size < 0:
                    raise ZipSafetyError("archive contains a negative file size")
                if info.compress_size > 0 and info.file_size / info.compress_size > max_ratio:
                    raise ZipSafetyError("archive compression ratio exceeds the safety limit")
                total += info.file_size
                if total > max_uncompressed_bytes:
                    raise ZipSafetyError("archive exceeds the uncompressed-size limit")
                try:
                    with archive.open(info) as handle:
                        member = handle.read(info.file_size + 1)
                except (RuntimeError, OSError, zipfile.BadZipFile) as exc:
                    raise ZipSafetyError(f"cannot read archive member {name}") from exc
                if len(member) != info.file_size:
                    raise ZipSafetyError(f"archive member size mismatch: {name}")
                found.append(
                    ZipEntry(
                        filename=_clean_name(name),
                        data=member,
                        parent_archive=parent,
                        depth=depth,
                        relative_path=name,
                    )
                )
                if Path(name).suffix.casefold() == ".zip":
                    if depth >= max_depth:
                        raise ZipSafetyError(f"nested ZIP depth exceeds {max_depth}")
                    walk(member, depth=depth + 1, parent=_clean_name(name))

    walk(data, depth=1, parent=None)
    return found


def _pdf_text(data: bytes, limit: int) -> ExtractionResult:
    try:
        reader = PdfReader(io.BytesIO(data))
        if reader.is_encrypted:
            try:
                reader.decrypt("")
            except Exception as exc:
                raise ValueError("PDF is password protected") from exc
        pages: list[str] = []
        for number, page in enumerate(reader.pages, start=1):
            text = page.extract_text() or ""
            if text.strip():
                pages.append(f"[Page {number}]\n{text.strip()}")
        text, truncated = _bounded("\n\n".join(pages), limit)
        return ExtractionResult(
            text=text or None,
            metadata={"page_count": len(reader.pages), "truncated": truncated},
            status=DocumentExtractionStatus.EXTRACTED if text else DocumentExtractionStatus.UNSUPPORTED,
        )
    except Exception as exc:
        return ExtractionResult(None, {}, DocumentExtractionStatus.FAILED, str(exc))


def _cell_text(value: Any) -> str:
    if value is None:
        return ""
    return re.sub(r"\s+", " ", str(value)).strip()


def _xlsx_text(data: bytes, limit: int) -> ExtractionResult:
    try:
        workbook = load_workbook(io.BytesIO(data), read_only=True, data_only=True)
    except Exception as exc:
        return ExtractionResult(None, {}, DocumentExtractionStatus.FAILED, str(exc))
    parts: list[str] = []
    sheet_names = list(workbook.sheetnames)
    ordered = sorted(
        sheet_names,
        key=lambda name: not any(word in name.casefold() for word in _REQUIREMENT_SHEET_WORDS),
    )
    try:
        for sheet_name in ordered:
            sheet = workbook[sheet_name]
            parts.append(f"[Sheet: {sheet_name}]")
            rows = 0
            for row in sheet.iter_rows(values_only=True):
                values = [_cell_text(value) for value in row[:40]]
                line = " | ".join(value for value in values if value)
                if not line:
                    continue
                parts.append(line)
                rows += 1
                if rows >= 300:
                    parts.append("[Sheet truncated]")
                    break
    finally:
        workbook.close()
    text, truncated = _bounded("\n".join(parts), limit)
    return ExtractionResult(
        text=text or None,
        metadata={"sheet_names": sheet_names, "truncated": truncated},
        status=DocumentExtractionStatus.EXTRACTED if text else DocumentExtractionStatus.UNSUPPORTED,
    )


def _xls_text(data: bytes, limit: int) -> ExtractionResult:
    try:
        workbook = xlrd.open_workbook(file_contents=data)
    except Exception as exc:
        return ExtractionResult(None, {}, DocumentExtractionStatus.FAILED, str(exc))
    parts: list[str] = []
    names = workbook.sheet_names()
    for sheet_name in names:
        sheet = workbook.sheet_by_name(sheet_name)
        parts.append(f"[Sheet: {sheet_name}]")
        for row_index in range(min(sheet.nrows, 300)):
            values = [_cell_text(value) for value in sheet.row_values(row_index)[:40]]
            line = " | ".join(value for value in values if value)
            if line:
                parts.append(line)
    text, truncated = _bounded("\n".join(parts), limit)
    return ExtractionResult(
        text=text or None,
        metadata={"sheet_names": names, "truncated": truncated},
        status=DocumentExtractionStatus.EXTRACTED if text else DocumentExtractionStatus.UNSUPPORTED,
    )


def _csv_text(data: bytes, limit: int) -> ExtractionResult:
    decoded: str | None = None
    for encoding in ("utf-8-sig", "cp1252"):
        try:
            decoded = data.decode(encoding)
            break
        except UnicodeDecodeError:
            continue
    if decoded is None:
        return ExtractionResult(None, {}, DocumentExtractionStatus.FAILED, "unsupported CSV encoding")
    rows = csv.reader(io.StringIO(decoded))
    parts: list[str] = []
    for index, row in enumerate(rows):
        if index >= 500:
            break
        line = " | ".join(_cell_text(value) for value in row if _cell_text(value))
        if line:
            parts.append(line)
    text, truncated = _bounded("\n".join(parts), limit)
    return ExtractionResult(
        text=text or None,
        metadata={"row_count": min(index + 1, 500), "truncated": truncated},
        status=DocumentExtractionStatus.EXTRACTED if text else DocumentExtractionStatus.UNSUPPORTED,
    )


def _docx_text(data: bytes, limit: int) -> ExtractionResult:
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            xml = archive.read("word/document.xml")
    except (KeyError, zipfile.BadZipFile, OSError) as exc:
        return ExtractionResult(None, {}, DocumentExtractionStatus.FAILED, f"invalid DOCX: {exc}")
    try:
        root = ElementTree.fromstring(xml)
    except ElementTree.ParseError as exc:
        return ExtractionResult(None, {}, DocumentExtractionStatus.FAILED, f"invalid DOCX XML: {exc}")
    namespace = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
    parts: list[str] = []
    paragraphs = 0
    tables = 0
    for paragraph in root.iter(f"{namespace}p"):
        text = "".join(node.text or "" for node in paragraph.iter(f"{namespace}t")).strip()
        if text:
            parts.append(text)
            paragraphs += 1
    for table in root.iter(f"{namespace}tbl"):
        tables += 1
        parts.append("[Table]")
        for row_index, row in enumerate(table.iter(f"{namespace}tr")):
            if row_index >= 100:
                break
            cells = []
            for cell in row.iter(f"{namespace}tc"):
                cells.append("".join(node.text or "" for node in cell.iter(f"{namespace}t")).strip())
            line = " | ".join(cell for cell in cells if cell)
            if line:
                parts.append(line)
    text, truncated = _bounded("\n".join(parts), limit)
    return ExtractionResult(
        text=text or None,
        metadata={"paragraph_count": paragraphs, "table_count": tables, "truncated": truncated},
        status=DocumentExtractionStatus.EXTRACTED if text else DocumentExtractionStatus.UNSUPPORTED,
    )


def _gaeb_text(data: bytes, limit: int, suffix: str) -> ExtractionResult:
    tmp = Path(tempfile.gettempdir()) / f"{uuid4().hex}{suffix}"
    tmp.write_bytes(data)
    try:
        parsed = parse_gaeb(tmp)
    except Exception as exc:
        return ExtractionResult(None, {}, DocumentExtractionStatus.FAILED, str(exc))
    finally:
        tmp.unlink(missing_ok=True)
    lines = [
        f"{item.position_number} | {item.short_text} | {item.long_text or ''} | "
        f"{item.quantity} {item.unit.value}"
        for item in parsed.tender.items
    ]
    text, truncated = _bounded("\n".join(lines), limit)
    return ExtractionResult(
        text=text or None,
        metadata={
            "gaeb_positions": len(parsed.tender.items),
            "source_version": parsed.source_version,
            "truncated": truncated,
        },
        status=DocumentExtractionStatus.EXTRACTED if text else DocumentExtractionStatus.UNSUPPORTED,
    )


def extract_document_text(
    filename: str,
    data: bytes,
    *,
    text_limit: int = 200_000,
) -> ExtractionResult:
    """Extract bounded, citation-friendly text from one supported file."""

    suffix = Path(filename).suffix.casefold()
    if suffix == ".pdf":
        return _pdf_text(data, text_limit)
    if suffix == ".xlsx":
        return _xlsx_text(data, text_limit)
    if suffix == ".xls":
        return _xls_text(data, text_limit)
    if suffix == ".csv":
        return _csv_text(data, text_limit)
    if suffix == ".docx":
        return _docx_text(data, text_limit)
    if suffix in {".x83", ".d83", ".x84"}:
        return _gaeb_text(data, text_limit, suffix)
    if suffix == ".zip":
        return ExtractionResult(
            text=None,
            metadata={"archive": True},
            status=DocumentExtractionStatus.PENDING,
        )
    return ExtractionResult(None, {}, DocumentExtractionStatus.UNSUPPORTED)


def documents_hash(documents: list[TenderDocument]) -> str:
    """Hash document identity and extraction state for stale-evaluation checks."""

    canonical = "\n".join(
        f"{item.id}|{item.sha256}|{item.extraction_status.value}|{item.source.value}"
        for item in sorted(documents, key=lambda row: str(row.id))
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _object_name(tender_id: UUID, filename: str, digest: str) -> str:
    safe = re.sub(r"[^A-Za-z0-9._-]+", "_", _clean_name(filename))[:180] or "document"
    return f"tender-documents/{tender_id}/{digest[:2]}/{uuid4().hex}-{safe}"


class DocumentIngestor:
    """Store, scan and extract tender documents with one database transaction."""

    def __init__(
        self,
        session: AsyncSession,
        storage: MinioObjectStorage,
        scanner: ClamAVScanner,
        settings: Settings,
    ) -> None:
        self.session = session
        self.storage = storage
        self.scanner = scanner
        self.settings = settings

    async def _quarantine(
        self,
        *,
        tender_id: UUID,
        filename: str,
        data: bytes,
        source: DocumentSource,
        parent_id: UUID | None,
        signature: str | None,
    ) -> TenderDocument:
        row = TenderDocument(
            tender_id=tender_id,
            parent_document_id=parent_id,
            filename=_clean_name(filename),
            mime_type=detect_mime_type(filename),
            byte_size=len(data),
            sha256=hashlib.sha256(data).hexdigest(),
            minio_object_key="",
            source=source,
            clamav_status=ClamAVStatus.QUARANTINED,
            extraction_status=DocumentExtractionStatus.FAILED,
            extraction_error=f"ClamAV quarantine: {signature or 'malware detected'}",
            extraction_metadata={"signature": signature},
        )
        self.session.add(row)
        await self.session.commit()
        raise DocumentRejectedError(f"{filename} rejected by ClamAV ({signature or 'malware'})")

    async def ingest(
        self,
        *,
        tender_id: UUID,
        filename: str,
        data: bytes,
        source: DocumentSource = DocumentSource.MANUAL_UPLOAD,
        document_group: DocumentGroup | None = None,
        relative_path: str | None = None,
        parent_id: UUID | None = None,
        mime_type: str | None = None,
        scan: Any | None = None,
        _depth: int = 0,
        expand_zip: bool = True,
    ) -> list[TenderDocument]:
        filename = _bounded_filename(filename)
        relative_path = _bounded_relative_path(relative_path)
        resolved_mime = (mime_type or detect_mime_type(filename)).split(";", 1)[0].strip()[:128]
        resolved_mime = resolved_mime or "application/octet-stream"
        if len(data) > self.settings.document_max_download_mb * 1024 * 1024:
            raise DocumentIngestionError(f"{filename} exceeds {self.settings.document_max_download_mb} MB")
        if Path(filename).suffix.casefold() not in SUPPORTED_SUFFIXES:
            raise DocumentIngestionError(f"unsupported document type: {filename}")
        digest = hashlib.sha256(data).hexdigest()
        existing = (
            (
                await self.session.execute(
                    select(TenderDocument).where(
                        TenderDocument.tender_id == tender_id,
                        TenderDocument.sha256 == digest,
                        TenderDocument.clamav_status == ClamAVStatus.CLEAN,
                    )
                )
            )
            .scalars()
            .first()
        )
        if existing is not None:
            return [existing]
        if scan is None:
            try:
                scan = await self.scanner.scan_bytes(data)
            except ClamAVError as exc:
                raise DocumentIngestionError(f"malware scanner unavailable: {exc}") from exc
        if not scan.clean:
            await self._quarantine(
                tender_id=tender_id,
                filename=filename,
                data=data,
                source=source,
                parent_id=parent_id,
                signature=scan.signature,
            )
        object_name = _object_name(tender_id, filename, digest)
        try:
            await self.storage.put_bytes(object_name, data, resolved_mime)
        except ObjectStorageError as exc:
            raise DocumentIngestionError(f"cannot store {filename}: {exc}") from exc
        result = extract_document_text(
            filename,
            data,
            text_limit=self.settings.document_text_limit,
        )
        row = TenderDocument(
            tender_id=tender_id,
            parent_document_id=parent_id,
            filename=_clean_name(filename),
            mime_type=resolved_mime,
            byte_size=len(data),
            sha256=digest,
            minio_object_key=object_name,
            source=source,
            document_group=classify_document_group(
                filename,
                relative_path=relative_path,
                explicit=document_group,
            ),
            relative_path=relative_path,
            clamav_status=ClamAVStatus.CLEAN,
            extraction_status=result.status,
            extracted_text=result.text,
            extraction_metadata=result.metadata,
            extraction_error=result.error,
        )
        self.session.add(row)
        await self.session.flush()
        created = [row]

        if filename.casefold().endswith(".zip") and expand_zip:
            try:
                entries = safe_unpack_zip(
                    data,
                    max_depth=self.settings.document_max_zip_depth,
                    max_files=self.settings.document_max_files,
                    max_uncompressed_bytes=self.settings.document_max_uncompressed_mb * 1024 * 1024,
                )
            except ZipSafetyError as exc:
                row.extraction_status = DocumentExtractionStatus.FAILED
                row.extraction_error = str(exc)
                await self.session.commit()
                raise DocumentIngestionError(str(exc)) from exc
            archive_ids: dict[str | None, UUID] = {None: row.id}
            row.extraction_status = DocumentExtractionStatus.EXTRACTED
            row.extraction_metadata = {
                **row.extraction_metadata,
                "children": len(entries),
                "nested_depth": max((entry.depth for entry in entries), default=0),
            }
            for entry in entries:
                if _depth >= self.settings.document_max_zip_depth:
                    break
                if Path(entry.filename).suffix.casefold() not in SUPPORTED_SUFFIXES:
                    continue
                parent = archive_ids.get(entry.parent_archive, row.id)
                # ``safe_unpack_zip`` already returned every nested member, so a
                # nested ZIP row itself must not expand its children again.
                children = await self.ingest(
                    tender_id=tender_id,
                    filename=entry.filename,
                    data=entry.data,
                    source=DocumentSource.ZIP_EXTRACTED,
                    parent_id=parent,
                    relative_path=entry.relative_path,
                    _depth=_depth + 1,
                    expand_zip=False,
                )
                created.extend(children)
                if Path(entry.filename).suffix.casefold() == ".zip" and children:
                    nested = children[0]
                    nested_children = [item for item in entries if item.parent_archive == entry.filename]
                    nested.extraction_status = DocumentExtractionStatus.EXTRACTED
                    nested.extraction_metadata = {
                        **nested.extraction_metadata,
                        "children": len(nested_children),
                        "nested_depth": max((item.depth for item in nested_children), default=entry.depth),
                    }
                    archive_ids[entry.filename] = nested.id

        access_status = (
            DocumentAccessStatus.DOWNLOADED
            if source is DocumentSource.PORTAL_AUTO
            else DocumentAccessStatus.MANUAL_UPLOADED
        )
        tender = await self.session.get(TenderORM, tender_id)
        if tender is not None:
            tender.document_access_status = access_status
        await self.session.commit()
        return created


async def _load_tender_document(
    stored: StoredTender,
    storage: MinioObjectStorage,
) -> StoredTender:
    """Return ``stored`` with its GAEB document parsed from MinIO when needed."""

    if stored.document is not None or not stored.source_object:
        return stored

    suffix = Path(stored.source_filename or stored.source_object).suffix.lower()
    if suffix not in {".x83", ".d83"}:
        return stored

    try:
        data = await storage.get_bytes(stored.source_object)
    except ObjectStorageError as exc:
        raise TenderDocumentError(str(exc)) from exc

    tmp = Path(tempfile.gettempdir()) / f"{uuid4().hex}{suffix}"
    tmp.write_bytes(data)
    try:
        parsed = await run_in_threadpool(parse_gaeb, tmp)
    except Exception as exc:
        raise TenderDocumentError(f"cannot rehydrate GAEB source: {exc}") from exc
    finally:
        tmp.unlink(missing_ok=True)

    return StoredTender(
        tender=stored.tender,
        document=parsed.document,
        source_filename=stored.source_filename,
        source_path=stored.source_path,
        source_object=stored.source_object,
        document_access_status=stored.document_access_status,
        qualification=stored.qualification,
        documents=stored.documents,
    )


async def load_tender_document(
    stored: StoredTender,
    storage: MinioObjectStorage,
) -> StoredTender:
    """Backward-compatible async wrapper for GAEB rehydration."""

    return await _load_tender_document(stored, storage)
