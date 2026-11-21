"""Reset only the supplier master data, preserving business and identity data.

Deletes the supplier directory plus test-only supplier quotes, purchase orders
and supplier invoices that would otherwise block the supplier FKs. Tenders,
users, customers, worker runs and the existing audit chain are never deleted;
the cleanup is recorded as a new ``SYSTEM_MIGRATION`` audit entry in the same
transaction.

Run a preview first, then confirm the destructive operation::

    python scripts/reset_suppliers.py --dry-run --json
    python scripts/reset_suppliers.py --yes --json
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

from sqlalchemy import delete, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from src.config import get_settings
from src.db import dispose_engine, get_session_factory
from src.models.enums import AuditEventType
from src.models.orm import (
    Customer,
    PurchaseOrder,
    Supplier,
    SupplierInvoice,
    SupplierQuote,
    Tender,
    User,
    WorkerRun,
)
from src.services.audit_service import AuditService

__all__ = ["main", "reset"]


async def _count(session: AsyncSession, model: type[Any]) -> int:
    return int((await session.execute(select(func.count()).select_from(model))).scalar_one())


async def reset(*, confirm: bool, dry_run: bool) -> dict[str, object]:
    if not confirm and not dry_run:
        raise SystemExit("Refusing to delete suppliers without --yes (use --dry-run to preview).")

    factory = get_session_factory(get_settings())
    try:
        async with factory() as session:
            supplier_ids = list((await session.execute(select(Supplier.id))).scalars())
            purchase_order_ids = list(
                (
                    await session.execute(
                        select(PurchaseOrder.id).where(PurchaseOrder.supplier_id.in_(supplier_ids))
                    )
                ).scalars()
            )
            quote_ids = list(
                (
                    await session.execute(
                        select(SupplierQuote.id).where(SupplierQuote.supplier_id.in_(supplier_ids))
                    )
                ).scalars()
            )
            invoice_ids = list(
                (
                    await session.execute(
                        select(SupplierInvoice.id).where(
                            or_(
                                SupplierInvoice.supplier_id.in_(supplier_ids),
                                SupplierInvoice.purchase_order_id.in_(purchase_order_ids),
                            )
                        )
                    )
                ).scalars()
            )
            before = {
                "suppliers": len(supplier_ids),
                "supplier_quotes": len(quote_ids),
                "purchase_orders": len(purchase_order_ids),
                "supplier_invoices": len(invoice_ids),
                "tenders": await _count(session, Tender),
                "users": await _count(session, User),
                "customers": await _count(session, Customer),
                "worker_runs": await _count(session, WorkerRun),
            }
            summary: dict[str, object] = {"before": before, "dry_run": dry_run}
            if dry_run:
                return summary

            if invoice_ids:
                await session.execute(delete(SupplierInvoice).where(SupplierInvoice.id.in_(invoice_ids)))
            if purchase_order_ids:
                await session.execute(delete(PurchaseOrder).where(PurchaseOrder.id.in_(purchase_order_ids)))
            if quote_ids:
                await session.execute(delete(SupplierQuote).where(SupplierQuote.id.in_(quote_ids)))
            if supplier_ids:
                await session.execute(delete(Supplier).where(Supplier.id.in_(supplier_ids)))

            audit = AuditService(session)
            await audit.append(
                event_type=AuditEventType.SYSTEM_MIGRATION,
                actor="system:reset_suppliers",
                entity_type="supplier_directory",
                entity_id="supplier-directory-reset",
                payload={
                    "action": "reset_supplier_directory",
                    "deleted": before,
                    "preserved": {
                        "tenders": before["tenders"],
                        "users": before["users"],
                        "customers": before["customers"],
                        "worker_runs": before["worker_runs"],
                    },
                },
                commit=False,
            )
            await session.commit()

            summary["after"] = {
                "suppliers": await _count(session, Supplier),
                "supplier_quotes": await _count(session, SupplierQuote),
                "purchase_orders": await _count(session, PurchaseOrder),
                "supplier_invoices": await _count(session, SupplierInvoice),
                "tenders": await _count(session, Tender),
                "users": await _count(session, User),
                "customers": await _count(session, Customer),
                "worker_runs": await _count(session, WorkerRun),
            }
            return summary
    finally:
        await dispose_engine()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--yes", action="store_true", help="confirm supplier deletion")
    parser.add_argument("--dry-run", action="store_true", help="show counts without deleting")
    parser.add_argument("--json", action="store_true", help="print JSON")
    args = parser.parse_args()
    summary = asyncio.run(reset(confirm=args.yes, dry_run=args.dry_run))
    if args.json:
        print(json.dumps(summary, indent=2, ensure_ascii=False))
    else:
        print(json.dumps(summary, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
