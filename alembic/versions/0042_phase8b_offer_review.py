"""Phase 8B: persisted offer rejection/return review metadata.

Revision ID: 0042_phase8b_offer_review
Revises: 0041_phase7c_pricing_alignment
Create Date: 2026-12-16
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "0042_phase8b_offer_review"
down_revision: str | None = "0041_phase7c_pricing_alignment"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("customer_offers", sa.Column("rejection_reason", sa.Text(), nullable=True))
    op.add_column(
        "customer_offers",
        sa.Column("rejected_by", sa.String(length=128), nullable=True),
    )
    op.add_column(
        "customer_offers",
        sa.Column("rejected_at", sa.DateTime(timezone=True), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("customer_offers", "rejected_at")
    op.drop_column("customer_offers", "rejected_by")
    op.drop_column("customer_offers", "rejection_reason")
