"""PDF text/table extraction and PDF-attachment quote parsing."""

from __future__ import annotations

import io

import pytest
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.pdfgen import canvas
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

import src.services.pdf_text as pdf_text
from src.models.enums import DocumentExtractionStatus, EmailQuoteParseStatus
from src.services.email_quote_parser import (
    QuoteAttachmentText,
    attachment_source_label,
    parse_supplier_quote,
)
from src.services.pdf_text import extract_pdf_text, ocr_available
from src.services.tender_documents import extract_document_text


def _quote_pdf() -> bytes:
    buffer = io.BytesIO()
    document = SimpleDocTemplate(buffer, pagesize=A4)
    styles = getSampleStyleSheet()
    table = Table(
        [
            ["Pos.", "Artikel / Spezifikation", "Verkaufseinheit (VE)", "Preis je VE", "MOQ", "Lieferzeit"],
            [
                "1",
                "Toilettenpapier, 3-lagig, weiß",
                "Karton mit 64 Rollen",
                "25,60 €",
                "5 Kartons",
                "5-7 Werktage",
            ],
            [
                "2",
                "Kosmetiktücher, 2-lagig",
                "Karton mit 30 Boxen",
                "21,00 €",
                "5 Kartons",
                "5-7 Werktage",
            ],
        ],
        colWidths=[30, 180, 110, 70, 60, 80],
    )
    table.setStyle(
        TableStyle(
            [
                ("GRID", (0, 0), (-1, -1), 0.5, colors.black),
                ("FONTSIZE", (0, 0), (-1, -1), 8),
            ]
        )
    )
    document.build(
        [
            Paragraph("Angebot 1778283", styles["Heading2"]),
            Spacer(1, 8),
            table,
            Spacer(1, 8),
            Paragraph("Zahlungsbedingungen: 14 Tage netto ab Rechnungsdatum.", styles["BodyText"]),
            Paragraph("Angebotsgültigkeit: Bis einschließlich 14.12.2026.", styles["BodyText"]),
        ]
    )
    return buffer.getvalue()


def _blank_pdf() -> bytes:
    buffer = io.BytesIO()
    document = SimpleDocTemplate(buffer, pagesize=A4)
    document.build([Spacer(1, 24)])
    return buffer.getvalue()


def test_extract_pdf_text_reads_text_and_tables() -> None:
    result = extract_pdf_text(_quote_pdf())

    assert result.error is None
    assert result.page_count == 1
    assert result.table_count >= 1
    assert result.ocr_pages == 0
    text = result.text or ""
    assert "Angebot 1778283" in text
    assert "Toilettenpapier" in text
    assert "25,60" in text
    assert "[Table]" in text
    assert " | " in text


def test_extract_pdf_text_rejects_a_corrupt_file() -> None:
    result = extract_pdf_text(b"this is not a pdf")

    assert result.text is None
    assert result.error is not None
    assert result.page_count == 0


def test_tender_document_extraction_delegates_to_the_pdf_reader() -> None:
    result = extract_document_text("angebot.pdf", _quote_pdf())

    assert result.status is DocumentExtractionStatus.EXTRACTED
    assert result.metadata["page_count"] == 1
    assert int(result.metadata["table_count"]) >= 1
    assert result.metadata["ocr_pages"] == 0
    assert "Toilettenpapier" in (result.text or "")


def test_scanned_pdf_falls_back_to_ocr(monkeypatch: pytest.MonkeyPatch) -> None:
    class FakeOcr:
        @staticmethod
        def image_to_string(image: object, *, lang: str) -> str:
            assert lang
            return "Lieferzeit: 5 Werktage"

    monkeypatch.setattr(pdf_text, "_ocr_engine", lambda: (FakeOcr, object))
    monkeypatch.setattr(pdf_text, "_render_page_image", lambda data, index: object())

    assert ocr_available() is True
    result = extract_pdf_text(_blank_pdf())

    assert result.error is None
    assert result.ocr_pages == 1
    assert "Lieferzeit: 5 Werktage" in (result.text or "")


