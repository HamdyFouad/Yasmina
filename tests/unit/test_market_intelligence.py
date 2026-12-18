"""Market intelligence: window, normalization, analytics and outreach drafts."""

from __future__ import annotations

import json
from collections.abc import Sequence
from datetime import date
from decimal import Decimal
from types import SimpleNamespace
from typing import Any
from uuid import uuid4

import httpx

from src.config import Settings
from src.models.enums import AwardSourcePortal, WinnerSizeTier
from src.models.orm import AwardedContract
from src.repositories.award_repository import AwardFilter, AwardRecord, _cpv_condition
from src.services.award_intelligence import (
    AwardIntelligenceService,
    TedAwardSource,
    build_outreach_draft,
    build_ted_query,
    normalize_winner_key,
    parse_ted_award,
    resolve_bundesland,
    rolling_years,
    size_tier_for,
)


def make_settings() -> Settings:
    return Settings(
        _env_file=None,
        database_url=None,
        market_intelligence_sync_years=5,
        market_intelligence_cpv_codes="39830000,33760000",
        market_intelligence_large_min_value_eur=1_000_000,
        market_intelligence_medium_min_value_eur=150_000,
    )


class FakeAudit:
    def __init__(self) -> None:
        self.entries: list[dict[str, Any]] = []

    async def append(self, **kwargs: Any) -> None:
        self.entries.append(kwargs)


class FakeSource:
    def __init__(self, records: dict[int, list[AwardRecord]]) -> None:
        self.records = records
        self.calls: list[tuple[int, tuple[str, ...], str | None]] = []

    async def fetch_year(
        self, year: int, *, cpv_codes: Sequence[str], keyword: str | None = None
    ) -> list[AwardRecord]:
        self.calls.append((year, tuple(cpv_codes), keyword))
        return list(self.records.get(year, []))


class FakeAwardRepository:
    def __init__(self, rows: list[AwardedContract] | None = None) -> None:
        self.rows = rows or []
        self.upserted: list[AwardRecord] = []
        self.drafts: dict[Any, dict[str, Any]] = {}
        self.linked: list[tuple[str, Any]] = []

    async def upsert_many(self, records: Sequence[AwardRecord]) -> tuple[int, int]:
        existing = {(record.source_portal, record.source_notice_id) for record in self.upserted}
        inserted = 0
        updated = 0
        for record in records:
            key = (record.source_portal, record.source_notice_id)
            if key in existing:
                updated += 1
            else:
                inserted += 1
                existing.add(key)
            self.upserted = [
                item
                for item in self.upserted
                if (item.source_portal, item.source_notice_id)
                != (record.source_portal, record.source_notice_id)
            ]
            self.upserted.append(record)
        return inserted, updated

    async def all_awards(self, filters: AwardFilter, *, limit: int = 20_000) -> list[AwardedContract]:
        rows = [
            row
            for row in self.rows
            if (filters.year is None or row.award_year == filters.year)
            and (not filters.bundesland or row.winner_bundesland == filters.bundesland)
        ]
        if filters.search:
            needle = filters.search.casefold()
            rows = [
                row
                for row in rows
                if needle in (row.winner_name or "").casefold()
                or needle in (row.title or "").casefold()
                or needle in (row.contracting_authority or "").casefold()
            ]
        return rows[:limit]

    async def rows_for_winner_keys(self, keys: Sequence[str]) -> list[AwardedContract]:
        return [row for row in self.rows if row.winner_normalized_key in set(keys)]

    async def list_awards(
        self,
        filters: AwardFilter,
        *,
        sort_by: str = "award_date",
        sort_dir: str = "desc",
        limit: int = 100,
        offset: int = 0,
    ) -> list[AwardedContract]:
        rows = await self.all_awards(filters)
        rows.sort(
            key=lambda row: row.award_date or date.min,
            reverse=sort_dir == "desc",
        )
        return rows[offset : offset + limit]

    async def count_awards(self, filters: AwardFilter) -> int:
        return len(await self.all_awards(filters))

    async def get(self, award_id: Any) -> AwardedContract | None:
        return next((row for row in self.rows if row.id == award_id), None)

    async def save_outreach_draft(self, award_id: Any, draft: dict[str, Any]) -> AwardedContract | None:
        row = await self.get(award_id)
        if row is None:
            return None
        row.outreach_draft_json = draft
        self.drafts[award_id] = draft
        return row

    async def link_supplier_for_winner(self, key: str, supplier_id: Any) -> int:
        self.linked.append((key, supplier_id))
        return sum(1 for row in self.rows if row.winner_normalized_key == key)

    async def count_awards_for_winner(self, key: str) -> int:
        return sum(1 for row in self.rows if row.winner_normalized_key == key)

    async def distinct_years(self) -> list[int]:
        return sorted({row.award_year for row in self.rows if row.award_year}, reverse=True)


