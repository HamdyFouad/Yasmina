"""offer supplier link

Revision ID: 0027_offer_supplier_link
Revises: 0026_email_quote_draft_offers
Create Date: 2026-11-30 15:45:00.000000

The source e-mail is derived from ``email_messages.draft_offer_id`` (unique),
so this migration only adds the supplier reference. Keeping a single owner for
the e-mail link avoids mutually dependent foreign keys between
``customer_offers`` and ``email_messages``.
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "0027_offer_supplier_link"
down_revision: str | None = "0026_email_quote_draft_offers"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "customer_offers",
        sa.Column("supplier_id", postgresql.UUID(as_uuid=True), nullable=True),
    )
    op.create_foreign_key(
        "fk_customer_offers_supplier_id",
        "customer_offers",
        "suppliers",
        ["supplier_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_index(
        "ix_customer_offers_supplier_id",
        "customer_offers",
        ["supplier_id"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index("ix_customer_offers_supplier_id", table_name="customer_offers")
    op.drop_constraint(
        "fk_customer_offers_supplier_id",
        "customer_offers",
        type_="foreignkey",
    )
    op.drop_column("customer_offers", "supplier_id")
