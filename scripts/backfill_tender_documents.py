"""Backfill portal documents and timeline milestones for stored tenders.

Run against a migrated database:

    python scripts/backfill_tender_documents.py --limit 52
    python scripts/backfill_tender_documents.py --url-contains /VMPSatellite/public/company/project/

The command never deletes tenders or suppliers. It only adds document rows,
updates the six timeline fields, and (unless ``--no-qualify``) refreshes the
tender qualification.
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
from src.db import get_session_factory
from src.integrations.clamav_client import ClamAVScanner
from src.integrations.minio_client import MinioObjectStorage
from src.repositories.tender_repository import TenderRepository
from src.services.audit_service import AuditService
from src.services.portal_fetcher import PortalDocumentFetcher
from src.services.tender_qualification import TenderQualificationService


def _progress(message: str) -> None:
    print(message, file=sys.stderr, flush=True)


async def backfill(
    *,
    limit: int | None,
    dry_run: bool,
    qualify: bool,
    url_contains: list[str] | None = None,
) -> dict[str, Any]:
    settings = get_settings()
    factory = get_session_factory(settings)
    summary: dict[str, Any] = {
        "tenders": 0,
        "attempted": 0,
        "documents_fetched": 0,
        "tenders_with_documents": 0,
        "milestones_filled": 0,
        "login_required": 0,
        "no_portal_url": 0,
        "errors": [],
        "dry_run": dry_run,
    }
    async with factory() as session:
        repository = TenderRepository(session)
        tenders = await repository.list_tenders(limit=limit or 10_000)
        if url_contains:
            needles = [needle.casefold() for needle in url_contains if needle]
            tenders = [
                stored
                for stored in tenders
                if any(
                    needle
                    in f"{stored.tender.source_reference or ''} "
                    f"{stored.tender.documents_url or ''}".casefold()
                    for needle in needles
                )
            ]
        summary["tenders"] = len(tenders)
        if dry_run:
            summary["targets"] = [
                {
                    "tender_id": str(stored.tender.id),
                    "tender_number": stored.tender.tender_number,
                    "portal_url": stored.tender.source_reference,
                    "documents_url": stored.tender.documents_url,
                }
                for stored in tenders
            ]
            return summary

        storage = MinioObjectStorage(settings)
        scanner = ClamAVScanner(
            settings.clamav_host,
            settings.clamav_port,
            timeout=settings.clamav_timeout_seconds,
        )
        audit = AuditService(session)
        fetcher = PortalDocumentFetcher(session, settings, storage, scanner, audit=audit)
        for index, stored in enumerate(tenders, start=1):
            tender = stored.tender
            if not tender.source_reference or not tender.source_reference.startswith(("http://", "https://")):
                summary["no_portal_url"] += 1
                _progress(f"[{index}/{len(tenders)}] {tender.tender_number}: no portal URL")
                continue
            summary["attempted"] += 1
            try:
                result = await fetcher.fetch(tender.id, actor="system:backfill")
            except Exception as exc:
                summary["errors"].append({"tender_number": tender.tender_number, "error": str(exc)})
                _progress(f"[{index}/{len(tenders)}] {tender.tender_number}: {exc}")
                continue
            if result.documents_fetched:
                summary["tenders_with_documents"] += 1
                summary["documents_fetched"] += result.documents_fetched
            summary["milestones_filled"] += result.milestones_filled
            if result.login_required:
                summary["login_required"] += 1
            if result.errors:
                summary["errors"].extend(
                    {"tender_number": tender.tender_number, "error": error} for error in result.errors
                )
            if qualify:
                try:
                    await TenderQualificationService(
                        session,
                        settings,
                        audit=audit,
                    ).evaluate(tender.id, actor="system:backfill", force=True)
                except Exception as exc:
                    summary["errors"].append(
                        {"tender_number": tender.tender_number, "qualification_error": str(exc)}
                    )
            _progress(
                f"[{index}/{len(tenders)}] {tender.tender_number}: "
                f"{result.documents_fetched} document(s), "
                f"{result.milestones_filled} milestone(s), "
                f"login={result.login_required}"
            )
    return summary


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--limit", type=int, default=None)
    parser.add_argument("--url-contains", action="append", default=None)
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--no-qualify", action="store_true")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()
    summary = asyncio.run(
        backfill(
            limit=args.limit,
            dry_run=args.dry_run,
            qualify=not args.no_qualify,
            url_contains=args.url_contains,
        )
    )
    if args.json:
        print(json.dumps(summary, ensure_ascii=False, indent=2, default=str))
    else:
        print(
            f"tenders={summary['tenders']} attempted={summary['attempted']} "
            f"tenders_with_documents={summary['tenders_with_documents']} "
            f"documents={summary['documents_fetched']} "
            f"milestones_filled={summary['milestones_filled']} "
            f"login_required={summary['login_required']} errors={len(summary['errors'])}"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
