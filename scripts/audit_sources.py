"""Audit the 101-source procurement registry against the portal catalogue.

The registry (``config/sources.yaml``) is the operator-facing source list.  This
script is the maintainable replacement for the one-off reachability audit:

* default: fully offline consistency check of registry and portal catalogue
* ``--probe``: optional read-only HEAD/GET reachability and platform signature
  detection for the selected sources (never writes scraper state)

Examples::

    python scripts/audit_sources.py
    python scripts/audit_sources.py --json --output var/source-audit.json
    python scripts/audit_sources.py --probe --status active --json
"""

from __future__ import annotations

import argparse
import asyncio
import json
import re
import sys
from collections import Counter
from collections.abc import Iterable, Sequence
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

import httpx

_ROOT = Path(__file__).resolve().parents[1]
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from src.config import Settings
from src.scrapers.portal_config import PortalConfigError, PortalTarget, load_portal_targets
from src.scrapers.source_registry import (
    SOURCE_STATUSES,
    SourceEntry,
    SourceRegistryError,
    load_source_registry,
    normalize_domain,
    source_registry_summary,
)

SIGNATURES: dict[str, re.Pattern[str]] = {
    "cosinex_vmpcenter": re.compile(r"VMPCenter", re.I),
    "cosinex_vmpsatellite": re.compile(r"VMPSatellite", re.I),
    "netserver": re.compile(r"NetServer", re.I),
    "rib": re.compile(r"publicationsFrame|iTWO|RIB\b|vergabe\.rib\.de", re.I),
    "healy_hudson": re.compile(r"Healy\s*Hudson|evergabe\.bieter|subproject", re.I),
    "xvergabe": re.compile(r"xvergabe|XVergabe|DTVP", re.I),
    "negometrix": re.compile(r"Negometrix", re.I),
    "mercell": re.compile(r"Mercell", re.I),
    "simap": re.compile(r"SIMAP|simap\.ch", re.I),
    "ai_hosting": re.compile(r"ai-hosting", re.I),
    "eva": re.compile(r"e-va\.eu", re.I),
}


@dataclass(slots=True)
class SourceAudit:
    index: int
    id: str
    label: str
    url: str
    domain: str
    group: str
    country: str
    status: str
    adapter: str
    enabled: bool
    runnable: bool
    catalogue_target: str | None
    target_enabled: bool | None
    issues: list[str]

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(slots=True)
class ProbeResult:
    index: int
    domain: str
    status_code: int | None
    final_url: str | None
    content_type: str | None
    redirected: bool
    signatures: list[str]
    error: str | None

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


def _select(
    sources: Sequence[SourceEntry],
    *,
    statuses: Iterable[str] = (),
    groups: Iterable[str] = (),
    indexes: Iterable[int] = (),
) -> list[SourceEntry]:
    status_filter = {value.lower() for value in statuses}
    group_filter = {value.lower() for value in groups}
    index_filter = set(indexes)
    return [
        source
        for source in sources
        if (not status_filter or source.status in status_filter)
        and (not group_filter or source.group in group_filter)
        and (not index_filter or source.index in index_filter)
    ]


def audit_sources(
    sources: Sequence[SourceEntry],
    targets: Sequence[PortalTarget],
) -> list[SourceAudit]:
    by_id = {target.id: target for target in targets}
    by_domain = {normalize_domain(target.effective_domain): target for target in targets}
    results: list[SourceAudit] = []
    for source in sources:
        catalogue = by_id.get(source.target_id or "") or by_domain.get(source.domain)
        issues: list[str] = []
        if source.target_id is not None and source.target_id not in by_id:
            issues.append(f"target_id {source.target_id!r} is not in portals.yaml")
        if source.status == "active" and not source.runnable:
            issues.append(f"active source has no executable adapter ({source.adapter})")
        if source.status == "active" and catalogue is None:
            issues.append("active source has no verified catalogue target")
        if catalogue is not None and source.status == "active" and not catalogue.enabled:
            issues.append(f"active source maps to disabled target {catalogue.id!r}")
        if source.enabled and source.status != "active":
            issues.append(f"source is enabled but its status is {source.status!r}")
        if (
            source.status == "active"
            and source.resolved_url is not None
            and normalize_domain(source.resolved_url) != source.domain
            and source.target_id is None
            and catalogue is None
        ):
            issues.append(f"resolved_url leaves the registered domain ({source.resolved_url})")
        results.append(
            SourceAudit(
                index=source.index,
                id=source.id,
                label=source.label,
                url=source.url,
                domain=source.domain,
                group=source.group,
                country=source.country,
                status=source.status,
                adapter=source.adapter,
                enabled=source.enabled,
                runnable=source.runnable,
                catalogue_target=catalogue.id if catalogue is not None else None,
                target_enabled=catalogue.enabled if catalogue is not None else None,
                issues=issues,
            )
        )
    return results


