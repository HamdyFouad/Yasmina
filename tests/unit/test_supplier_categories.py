"""Supplier product-category normalization tests."""

from __future__ import annotations

import pytest

from src.services.supplier_categories import (
    normalize_categories,
    normalize_category,
    parse_category_query,
)


def test_category_labels_normalize_to_lowercase_snake_case() -> None:
    assert normalize_category("Paper Towels") == "paper_towels"
    assert normalize_category("  Müllsäcke  ") == "muellsaecke"
    assert normalize_category("Paper-Towels") == "paper_towels"
    assert normalize_categories(["Paper Towels", "paper_towels", " Napkins "]) == (
        "paper_towels",
        "napkins",
    )


def test_category_query_accepts_repeated_and_comma_separated_values() -> None:
    assert parse_category_query(["Paper Towels,Waste-Bags", "napkins"]) == (
        "paper_towels",
        "waste_bags",
        "napkins",
    )
    assert parse_category_query(None) == ()


def test_empty_category_is_rejected() -> None:
    with pytest.raises(ValueError):
        normalize_category("!!!")
