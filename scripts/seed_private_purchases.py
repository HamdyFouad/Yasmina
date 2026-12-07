"""Import the curated private-sector source directory into Private Purchases.

The committed dataset ``data/private_purchases_seed.csv`` holds 199 private
RFPs, corporate buyer portals and B2B suppliers (German, Austrian, Swiss and
EU/global companies) with the same columns the dashboard import accepts. This
script upserts it through :meth:`PrivateProcurementService.import_csv`, so the
CLI and the **Import CSV** button share one validated code path.

The import is idempotent: the first run reports the rows as imported, a second
run reports them as updated, and neither run duplicates records or resets the
workflow ``status``, customer/supplier links or saved outreach drafts.

Examples::

    python scripts/seed_private_purchases.py --dry-run --json
    python scripts/seed_private_purchases.py
    python scripts/seed_private_purchases.py --file data/private_purchases_seed.csv
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from pathlib import Path
from typing import Any

_ROOT = Path(__file__).resolve().parents[1]
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from src.config import get_settings
from src.db import dispose_engine, get_session_factory
from src.services.private_procurement import PrivateProcurementService
from src.services.private_purchase_import import parse_private_purchase_csv

__all__ = ["DEFAULT_FILE", "main", "seed"]

DEFAULT_FILE = _ROOT / "data" / "private_purchases_seed.csv"
_ACTOR = "seed-private-purchases"


def _dry_run(path: Path) -> dict[str, Any]:
    parsed = parse_private_purchase_csv(path.read_bytes(), filename=path.name)
    return {
        "dry_run": True,
        "file": str(path),
        "rows": parsed.data_rows,
        "stored": len(parsed.rows),
        "imported": 0,
        "updated": 0,
        "skipped": parsed.skipped,
        "errors": list(parsed.errors),
        "record_types": parsed.record_types,
        "cpv_categories": parsed.cpv_categories,
    }


async def seed(path: Path) -> dict[str, Any]:
    settings = get_settings()
    factory = get_session_factory(settings)
    try:
        async with factory() as session:
            service = PrivateProcurementService(session, settings)
            summary = await service.import_csv(
                path.read_bytes(),
                filename=path.name,
                actor=_ACTOR,
            )
    finally:
        await dispose_engine()
    return {"dry_run": False, "file": str(path), **summary}


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=("Import data/private_purchases_seed.csv into private_opportunities idempotently.")
    )
    parser.add_argument(
        "--file",
        type=Path,
        default=DEFAULT_FILE,
        help=f"CSV file to import (default: {DEFAULT_FILE.relative_to(_ROOT)})",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="validate and count the CSV without touching the database",
    )
    parser.add_argument("--json", action="store_true", help="print a JSON summary")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    path: Path = args.file
    if not path.is_file():
        print(f"error: CSV file not found: {path}", file=sys.stderr)
        return 2
    try:
        summary = _dry_run(path) if args.dry_run else asyncio.run(seed(path))
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1

    if args.json:
        print(json.dumps(summary, indent=2, ensure_ascii=False))
    else:
        mode = "dry run" if summary["dry_run"] else "import"
        print(f"private purchases {mode}: {summary['file']}")
        print(
            f"  rows={summary['rows']} stored={summary['stored']} "
            f"imported={summary['imported']} updated={summary['updated']} "
            f"skipped={summary['skipped']}"
        )
        print(f"  record_types={summary['record_types']}")
        print(f"  cpv_categories={', '.join(summary['cpv_categories'])}")
        for error in summary["errors"][:10]:
            print(f"  ! {error}")
    return 0 if summary["stored"] else 2


if __name__ == "__main__":
    raise SystemExit(main())
