"""Canonical registry for the 101 procurement sources and target selection.

The registry is data-driven (``config/sources.yaml``).  It stores the operator's
source list independently from the executable portal catalogue: an entry may be
reachable but still require a login, a custom adapter or a later live audit.  The
worker can run the currently enabled subset, include family-compatible entries
with ``--include-unverified``, or select exact source IDs/domains/groups.
"""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import yaml

from src.scrapers.portal_config import PortalTarget

__all__ = [
    "FAMILY_COMPATIBLE_STATUSES",
    "SOURCE_ADAPTERS",
    "SOURCE_STATUSES",
    "SourceEntry",
    "SourcePlan",
    "SourceRegistryError",
    "default_source_config_path",
    "load_source_registry",
    "merge_source_targets",
    "normalize_domain",
    "select_sources",
    "source_registry_summary",
    "source_run_report",
]

SOURCE_ADAPTERS = frozenset(
    {"standard", "cosinex", "netserver", "rib", "xvergabe", "ted", "bkms", "unsupported"}
)
SUPPORTED_ADAPTERS = frozenset({"standard", "cosinex", "netserver", "rib", "xvergabe", "ted", "bkms"})
SOURCE_STATUSES = frozenset(
    {
        "active",
        "known_disabled",
        "family_compatible",
        "needs_audit",
        "requires_auth",
        "blocked",
        "unreachable",
        "unsupported",
    }
)
FAMILY_COMPATIBLE_STATUSES = frozenset({"family_compatible", "needs_audit", "known_disabled"})
_STATUS_ORDER = (
    "active",
    "family_compatible",
    "needs_audit",
    "known_disabled",
    "requires_auth",
    "blocked",
    "unreachable",
    "unsupported",
)
_ADAPTER_ORDER = ("standard", "netserver", "cosinex", "rib", "xvergabe", "ted", "bkms", "unsupported")
_SOURCE_ID_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,80}$")


class SourceRegistryError(ValueError):
    """Raised when the 101-source registry is missing or malformed."""


@dataclass(frozen=True, slots=True)
class SourceEntry:
    index: int
    id: str
    label: str
    url: str
    domain: str
    country: str
    region: str | None
    group: str
    adapter: str
    status: str
    enabled: bool
    note: str | None = None
    resolved_url: str | None = None
    target_id: str | None = None

    @property
    def family(self) -> str:
        return self.adapter

    @property
    def runnable(self) -> bool:
        return self.adapter in SUPPORTED_ADAPTERS

    def as_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "index": self.index,
            "id": self.id,
            "label": self.label,
            "url": self.url,
            "domain": self.domain,
            "country": self.country,
            "region": self.region,
            "group": self.group,
            "adapter": self.adapter,
            "family": self.family,
            "status": self.status,
            "enabled": self.enabled,
        }
        if self.target_id is not None:
            payload["target_id"] = self.target_id
        if self.resolved_url is not None:
            payload["resolved_url"] = self.resolved_url
        if self.note is not None:
            payload["note"] = self.note
        return payload


@dataclass(frozen=True, slots=True)
class SourcePlan:
    """Resolved source selection and the portal targets that should run."""

    targets: tuple[PortalTarget, ...]
    selected_sources: tuple[SourceEntry, ...]
    skipped_sources: tuple[tuple[SourceEntry, str], ...]
    explicit: bool
    include_unverified: bool
    registry_total: int = 0

    def as_dict(self) -> dict[str, Any]:
        return {
            "targets": [target.id for target in self.targets],
            "registry_total": self.registry_total,
            "selected": [source.index for source in self.selected_sources],
            "skipped": [
                {"index": source.index, "id": source.id, "reason": reason}
                for source, reason in self.skipped_sources
            ],
            "explicit": self.explicit,
            "include_unverified": self.include_unverified,
        }


def default_source_config_path() -> Path:
    packaged = Path(__file__).resolve().parents[2] / "config" / "sources.yaml"
    if packaged.is_file():
        return packaged
    return Path("config/sources.yaml")