class FakeSuppliers:
    def __init__(self) -> None:
        self.created: list[Any] = []
        self.existing: list[Any] = []

    async def list_suppliers(self, **kwargs: Any) -> list[Any]:
        return list(self.existing)

    async def create_supplier(self, payload: Any) -> Any:
        self.created.append(payload)
        return SimpleNamespace(
            id=uuid4(),
            name=payload.name,
            as_dict=lambda: {
                "id": str(uuid4()),
                "name": payload.name,
                "relationship_type": payload.relationship_type.value if payload.relationship_type else None,
            },
        )

    async def get_supplier(self, supplier_id: Any) -> Any:
        return None


def make_award(
    *,
    winner: str,
    state: str | None,
    year: int,
    value: str,
    title: str = "Hygienepapier",
    authority: str = "Stadt Muster",
) -> AwardedContract:
    return AwardedContract(
        id=uuid4(),
        source_portal=AwardSourcePortal.TED,
        source_notice_id=f"notice-{uuid4()}",
        winner_name=winner,
        winner_normalized_key=normalize_winner_key(winner),
        winner_bundesland=state,
        winner_email="info@example.de",
        title=title,
        contracting_authority=authority,
        award_date=date(year, 6, 1),
        award_year=year,
        awarded_value_net=Decimal(value),
        cpv_codes=["39830000"],
        raw_payload={},
    )


def make_service(
    rows: list[AwardedContract] | None = None,
    *,
    source: FakeSource | None = None,
) -> tuple[AwardIntelligenceService, FakeAwardRepository, FakeSuppliers, FakeAudit]:
    repository = FakeAwardRepository(rows)
    suppliers = FakeSuppliers()
    audit = FakeAudit()
    service = AwardIntelligenceService(
        None,  # type: ignore[arg-type]
        make_settings(),
        repository=repository,  # type: ignore[arg-type]
        source=source or FakeSource({}),
        audit=audit,  # type: ignore[arg-type]
        supplier_repository=suppliers,  # type: ignore[arg-type]
    )
    return service, repository, suppliers, audit


def test_award_cpv_condition_matches_base_or_prefix() -> None:
    rendered = str(_cpv_condition(["1964", "18143000"]).compile(compile_kwargs={"literal_binds": True}))
    assert "jsonb_array_elements_text" in rendered
    assert "regexp_replace" in rendered
    assert "1964%" in rendered
    assert "18143000%" in rendered


def test_rolling_five_year_window_and_normalization() -> None:
    assert rolling_years(current_year=2026) == [2022, 2023, 2024, 2025, 2026]
    assert rolling_years(current_year=2026, span=3) == [2024, 2025, 2026]
    assert normalize_winner_key("Müller GmbH & Co. KG") == normalize_winner_key("Müller AG")
    assert normalize_winner_key("OneEuro") == "oneeuro"


def test_bundesland_resolution_from_postal_code_and_city() -> None:
    assert resolve_bundesland(postal_code="80331") == "Bayern"
    assert resolve_bundesland(postal_code="50667") == "Nordrhein-Westfalen"
    assert resolve_bundesland(postal_code="10115") == "Berlin"
    assert resolve_bundesland(city="Hamburg") == "Hamburg"
    assert resolve_bundesland(city="Wolfsburg") == "Niedersachsen"
    assert resolve_bundesland(city="Leipzig") == "Sachsen"
    assert resolve_bundesland(city="Unbekannt", postal_code="99999") == "Thüringen"


