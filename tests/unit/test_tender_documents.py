"""ZIP safety policy and multi-format tender document extraction."""

from __future__ import annotations

import io
import zipfile

import pytest
from openpyxl import Workbook

from src.models.enums import DocumentExtractionStatus
from src.services.tender_documents import (
    ZipSafetyError,
    detect_mime_type,
    extract_document_text,
    safe_unpack_zip,
)


def _zip(files: dict[str, bytes]) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for name, data in files.items():
            archive.writestr(name, data)
    return buffer.getvalue()


def test_rejects_zip_traversal() -> None:
    with pytest.raises(ZipSafetyError, match="zip-slip traversal"):
        safe_unpack_zip(_zip({"../evil.pdf": b"x"}))


def test_rejects_zip_absolute_path() -> None:
    with pytest.raises(ZipSafetyError, match="zip-slip absolute"):
        safe_unpack_zip(_zip({"/etc/passwd": b"x"}))


def test_rejects_zip_symlink() -> None:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        info = zipfile.ZipInfo("link.pdf")
        info.external_attr = 0o120777 << 16
        archive.writestr(info, b"target")
    with pytest.raises(ZipSafetyError, match="symbolic link"):
        safe_unpack_zip(buffer.getvalue())


def test_rejects_zip_bomb_ratio() -> None:
    payload = _zip({"bomb.txt": b"\0" * 1_000_000})
    with pytest.raises(ZipSafetyError, match="compression ratio"):
        safe_unpack_zip(payload, max_ratio=10)


def test_rejects_too_many_files_and_oversized_archives() -> None:
    payload = _zip({"a.txt": b"a", "b.txt": b"b", "c.txt": b"c"})
    with pytest.raises(ZipSafetyError, match="exceeds 2 files"):
        safe_unpack_zip(payload, max_files=2)
    with pytest.raises(ZipSafetyError, match="uncompressed-size"):
        safe_unpack_zip(payload, max_uncompressed_bytes=2)


def test_rejects_nested_depth_and_flattens_nested_entries() -> None:
    inner = _zip({"nested.txt": b"hello"})
    outer = _zip({"inner.zip": inner, "readme.pdf": b"pdf"})
    entries = safe_unpack_zip(outer, max_depth=2)
    names = [entry.filename for entry in entries]
    assert names == ["inner.zip", "nested.txt", "readme.pdf"]
    assert entries[1].parent_archive == "inner.zip"
    assert entries[1].depth == 2
    assert entries[1].relative_path == "nested.txt"
    with pytest.raises(ZipSafetyError, match="nested ZIP depth"):
        safe_unpack_zip(outer, max_depth=1)


def test_extracts_xlsx_sheets_and_csv() -> None:
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "Eignungskriterien"
    sheet.append(["Kriterium", "Anforderung"])
    sheet.append(["Referenzen", "mindestens 3"])
    buffer = io.BytesIO()
    workbook.save(buffer)
    workbook.close()

    xlsx = extract_document_text("criteria.xlsx", buffer.getvalue())
    assert xlsx.status is DocumentExtractionStatus.EXTRACTED
    assert "[Sheet: Eignungskriterien]" in (xlsx.text or "")
    assert "mindestens 3" in (xlsx.text or "")

    csv = extract_document_text("criteria.csv", b"Kriterium;Anforderung\nReferenzen;mindestens 3\n")
    assert csv.status is DocumentExtractionStatus.EXTRACTED
    assert "Referenzen" in (csv.text or "")


def test_extracts_docx_paragraphs_and_tables() -> None:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr(
            "word/document.xml",
            (
                '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
                "<w:body><w:p><w:r><w:t>Eignungskriterien</w:t></w:r></w:p>"
                "<w:tbl><w:tr><w:tc><w:p><w:r><w:t>Referenzen</w:t></w:r></w:p></w:tc>"
                "<w:tc><w:p><w:r><w:t>3</w:t></w:r></w:p></w:tc></w:tr></w:tbl>"
                "</w:body></w:document>"
            ),
        )
    result = extract_document_text("criteria.docx", buffer.getvalue())
    assert result.status is DocumentExtractionStatus.EXTRACTED
    assert "Eignungskriterien" in (result.text or "")
    assert "Referenzen | 3" in (result.text or "")


def test_unsupported_and_archive_types() -> None:
    assert extract_document_text("photo.png", b"\x89PNG").status is DocumentExtractionStatus.UNSUPPORTED
    archive = extract_document_text("bundle.zip", _zip({"a.pdf": b"x"}))
    assert archive.status is DocumentExtractionStatus.PENDING
    assert archive.metadata["archive"] is True


def test_detects_mime_types() -> None:
    assert detect_mime_type("tender.X83") == "application/xml"
    assert detect_mime_type("criteria.xlsx").endswith("spreadsheetml.sheet")
    assert detect_mime_type("unknown.bin") == "application/octet-stream"