def normalize_domain(value: str) -> str:
    """Normalize a URL or host to a comparable bare domain."""

    raw = value.strip().lower()
    if "://" not in raw:
        raw = f"https://{raw}"
    host = urlsplit(raw).hostname or ""
    return host.removeprefix("www.")


def _require_text(data: Mapping[str, Any], key: str, *, index: int) -> str:
    value = data.get(key)
    if not isinstance(value, str) or not value.strip():
        raise SourceRegistryError(f"source {index}: {key} must be a non-empty string")
    return value.strip()


def _parse_source(raw: Any) -> SourceEntry:
    if not isinstance(raw, Mapping):
        raise SourceRegistryError("each source must be a mapping")
    try:
        index = int(raw["index"])
    except (KeyError, TypeError, ValueError) as exc:
        raise SourceRegistryError("source index must be an integer") from exc
    if not 1 <= index <= 10_000:
        raise SourceRegistryError(f"source {index}: index out of range")
    source_id = _require_text(raw, "id", index=index)
    if not _SOURCE_ID_RE.match(source_id):
        raise SourceRegistryError(f"source {index}: invalid id {source_id!r}")
    label = _require_text(raw, "label", index=index)
    url = _require_text(raw, "url", index=index)
    if not url.startswith(("http://", "https://")):
        raise SourceRegistryError(f"source {index}: url must be absolute HTTP(S)")
    domain = normalize_domain(_require_text(raw, "domain", index=index))
    if not domain:
        raise SourceRegistryError(f"source {index}: domain is empty")
    adapter = _require_text(raw, "adapter", index=index).lower()
    if adapter not in SOURCE_ADAPTERS:
        raise SourceRegistryError(f"source {index}: unknown adapter {adapter!r}")
    status = _require_text(raw, "status", index=index).lower()
    if status not in SOURCE_STATUSES:
        raise SourceRegistryError(f"source {index}: unknown status {status!r}")
    country = _require_text(raw, "country", index=index).upper()
    region = raw.get("region")
    group = _require_text(raw, "group", index=index).lower()
    enabled = bool(raw.get("enabled", False))
    note = raw.get("note")
    resolved_url = raw.get("resolved_url")
    target_id = raw.get("target_id")
    if note is not None and not isinstance(note, str):
        raise SourceRegistryError(f"source {index}: note must be text")
    if resolved_url is not None and not isinstance(resolved_url, str):
        raise SourceRegistryError(f"source {index}: resolved_url must be text")
    if target_id is not None and not isinstance(target_id, str):
        raise SourceRegistryError(f"source {index}: target_id must be text")
    return SourceEntry(
        index=index,
        id=source_id,
        label=label,
        url=url,
        domain=domain,
        country=country,
        region=str(region).strip() if region else None,
        group=group,
        adapter=adapter,
        status=status,
        enabled=enabled,
        note=note.strip() if note else None,
        resolved_url=resolved_url.strip() if resolved_url else None,
        target_id=target_id.strip() if target_id else None,
    )


def load_source_registry(path: str | Path | None = None) -> tuple[SourceEntry, ...]:
    """Load, validate and domain-deduplicate the source registry."""

    config_path = Path(path) if path is not None else default_source_config_path()
    if not config_path.is_file():
        raise SourceRegistryError(f"source registry not found: {config_path}")
    try:
        raw = yaml.safe_load(config_path.read_text(encoding="utf-8")) or {}
    except yaml.YAMLError as exc:
        raise SourceRegistryError(f"source registry YAML is invalid: {exc}") from exc
    rows = raw.get("sources") if isinstance(raw, Mapping) else None
    if not isinstance(rows, list) or not rows:
        raise SourceRegistryError("source registry must contain a non-empty sources list")
    entries = tuple(_parse_source(row) for row in rows)
    indexes = {entry.index for entry in entries}
    ids = {entry.id for entry in entries}
    if len(indexes) != len(entries):
        raise SourceRegistryError("source indexes must be unique")
    if len(ids) != len(entries):
        raise SourceRegistryError("source ids must be unique")
    seen_domains: set[str] = set()
    deduped: list[SourceEntry] = []
    for entry in entries:
        if entry.domain in seen_domains:
            continue
        seen_domains.add(entry.domain)
        deduped.append(entry)
    return tuple(deduped)