def test_size_tiers_follow_thresholds() -> None:
    settings = make_settings()
    assert (
        size_tier_for(wins=1, total_value=Decimal("10000"), states=1, settings=settings)
        is WinnerSizeTier.SMALL
    )
    assert (
        size_tier_for(wins=2, total_value=Decimal("10000"), states=1, settings=settings)
        is WinnerSizeTier.MEDIUM
    )
    assert (
        size_tier_for(wins=1, total_value=Decimal("200000"), states=1, settings=settings)
        is WinnerSizeTier.MEDIUM
    )
    assert (
        size_tier_for(wins=5, total_value=Decimal("0"), states=1, settings=settings) is WinnerSizeTier.LARGE
    )
    assert (
        size_tier_for(wins=1, total_value=Decimal("10"), states=3, settings=settings) is WinnerSizeTier.LARGE
    )


def test_parses_ted_contract_award_notice() -> None:
    notice = {
        "publication-number": "123456-2026",
        "notice-title": {"deu": "Hygienepapier für Schulen"},
        "winner-name": {"deu": ["Muster Reinigung GmbH"]},
        "winner-city": ["München"],
        "winner-post-code": ["80331"],
        "winner-country": ["DEU"],
        "buyer-name": {"deu": ["Stadt München"]},
        "buyer-city": {"mul": ["München"]},
        "classification-cpv": ["39830000", "33760000-2"],
        "winner-decision-date": ["2025-12-04+01:00"],
        "publication-date": "2026-01-02+01:00",
        "result-value-notice": "125000.50",
        "result-value-cur-notice": "EUR",
        "contract-tender-id": ["TEN-0042"],
    }
    record = parse_ted_award(notice)
    assert record is not None
    assert record.source_notice_id == "123456-2026"
    assert record.winner_name == "Muster Reinigung GmbH"
    assert record.winner_bundesland == "Bayern"
    assert record.winner_country == "DE"
    assert record.award_date == date(2025, 12, 4)
    assert record.award_year == 2025
    assert record.awarded_value_net == Decimal("125000.50")
    assert record.tender_reference == "TEN-0042"
    assert record.contracting_authority == "Stadt München"
    assert record.cpv_codes[0] == "39830000"
    assert record.category_label == "Hygiene- und Reinigungsprodukte"
    assert record.notice_url.endswith("/123456-2026")


def test_ted_query_covers_year_cpv_and_keyword() -> None:
    query = build_ted_query(2024, ("39830000", "9091*"), "reinigung")
    assert "publication-date >= 20240101" in query
    assert "notice-type = can-standard" in query
    assert "notice-type = can-social" in query
    assert "classification-cpv=39830000" in query
    assert "classification-cpv=9091*" in query
    assert 'notice-title ~ "reinigung"' in query


def test_ted_query_adds_wildcards_to_partial_cpv_prefixes() -> None:
    query = build_ted_query(2024, ("1964", "184243", "19641000", "39830000"))

    assert "classification-cpv=1964*" in query
    assert "classification-cpv=184243*" in query
    assert "classification-cpv=39830000" in query
    # The 1964* wildcard already covers 19641000.
    assert "classification-cpv=19641000" not in query
    assert "classification-cpv=1964 " not in query


async def test_ted_source_broadens_cpv_values_rejected_by_expert_search() -> None:
    queries: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        payload = json.loads(request.content)
        queries.append(payload["query"])
        if len(queries) == 1:
            value = "19641000"
        elif len(queries) == 2:
            value = "196410*"
        else:
            return httpx.Response(200, json={"notices": [], "totalNoticeCount": 0})
        return httpx.Response(
            400,
            json={
                "message": (
                    f"Value '{value}' is not supported for search field 'classification-cpv' in expert search"
                ),
                "error": {
                    "type": "QUERY_UNSUPPORTED_FIELD_VALUE",
                    "fieldName": "classification-cpv",
                    "fieldValue": value,
                },
            },
        )

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    try:
        source = TedAwardSource(make_settings(), client=client)
        records = await source.fetch_year(2023, cpv_codes=("19641000",))
    finally:
        await client.aclose()

    assert records == []
    assert len(queries) == 3
    assert "classification-cpv=19641000" in queries[0]
    assert "classification-cpv=196410*" in queries[1]
    assert "classification-cpv=1964*" in queries[2]
    assert source.last_diagnostics["broadened_cpv"] == [
        {"from": "19641000", "to": "196410*"},
        {"from": "196410*", "to": "1964*"},
    ]


