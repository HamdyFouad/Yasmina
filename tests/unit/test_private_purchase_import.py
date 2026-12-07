"""CSV import tests for the Private Purchases module."""

from __future__ import annotations

import csv
import io
from pathlib import Path

import pytest

from src.models.enums import PrivateCompanyType, PrivateRecordType
from src.services.private_purchase_import import (
    MAX_PRIVATE_IMPORT_ROWS,
    PRIVATE_IMPORT_COLUMNS,
    PrivateImportError,
    parse_private_purchase_csv,
)

SEED_FILE = Path(__file__).resolve().parents[2] / "data" / "private_purchases_seed.csv"


def make_csv(
    rows: list[dict[str, str]],
    *,
    headers: list[str] | None = None,
    delimiter: str = ",",
    bom: bool = False,
) -> bytes:
    columns = headers or list(PRIVATE_IMPORT_COLUMNS)
    buffer = io.StringIO()
    writer = csv.DictWriter(
        buffer,
        fieldnames=columns,
        delimiter=delimiter,
        lineterminator="\n",
        extrasaction="ignore",
    )
    writer.writeheader()
    for row in rows:
        writer.writerow({column: row.get(column, "") for column in columns})
    data = buffer.getvalue().encode("utf-8")
    return b"\xef\xbb\xbf" + data if bom else data


def base_row(**overrides: str) -> dict[str, str]:
    row = {
        "record_type": "corporate_buyer_portal",
        "company_name": "Beispiel Einkauf GmbH",
        "company_type": "private_enterprise",
        "source_url": "https://beispiel-einkauf.de/lieferanten",
        "title": "Lieferantenportal",
        "description": "Zentraler Einkauf fuer Hygieneartikel.",
        "cpv_categories": "waste_bags;cleaning_reinigung",
        "matched_keywords": "Einkauf;Hygiene",
        "street": "Musterstrasse 1",
        "postal_code": "10115",
        "city": "Berlin",
        "bundesland": "Berlin",
        "country": "DE",
        "contact_email": "einkauf@beispiel-einkauf.de",
        "contact_phone": "+49 30 123456",
        "website": "https://beispiel-einkauf.de",
    }
    row.update(overrides)
    return row


def test_seed_dataset_parses_without_errors() -> None:
    assert SEED_FILE.is_file()
    parsed = parse_private_purchase_csv(SEED_FILE.read_bytes(), filename=SEED_FILE.name)

    assert parsed.data_rows == 199
    assert len(parsed.rows) == 199
    assert parsed.skipped == 0
    assert parsed.errors == ()
    assert parsed.record_types == {
        "corporate_buyer_portal": 65,
        "private_rfp": 34,
        "private_supplier": 100,
    }
    assert parsed.cpv_categories == [
        "bags_pouches",
        "cleaning_reinigung",
        "films_packaging",
        "ppe_safety",
        "tapes_strapping_ropes",
        "tarpaulins_nets_construction",
        "waste_bags",
    ]
    urls = [row.record.source_url for row in parsed.rows]
    assert len(urls) == len(set(urls))
    companies = {row.record.company_name for row in parsed.rows}
    assert {"a&o hostels Marketing GmbH", "thyssenkrupp AG", "Zalando SE"} <= companies
    for row in parsed.rows:
        record = row.record
        assert record.source_url.startswith("https://")
        assert record.source_domain
        assert record.country
        assert record.cpv_categories
        assert record.cpv_codes
        assert all(len(code.split("-")[0]) == 8 for code in record.cpv_codes)


def test_bom_semicolon_delimiter_and_multi_values() -> None:
    data = make_csv(
        [
            base_row(
                cpv_categories="waste_bags|films_packaging",
                matched_keywords="Müllsäcke|Folie",
                company_name="Süd Verpackung GmbH",
            )
        ],
        delimiter=";",
        bom=True,
    )
    parsed = parse_private_purchase_csv(data, filename="leads.csv")

    assert parsed.skipped == 0
    record = parsed.rows[0].record
    assert record.company_name == "Süd Verpackung GmbH"
    assert record.cpv_categories == ("waste_bags", "films_packaging")
    assert record.matched_keywords == ("Müllsäcke", "Folie")
    assert record.cpv_codes == (
        "19640000-4",
        "19641000-1",
        "19642000-8",
        "18931000-4",
        "19520000-7",
        "19521000-4",
        "19521100-5",
        "19521200-6",
        "19521300-7",
        "19521400-8",
        "44617000-8",
    )


