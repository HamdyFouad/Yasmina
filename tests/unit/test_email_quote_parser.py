"""Supplier quotation extraction from HTML, text tables and LLM enrichment."""

from __future__ import annotations

from decimal import Decimal

import pytest

from src.config import Settings
from src.models.email_quotes import ExtractedQuoteLine, ExtractedQuoteTier, ExtractedSupplierQuote
from src.models.enums import EmailQuoteParseStatus
from src.services.email_accounts import strip_html
from src.services.email_quote_parser import (
    EmailQuoteParser,
    QuoteAttachmentText,
    _parse_decimal,
    parse_supplier_quote,
)

LIVE_STYLE_HTML = """
<div>
  <p>Guten Tag,</p>
  <p>Angebotsnummer: 1778283</p>
  <table>
    <thead>
      <tr><th>Pos.</th><th>Artikel / Spezifikation</th><th>Verkaufseinheit (VE)</th>
      <th>Preis je VE</th><th>Staffelpreis</th><th>MOQ</th><th>Lieferzeit</th></tr>
    </thead>
    <tbody>
      <tr><td>1</td><td>Toilettenpapier, 3-lagig, 250 Blatt/Rolle</td>
        <td>Karton mit 64 Rollen</td><td>25,60 €</td><td>Ab 30 Kartons: 24,32 €</td>
        <td>5 Kartons</td><td>5–7 Werktage</td></tr>
      <tr><td>2</td><td>Kosmetiktücher, 2-lagig, 100 Tücher/Box</td>
        <td>Karton mit 30 Boxen</td><td>21,00 €</td><td>Ab 40 Kartons: 19,95 €</td>
        <td>5 Kartons</td><td>5–7 Werktage</td></tr>
    </tbody>
  </table>
  <p>Zahlungsbedingungen: 14 Tage netto ab Rechnungsdatum.</p>
  <p>Angebotsgültigkeit: Bis einschließlich 14.12.2026.</p>
</div>
"""


def test_html_table_quote_extracts_lines_and_commercial_terms() -> None:
    parsed = parse_supplier_quote(
        subject="Re: RFQ TED-297828-2026",
        body_text="Angebotsnummer: 1778283\nZahlungsbedingungen: 14 Tage netto.",
        body_html=LIVE_STYLE_HTML,
    )

    assert parsed.status is EmailQuoteParseStatus.EXTRACTED
    quote = parsed.quote
    assert len(quote.line_items) == 2
    first = quote.line_items[0]
    assert first.position_number == "1"
    assert "Toilettenpapier" in first.description
    assert first.unit_price_net == "25.6"
    assert first.unit == "Karton mit 64 Rollen"
    assert first.pack_size == 64
    assert first.minimum_order_quantity == "5 Kartons"
    assert first.volume_tiers[0].min_quantity == "30"
    assert first.volume_tiers[0].unit_price_net == "24.32"
    assert first.lead_time_text == "5–7 Werktage"
    assert quote.quote_reference == "1778283"
    assert quote.lead_time_days == 7
    assert quote.minimum_order_quantity == "5 Kartons"
    assert quote.payment_terms == "14 Tage netto."
    assert quote.quotation_validity is not None
    assert "14.12.2026" in quote.quotation_validity
    assert quote.confidence >= 0.8
    assert quote.source_evidence


def test_pack_size_volume_tiers_and_incoterms_are_extracted() -> None:
    parsed = parse_supplier_quote(
        subject="Supplier quotation",
        body_text=(
            "Incoterms: DAP\n"
            "Pos. | Artikel | Menge | VE | Preis je VE | Pack size | Staffelpreis\n"
            "1 | Toilettenpapier 3-lagig | 10 | Karton | 25,60 | 64 | Ab 30 Kartons: 24,32\n"
        ),
    )

    assert parsed.status is EmailQuoteParseStatus.EXTRACTED
    line = parsed.quote.line_items[0]
    assert line.pack_size == 64
    assert [(tier.min_quantity, tier.unit_price_net) for tier in line.volume_tiers] == [("30", "24.32")]
    assert parsed.quote.incoterms == "DAP"


def test_attachment_text_table_extracts_quantity_and_total() -> None:
    attachment = QuoteAttachmentText(
        filename="quote.csv",
        text=(
            "[Sheet: Quote]\n"
            "Pos. | Artikel | Menge | VE | Preis je VE\n"
            "1.1 | Nitrilhandschuhe blau | 10 | Karton | 12,50\n"
        ),
    )

    parsed = parse_supplier_quote(
        subject="RFQ TENDER-2",
        body_text="Please see the attached quotation.",
        attachments=(attachment,),
    )

    assert parsed.status is EmailQuoteParseStatus.EXTRACTED
    line = parsed.quote.line_items[0]
    assert line.position_number == "1.1"
    assert line.quantity == "10"
    assert line.unit == "Karton"
    assert line.unit_price_net == "12.5"
    assert line.total_net == "125"
    assert line.source == "Attachment: quote.csv"


