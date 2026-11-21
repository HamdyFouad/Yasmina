"""Normalization helpers for supplier product-category slugs."""

from __future__ import annotations

import re
from collections.abc import Iterable

__all__ = ["normalize_categories", "normalize_category", "parse_category_query"]

_SLUG_RE = re.compile(r"[^a-z0-9]+")
_TRANSLITERATION = str.maketrans(
    {
        "ä": "ae",
        "ö": "oe",
        "ü": "ue",
        "ß": "ss",
        "ł": "l",
        "ą": "a",
        "ę": "e",
        "ś": "s",
        "ź": "z",
        "ż": "z",
        "ć": "c",
        "ń": "n",
        "ó": "o",
    }
)


def normalize_category(value: str) -> str:
    """Convert a human label or slug into a stable lowercase snake_case slug."""

    if not isinstance(value, str):
        raise ValueError("product category must be a string")
    slug = _SLUG_RE.sub("_", value.strip().casefold().translate(_TRANSLITERATION)).strip("_")
    if not slug:
        raise ValueError("product category cannot be empty")
    if len(slug) > 64:
        raise ValueError("product categories must be at most 64 characters")
    return slug


def normalize_categories(values: Iterable[str]) -> tuple[str, ...]:
    """Normalize, trim and deduplicate categories while preserving input order."""

    normalized: list[str] = []
    for value in values:
        slug = normalize_category(value)
        if slug not in normalized:
            normalized.append(slug)
    return tuple(normalized)


def parse_category_query(values: Iterable[str] | None) -> tuple[str, ...]:
    """Parse repeated and/or comma-separated category query parameters."""

    if not values:
        return ()
    flattened: list[str] = []
    for value in values:
        flattened.extend(part for part in value.split(",") if part.strip())
    return normalize_categories(flattened)
