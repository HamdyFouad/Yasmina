"""Deterministic German tender milestone extraction.

Portal APIs/XML are authoritative. This module only fills gaps from extracted
notice/application text and never invents a timestamp when no labelled date is
present.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from datetime import UTC, date, datetime, time
from zoneinfo import ZoneInfo

__all__ = [
    "MILESTONE_FIELDS",
    "extract_milestones_from_text",
    "merge_missing_milestones",
    "timeline_from_documents",
]

MILESTONE_FIELDS = (
    "published_at",
    "questions_deadline_at",
    "submission_deadline",
    "bid_opening_at",
    "contract_start_at",
    "contract_end_at",
)

_LABEL_PATTERNS: dict[str, tuple[str, ...]] = {
    "questions_deadline_at": (
        "bieterfragen",
        "rueckfragen",
        "rückfragen",
        "fragen bis",
        "frist fuer bieterfragen",
        "frist für bieterfragen",
        "additionalinformationrequestperiod",
    ),
    "bid_opening_at": (
        "eroeffnungstermin",
        "eröffnungstermin",
        "angebotsoeffnung",
        "angebotsöffnung",
        "bid opening",
        "opening of tenders",
    ),
    "submission_deadline": (
        "submissionstermin",
        "angebotsfrist",
        "abgabefrist",
        "angebotsabgabe",
        "submission deadline",
        "deadline for submission",
        "end of application period",
    ),
    "contract_start_at": (
        "ausfuehrungsbeginn",
        "ausführungsbeginn",
        "vertragsbeginn",
        "beginn der ausfuehrung",
        "beginn der ausführung",
        "laufzeitbeginn",
        "start of contract",
    ),
    "contract_end_at": (
        "ausfuehrungsende",
        "ausführungsende",
        "vertragsende",
        "ende der ausfuehrung",
        "ende der ausführung",
        "laufzeitende",
        "end of contract",
    ),
    "published_at": (
        "veroeffentlichung",
        "veröffentlichung",
        "bekanntmachung vom",
        "publication date",
        "date of publication",
        "published on",
    ),
}
_END_OF_DAY_FIELDS = frozenset(
    {"questions_deadline_at", "submission_deadline", "bid_opening_at", "contract_end_at"}
)
_MONTHS = {
    "januar": 1,
    "jan": 1,
    "februar": 2,
    "feb": 2,
    "maerz": 3,
    "märz": 3,
    "mar": 3,
    "april": 4,
    "apr": 4,
    "mai": 5,
    "may": 5,
    "juni": 6,
    "jun": 6,
    "juli": 7,
    "jul": 7,
    "august": 8,
    "aug": 8,
    "september": 9,
    "sep": 9,
    "oktober": 10,
    "okt": 10,
    "oct": 10,
    "november": 11,
    "nov": 11,
    "dezember": 12,
    "dez": 12,
    "dec": 12,
}
_DATE_RE = re.compile(
    r"(?P<day>\d{1,2})[./](?P<month>\d{1,2})[./](?P<year>20\d{2})"
    r"(?:[^\d]{0,24}?(?P<hour>\d{1,2}):(?P<minute>\d{2}))?",
)
_MONTH_DATE_RE = re.compile(
    r"(?P<day>\d{1,2})\.?\s+(?P<month>" + "|".join(_MONTHS) + r")\s+(?P<year>20\d{2})"
    r"(?:[^\d]{0,24}?(?P<hour>\d{1,2}):(?P<minute>\d{2}))?",
    re.IGNORECASE,
)
_ISO_DATE_RE = re.compile(
    r"(?P<year>20\d{2})-(?P<month>\d{2})-(?P<day>\d{2})"
    r"(?:[T ](?P<hour>\d{2}):(?P<minute>\d{2}))?",
)


def _local_zone() -> ZoneInfo:
    return ZoneInfo("Europe/Berlin")


def _combine(value: date, hour: int, minute: int, *, end_of_day: bool) -> datetime:
    if end_of_day and hour == 0 and minute == 0:
        return datetime.combine(value, time(23, 59), tzinfo=_local_zone())
    return datetime.combine(value, time(hour, minute), tzinfo=_local_zone())


def _match_to_datetime(match: re.Match[str], *, end_of_day: bool) -> datetime | None:
    try:
        value = date(int(match.group("year")), int(match.group("month")), int(match.group("day")))
        hour = int(match.group("hour") or 0)
        minute = int(match.group("minute") or 0)
        if not (0 <= hour <= 23 and 0 <= minute <= 59):
            return None
        return _combine(value, hour, minute, end_of_day=end_of_day)
    except (ValueError, TypeError):
        return None


def parse_german_datetime(raw: str, *, end_of_day: bool = False) -> datetime | None:
    """Parse one German/ISO date with an optional time, in Europe/Berlin."""

    text = raw.strip()
    if not text:
        return None
    for pattern in (_ISO_DATE_RE, _DATE_RE):
        match = pattern.search(text)
        if match is not None:
            return _match_to_datetime(match, end_of_day=end_of_day)
    match = _MONTH_DATE_RE.search(text)
    if match is not None:
        month = _MONTHS.get(match.group("month").casefold())
        if month is None:
            return None
        try:
            value = date(int(match.group("year")), month, int(match.group("day")))
        except ValueError:
            return None
        hour = int(match.group("hour") or 0)
        minute = int(match.group("minute") or 0)
        if not (0 <= hour <= 23 and 0 <= minute <= 59):
            return None
        return _combine(value, hour, minute, end_of_day=end_of_day)
    return None


def _nearest_datetime(
    text: str,
    start: int,
    end: int,
    *,
    end_of_day: bool,
) -> datetime | None:
    for window in (text[start : end + 180], text[max(0, start - 80) : end]):
        match = _ISO_DATE_RE.search(window) or _DATE_RE.search(window) or _MONTH_DATE_RE.search(window)
        if match is not None:
            parsed = parse_german_datetime(match.group(0), end_of_day=end_of_day)
            if parsed is not None:
                return parsed
    return None


def _runtime_range(text: str) -> tuple[datetime | None, datetime | None]:
    lowered = text.casefold()
    for label in ("laufzeit", "vertragslaufzeit", "contract duration"):
        index = lowered.find(label)
        if index < 0:
            continue
        segment = text[index : index + 260]
        values: list[datetime] = []
        for pattern in (_ISO_DATE_RE, _DATE_RE, _MONTH_DATE_RE):
            for match in pattern.finditer(segment):
                parsed = parse_german_datetime(match.group(0))
                if parsed is not None and parsed not in values:
                    values.append(parsed)
                if len(values) >= 2:
                    break
            if len(values) >= 2:
                break
        if len(values) >= 2:
            return values[0], values[1]
    return None, None


def extract_milestones_from_text(text: str) -> dict[str, datetime]:
    """Extract labelled milestones from notice/application text.

    Only the first unambiguous match per field is returned. Structured portal
    values should be merged separately and always win.
    """

    if not text.strip():
        return {}
    lowered = text.casefold()
    found: dict[str, datetime] = {}
    for field_name, labels in _LABEL_PATTERNS.items():
        for label in labels:
            index = lowered.find(label)
            if index < 0:
                continue
            value = _nearest_datetime(
                text,
                index,
                index + len(label),
                end_of_day=field_name in _END_OF_DAY_FIELDS,
            )
            if value is None:
                continue
            found[field_name] = value
            break
    runtime_start, runtime_end = _runtime_range(text)
    if runtime_start is not None:
        found.setdefault("contract_start_at", runtime_start)
    if runtime_end is not None:
        found.setdefault("contract_end_at", runtime_end)
    return found


def merge_missing_milestones(
    structured: dict[str, datetime | None],
    extracted: Mapping[str, datetime | None],
) -> dict[str, datetime | None]:
    """Keep structured timestamps and fill only missing fields from text."""

    merged: dict[str, datetime | None] = dict(structured)
    for field_name in MILESTONE_FIELDS:
        candidate = extracted.get(field_name)
        if merged.get(field_name) is None and candidate is not None:
            merged[field_name] = candidate.astimezone(UTC)
    return merged


def timeline_from_documents(
    existing: dict[str, datetime | None],
    texts: Iterable[str | None],
    *,
    publication_date: date | None = None,
) -> dict[str, datetime | None]:
    """Fill missing milestones from extracted document text.

    Existing portal values always win. When no publication timestamp was found,
    fall back to the publication date at local midnight in ``Europe/Berlin``.
    """

    timeline = dict(existing)
    for text in texts:
        if text:
            timeline = merge_missing_milestones(timeline, extract_milestones_from_text(text))
    if timeline.get("published_at") is None and publication_date is not None:
        timeline["published_at"] = datetime.combine(
            publication_date,
            time.min,
            tzinfo=_local_zone(),
        ).astimezone(UTC)
    return timeline