def test_message_without_prices_is_no_quote_found() -> None:
    parsed = parse_supplier_quote(
        subject="Re: RFQ TENDER-3",
        body_text="Thank you, we will review the request and come back to you.",
    )

    assert parsed.status is EmailQuoteParseStatus.NO_QUOTE_FOUND
    assert parsed.quote.line_items == []
    assert parsed.quote.total_amount_net is None
    assert parsed.quote.confidence == 0.0


def test_pdf_attachment_wins_over_the_earlier_body_quote() -> None:
    attachment = QuoteAttachmentText(
        filename="updated-quote.pdf",
        text=(
            "[Page 1]\n"
            "Pos. | Artikel | Menge | Preis je VE\n"
            "1 | Nitrilhandschuhe blau | 10 | 12,50\n"
            "Lieferzeit: 3 Werktage\n"
            "Zahlungsbedingungen: 10 Tage netto.\n"
        ),
    )

    parsed = parse_supplier_quote(
        subject="Re: RFQ TENDER-5",
        body_text=(
            "Please find the updated PDF quotation attached.\n"
            "Pos. | Artikel | Menge | Preis je VE\n"
            "1 | Nitrilhandschuhe blau | 10 | 10,00\n"
            "Lieferzeit: 10 Werktage\n"
        ),
        attachments=(attachment,),
    )

    assert parsed.status is EmailQuoteParseStatus.EXTRACTED
    assert parsed.quote.line_items[0].source == "PDF attachment: updated-quote.pdf"
    assert parsed.quote.line_items[0].unit_price_net == "12.5"
    assert parsed.quote.lead_time_text == "3 Werktage"
    assert parsed.quote.source_evidence[0].startswith("PDF attachment: updated-quote.pdf")


def test_strip_html_preserves_table_rows_for_reparsing() -> None:
    text = strip_html(
        "<p>Offer</p><table><tr><th>Pos.</th><th>Artikel</th><th>Preis je VE</th></tr>"
        "<tr><td>1</td><td>Papier</td><td>25,60 €</td></tr></table>"
    )

    assert "Offer" in text
    assert "Pos. | Artikel | Preis je VE" in text
    assert "1 | Papier | 25,60 €" in text


@pytest.mark.asyncio
async def test_llm_enrichment_fills_missing_quote_fields() -> None:
    class FakeLLM:
        def extract_supplier_quote(self, *, content: str, context: str) -> ExtractedSupplierQuote:
            assert "TENDER-4" in content
            assert "Supplier" in context
            return ExtractedSupplierQuote(
                line_items=[
                    ExtractedQuoteLine(
                        description="Handschuhe",
                        quantity="10",
                        unit="Karton",
                        unit_price_net="12.50",
                        total_net="125.00",
                        source="email_body",
                    )
                ],
                total_amount_net="125.00",
                payment_terms="30 days net",
                confidence=0.8,
                source_evidence=["Handschuhe 10 Karton 12.50"],
            )

    parser = EmailQuoteParser(
        Settings(_env_file=None, deepseek_api_key="test-key"),
        llm=FakeLLM(),  # type: ignore[arg-type]
    )
    parsed = await parser.parse(
        subject="RFQ TENDER-4",
        body_text="Please find our offer.",
        context="Supplier: Example GmbH",
    )

    assert parsed.status is EmailQuoteParseStatus.EXTRACTED
    assert parsed.quote.line_items[0].unit_price_net == "12.50"
    assert parsed.quote.total_amount_net == "125.00"
    assert parsed.quote.payment_terms == "30 days net"
    assert any(item.startswith("LLM:") for item in parsed.quote.source_evidence)


def test_fragmented_cell_lines_are_reconstructed() -> None:
    text = "\n".join(
        [
            "Quotation Q-2026-001",
            "Item",
            "Description",
            "Qty",
            "Unit",
            "Unit Price",
            "Total",
            "1",
            "Toilet paper 3-ply",
            "100",
            "rolls",
            "12.50",
            "1,250.00",
            "2",
            "Paper towels",
            "40",
            "packs",
            "8.75",
            "350.00",
            "Subtotal: 1,810.00 EUR",
            "VAT 19%: 343.90 EUR",
            "Total: 2,153.90 EUR",
            "Payment terms: Net 30",
        ]
    )
    parsed = parse_supplier_quote(
        subject="RFQ",
        body_text="see attached",
        attachments=(QuoteAttachmentText("quote.pdf", text),),
    )

    assert parsed.status is EmailQuoteParseStatus.EXTRACTED
    assert [line.description for line in parsed.quote.line_items] == [
        "Toilet paper 3-ply",
        "Paper towels",
    ]
    first = parsed.quote.line_items[0]
    assert first.quantity == "100"
    assert first.unit == "rolls"
    assert first.unit_price_net == "12.5"
    assert first.total_net == "1250"
    assert parsed.quote.total_amount_net == "2153.9"
    assert parsed.quote.quote_reference == "Q-2026-001"
    assert parsed.quote.payment_terms == "Net 30"