def test_prepare_clips_columns_and_drops_negative_values() -> None:
    record = AwardRecord(
        source_portal=AwardSourcePortal.TED,
        source_notice_id="notice-1",
        winner_name="W" * 300,
        winner_normalized_key="w",
        title="T" * 600,
        winner_city="C" * 200,
        winner_postal_code="1" * 30,
        winner_country="DEU",
        awarded_value_net=Decimal("-1"),
        currency="EURO",
    )
    prepared = AwardIntelligenceService._prepare(record)
    assert len(prepared.winner_name) == 256
    assert len(prepared.title) == 512
    assert len(prepared.winner_city) == 128
    assert len(prepared.winner_postal_code) == 16
    assert prepared.winner_country == "DE"
    assert prepared.awarded_value_net is None
    assert prepared.currency == "EUR"


async def test_sync_reports_legacy_notices_without_searchable_winners() -> None:
    source = FakeSource({2022: []})
    source.last_diagnostics = {
        "year": 2022,
        "query": "test",
        "pages": 1,
        "notices": 2037,
        "parsed": 0,
        "skipped": 2037,
        "skipped_missing_winner": 2037,
        "skipped_missing_id": 0,
        "total_available": 2037,
        "error": None,
    }
    service, _, _, _ = make_service(source=source)
    result = await service.sync(year=2022, actor="tester")
    assert result["fetched"] == 0
    assert result["per_year"][0]["skipped_missing_winner"] == 2037
    assert "legacy notices" in result["warnings"][0]


async def test_sync_reports_broadened_cpv_as_warning() -> None:
    source = FakeSource({2023: []})
    source.last_diagnostics = {
        "year": 2023,
        "query": "test",
        "pages": 1,
        "notices": 0,
        "parsed": 0,
        "skipped": 0,
        "skipped_missing_winner": 0,
        "skipped_missing_id": 0,
        "total_available": 0,
        "broadened_cpv": [{"from": "19641000", "to": "196410*"}],
        "error": None,
    }
    service, _, _, _ = make_service(source=source)

    result = await service.sync(year=2023, actor="tester")

    assert result["errors"] == []
    assert result["per_year"][0]["broadened_cpv"] == [{"from": "19641000", "to": "196410*"}]
    assert any("broader parent" in warning for warning in result["warnings"])


async def test_sync_uses_rolling_window_and_additive_year() -> None:
    record_2022 = AwardRecord(
        source_portal=AwardSourcePortal.TED,
        source_notice_id="n-2022",
        winner_name="Alpha GmbH",
        winner_normalized_key="alpha",
        award_year=2022,
    )
    record_2021 = AwardRecord(
        source_portal=AwardSourcePortal.TED,
        source_notice_id="n-2021",
        winner_name="Beta GmbH",
        winner_normalized_key="beta",
        award_year=2021,
    )
    source = FakeSource({2022: [record_2022], 2021: [record_2021]})
    service, repository, _, audit = make_service(source=source)

    default = await service.sync(actor="tester")
    assert default["years"] == rolling_years(span=5)
    assert default["inserted"] == 1
    assert [call[0] for call in source.calls] == rolling_years(span=5)
    assert source.calls[0][1] == ("39830000", "33760000")
    assert audit.entries[-1]["event_type"] == "AWARD_NOTICES_SYNCED"

    backfill = await service.sync(
        year=2021,
        cpv_categories=["ppe_safety"],
        actor="tester",
    )
    assert backfill["years"] == [2021]
    assert backfill["inserted"] == 1
    assert source.calls[-1][1] == ("18143000", "18113000", "18141000")
    assert {record.source_notice_id for record in repository.upserted} == {"n-2022", "n-2021"}


async def test_sync_select_all_uses_the_registry_and_rejects_an_empty_selection() -> None:
    service, _, _, _ = make_service(source=FakeSource({}))

    result = await service.sync(year=2026, select_all=True, actor="tester")
    assert result["years"] == [2026]
    call = service.source.calls[-1]
    assert "19640000" in call[1]
    assert "18143000" in call[1]
    assert "9091" in call[1]

    try:
        await service.sync(year=2026, select_all=False, actor="tester")
    except ValueError as exc:
        assert "at least one CPV" in str(exc)
    else:  # pragma: no cover
        raise AssertionError("expected an empty CPV selection to be rejected")


