"""PDF text, table and OCR extraction shared by quote and tender parsing.

The deterministic quote parser understands pipe-separated tables, so this module
renders PDF tables as ``cell | cell`` rows next to the page text. Text-layer
extraction (``pypdf``) is the primary path; ``pdfplumber`` adds table structure
and an optional OCR fallback covers scanned pages when Tesseract is installed.
"""

from __future__ import annotations

import io
import logging
from dataclasses import dataclass
from functools import lru_cache
from typing import Any

from pypdf import PdfReader

__all__ = ["PdfTextResult", "extract_pdf_text", "ocr_available"]

logger = logging.getLogger("yasmina.pdf_text")

_MIN_PAGE_TEXT_CHARS = 24


@dataclass(frozen=True, slots=True)
class PdfTextResult:
    """Bounded PDF extraction output with provenance counters."""

    text: str | None
    page_count: int
    table_count: int
    ocr_pages: int
    truncated: bool
    error: str | None = None


def _bounded(value: str, limit: int) -> tuple[str, bool]:
    if len(value) <= limit:
        return value, False
    return value[:limit], True


@lru_cache(maxsize=1)
def _ocr_engine() -> tuple[Any, Any] | None:
    """Return ``(pytesseract, PIL.Image)`` when a working Tesseract is present."""

    try:
        import pytesseract
        from PIL import Image
    except Exception:  # pragma: no cover - optional dependency
        return None
    try:
        pytesseract.get_tesseract_version()
    except Exception:  # pragma: no cover - host without tesseract binary
        return None
    return pytesseract, Image


def ocr_available() -> bool:
    """True when the optional OCR toolchain (pytesseract + Tesseract) is usable."""

    return _ocr_engine() is not None


def _ocr_text(image: Any) -> str:
    engine = _ocr_engine()
    if engine is None:
        return ""
    pytesseract, _image_module = engine
    for language in ("deu+eng", "eng"):
        try:
            return str(pytesseract.image_to_string(image, lang=language)).strip()
        except Exception:  # pragma: no cover - missing traineddata
            continue
    return ""


def _render_page_image(data: bytes, index: int) -> Any | None:
    """Render one PDF page to a PIL image through pdfplumber/pypdfium2."""

    try:
        import pdfplumber
    except Exception:  # pragma: no cover - optional dependency
        return None
    try:
        with pdfplumber.open(io.BytesIO(data)) as pdf:
            if index >= len(pdf.pages):
                return None
            return pdf.pages[index].to_image(resolution=200).original
    except Exception:  # pragma: no cover - renderer unavailable
        logger.debug("pdf page rendering failed", exc_info=True)
        return None


def _pdfplumber_tables(data: bytes, *, max_pages: int) -> dict[int, list[list[list[str]]]]:
    """Extract tables per page index; empty when pdfplumber is unavailable."""

    try:
        import pdfplumber
    except Exception:  # pragma: no cover - optional dependency
        return {}
    try:
        with pdfplumber.open(io.BytesIO(data)) as pdf:
            tables: dict[int, list[list[list[str]]]] = {}
            for index, page in enumerate(pdf.pages):
                if index >= max_pages:
                    break
                try:
                    found = page.extract_tables()
                except Exception:
                    logger.debug("pdf table extraction failed page=%s", index, exc_info=True)
                    continue
                rendered: list[list[list[str]]] = []
                for table in found:
                    rows: list[list[str]] = []
                    for row in table or []:
                        cells = [
                            " ".join(str(cell or "").split()) for cell in (row or []) if cell is not None
                        ]
                        if any(cells):
                            rows.append(cells)
                    if len(rows) >= 2:
                        rendered.append(rows)
                if rendered:
                    tables[index] = rendered
            return tables
    except Exception:
        logger.debug("pdfplumber open failed", exc_info=True)
        return {}


def extract_pdf_text(
    data: bytes,
    *,
    text_limit: int = 200_000,
    max_pages: int = 30,
    ocr_enabled: bool = True,
) -> PdfTextResult:
    """Extract bounded PDF text with table rows and an OCR fallback."""

    try:
        reader = PdfReader(io.BytesIO(data))
        if reader.is_encrypted:
            try:
                reader.decrypt("")
            except Exception as exc:
                raise ValueError("PDF is password protected") from exc
        page_count = len(reader.pages)
    except Exception as exc:
        return PdfTextResult(None, 0, 0, 0, False, str(exc))

    tables = _pdfplumber_tables(data, max_pages=max_pages)
    use_ocr = ocr_enabled and ocr_available()
    pages: list[str] = []
    table_count = sum(len(found) for found in tables.values())
    ocr_pages = 0
    for index, page in enumerate(reader.pages):
        if index >= max_pages:
            break
        try:
            text = page.extract_text() or ""
        except Exception:
            text = ""
        text = text.strip()
        if len(text) < _MIN_PAGE_TEXT_CHARS and use_ocr:
            image = _render_page_image(data, index)
            if image is not None:
                ocr_text = _ocr_text(image)
                if len(ocr_text) > len(text):
                    text = ocr_text
                    ocr_pages += 1
        sections: list[str] = []
        if text:
            sections.append(text)
        for table in tables.get(index, []):
            rows = [" | ".join(cells) for cells in table]
            sections.append("[Table]\n" + "\n".join(rows))
        if sections:
            pages.append(f"[Page {index + 1}]\n" + "\n".join(sections))

    combined = "\n\n".join(pages)
    text, truncated = _bounded(combined, text_limit)
    return PdfTextResult(
        text=text or None,
        page_count=page_count,
        table_count=table_count,
        ocr_pages=ocr_pages,
        truncated=truncated,
    )
