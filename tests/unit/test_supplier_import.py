"""Excel supplier import parsing and template tests."""

from __future__ import annotations

from io import BytesIO

import pytest
from openpyxl import Workbook, load_workbook

from src.services.supplier_import import (
    SupplierImportError,
    build_supplier_template,
    parse_supplier_workbook,
)


def workbook_bytes(rows: list[list[object]], *, title: str = "Suppliers") -> bytes:
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = title
    for row in rows:
        sheet.append(row)
    output = BytesIO()
    workbook.save(output)
    workbook.close()
    return output.getvalue()


def test_template_has_canonical_headers_and_instructions() -> None:
    data = build_supplier_template()
    workbook = load_workbook(BytesIO(data), read_only=True)

    headers = [cell.value for cell in workbook["Suppliers"][1]]
    assert headers[:4] == ["name", "legal_name", "email", "phone"]
    assert "contact_email" in headers
    assert "is_active" in headers
    assert [cell.value for cell in workbook["Instructions"][1]] == [
        "Column",
        "Required",
        "Format / example",
    ]
    workbook.close()


def test_parse_supplier_workbook_accepts_aliases_and_primary_contact() -> None:
    data = workbook_bytes(
        [
            [
                "Supplier name",
                "E-mail",
                "PLZ",
                "Ort",
                "Country",
                "Delivery",
                "Active",
                "Ansprechpartner",
                "contact_mail",
            ],
            [
                "Hygiene Partner Nord GmbH",
                "orders@hygiene.example",
                "04109",
                "Leipzig",
                "de",
                7,
                "TRUE",
                "Erika Muster",
                "erika@hygiene.example",
            ],
            [None, None, None, None, None, None, None, None, None],
        ]
    )

    rows = parse_supplier_workbook(data)

    assert len(rows) == 1
    row = rows[0]
    assert row.row_number == 2
    assert row.payload.name == "Hygiene Partner Nord GmbH"
    assert row.payload.country_code == "DE"
    assert row.payload.delivery_days == 7
    assert row.payload.contacts[0].name == "Erika Muster"
    assert row.payload.contacts[0].is_primary is True


def test_parse_supplier_workbook_reads_website_and_product_categories() -> None:
    data = workbook_bytes(
        [
            ["name", "website", "product_categories"],
            [
                "Tissue Supplier",
                "https://tissue.example",
                "Tissue; Paper towels, Napkins",
            ],
        ]
    )

    row = parse_supplier_workbook(data)[0]

    assert row.payload.website == "https://tissue.example"
    assert row.payload.product_categories == ["tissue", "paper_towels", "napkins"]


def test_parse_supplier_workbook_accepts_german_category_headers() -> None:
    data = workbook_bytes(
        [
            ["Firma", "Webseite", "Kategorien", "Land"],
            [
                "Hygiene Nord",
                "https://hygiene.example",
                "Müllsäcke; Paper Towels",
                "de",
            ],
        ]
    )

    row = parse_supplier_workbook(data)[0]

    assert row.payload.website == "https://hygiene.example"
    assert row.payload.country_code == "DE"
    assert row.payload.product_categories == ["muellsaecke", "paper_towels"]


def test_parse_supplier_workbook_reports_validation_problems() -> None:
    data = workbook_bytes(
        [
            ["name", "email", "delivery_days"],
            ["Valid Supplier", "valid@example.de", 3],
            ["", "not-an-email", "soon"],
            ["Valid Supplier", "duplicate@example.de", 2],
        ]
    )

    with pytest.raises(SupplierImportError) as excinfo:
        parse_supplier_workbook(data)

    message = str(excinfo.value)
    assert "Row 3" in message
    assert "Row 4: supplier name duplicates row 2." in message


def test_parse_supplier_workbook_rejects_unknown_columns_and_empty_sheets() -> None:
    unknown = workbook_bytes([["name", "mystery"], ["Supplier", "x"]])
    with pytest.raises(SupplierImportError, match="Unknown column"):
        parse_supplier_workbook(unknown)

    empty = workbook_bytes([["name"]])
    with pytest.raises(SupplierImportError, match="no supplier rows"):
        parse_supplier_workbook(empty)


def test_parse_supplier_workbook_requires_contact_name_for_contact_details() -> None:
    data = workbook_bytes(
        [
            ["name", "contact_email"],
            ["Supplier", "contact@example.de"],
        ]
    )

    with pytest.raises(SupplierImportError, match="Contact name is required"):
        parse_supplier_workbook(data)