async def test_winner_analytics_shares_breakdowns_and_sorting() -> None:
    rows = [
        make_award(winner="Alpha GmbH", state="Bayern", year=2024, value="100000"),
        make_award(winner="Alpha GmbH", state="Bayern", year=2025, value="100000"),
        make_award(winner="Alpha GmbH", state="Bayern", year=2026, value="100000"),
        make_award(winner="Alpha GmbH", state="Bayern", year=2026, value="100000"),
        make_award(winner="Alpha GmbH", state="Hessen", year=2026, value="50000"),
        make_award(winner="Beta GmbH", state="Bayern", year=2026, value="20000"),
    ]
    service, _, _, _ = make_service(rows)

    result = await service.winners(AwardFilter(), sort_by="wins_count")
    alpha = result["winners"][0]
    assert alpha["winner_name"] == "Alpha GmbH"
    assert alpha["wins_count"] == 5
    assert alpha["win_share_count_pct"] == 83.3
    assert alpha["total_awarded_value_net"] == "450000.00"
    assert alpha["win_share_value_pct"] == 95.7
    assert alpha["estimated_size_tier"] == "large"
    assert alpha["bundesland_breakdown"] == [
        {"bundesland": "Bayern", "count": 4, "share_pct": 80.0, "total_awarded_value_net": "400000.00"},
        {"bundesland": "Hessen", "count": 1, "share_pct": 20.0, "total_awarded_value_net": "50000.00"},
    ]
    years = {item["year"]: item["wins_count"] for item in alpha["yearly_breakdown"]}
    assert years[2024] == 1
    assert years[2026] == 3
    assert alpha["top_authorities"][0]["wins_count"] == 5

    by_name = await service.winners(AwardFilter(), sort_by="winner_name", sort_dir="asc")
    assert [item["winner_name"] for item in by_name["winners"]] == ["Alpha GmbH", "Beta GmbH"]

    bayern = await service.analytics(AwardFilter(bundesland="Bayern"))
    assert bayern["summary"]["total_awarded_tenders"] == 5
    assert bayern["summary"]["unique_winners"] == 2
    assert bayern["summary"]["top_winner"]["winner_name"] == "Alpha GmbH"
    assert bayern["summary"]["top_winner"]["win_share_count_pct"] == 80.0
    assert bayern["bundesland_distribution"][0]["bundesland"] == "Bayern"

    large = await service.analytics(AwardFilter(), size_tier="large")
    assert large["summary"]["unique_winners"] == 1
    assert large["summary"]["total_awarded_tenders"] == 5
    small = await service.winners(AwardFilter(), size_tier="small")
    assert [item["winner_name"] for item in small["winners"]] == ["Beta GmbH"]


async def test_outreach_generation_is_bilingual_dynamic_and_persisted() -> None:
    row = make_award(
        winner="Alpha GmbH",
        state="Bayern",
        year=2026,
        value="125000",
        title="Hygienepapier für Schulen",
        authority="Stadt München",
    )
    service, repository, _, audit = make_service([row])

    german = await service.draft_outreach(row.id, language="de", actor="tester")
    assert "Herzlichen Glückwunsch zum Zuschlag" in german["subject"]
    assert "Hygienepapier für Schulen" in german["body"]
    assert "Stadt München" in german["body"]
    assert "OneEuro" in german["body"]
    assert "Wolfsburg" in german["body"]
    assert "English version" not in german["body"]
    assert german["status"] == "draft"

    bilingual = await service.draft_outreach(row.id, language="de_en", actor="tester")
    assert "English version" in bilingual["body"]
    assert "Congratulations on winning" in bilingual["body"]
    assert repository.drafts[row.id]["language"] == "de_en"
    assert audit.entries[-1]["event_type"] == "OUTREACH_DRAFT_CREATED"

    saved = await service.save_draft(
        row.id,
        {
            "recipient_email": "kontakt@alpha.example",
            "subject": "Partnerschaft",
            "body": "Guten Tag",
            "language": "de",
        },
        actor="tester",
    )
    assert saved["status"] == "pending_review"
    assert saved["recipient_email"] == "kontakt@alpha.example"


async def test_promote_winner_records_relationship_and_links_awards() -> None:
    row = make_award(winner="Alpha GmbH", state="Bayern", year=2026, value="125000")
    service, repository, suppliers, audit = make_service([row])

    result = await service.promote(
        row.id,
        relationship_type="subcontracting_partner",
        actor="tester",
    )

    assert result["created"] is True
    assert result["linked_awards"] == 1
    assert result["winner_normalized_key"] == row.winner_normalized_key
    assert suppliers.created[0].relationship_type.value == "subcontracting_partner"
    assert repository.linked[0][0] == "alpha"
    assert audit.entries[-1]["event_type"] == "WINNER_PROMOTED_TO_SUPPLIER"


