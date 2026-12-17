"""Phase 6 parity: standalone invoices and offer version lineage.

Revision ID: 0040_phase6_parity
Revises: 0039_supplier_quote_notes
Create Date: 2026-12-15
"""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "0040_phase6_parity"
down_revision = "0039_supplier_quote_notes"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.alter_column(
        "purchase_orders",
        "status",
        existing_type=sa.String(length=16),
        type_=sa.String(length=32),
        existing_nullable=False,
        postgresql_using="status::varchar",
    )
    op.alter_column("invoices", "offer_id", existing_type=postgresql.UUID(as_uuid=True), nullable=True)
    op.add_column("invoices", sa.Column("owner", sa.String(length=128), nullable=True))
    op.create_index("ix_invoices_owner", "invoices", ["owner"])

    op.add_column(
        "customer_offers",
        sa.Column("version", sa.Integer(), nullable=False, server_default=sa.text("1")),
    )
    op.add_column(
        "customer_offers",
        sa.Column("parent_offer_id", postgresql.UUID(as_uuid=True), nullable=True),
    )
    op.create_index("ix_customer_offers_parent_offer_id", "customer_offers", ["parent_offer_id"])
    op.create_foreign_key(
        "fk_customer_offers_parent_offer_id",
        "customer_offers",
        "customer_offers",
        ["parent_offer_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_check_constraint("version_positive", "customer_offers", "version >= 1")


def downgrade() -> None:
    op.execute(
        "ALTER TABLE customer_offers DROP CONSTRAINT IF EXISTS ck_customer_offers_version_positive"
    )
    op.drop_constraint("fk_customer_offers_parent_offer_id", "customer_offers", type_="foreignkey")
    op.drop_index("ix_customer_offers_parent_offer_id", table_name="customer_offers")
    op.drop_column("customer_offers", "parent_offer_id")
    op.drop_column("customer_offers", "version")

    op.drop_index("ix_invoices_owner", table_name="invoices")
    op.drop_column("invoices", "owner")
    op.alter_column("invoices", "offer_id", existing_type=postgresql.UUID(as_uuid=True), nullable=False)
    op.alter_column(
        "purchase_orders",
        "status",
        existing_type=sa.String(length=32),
        type_=sa.String(length=16),
        existing_nullable=False,
        postgresql_using="status::varchar",
    )
