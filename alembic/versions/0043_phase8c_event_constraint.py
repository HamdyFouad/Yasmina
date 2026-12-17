"""Phase 8C: remove duplicate invoice event check constraint blocking dunning events.

Revision ID: 0043_phase8c_event_constraint
Revises: 0042_phase8b_offer_review
Create Date: 2026-12-17 00:00:00.000000
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "0043_phase8c_event_constraint"
down_revision: str | None = "0042_phase8b_offer_review"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_EVENT_TYPES_WITH_EMAIL = (
    "'ISSUED', 'PAYMENT_RECORDED', 'CREDIT_ISSUED', "
    "'STATUS_CHANGED', 'CANCELLED', 'EMAIL_SENT'"
)
_EVENT_TYPES_LEGACY = (
    "'ISSUED', 'PAYMENT_RECORDED', 'CREDIT_ISSUED', 'STATUS_CHANGED', 'CANCELLED'"
)


def upgrade() -> None:
    op.execute(
        "ALTER TABLE invoice_events DROP CONSTRAINT IF EXISTS "
        "ck_invoice_events_ck_invoice_events_event_type_valid"
    )
    op.execute(
        "ALTER TABLE invoice_events DROP CONSTRAINT IF EXISTS ck_invoice_events_event_type_valid"
    )
    op.execute(
        "ALTER TABLE invoice_events ADD CONSTRAINT ck_invoice_events_event_type_valid "
        f"CHECK (event_type IN ({_EVENT_TYPES_WITH_EMAIL}))"
    )


def downgrade() -> None:
    op.execute(
        "ALTER TABLE invoice_events DROP CONSTRAINT IF EXISTS ck_invoice_events_event_type_valid"
    )
    op.execute(
        "ALTER TABLE invoice_events ADD CONSTRAINT "
        "ck_invoice_events_ck_invoice_events_event_type_valid "
        f"CHECK (event_type IN ({_EVENT_TYPES_LEGACY}))"
    )
    op.execute(
        "ALTER TABLE invoice_events ADD CONSTRAINT ck_invoice_events_event_type_valid "
        f"CHECK (event_type IN ({_EVENT_TYPES_LEGACY}))"
    )
