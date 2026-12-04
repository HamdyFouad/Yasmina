"""Registry, selection and target-materialization tests for the 101 sources."""

from __future__ import annotations

from pathlib import Path

import pytest

from src.scrapers.portal_config import PortalTarget
from src.scrapers.source_registry import (
    SourceEntry,
    SourceRegistryError,
    load_source_registry,
    merge_source_targets,
    normalize_domain,
    select_sources,
    source_registry_summary,
    source_run_report,
)


def make_source(index: int = 1, **overrides: object) -> SourceEntry:
    data: dict[str, object] = {
        "index": index,
        "id": f"source-{index}",
        "label": f"Source {index}",
        "url": f"https://source-{index}.example",
        "domain": f"source-{index}.example",
        "country": "DE",
        "region": None,
        "group": "state",
        "adapter": "netserver",
        "status": "family_compatible",
        "enabled": False,
    }
    data.update(overrides)
    return SourceEntry(**data)  # type: ignore[arg-type]


def make_target(
    target_id: str,
    domain: str,
    *,
    enabled: bool = True,
    engine: str = "netserver",
) -> PortalTarget:
    return PortalTarget(
        id=target_id,
        name=target_id.title(),
        start_url=f"https://{domain}",
        engine=engine,
        portal_name=target_id,
        portal_code=target_id[:4].upper(),
        enabled=enabled,
    )


def test_repository_registry_is_complete_and_consistent() -> None:
    sources = load_source_registry()

    assert len(sources) == 101
    assert len({source.index for source in sources}) == 101
    assert len({source.id for source in sources}) == 101
    assert len({source.domain for source in sources}) == 101
    assert {source.country for source in sources} == {"AT", "CH", "DE", "EU"}
    summary = source_registry_summary(sources)
    assert summary["total"] == 101
    assert summary["enabled"] == 10
    assert summary["by_status"] == {
        "active": 10,
        "family_compatible": 44,
        "needs_audit": 9,
        "known_disabled": 1,
        "requires_auth": 14,
        "blocked": 2,
        "unreachable": 17,
        "unsupported": 4,
    }
    assert summary["by_adapter"]["standard"] == 43
    assert summary["by_adapter"]["netserver"] == 31
    assert summary["by_adapter"]["cosinex"] == 14


def test_berlin_cooperation_entry_keeps_original_url_and_note() -> None:
    sources = load_source_registry()
    entry = next(source for source in sources if source.index == 91)

    assert entry.label == "procurement cooperation.berlin"
    assert entry.url == "https://vergabekooperation.berlin"
    assert entry.note is not None
    assert entry.status == "family_compatible"


def test_registry_rejects_malformed_entries(tmp_path: Path) -> None:
    path = tmp_path / "sources.yaml"
    path.write_text(
        "sources:\n  - index: 1\n    id: broken\n    label: Broken\n    url: not-a-url\n"
        "    domain: broken.example\n    adapter: standard\n    status: active\n    country: DE\n"
        "    group: state\n",
        encoding="utf-8",
    )

    with pytest.raises(SourceRegistryError, match="absolute HTTP"):
        load_source_registry(path)


def test_select_sources_matches_index_id_domain_and_group() -> None:
    first = make_source(1, group="state", domain="alpha.example", url="https://alpha.example")
    second = make_source(2, group="federal", domain="beta.example", url="https://www.beta.example")

    assert select_sources([first, second], source_ids=["1"]) == (first,)
    assert select_sources([first, second], source_ids=["source-2"]) == (second,)
    assert select_sources([first, second], source_domains=["beta.example"]) == (second,)
    assert select_sources([first, second], source_domains=["https://www.beta.example/path"]) == (second,)
    assert select_sources([first, second], source_groups=["FEDERAL"]) == (second,)
    assert select_sources([first, second], source_groups=["missing"]) == ()


def test_merge_uses_existing_target_and_attaches_source_metadata() -> None:
    target = make_target("nrw", "evergabe.nrw.de", engine="cosinex")
    source = make_source(
        33,
        id="evergabe-nrw-de",
        domain="evergabe.nrw.de",
        adapter="cosinex",
        status="active",
        enabled=True,
        target_id="nrw",
    )

    plan = merge_source_targets([target], [source])

    assert plan.explicit is False
    assert plan.registry_total == 1
    assert plan.selected_sources == (source,)
    assert [item.id for item in plan.targets] == ["nrw"]
    merged = plan.targets[0]
    assert merged.engine == "cosinex"
    assert merged.enabled is True
    assert merged.metadata["source_index"] == 33
    assert merged.metadata["source_status"] == "active"