def _matches(entry: SourceEntry, *, ids: set[str], domains: set[str], groups: set[str]) -> bool:
    if not ids and not domains and not groups:
        return True
    return (
        str(entry.index) in ids
        or entry.id in ids
        or entry.domain in domains
        or normalize_domain(entry.url) in domains
        or (entry.resolved_url is not None and normalize_domain(entry.resolved_url) in domains)
        or entry.group in groups
    )


def select_sources(
    sources: Sequence[SourceEntry],
    *,
    source_ids: Iterable[str] = (),
    source_domains: Iterable[str] = (),
    source_groups: Iterable[str] = (),
    statuses: Iterable[str] | None = None,
    enabled_only: bool = False,
) -> tuple[SourceEntry, ...]:
    ids = {str(value).strip().lower() for value in source_ids if str(value).strip()}
    domains = {normalize_domain(str(value)) for value in source_domains if str(value).strip()}
    groups = {str(value).strip().lower() for value in source_groups if str(value).strip()}
    allowed_statuses = {str(value).strip().lower() for value in statuses or ()}
    selected: list[SourceEntry] = []
    for entry in sources:
        if enabled_only and not entry.enabled:
            continue
        if allowed_statuses and entry.status not in allowed_statuses:
            continue
        if _matches(entry, ids=ids, domains=domains, groups=groups):
            selected.append(entry)
    return tuple(selected)


def _source_target(entry: SourceEntry) -> PortalTarget:
    start_url = entry.resolved_url or entry.url
    return PortalTarget(
        id=entry.id,
        name=entry.label,
        start_url=start_url,
        engine="standard" if entry.adapter in {"ted", "bkms"} else entry.adapter,
        portal_name=entry.id,
        portal_code=f"S{entry.index:03d}",
        country=entry.country,
        region=entry.region,
        enabled=entry.enabled,
        metadata={
            "source_index": entry.index,
            "source_id": entry.id,
            "source_status": entry.status,
            "source_group": entry.group,
            "source_domain": entry.domain,
            "source_url": entry.url,
            "source_label": entry.label,
            "resolved_url": entry.resolved_url,
            "verified": entry.status in {"active", "family_compatible"},
        },
    )


def _target_with_source(target: PortalTarget, entry: SourceEntry) -> PortalTarget:
    return replace(
        target,
        metadata={
            **dict(target.metadata),
            "source_index": entry.index,
            "source_id": entry.id,
            "source_status": entry.status,
            "source_group": entry.group,
            "source_domain": entry.domain,
            "source_url": entry.url,
            "source_label": entry.label,
        },
    )