def test_build_outreach_handles_missing_optional_values() -> None:
    row = make_award(winner="Alpha GmbH", state=None, year=2026, value="0")
    row.award_date = None
    row.awarded_value_net = None
    row.contracting_authority = None
    draft = build_outreach_draft(row, make_settings(), language="de")
    assert "Herzlichen Glückwunsch" in draft["subject"]
    assert "Auftragswert" not in draft["body"]
    assert "OneEuro" in draft["body"]


async def test_awards_size_tiers_fallback_and_filtered_analytics() -> None:
    rows = [
        *[make_award(winner="Large GmbH", state="Bayern", year=2024, value="100000") for _ in range(5)],
        *[
            make_award(winner="Medium Bayern GmbH", state="Bayern", year=2025, value="50000")
            for _ in range(2)
        ],
        *[
            make_award(winner="Medium Hessen GmbH", state="Hessen", year=2025, value="50000")
            for _ in range(2)
        ],
        make_award(winner="Small GmbH", state="Bayern", year=2026, value="10000"),
    ]
    service, _, _, _ = make_service(rows)

    all_awards = await service.awards(AwardFilter(), limit=50)
    tiers = {item["winner_name"]: item["estimated_size_tier"] for item in all_awards["awards"]}
    assert tiers["Large GmbH"] == "large"
    assert tiers["Medium Bayern GmbH"] == "medium"
    assert tiers["Medium Hessen GmbH"] == "medium"
    assert tiers["Small GmbH"] == "small"

    medium_awards = await service.awards(AwardFilter(), size_tier="medium", limit=50)
    assert medium_awards["count"] == 4
    assert {item["estimated_size_tier"] for item in medium_awards["awards"]} == {"medium"}
    assert {item["winner_name"] for item in medium_awards["awards"]} == {
        "Medium Bayern GmbH",
        "Medium Hessen GmbH",
    }
    large_awards = await service.awards(AwardFilter(), size_tier="large", limit=50)
    assert large_awards["count"] == 5
    assert {item["estimated_size_tier"] for item in large_awards["awards"]} == {"large"}
    assert {item["winner_name"] for item in large_awards["awards"]} == {"Large GmbH"}

    medium_winners = await service.winners(AwardFilter(), size_tier="medium")
    assert {item["winner_name"] for item in medium_winners["winners"]} == {
        "Medium Bayern GmbH",
        "Medium Hessen GmbH",
    }
    assert all(item["estimated_size_tier"] == "medium" for item in medium_winners["winners"])

    analytics = await service.analytics(AwardFilter(), size_tier="medium")
    assert analytics["summary"]["total_awarded_tenders"] == 4
    assert analytics["summary"]["unique_winners"] == 2
    assert analytics["summary"]["total_awarded_value_net"] == "200000.00"
    distribution = {item["bundesland"]: item for item in analytics["bundesland_distribution"]}
    assert distribution["Bayern"]["count"] == 2
    assert distribution["Hessen"]["count"] == 2
    assert distribution["Bayern"]["share_pct"] == 50.0
    assert distribution["Hessen"]["share_pct"] == 50.0
    assert sum(item["share_pct"] for item in distribution.values()) == 100.0

    dateless = make_award(winner="Dateless GmbH", state="Bayern", year=2026, value="12000")
    dateless.award_date = None
    dateless.award_year = None
    service_dateless, _, _, _ = make_service([dateless])
    winners = await service_dateless.winners(AwardFilter())
    assert winners["winners"][0]["latest_award_date"] is None
    assert winners["winners"][0]["latest_award_id"] == str(dateless.id)


async def test_bilingual_outreach_template_has_clean_utf8_quotes() -> None:
    row = make_award(
        winner="Alpha GmbH",
        state="Bayern",
        year=2026,
        value="125000",
        title="Hygienepapier für Schulen",
        authority="Stadt München",
    )
    service, _, _, _ = make_service([row])

    draft = await service.draft_outreach(row.id, language="de_en", actor="tester")

    assert "English version" in draft["body"]
    assert "“Hygienepapier für Schulen”" in draft["body"]
    assert "Ã" not in draft["body"]
    assert "â€" not in draft["body"]
    assert "\ufffd" not in draft["body"]
