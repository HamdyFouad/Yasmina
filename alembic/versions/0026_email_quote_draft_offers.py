"""email quote parsing and draft offer links

Revision ID: 0026_email_quote_draft_offers
Revises: 0025_email_oauth_accounts
Create Date: 2026-11-30 13:00:00.000000

"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "0026_email_quote_draft_offers"
down_revision: str | None = "0025_email_oauth_accounts"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "email_messages",
        sa.Column("parsed_quote_json", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    )
    op.add_column(
        "email_messages",
        sa.Column("quote_parse_status", sa.String(length=32), nullable=True),
    )
    op.add_column(
        "email_messages",
        sa.Column("draft_offer_id", postgresql.UUID(as_uuid=True), nullable=True),
    )
    op.create_check_constraint(
        "email_quote_parse_status_valid",
        "email_messages",
        "quote_parse_status IS NULL OR quote_parse_status IN ('extracted', 'no_quote_found')",
    )
    op.create_foreign_key(
        "fk_email_messages_draft_offer_id",
        "email_messages",
        "customer_offers",
        ["draft_offer_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_unique_constraint(
        "uq_email_messages_draft_offer_id",
        "email_messages",
        ["draft_offer_id"],
    )


def downgrade() -> None:
    op.drop_constraint(
        "uq_email_messages_draft_offer_id",
        "email_messages",
        type_="unique",
    )
    op.drop_constraint(
        "fk_email_messages_draft_offer_id",
        "email_messages",
        type_="foreignkey",
    )
    op.drop_constraint(
        "email_quote_parse_status_valid",
        "email_messages",
        type_="check",
    )
    op.drop_column("email_messages", "draft_offer_id")
    op.drop_column("email_messages", "quote_parse_status")
    op.drop_column("email_messages", "parsed_quote_json")
