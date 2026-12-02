"""Unit tests for full-dataset XLSX/PDF export builders."""

from __future__ import annotations

from datetime import UTC, date, datetime
from decimal import Decimal
from io import BytesIO

from openpyxl import load_workbook

from src.services.data_exports import (
    ExportColumn,
    ExportDataset,
    ExportTable,
    build_pdf,
    build_xlsx,
    format_currency_eur,
    format_date_de,
    safe_excel_text,
)


def make_dataset() -> ExportDataset:
    wins = ExportTable(
        name="Winners Summary",
        title="Winning companies",
        columns=(
            ExportColumn("winner_name", "Winner", weight=3),
            ExportColumn("wins", "Wins", kind="int"),
            ExportColumn("volume", "Awarded volume", kind="currency"),
            ExportColumn("share", "Win share", kind="percent"),
            ExportColumn("award_date", "Latest award", kind="date"),
        ),
        rows=[
            {
                "winner_name": '=HYPERLINK("https://evil.example")',
                "wins": 4,
                "volume": Decimal("125000.50"),
                "share": 66.7,
                "award_date": date(2026, 3, 12),
            },
            {
                "winner_name": "Clean GmbH",
                "wins": 2,
                "volume": Decimal("50000.00"),
                "share": 33.3,
                "award_date": date(2025, 11, 1),
            },
        ],
    )
    awards = ExportTable(
        name="All Awarded Contracts",
        title="Awarded contracts",
        columns=(
            ExportColumn("notice_id", "Notice ID"),
            ExportColumn("title", "Tender title", wrap=True),
        ),
        rows=[{"notice_id": "123-2026", "title": "Rahmenvertrag Reinigung"}],
    )
    return ExportDataset(
        filename_base="yasmina-market-winners",
        title="Market Winners",
        tables=(wins, awards),
        filters={"Year": "2026", "Bundesland": "Bayern"},
    )


def test_xlsx_has_metadata_sheets_and_formula_protection() -> None:
    generated = datetime(2026, 12, 2, 10, 30, tzinfo=UTC)
    data = build_xlsx(make_dataset(), generated_at=generated)
    workbook = load_workbook(BytesIO(data))

    assert workbook.sheetnames == ["Winners Summary", "All Awarded Contracts"]
    winners = workbook["Winners Summary"]
    assert winners["A1"].value == "Winning companies"
    assert winners["A2"].value == "Generated: 02.12.2026 10:30 UTC"
    assert winners["A3"].value == "Total records: 2"
    assert winners["A4"].value == "Filters: Year: 2026, Bundesland: Bayern"
    assert winners["A6"].value == "Winner"
    assert winners["A7"].value == '\'=HYPERLINK("https://evil.example")'
    assert winners["B7"].value == 4
    assert winners["C7"].value == 125000.50
    assert winners["E7"].value.date() == date(2026, 3, 12)

    contracts = workbook["All Awarded Contracts"]
    assert contracts["A3"].value == "Total records: 1"
    assert contracts["A7"].value == "123-2026"
    assert format_currency_eur(Decimal("1234.5")) == "1.234,50 €"
    assert format_date_de(date(2026, 1, 2)) == "02.01.2026"
    assert safe_excel_text("+49 123") == "'+49 123"


def test_pdf_is_valid_and_non_empty() -> None:
    data = build_pdf(make_dataset(), generated_at=datetime(2026, 12, 2, tzinfo=UTC))
    assert data.startswith(b"%PDF-")
    assert b"Market Winners" in data
    assert len(data) > 1000