def test_english_pipe_table_headers_map_qty_and_prices() -> None:
    text = (
        "[Table]\n"
        "Item | Description | Qty | Unit | Unit Price | Total\n"
        "1 | Toilet paper 3-ply | 100 | rolls | 12.50 | 1,250.00\n"
    )
    parsed = parse_supplier_quote(
        subject="RFQ",
        body_text="see attached",
        attachments=(QuoteAttachmentText("quote.pdf", text),),
    )

    assert parsed.status is EmailQuoteParseStatus.EXTRACTED
    line = parsed.quote.line_items[0]
    assert line.description == "Toilet paper 3-ply"
    assert line.quantity == "100"
    assert line.unit == "rolls"
    assert line.unit_price_net == "12.5"
    assert line.total_net == "1250"
    assert parsed.quote.total_amount_net == "1250"


def test_parse_decimal_preserves_three_and_four_decimal_prices() -> None:
    assert _parse_decimal("0.045") == Decimal("0.045")
    assert _parse_decimal("0.0450") == Decimal("0.0450")
    assert _parse_decimal("-0.045") == Decimal("-0.045")
    assert _parse_decimal("0,0450") == Decimal("0.0450")
    # Non-zero integer prefixes followed by three digits remain thousands.
    assert _parse_decimal("1.250") == Decimal("1250")
    assert _parse_decimal("1.250,00") == Decimal("1250.00")
    assert _parse_decimal("1250.00") == Decimal("1250.00")


def test_volume_tiers_support_four_decimals_and_high_prices() -> None:
    parsed = parse_supplier_quote(
        subject="Supplier quotation",
        body_text=(
            "Pos. | Artikel | Menge | VE | Preis je VE | Staffelpreis\n"
            "1 | Toilettenpapier 3-lagig | 100 | Karton | 0,0450 | "
            "Ab 100: 0,0450; Ab 1000: 1.250,00\n"
        ),
    )

    line = parsed.quote.line_items[0]
    assert line.unit_price_net == "0.045"
    assert [(tier.min_quantity, tier.unit_price_net) for tier in line.volume_tiers] == [
        ("100", "0.045"),
        ("1000", "1250"),
    ]


def test_non_tabular_quote_extracts_pack_size_tiers_and_incoterms() -> None:
    parsed = parse_supplier_quote(
        subject="Supplier quotation",
        body_text=(
            "Incoterms: DAP\n"
            "Toilettenpapier 3-lagig 10 Karton 12,50\n"
            "Pack size: 64\n"
            "Staffelpreis: Ab 30 Kartons: 10,50\n"
        ),
    )

    assert parsed.status is EmailQuoteParseStatus.EXTRACTED
    line = parsed.quote.line_items[0]
    assert line.pack_size == 64
    assert [(tier.min_quantity, tier.unit_price_net) for tier in line.volume_tiers] == [("30", "10.5")]
    assert parsed.quote.incoterms == "DAP"


@pytest.mark.asyncio
async def test_llm_enrichment_merges_line_pack_size_tiers_and_incoterms() -> None:
    class FakeLLM:
        def extract_supplier_quote(self, *, content: str, context: str) -> ExtractedSupplierQuote:
            assert "TENDER-PACK" in content
            return ExtractedSupplierQuote(
                line_items=[
                    ExtractedQuoteLine(
                        description="Toilettenpapier 3-lagig",
                        quantity="10",
                        unit="Karton",
                        unit_price_net="12.50",
                        total_net="125.00",
                        pack_size=64,
                        volume_tiers=[ExtractedQuoteTier(min_quantity="30", unit_price_net="11.00")],
                        source="email_body",
                    )
                ],
                incoterms="DAP",
                confidence=0.8,
                source_evidence=["LLM tier"],
            )

    parser = EmailQuoteParser(
        Settings(_env_file=None, deepseek_api_key="test-key"),
        llm=FakeLLM(),  # type: ignore[arg-type]
    )
    parsed = await parser.parse(
        subject="RFQ TENDER-PACK",
        body_text=(
            "Pos. | Artikel | Menge | VE | Preis je VE\n1 | Toilettenpapier 3-lagig | 10 | Karton | 12,50\n"
        ),
        context="Supplier: Example GmbH",
    )

    line = parsed.quote.line_items[0]
    assert line.pack_size == 64
    assert [(tier.min_quantity, tier.unit_price_net) for tier in line.volume_tiers] == [("30", "11.00")]
    assert parsed.quote.incoterms == "DAP"