def test_formula_protection_keeps_phone_numbers_intact() -> None:
    data = make_csv(
        [
            base_row(
                title='=HYPERLINK("http://evil.example")',
                description="@SUM(1+1)",
                street="-2+3",
                contact_phone="+49 7940 15-0",
                company_name="Normal GmbH",
            )
        ]
    )
    parsed = parse_private_purchase_csv(data)

    record = parsed.rows[0].record
    assert record.title == '\'=HYPERLINK("http://evil.example")'
    assert record.description == "'@SUM(1+1)"
    assert record.street == "'-2+3"
    assert record.contact_phone == "+49 7940 15-0"


def test_type_aliases_and_defaults() -> None:
    data = make_csv(
        [
            base_row(
                record_type="supplier",
                company_type="marktplatz",
                source_url="https://marktplatz.example/",
                cpv_categories="cleaning_reinigung",
            ),
            base_row(
                record_type="buyer",
                company_type="",
                source_url="https://buyer.example/",
            ),
        ]
    )
    parsed = parse_private_purchase_csv(data)

    first, second = parsed.rows
    assert first.record.record_type is PrivateRecordType.PRIVATE_SUPPLIER
    assert first.record.company_type is PrivateCompanyType.B2B_MARKETPLACE
    assert second.record.record_type is PrivateRecordType.CORPORATE_BUYER_PORTAL
    assert second.record.company_type is PrivateCompanyType.PRIVATE_ENTERPRISE


def test_company_type_is_inferred_as_other_for_suppliers() -> None:
    parsed = parse_private_purchase_csv(make_csv([base_row(record_type="private_supplier", company_type="")]))
    assert parsed.rows[0].record.company_type is PrivateCompanyType.OTHER


def test_invalid_rows_are_skipped_and_reported() -> None:
    data = make_csv(
        [
            base_row(company_name="Gültig GmbH", source_url="https://gueltig.example/"),
            base_row(record_type="unbekannt", source_url="https://bad-type.example/"),
            base_row(source_url="", company_name="Ohne URL GmbH"),
            base_row(cpv_categories="unknown_category", source_url="https://bad-cat.example/"),
            base_row(cpv_codes="19-4", source_url="https://bad-cpv.example/"),
            base_row(country="Deutschland", source_url="https://bad-country.example/"),
            base_row(company_name="", source_url="https://no-name.example/"),
        ]
    )
    parsed = parse_private_purchase_csv(data)

    assert [row.record.company_name for row in parsed.rows] == ["Gültig GmbH"]
    assert parsed.data_rows == 7
    assert parsed.skipped == 6
    joined = "\n".join(parsed.errors)
    assert "Row 3: unknown record_type" in joined
    assert "Row 4: source_url is required" in joined
    assert "Row 5: unknown CPV category" in joined
    assert "Row 6: invalid CPV code" in joined
    assert "Row 7: invalid country" in joined
    assert "Row 8: company_name is required" in joined


def test_duplicate_source_url_keeps_the_first_row() -> None:
    data = make_csv(
        [
            base_row(company_name="Erste GmbH", source_url="https://doppelt.example/"),
            base_row(company_name="Zweite GmbH", source_url="https://doppelt.example/"),
        ]
    )
    parsed = parse_private_purchase_csv(data)

    assert len(parsed.rows) == 1
    assert parsed.rows[0].record.company_name == "Erste GmbH"
    assert parsed.skipped == 1
    assert "duplicate source_url" in parsed.errors[0]


