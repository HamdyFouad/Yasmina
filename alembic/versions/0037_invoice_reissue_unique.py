"""Allow a reissued invoice after the previous one was cancelled or credited.

Revision ID: 0037_invoice_reissue_unique
Revises: 0036_phase4_erpnext_outbox
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "0037_invoice_reissue_unique"
down_revision: str | None = "0036_phase4_erpnext_outbox"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_ACTIVE_INVOICE = "status NOT IN ('CANCELLED', 'CREDITED')"


def upgrade() -> None:
    # The original unconditional unique constraint made the documented
    # cancel/credit -> reissue flow impossible at the database level. Keep one
    # active invoice per offer while retaining the cancelled/credited history.
    op.drop_constraint("uq_invoices_offer_id", "invoices", type_="unique")
    op.create_index(
        "uq_invoices_active_offer",
        "invoices",
        ["offer_id"],
        unique=True,
        postgresql_where=sa.text(_ACTIVE_INVOICE),
    )


def downgrade() -> None:
    # Reinstating the old constraint is only possible when no offer has more
    # than one historical invoice. The downgrade is intentionally explicit so a
    # test/orphan cleanup failure surfaces instead of silently deleting rows.
    op.drop_index("uq_invoices_active_offer", table_name="invoices")
    op.create_unique_constraint("uq_invoices_offer_id", "invoices", ["offer_id"])
