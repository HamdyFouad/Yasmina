"""Deterministic German tender milestone extraction."""

from __future__ import annotations

from datetime import UTC, date, datetime

from src.services.tender_timeline import (
    extract_milestones_from_text,
    merge_missing_milestones,
    parse_german_datetime,
    timeline_from_documents,
)


def test_extracts_questions_opening_and_contract_from_german_notice_text() -> None:
    text = (
        "Bekanntmachung vom 04.03.2026. "
        "Frist für Bieterfragen: 18.03.2026 um 12:00 Uhr. "
        "Submissionstermin: 02.04.2026, 10:00 Uhr. "
        "Vertragsbeginn: 01.05.2026. Vertragsende: 30.04.2027. "
        "Eröffnungstermin: 02.04.2026 10:15."
    )
    result = extract_milestones_from_text(text)

    assert result["published_at"].isoformat() == "2026-03-04T00:00:00+01:00"
    assert result["questions_deadline_at"].isoformat() == "2026-03-18T12:00:00+01:00"
    assert result["submission_deadline"].isoformat() == "2026-04-02T10:00:00+02:00"
    assert result["bid_opening_at"].isoformat() == "2026-04-02T10:15:00+02:00"
    assert result["contract_start_at"].isoformat() == "2026-05-01T00:00:00+02:00"
    assert result["contract_end_at"].isoformat() == "2027-04-30T23:59:00+02:00"


def test_laufzeit_range_fills_both_contract_milestones() -> None:
    result = extract_milestones_from_text(
        "Laufzeit: 01.08.2026 bis 31.07.2028. Die Vergabe erfolgt in zwei Losen."
    )
    assert result["contract_start_at"].date().isoformat() == "2026-08-01"
    assert result["contract_end_at"].date().isoformat() == "2028-07-31"


def test_missing_structured_dates_are_filled_without_overwriting() -> None:
    structured = {
        "published_at": None,
        "questions_deadline_at": datetime(2026, 3, 1, 8, 0, tzinfo=UTC),
        "submission_deadline": datetime(2026, 4, 2, 8, 0, tzinfo=UTC),
        "bid_opening_at": None,
        "contract_start_at": None,
        "contract_end_at": None,
    }
    extracted = {
        "questions_deadline_at": datetime(2026, 3, 2, 8, 0, tzinfo=UTC),
        "published_at": datetime(2026, 2, 20, tzinfo=UTC),
    }
    merged = merge_missing_milestones(structured, extracted)
    assert merged["questions_deadline_at"] == structured["questions_deadline_at"]
    assert merged["published_at"] == extracted["published_at"]


def test_parses_iso_and_german_dates() -> None:
    assert parse_german_datetime("2026-05-15+02:00").date().isoformat() == "2026-05-15"
    assert parse_german_datetime("15. Mai 2026").month == 5
    assert parse_german_datetime("kein Datum") is None


def test_timeline_from_uploaded_text_keeps_structured_values_and_berlin_fallback() -> None:
    existing = {
        "published_at": None,
        "questions_deadline_at": None,
        "submission_deadline": datetime(2026, 4, 2, 8, 0, tzinfo=UTC),
        "bid_opening_at": None,
        "contract_start_at": None,
        "contract_end_at": None,
    }
    timeline = timeline_from_documents(
        existing,
        ["Frist für Bieterfragen: 18.03.2026 um 12:00 Uhr. Submissionstermin: 03.04.2026."],
        publication_date=date(2026, 3, 4),
    )
    assert timeline["submission_deadline"] == existing["submission_deadline"]
    assert timeline["questions_deadline_at"].isoformat() == "2026-03-18T11:00:00+00:00"
    assert timeline["published_at"].isoformat() == "2026-03-03T23:00:00+00:00"