def test_missing_required_header_is_rejected() -> None:
    data = make_csv(
        [base_row()],
        headers=["company_name", "source_url", "cpv_categories"],
    )
    with pytest.raises(PrivateImportError) as excinfo:
        parse_private_purchase_csv(data)
    assert "missing required column(s): record_type" in str(excinfo.value)


def test_blank_and_unreadable_files_are_rejected() -> None:
    with pytest.raises(PrivateImportError, match="empty"):
        parse_private_purchase_csv(b"")
    with pytest.raises(PrivateImportError, match="empty"):
        parse_private_purchase_csv(b"\n\n  \n")
    with pytest.raises(PrivateImportError, match="UTF-8"):
        parse_private_purchase_csv(b"\xff\xfe\x81record_type")


def test_row_limit_is_enforced() -> None:
    rows = [
        base_row(
            company_name=f"Firma {index}",
            source_url=f"https://firma-{index}.example/",
        )
        for index in range(MAX_PRIVATE_IMPORT_ROWS + 1)
    ]
    with pytest.raises(PrivateImportError, match="more than"):
        parse_private_purchase_csv(make_csv(rows))


def test_cpvs_are_derived_from_categories_and_back() -> None:
    from_categories = parse_private_purchase_csv(
        make_csv([base_row(cpv_categories="ppe_safety", cpv_codes="")])
    )
    assert from_categories.rows[0].record.cpv_codes == (
        "18143000-3",
        "18113000-4",
        "18141000-9",
    )

    from_codes = parse_private_purchase_csv(
        make_csv([base_row(cpv_categories="", cpv_codes="19521000;44424200")])
    )
    record = from_codes.rows[0].record
    assert record.cpv_categories == ("films_packaging", "tapes_strapping_ropes")
    assert record.cpv_codes == ("19521000-4", "44424200-0")


def test_bundesland_is_resolved_from_city_when_missing() -> None:
    parsed = parse_private_purchase_csv(
        make_csv([base_row(bundesland="", city="München", postal_code="80331")])
    )
    assert parsed.rows[0].record.bundesland == "Bayern"


def test_header_aliases_and_whitespace_are_accepted() -> None:
    data = (
        "Record Type,Firma,Unternehmenstyp,Quelle,Titel,Beschreibung,"
        "CPV Kategorien,Schlagwörter,Straße,PLZ,Stadt,Region,Land,E-Mail,"
        "Telefon,Webseite\n"
        "corporate_buyer_portal,Beispiel Einkauf GmbH,private_enterprise,"
        "https://aliase.example/,Titel,Beschreibung,"
        "waste_bags;cleaning_reinigung,Einkauf;Hygiene,Musterstrasse 1,"
        "10115,Köln, ,DE,einkauf@beispiel-einkauf.de,+49 30 123456,"
        "https://beispiel-einkauf.de\n"
    ).encode()
    parsed = parse_private_purchase_csv(data)

    assert parsed.skipped == 0
    record = parsed.rows[0].record
    assert record.company_name == "Beispiel Einkauf GmbH"
    assert record.source_url == "https://aliase.example/"
    assert record.street == "Musterstrasse 1"
    assert record.postal_code == "10115"
    assert record.city == "Köln"
    assert record.bundesland == "Nordrhein-Westfalen"
    assert record.contact_email == "einkauf@beispiel-einkauf.de"
    assert record.cpv_categories == ("waste_bags", "cleaning_reinigung")


def test_non_http_links_are_dropped_from_optional_urls() -> None:
    parsed = parse_private_purchase_csv(
        make_csv(
            [
                base_row(
                    portal_registration_url="javascript:alert(1)",
                    website="mailto:info@example.org",
                )
            ]
        )
    )
    record = parsed.rows[0].record
    assert record.portal_registration_url is None
    assert record.website is None


def test_raw_metadata_records_the_import_row() -> None:
    parsed = parse_private_purchase_csv(make_csv([base_row()]), filename="leads.csv")
    assert parsed.rows[0].record.raw_metadata == {
        "import": {"source": "csv", "filename": "leads.csv", "row": 2}
    }