def merge_source_targets(
    existing_targets: Sequence[PortalTarget],
    sources: Sequence[SourceEntry],
    *,
    source_ids: Iterable[str] = (),
    source_domains: Iterable[str] = (),
    source_groups: Iterable[str] = (),
    include_unverified: bool = False,
) -> SourcePlan:
    """Merge executable portal targets with the selected registered sources.

    Without an explicit source filter the existing enabled portal catalogue is
    kept intact and enabled registry sources are added.  ``include_unverified``
    additionally exposes family-compatible/needs-audit sources.  Explicit
    filters select matching registered sources and ignore unrelated targets, but
    only sources with a verified or explicitly enabled status.
    """

    filter_values = (
        tuple(str(value).strip() for value in source_ids if str(value).strip()),
        tuple(str(value).strip() for value in source_domains if str(value).strip()),
        tuple(str(value).strip() for value in source_groups if str(value).strip()),
    )
    explicit = any(filter_values)
    if explicit:
        candidates = select_sources(
            sources,
            source_ids=filter_values[0],
            source_domains=filter_values[1],
            source_groups=filter_values[2],
        )
        allowed_statuses = {"active"} | (set(FAMILY_COMPATIBLE_STATUSES) if include_unverified else set())
        selected = tuple(source for source in candidates if source.status in allowed_statuses)
        skipped = [
            (
                source,
                (
                    f"status {source.status!r} requires --include-unverified"
                    if source.status in FAMILY_COMPATIBLE_STATUSES
                    else f"status {source.status!r} has no verified run path"
                ),
            )
            for source in candidates
            if source.status not in allowed_statuses
        ]
        base_targets: list[PortalTarget] = []
    else:
        selected = select_sources(
            sources,
            statuses=(
                ("active", "family_compatible", "needs_audit", "known_disabled")
                if include_unverified
                else ("active",)
            ),
            enabled_only=not include_unverified,
        )
        skipped = []
        base_targets = [target for target in existing_targets if include_unverified or target.enabled]

    targets: list[PortalTarget] = list(base_targets)
    by_id = {target.id: target for target in targets}
    by_domain = {normalize_domain(target.effective_domain): target for target in targets}
    for target in existing_targets:
        by_id.setdefault(target.id, target)
        by_domain.setdefault(normalize_domain(target.effective_domain), target)

    for source in selected:
        existing = by_id.get(source.target_id or "") or by_domain.get(source.domain)
        if existing is not None:
            merged = _target_with_source(existing, source)
            if existing.id in by_id:
                target_index = next(
                    (index for index, target in enumerate(targets) if target.id == existing.id),
                    None,
                )
                if target_index is None:
                    targets.append(merged)
                else:
                    targets[target_index] = merged
            else:
                targets.append(merged)
            by_id[existing.id] = merged
            by_domain[normalize_domain(merged.effective_domain)] = merged
            continue
        if not source.runnable:
            skipped.append((source, f"adapter {source.adapter!r} has no executable scraper"))
            continue
        materialized = _source_target(source)
        if materialized.id in by_id or source.domain in by_domain:
            continue
        targets.append(materialized)
        by_id[materialized.id] = materialized
        by_domain[source.domain] = materialized

    return SourcePlan(
        targets=tuple(targets),
        selected_sources=tuple(selected),
        skipped_sources=tuple(skipped),
        explicit=explicit,
        include_unverified=include_unverified,
        registry_total=len(sources),
    )


def _ordered_counts(counter: Counter[str], order: Sequence[str]) -> dict[str, int]:
    return {key: counter[key] for key in order if counter[key]} | {
        key: value for key, value in sorted(counter.items()) if key not in order
    }


def source_registry_summary(sources: Sequence[SourceEntry]) -> dict[str, Any]:
    status = Counter(entry.status for entry in sources)
    adapters = Counter(entry.adapter for entry in sources)
    groups = Counter(entry.group for entry in sources)
    countries = Counter(entry.country for entry in sources)
    return {
        "total": len(sources),
        "enabled": sum(1 for entry in sources if entry.enabled),
        "unique_domains": len({entry.domain for entry in sources}),
        "by_status": _ordered_counts(status, _STATUS_ORDER),
        "by_adapter": _ordered_counts(adapters, _ADAPTER_ORDER),
        "by_group": dict(sorted(groups.items())),
        "by_country": dict(sorted(countries.items())),
    }


def source_run_report(plan: SourcePlan, summaries: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """Aggregate per-source run outcomes from the portal summaries."""

    queried = 0
    succeeded = 0
    with_tenders = 0
    errors = 0
    locked = 0
    for summary in summaries:
        if summary.get("source_index") is None:
            continue
        queried += 1
        if summary.get("locked"):
            locked += 1
            continue
        summary_errors = list(summary.get("errors") or ())
        if summary_errors or summary.get("error"):
            errors += 1
        else:
            succeeded += 1
        if int(summary.get("discovered") or 0) > 0:
            with_tenders += 1
    return {
        "registry_total": plan.registry_total,
        "selected": len(plan.selected_sources),
        "not_selected": max(0, plan.registry_total - len(plan.selected_sources)),
        "queried": queried,
        "succeeded": succeeded,
        "with_tenders": with_tenders,
        "errors": errors,
        "locked": locked,
        "skipped": len(plan.skipped_sources),
    }
