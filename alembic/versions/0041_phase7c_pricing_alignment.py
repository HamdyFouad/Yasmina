"""Phase 7C: offer line pricing modes/discounts and constraint-name alignment.

Revision ID: 0041_phase7c_pricing_alignment
Revises: 0040_phase6_parity
Create Date: 2026-12-15
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "0041_phase7c_pricing_alignment"
down_revision: str | None = "0040_phase6_parity"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_FOUR_EYES_CHECK = (
    "approved_by IS NULL OR owner IS NULL "
    "OR lower(approved_by) <> lower(owner) "
    "OR (self_approved IS TRUE AND lower(approved_by) = lower(owner))"
)


def upgrade() -> None:
    op.add_column(
        "customer_offer_lines",
        sa.Column(
            "margin_mode",
            sa.String(length=16),
            nullable=False,
            server_default=sa.text("'markup'"),
        ),
    )
    op.add_column(
        "customer_offer_lines",
        sa.Column(
            "discount_rate",
            sa.Numeric(6, 4),
            nullable=False,
            server_default=sa.text("0.0000"),
        ),
    )
    op.execute(
        "ALTER TABLE customer_offer_lines ADD CONSTRAINT "
        "ck_customer_offer_lines_margin_mode_valid "
        "CHECK (margin_mode IN ('markup', 'gross'))"
    )
    op.execute(
        "ALTER TABLE customer_offer_lines ADD CONSTRAINT "
        "ck_customer_offer_lines_gross_margin_valid "
        "CHECK (margin_mode <> 'gross' OR margin_rate < 1)"
    )
    op.execute(
        "ALTER TABLE customer_offer_lines ADD CONSTRAINT "
        "ck_customer_offer_lines_discount_rate_range "
        "CHECK (discount_rate >= 0 AND discount_rate <= 1)"
    )

    # Align existing databases that applied the earlier non-conventional FK
    # name in 0040 and the pre-existing four-eyes expression ordering.
    op.execute(
        """
        DO $$
        BEGIN
            IF EXISTS (
                SELECT 1 FROM pg_constraint
                WHERE conname = 'customer_offers_parent_offer_id_fkey'
                  AND conrelid = 'customer_offers'::regclass
            ) AND NOT EXISTS (
                SELECT 1 FROM pg_constraint
                WHERE conname = 'fk_customer_offers_parent_offer_id'
                  AND conrelid = 'customer_offers'::regclass
            ) THEN
                ALTER TABLE customer_offers
                    RENAME CONSTRAINT customer_offers_parent_offer_id_fkey
                    TO fk_customer_offers_parent_offer_id;
            END IF;
        END $$
        """
    )
    op.execute("ALTER TABLE customer_offers DROP CONSTRAINT IF EXISTS ck_customer_offers_four_eyes")
    op.execute(
        "ALTER TABLE customer_offers ADD CONSTRAINT ck_customer_offers_four_eyes "
        f"CHECK ({_FOUR_EYES_CHECK}) NOT VALID"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_quotation_sync_jobs_reference_id "
        "ON quotation_sync_jobs (reference_id)"
    )


def downgrade() -> None:
    op.execute("ALTER TABLE customer_offer_lines DROP CONSTRAINT IF EXISTS ck_customer_offer_lines_discount_rate_range")
    op.execute("ALTER TABLE customer_offer_lines DROP CONSTRAINT IF EXISTS ck_customer_offer_lines_gross_margin_valid")
    op.execute("ALTER TABLE customer_offer_lines DROP CONSTRAINT IF EXISTS ck_customer_offer_lines_margin_mode_valid")
    op.drop_column("customer_offer_lines", "discount_rate")
    op.drop_column("customer_offer_lines", "margin_mode")
