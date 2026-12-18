"""Embed an uploaded raster logo into ReportLab PDF headers."""

from __future__ import annotations

from io import BytesIO

from reportlab.lib.units import mm
from reportlab.lib.utils import ImageReader
from reportlab.platypus import Image, Spacer, Table, TableStyle

__all__ = ["build_pdf_logo", "header_with_logo"]


def build_pdf_logo(
    logo: tuple[bytes, str] | None,
    *,
    max_width: float = 34 * mm,
    max_height: float = 14 * mm,
) -> Image | None:
    """Return a scaled ReportLab image for PNG/JPEG bytes, or None to fall back."""

    if logo is None:
        return None
    data, content_type = logo
    if content_type not in {"image/png", "image/jpeg"} or not data:
        return None
    try:
        width, height = ImageReader(BytesIO(data)).getSize()
        if width <= 0 or height <= 0:
            return None
        scale = min(max_width / width, max_height / height)
        return Image(BytesIO(data), width=width * scale, height=height * scale)
    except Exception:
        return None


def header_with_logo(
    company_paragraph: object,
    logo: tuple[bytes, str] | None,
    *,
    width: float = 110 * mm,
) -> object:
    """Stack the optional logo above the company header paragraph."""

    image = build_pdf_logo(logo)
    if image is None:
        return company_paragraph
    block = Table([[image], [Spacer(1, 4)], [company_paragraph]], colWidths=[width])
    block.setStyle(
        TableStyle(
            [
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
                ("LEFTPADDING", (0, 0), (-1, -1), 0),
                ("RIGHTPADDING", (0, 0), (-1, -1), 0),
                ("TOPPADDING", (0, 0), (-1, -1), 0),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 0),
            ]
        )
    )
    return block
