"""Normalization helpers for supplier-quote packaging conversion attributes.

Packaging conversion factors live in ``supplier_quote_lines.attributes`` so the
deterministic :mod:`src.services.unit_converter` can convert between supplier
and tender units. These helpers validate and merge the six documented factor
keys while preserving any unrelated attributes.
"""

from __future__ import annotations

from collections.abc import Mapping
from decimal import Decimal, InvalidOperation
from typing import Any

__all__ = [
    "PACKAGING_CONVERSION_KEYS",
    "merge_packaging_attributes",
    "normalize_packaging_attributes",
]

PACKAGING_CONVERSION_KEYS: tuple[str, ...] = (
    "units_per_pack",
    "packs_per_carton",
    "units_per_carton",
    "units_per_palette",
    "cartons_per_palette",
    "meters_per_roll",
)

_INTEGER_KEYS = frozenset(
    {
        "units_per_pack",
        "packs_per_carton",
        "units_per_carton",
        "units_per_palette",
        "cartons_per_palette",
    }
)
_MAX_FACTOR = Decimal("1000000000")


def _parse_positive(value: Any, key: str) -> int | float:
    if isinstance(value, bool) or value is None:
        raise ValueError(f"{key} must be a positive number")
    try:
        number = Decimal(str(value).strip().replace(",", "."))
    except (InvalidOperation, ValueError) as exc:
        raise ValueError(f"{key} must be a positive number") from exc
    if not number.is_finite() or number <= 0 or number > _MAX_FACTOR:
        raise ValueError(f"{key} must be a positive number")
    if key in _INTEGER_KEYS and number != number.to_integral_value():
        raise ValueError(f"{key} must be a positive whole number")
    if number == number.to_integral_value():
        return int(number)
    return float(number)


def normalize_packaging_attributes(attributes: Mapping[str, Any]) -> dict[str, Any]:
    """Validate known packaging keys and return a JSON-serializable copy."""

    normalized = dict(attributes)
    for key in PACKAGING_CONVERSION_KEYS:
        if key not in normalized:
            continue
        value = normalized[key]
        if value is None or (isinstance(value, str) and not value.strip()):
            normalized.pop(key)
            continue
        normalized[key] = _parse_positive(value, key)
    return normalized


def merge_packaging_attributes(
    existing: Mapping[str, Any] | None,
    incoming: Mapping[str, Any] | None,
) -> dict[str, Any]:
    """Merge conversion attributes while keeping unrelated existing keys.

    The six known packaging keys are replaced as a group so clearing an input
    removes the factor; other attributes (such as source metadata) survive.
    """

    merged = dict(existing or {})
    for key in PACKAGING_CONVERSION_KEYS:
        merged.pop(key, None)
    if incoming:
        sanitized = normalize_packaging_attributes(incoming)
        for key, value in sanitized.items():
            if key in PACKAGING_CONVERSION_KEYS or key not in merged:
                merged[key] = value
    return merged
