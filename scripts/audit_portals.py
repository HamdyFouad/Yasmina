"""Read-only coverage audit for the configured tender sources.

The audit runs the same API/HTML discovery path as the worker, but with
archival, attachment harvesting and detail-page enrichment disabled. It never
opens a database session or writes to object storage.

Examples::

    python scripts/audit_portals.py
    python scripts/audit_portals.py --all --output var/all-portals.json
    python scripts/audit_portals.py --json
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

_ROOT = Path(__file__).resolve().parents[1]
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from src.config import Settings  # noqa: E402
from src.scrapers.api_feeds import build_api_scraper  # noqa: E402
from src.scrapers.engines import build_engine_scraper  # noqa: E402
from src.scrapers.portal_config import PortalTarget, load_portal_targets  # noqa: E402

__all__ = ["audit_target", "exit_code", "main", "render_table"]


def _settings(timeout: float) -> Settings:
    return Settings(
        _env_file=None,
        app_env="local",
        database_url=None,
        scraper_timeout_seconds=timeout,
        scraper_request_delay_seconds=0.0,
        scraper_archive_raw=False,
        scraper_harvest_attachments=False,
        scraper_max_retries=0,
    )


async def audit_target(
    target: PortalTarget,
    settings: Settings,
    *,
    max_pages: int = 1,
) -> dict[str, Any]:
    """Run one target and return a machine-readable audit row."""

    started = datetime.now(UTC)
    row: dict[str, Any] = {
        "id": target.id,
        "name": target.name,
        "engine": target.engine,
        "start_url": target.start_url,
        "enabled": target.enabled,
        "api": target.api is not None,
        "used_api": False,
        "status": "error",
        "discovered": 0,
        "skipped_cpv": 0,
        "skipped_invalid": 0,
        "pages_fetched": 0,
        "errors": [],
        "started_at": started.isoformat(),
        "elapsed_seconds": 0.0,
    }
    try:
        if target.api is not None:
            scraper = build_api_scraper(target, settings)
            row["used_api"] = True
        else:
            scraper = build_engine_scraper(
                target,
                settings,
                fetch_details=False,
            )
        report = await scraper.scrape(max_pages=max_pages)
        row.update(
            {
                "discovered": len(report.discovered),
                "skipped_cpv": report.skipped_cpv,
                "skipped_invalid": report.skipped_invalid,
                "pages_fetched": report.pages_fetched,
                "errors": list(report.errors[:10]),
                "status": "ok" if report.discovered else "zero_results",
            }
        )
    except Exception as exc:
        row["status"] = "error"
        row["errors"] = [f"{type(exc).__name__}: {exc}"[:500]]
    finally:
        row["elapsed_seconds"] = round((datetime.now(UTC) - started).total_seconds(), 2)
    return row


def render_table(rows: list[dict[str, Any]]) -> str:
    """Render a compact operator table."""

    lines = [
        f"{'source':16} {'kind':8} {'status':13} {'found':>5} {'pages':>5} {'sec':>6}  note",
        "-" * 96,
    ]
    for row in rows:
        note = row["errors"][0] if row["errors"] else ""
        lines.append(
            f"{row['id']:16} "
            f"{'api' if row['used_api'] else 'html':8} "
            f"{row['status']:13} "
            f"{row['discovered']:5} "
            f"{row['pages_fetched']:5} "
            f"{row['elapsed_seconds']:6.1f}  {note[:48]}"
        )
    counts = Counter(row["status"] for row in rows)
    lines.append("-" * 96)
    lines.append("status: " + ", ".join(f"{key}={value}" for key, value in sorted(counts.items())))
    return "\n".join(lines)


def exit_code(rows: list[dict[str, Any]], *, fail_on_zero: bool = False) -> int:
    """Return a process exit code for CI/automated coverage checks."""

    if any(row["status"] == "error" for row in rows):
        return 1
    if fail_on_zero and any(row["enabled"] and row["status"] != "ok" for row in rows):
        return 1
    return 0


async def _run(args: argparse.Namespace) -> int:
    targets = load_portal_targets(enabled_only=not args.all)
    if args.source:
        targets = [target for target in targets if target.id in set(args.source)]
    settings = _settings(args.timeout)
    semaphore = asyncio.Semaphore(args.concurrency)

    async def run(target: PortalTarget) -> dict[str, Any]:
        async with semaphore:
            return await audit_target(target, settings, max_pages=args.max_pages)

    rows = await asyncio.gather(*(run(target) for target in targets))
    rows.sort(key=lambda row: (row["status"] != "ok", row["id"]))
    payload = {
        "audited_at": datetime.now(UTC).isoformat(),
        "scope": "all" if args.all else "enabled",
        "max_pages": args.max_pages,
        "sources": rows,
    }
    output = Path(args.output)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
    if args.json:
        print(json.dumps(payload, indent=2, ensure_ascii=False))
    else:
        print(render_table(rows))
        print(f"\nwrote {output}")
    return exit_code(rows, fail_on_zero=args.fail_on_zero)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--all", action="store_true", help="audit disabled targets too")
    parser.add_argument(
        "--source",
        action="append",
        default=[],
        help="limit to one target id; may be repeated",
    )
    parser.add_argument("--max-pages", type=int, default=1, help="listing pages per target")
    parser.add_argument("--concurrency", type=int, default=4, help="parallel targets")
    parser.add_argument("--timeout", type=float, default=15.0, help="HTTP timeout in seconds")
    parser.add_argument("--json", action="store_true", help="print JSON instead of a table")
    parser.add_argument(
        "--fail-on-zero",
        action="store_true",
        help="exit 1 when an enabled source returns zero matching tenders",
    )
    parser.add_argument(
        "--output",
        default="var/portal-audit.json",
        help="JSON report path (default: var/portal-audit.json)",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    return asyncio.run(_run(build_parser().parse_args(argv)))


if __name__ == "__main__":
    raise SystemExit(main())