async def probe_source(
    client: httpx.AsyncClient,
    semaphore: asyncio.Semaphore,
    source: SourceEntry,
) -> ProbeResult:
    url = source.resolved_url or source.url
    async with semaphore:
        try:
            response = await client.head(url)
            if response.status_code in {403, 405, 501}:
                await response.aclose()
                response = await client.get(url, headers={"Range": "bytes=0-65535"})
            body = b""
            content_type = response.headers.get("content-type")
            if response.status_code < 400 and "text" in (content_type or ""):
                body = (await response.aread())[:250_000]
            text = body.decode("utf-8", errors="ignore")
            signatures = sorted(name for name, pattern in SIGNATURES.items() if pattern.search(text))
            final_url = str(response.url)
            return ProbeResult(
                index=source.index,
                domain=source.domain,
                status_code=response.status_code,
                final_url=final_url,
                content_type=content_type,
                redirected=normalize_domain(final_url) != source.domain,
                signatures=signatures,
                error=None,
            )
        except Exception as exc:  # network failures are part of the audit
            return ProbeResult(
                index=source.index,
                domain=source.domain,
                status_code=None,
                final_url=None,
                content_type=None,
                redirected=False,
                signatures=[],
                error=f"{type(exc).__name__}: {exc}"[:240],
            )


async def probe_all(
    sources: Sequence[SourceEntry],
    *,
    timeout: float,
    concurrency: int,
) -> list[ProbeResult]:
    limits = httpx.Limits(max_connections=concurrency, max_keepalive_connections=concurrency)
    async with httpx.AsyncClient(
        follow_redirects=True,
        timeout=httpx.Timeout(timeout),
        limits=limits,
        headers={"User-Agent": "YasminaSourceAudit/2.0 (procurement research)"},
    ) as client:
        semaphore = asyncio.Semaphore(concurrency)
        return list(await asyncio.gather(*(probe_source(client, semaphore, source) for source in sources)))


def _summary(audits: Sequence[SourceAudit]) -> dict[str, Any]:
    return {
        "total": len(audits),
        "with_issues": sum(1 for audit in audits if audit.issues),
        "issues": sum(len(audit.issues) for audit in audits),
        "runnable": sum(1 for audit in audits if audit.runnable),
        "mapped_targets": sum(1 for audit in audits if audit.catalogue_target is not None),
        "by_status": dict(sorted(Counter(audit.status for audit in audits).items())),
        "by_adapter": dict(sorted(Counter(audit.adapter for audit in audits).items())),
        "by_group": dict(sorted(Counter(audit.group for audit in audits).items())),
    }


def _print_human(
    audits: Sequence[SourceAudit],
    probes: Sequence[ProbeResult] | None,
) -> None:
    probe_by_index = {probe.index: probe for probe in probes or ()}
    for audit in audits:
        target = audit.catalogue_target or "-"
        flags = ", ".join(audit.issues)
        probe = probe_by_index.get(audit.index)
        line = (
            f"{audit.index:3} {audit.status:18} {audit.adapter:12} {audit.domain:48} "
            f"target={target:22} {flags or 'ok'}"
        )
        if probe is not None:
            line += f" | HTTP {probe.status_code or 'ERR'} {','.join(probe.signatures) or probe.error or '-'}"
        print(line)
    summary = _summary(audits)
    print(
        f"\n{summary['total']} source(s): {summary['runnable']} runnable, "
        f"{summary['mapped_targets']} mapped to a catalogue target, "
        f"{summary['with_issues']} with consistency issues."
    )


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", default=None, help="registry path (default: config/sources.yaml)")
    parser.add_argument("--portal-config", default=None, help="portal catalogue path")
    parser.add_argument("--status", action="append", choices=sorted(SOURCE_STATUSES), default=[])
    parser.add_argument("--group", action="append", default=[])
    parser.add_argument("--index", action="append", type=int, default=[])
    parser.add_argument("--probe", action="store_true", help="run live read-only HTTP probes")
    parser.add_argument("--timeout", type=float, default=15.0)
    parser.add_argument("--concurrency", type=int, default=10)
    parser.add_argument("--json", action="store_true", dest="as_json")
    parser.add_argument("--output", default=None, help="write the JSON report to this path")
    parser.add_argument(
        "--strict",
        action="store_true",
        help="exit 1 when consistency issues or probe errors are present",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    settings = Settings(_env_file=None, database_url=None)
    try:
        sources = load_source_registry(args.config or settings.source_registry_file)
        targets = load_portal_targets(
            args.portal_config or settings.portal_config_file,
            enabled_only=False,
        )
    except (SourceRegistryError, PortalConfigError) as exc:
        print(f"source audit failed: {exc}", file=sys.stderr)
        return 2

    selected = _select(
        sources,
        statuses=args.status,
        groups=args.group,
        indexes=args.index,
    )
    if not selected:
        print("source audit failed: no source matches the filters", file=sys.stderr)
        return 2
    audits = audit_sources(selected, targets)
    probes = (
        asyncio.run(
            probe_all(
                selected,
                timeout=args.timeout,
                concurrency=max(1, args.concurrency),
            )
        )
        if args.probe
        else None
    )
    payload = {
        "registry": source_registry_summary(sources),
        "summary": _summary(audits),
        "sources": [audit.as_dict() for audit in audits],
        "probes": [probe.as_dict() for probe in probes or ()],
    }
    if args.output is not None:
        output = Path(args.output)
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
        print(f"wrote {output}")
    if args.as_json:
        print(json.dumps(payload, indent=2, ensure_ascii=False))
    else:
        _print_human(audits, probes)

    summary = payload["summary"]
    has_issues = bool(summary["with_issues"]) or any(
        probe.error is not None or (probe.status_code or 0) >= 400 for probe in probes or ()
    )
    return 1 if args.strict and has_issues else 0


if __name__ == "__main__":
    raise SystemExit(main())