def test_pdf_attachment_quote_is_parsed_with_source_attribution() -> None:
    extracted = extract_pdf_text(_quote_pdf())
    attachment = QuoteAttachmentText(filename="angebot-1778283.pdf", text=extracted.text or "")

    parsed = parse_supplier_quote(
        subject="Re: RFQ TED-297828-2026",
        body_text="Please see the attached quotation.",
        attachments=(attachment,),
    )

    assert parsed.status is EmailQuoteParseStatus.EXTRACTED
    assert len(parsed.quote.line_items) >= 2
    first = parsed.quote.line_items[0]
    assert first.description.startswith("Toilettenpapier")
    assert first.unit_price_net == "25.6"
    assert first.minimum_order_quantity == "5 Kartons"
    assert parsed.quote.lead_time_text is not None
    assert parsed.quote.payment_terms == "14 Tage netto ab Rechnungsdatum."
    assert parsed.quote.quotation_validity is not None
    evidence = " ".join(parsed.quote.source_evidence)
    assert "PDF attachment: angebot-1778283.pdf" in evidence
    assert "email_body" in evidence or "subject" in evidence


def test_attachment_source_labels_distinguish_pdf_files() -> None:
    assert attachment_source_label("quote.pdf") == "PDF attachment: quote.pdf"
    assert attachment_source_label("QUOTE.PDF") == "PDF attachment: QUOTE.PDF"
    assert attachment_source_label("quote.xlsx") == "Attachment: quote.xlsx"


def _fragmented_quote_pdf() -> bytes:
    buffer = io.BytesIO()
    document = canvas.Canvas(buffer, pagesize=A4)
    y = 780
    document.setFont("Helvetica-Bold", 11)
    document.drawString(50, y, "Quotation Q-2026-001")
    y -= 25
    document.setFont("Helvetica", 9)
    rows = [
        ["Item", "Description", "Qty", "Unit", "Unit Price", "Total"],
        ["1", "Toilet paper 3-ply", "100", "rolls", "12.50", "1,250.00"],
        ["2", "Paper towels", "40", "packs", "8.75", "350.00"],
        ["3", "Waste bags 120L", "50", "rolls", "4.20", "210.00"],
    ]
    xs = [50, 95, 300, 345, 400, 480]
    for row in rows:
        y -= 18
        for x, cell in zip(xs, row, strict=False):
            document.drawString(x, y, cell)
    y -= 30
    document.drawString(50, y, "Subtotal: 1,810.00 EUR")
    y -= 15
    document.drawString(50, y, "VAT 19%: 343.90 EUR")
    y -= 15
    document.drawString(50, y, "Total: 2,153.90 EUR")
    y -= 30
    document.drawString(50, y, "Payment terms: Net 30")
    y -= 15
    document.drawString(50, y, "Lead time: 5-7 working days")
    y -= 15
    document.drawString(50, y, "Validity: 30 days")
    document.showPage()
    document.save()
    return buffer.getvalue()


def test_borderless_table_rows_reach_the_quote_parser() -> None:
    result = extract_pdf_text(_fragmented_quote_pdf())

    text = result.text or ""
    assert "[Page 1]" in text
    assert "1 Toilet paper 3-ply 100 rolls 12.50 1,250.00" in text
    assert "Subtotal: 1,810.00" in text

    parsed = parse_supplier_quote(
        subject="RFQ TED-297828-2026",
        body_text="Please find attached our quotation.",
        attachments=(QuoteAttachmentText("Q-2026-001_Quotation_EN.pdf", text),),
    )

    assert parsed.status is EmailQuoteParseStatus.EXTRACTED
    assert parsed.quote.quote_reference == "Q-2026-001"
    assert parsed.quote.total_amount_net == "2153.9"
    assert parsed.quote.payment_terms == "Net 30"
    assert parsed.quote.lead_time_text == "5-7 working days"
    assert parsed.quote.quotation_validity == "30 days"
    assert len(parsed.quote.line_items) == 3
    first = parsed.quote.line_items[0]
    assert first.description == "Toilet paper 3-ply"
    assert first.quantity == "100"
    assert first.unit == "rolls"
    assert first.unit_price_net == "12.5"
    assert first.total_net == "1250"
    assert all(
        evidence.startswith("PDF attachment: Q-2026-001_Quotation_EN.pdf")
        for evidence in parsed.quote.source_evidence
        if evidence.startswith("PDF attachment")
    )
