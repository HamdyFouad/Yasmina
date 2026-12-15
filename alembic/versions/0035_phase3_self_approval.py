"""phase 3: solo-operator self-approved offer marker

Revision ID: 0035_phase3_self_approval
Revises: 0034_phase1_intake
Create Date: 2026-12-13 12:00:00.000000

"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "0035_phase3_self_approval"
down_revision: str | None = "0034_phase1_intake"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "customer_offers",
        sa.Column(
            "self_approved",
            sa.Boolean(),
            nullable=False,
            server_default=sa.text("false"),
        ),
    )
    op.execute("ALTER TABLE customer_offers DROP CONSTRAINT IF EXISTS ck_customer_offers_four_eyes")
    op.execute(
        "ALTER TABLE customer_offers ADD CONSTRAINT ck_customer_offers_four_eyes "
        "CHECK ("
        "approved_by IS NULL OR owner IS NULL "
        "OR lower(approved_by) <> lower(owner) "
        "OR (self_approved IS TRUE AND lower(approved_by) = lower(owner))"
        ") NOT VALID"
    )


def downgrade() -> None:
    op.execute("ALTER TABLE customer_offers DROP CONSTRAINT IF EXISTS ck_customer_offers_four_eyes")
    op.execute(
        "ALTER TABLE customer_offers ADD CONSTRAINT ck_customer_offers_four_eyes "
        "CHECK (approved_by IS NULL OR owner IS NULL OR lower(approved_by) <> lower(owner)) "
        "NOT VALID"
    )
    op.drop_column("customer_offers", "self_approved")
