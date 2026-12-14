"""Allow SMTP RFQ copies to be logged without a connected mailbox account.

Revision ID: 0038_email_nullable_account
Revises: 0037_invoice_reissue_unique
Create Date: 2026-12-14
"""

from __future__ import annotations

from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0038_email_nullable_account"
down_revision = "0037_invoice_reissue_unique"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.alter_column(
        "email_messages",
        "account_id",
        existing_type=postgresql.UUID(as_uuid=True),
        nullable=True,
    )


def downgrade() -> None:
    op.alter_column(
        "email_messages",
        "account_id",
        existing_type=postgresql.UUID(as_uuid=True),
        nullable=False,
    )