def test_merge_materializes_runnable_source_only_when_selected_explicitly() -> None:
    source = make_source(
        7,
        id="custom-netserver",
        url="https://custom.example",
        domain="custom.example",
        adapter="netserver",
        status="family_compatible",
        group="municipal",
    )

    plan = merge_source_targets(
        [],
        [source],
        source_ids=["custom-netserver"],
        include_unverified=True,
    )

    assert plan.explicit is True
    assert plan.registry_total == 1
    assert [item.id for item in plan.targets] == ["custom-netserver"]
    materialized = plan.targets[0]
    assert materialized.engine == "netserver"
    assert materialized.start_url == "https://custom.example"
    assert materialized.enabled is False
    assert materialized.metadata["source_status"] == "family_compatible"
    assert materialized.metadata["verified"] is True


def test_merge_skips_sources_without_executable_adapter() -> None:
    source = make_source(8, adapter="unsupported", status="unsupported")

    plan = merge_source_targets([], [source], source_ids=["8"])

    assert plan.targets == ()
    assert plan.selected_sources == ()
    assert plan.skipped_sources == ((source, "status 'unsupported' has no verified run path"),)


def test_explicit_family_source_requires_include_unverified() -> None:
    source = make_source(9, status="family_compatible", adapter="netserver")

    guarded = merge_source_targets([], [source], source_ids=["9"])
    piloted = merge_source_targets([], [source], source_ids=["9"], include_unverified=True)

    assert guarded.targets == ()
    assert guarded.skipped_sources == ((source, "status 'family_compatible' requires --include-unverified"),)
    assert [target.id for target in piloted.targets] == [source.id]


def test_include_unverified_adds_disabled_targets_and_statuses() -> None:
    enabled_target = make_target("bayern", "vergabe.bayern.de", engine="rib")
    disabled_target = make_target("hessen", "vergabe.hessen.de", enabled=False)
    active = make_source(
        1,
        id="bayern-source",
        domain="vergabe.bayern.de",
        adapter="rib",
        status="active",
        enabled=True,
        target_id="bayern",
    )
    compatible = make_source(
        2,
        id="hessen-source",
        domain="vergabe.hessen.de",
        adapter="netserver",
        status="family_compatible",
        target_id="hessen",
    )

    default_plan = merge_source_targets([enabled_target, disabled_target], [active, compatible])
    extended_plan = merge_source_targets(
        [enabled_target, disabled_target],
        [active, compatible],
        include_unverified=True,
    )

    assert [item.id for item in default_plan.targets] == ["bayern"]
    assert [item.id for item in extended_plan.targets] == ["bayern", "hessen"]
    assert extended_plan.include_unverified is True


def test_source_run_report_counts_queried_and_skipped() -> None:
    runnable = make_source(1, id="runnable", status="active")
    unsupported = make_source(2, id="unsupported", adapter="unsupported", status="unsupported")
    plan = merge_source_targets(
        [],
        [runnable, unsupported],
        source_ids=["runnable", "unsupported"],
    )
    summaries = [
        {
            "portal": "runnable",
            "source_index": 1,
            "discovered": 2,
            "errors": [],
            "results": [],
        },
        {
            "portal": "other",
            "source_index": 99,
            "discovered": 0,
            "errors": ["boom"],
            "results": [],
        },
        {
            "portal": "locked",
            "source_index": 42,
            "locked": True,
            "discovered": 0,
            "errors": [],
            "results": [],
        },
        {"portal": "unregistered", "discovered": 4, "errors": [], "results": []},
    ]

    report = source_run_report(plan, summaries)

    assert report == {
        "registry_total": 2,
        "selected": 1,
        "not_selected": 1,
        "queried": 3,
        "succeeded": 1,
        "with_tenders": 1,
        "errors": 1,
        "locked": 1,
        "skipped": 1,
    }


def test_normalize_domain_strips_scheme_www_and_port() -> None:
    assert normalize_domain("https://www.Example.COM:8443/path?q=1") == "example.com"
    assert normalize_domain("example.com") == "example.com"
