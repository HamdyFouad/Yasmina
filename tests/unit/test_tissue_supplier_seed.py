"""Validate the curated 40-supplier tissue seed dataset."""

from __future__ import annotations

from collections import Counter

from scripts.seed_tissue_suppliers import (
    DEFAULT_CSV,
    SUPPLIERS,
    load_seed_suppliers,
    load_supplier_csv,
)


def test_tissue_seed_has_expected_size_and_status_mix() -> None:
    assert len(SUPPLIERS) == 40
    assert sum(1 for supplier in SUPPLIERS if supplier.is_active) == 39

    inactive = [supplier for supplier in SUPPLIERS if not supplier.is_active]
    assert [supplier.name for supplier in inactive] == ["WEPA Poland Office (Rzeszów)"]


def test_tissue_seed_has_profile_contact_and_country_data() -> None:
    assert all(supplier.website for supplier in SUPPLIERS)
    assert all(supplier.product_categories for supplier in SUPPLIERS)
    assert all(supplier.contacts for supplier in SUPPLIERS)
    assert all(supplier.contacts[0].is_primary for supplier in SUPPLIERS)
    assert sum(1 for supplier in SUPPLIERS if supplier.contacts[0].email or supplier.contacts[0].phone) >= 37

    countries = Counter(supplier.country_code for supplier in SUPPLIERS)
    assert countries == {
        "DE": 15,
        "ES": 1,
        "HU": 1,
        "IE": 1,
        "PL": 21,
        "PT": 1,
    }
    assert all(len(supplier.country_code) == 2 for supplier in SUPPLIERS)
    assert all(supplier.website is None or supplier.website.startswith("https://") for supplier in SUPPLIERS)
    assert all(len(supplier.website or "") <= 500 for supplier in SUPPLIERS)
    assert all(len(supplier.product_categories) <= 20 for supplier in SUPPLIERS)
    assert all(
        category.replace("_", "").isalnum() and category == category.lower()
        for supplier in SUPPLIERS
        for category in supplier.product_categories
    )


def test_tissue_seed_preserves_the_requested_merges_and_classification() -> None:
    by_name = {supplier.name: supplier for supplier in SUPPLIERS}

    assert len(by_name["POL-MAK SP. Z O.O."].contacts) == 3
    assert by_name["POL-MAK SP. Z O.O."].phone == "+48 61 654 55 10"
    assert len(by_name["HANKE TISSUE Sp. z o.o."].contacts) == 3
    assert len(by_name["GŁUCHOŁASKIE ZAKŁADY PAPIERNICZE (GZP)"].contacts) == 2
    assert by_name["GŁUCHOŁASKIE ZAKŁADY PAPIERNICZE (GZP)"].city == "Głuchołazy"
    assert len(by_name["ARCTIC PAPER KOSTRZYN"].contacts) == 2

    arctic = by_name["ARCTIC PAPER KOSTRZYN"]
    assert arctic.product_categories == ("graphical_paper", "packaging_paper")
    assert "toilet_paper" not in arctic.product_categories
    assert by_name["WEPA Poland Office (Rzeszów)"].is_active is False
    assert by_name["WEPA PROFESSIONAL PIECHOWICE S.A."].is_active is True
    assert "waste_bags" in by_name["ABENA"].product_categories
    assert "paper_towels" in by_name["ABENA"].product_categories
    assert "waste_bags" in by_name["RAJA / RAJAPACK"].product_categories
    assert "paper_towels" in by_name["RAJA / RAJAPACK"].product_categories
    assert any("اطلب" in (supplier.notes or "") for supplier in SUPPLIERS)


def test_tracked_supplier_csv_adds_public_directory_without_personal_contacts() -> None:
    assert DEFAULT_CSV.is_file()
    raw = DEFAULT_CSV.read_text(encoding="utf-8")
    header = raw.splitlines()[0]
    assert "name,legal_name,email,phone,website,product_categories" in header
    assert "contact_name" not in header
    assert "contact_email" not in header
    assert "Additional e-mails" not in raw
    assert "Tomasz Molczyk" not in raw
    assert "Wojciech Bogacki" not in raw
    assert "Krzys" not in raw

    csv_suppliers = load_supplier_csv()
    assert len(csv_suppliers) == 74
    assert all(supplier.contacts and supplier.contacts[0].is_primary for supplier in csv_suppliers)
    assert all(supplier.product_categories for supplier in csv_suppliers)
    assert all(len(supplier.country_code) == 2 for supplier in csv_suppliers)

    merged = load_seed_suppliers()
    assert len(merged) == 74
    assert len({supplier.name.casefold() for supplier in merged}) == 74
    by_name = {supplier.name: supplier for supplier in merged}
    assert "CeDo / Paclan / Plasta" in by_name
    assert "Lucart Professional" in by_name
    assert "Terdex GmbH".casefold() in {name.casefold() for name in by_name}
    assert "waste_bags" in by_name["CeDo / Paclan / Plasta"].product_categories
    assert "hygiene_paper" in by_name["Lucart Professional"].product_categories
    assert len(by_name["POL-MAK SP. Z O.O."].contacts) == 3
    assert by_name["WEPA Poland Office (Rzeszów)"].is_active is False
