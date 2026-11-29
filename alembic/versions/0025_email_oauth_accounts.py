"""connected email accounts and synced messages

Revision ID: 0025_email_oauth_accounts
Revises: 0024_timeline_doc_groups
Create Date: 2026-11-28 12:00:00.000000

"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "0025_email_oauth_accounts"
down_revision: str | None = "0024_timeline_doc_groups"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "connected_email_accounts",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            server_default=sa.text("gen_random_uuid()"),
            nullable=False,
        ),
        sa.Column(
            "provider",
            sa.String(length=32),
            server_default=sa.text("'zoho_mail'"),
            nullable=False,
        ),
        sa.Column(
            "region_domain",
            sa.String(length=32),
            server_default=sa.text("'eu'"),
            nullable=False,
        ),
        sa.Column("email_address", sa.String(length=320), nullable=False),
        sa.Column("display_name", sa.String(length=256), nullable=True),
        sa.Column("provider_account_id", sa.String(length=128), nullable=True),
        sa.Column(
            "scopes",
            postgresql.ARRAY(sa.Text()),
            server_default=sa.text("'{}'::text[]"),
            nullable=False,
        ),
        sa.Column("encrypted_access_token", sa.Text(), nullable=False),
        sa.Column("encrypted_refresh_token", sa.Text(), nullable=False),
        sa.Column("token_expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("sync_cursor", sa.String(length=64), nullable=True),
        sa.Column(
            "status",
            sa.String(length=32),
            server_default=sa.text("'active'"),
            nullable=False,
        ),
        sa.Column("last_error", sa.Text(), nullable=True),
        sa.Column("last_synced_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "is_default_sender",
            sa.Boolean(),
            server_default=sa.text("true"),
            nullable=False,
        ),
        sa.Column("connected_by", sa.String(length=128), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.CheckConstraint(
            "provider IN ('zoho_mail')",
            name="connected_email_provider_valid",
        ),
        sa.CheckConstraint(
            "region_domain IN ('eu', 'com', 'in', 'com.au', 'jp', 'uk')",
            name="connected_email_region_valid",
        ),
        sa.CheckConstraint(
            "status IN ('active', 'reauth_required', 'disconnected')",
            name="connected_email_status_valid",
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_connected_email_accounts_email_address",
        "connected_email_accounts",
        ["email_address"],
        unique=True,
    )
    op.create_index(
        "ix_connected_email_accounts_status",
        "connected_email_accounts",
        ["status"],
        unique=False,
    )
    op.create_index(
        "ix_connected_email_accounts_default",
        "connected_email_accounts",
        ["is_default_sender", "status"],
        unique=False,
    )

    op.create_table(
        "email_messages",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            server_default=sa.text("gen_random_uuid()"),
            nullable=False,
        ),
        sa.Column("account_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("provider_message_id", sa.String(length=256), nullable=False),
        sa.Column("provider_thread_id", sa.String(length=256), nullable=True),
        sa.Column("folder_id", sa.String(length=128), nullable=True),
        sa.Column("direction", sa.String(length=32), nullable=False),
        sa.Column("from_email", sa.String(length=320), nullable=False),
        sa.Column("from_name", sa.String(length=256), nullable=True),
        sa.Column(
            "to_emails",
            postgresql.ARRAY(sa.Text()),
            server_default=sa.text("'{}'::text[]"),
            nullable=False,
        ),
        sa.Column(
            "cc_emails",
            postgresql.ARRAY(sa.Text()),
            server_default=sa.text("'{}'::text[]"),
            nullable=False,
        ),
        sa.Column("subject", sa.Text(), server_default=sa.text("''"), nullable=False),
        sa.Column("snippet", sa.Text(), server_default=sa.text("''"), nullable=False),
        sa.Column("body_text", sa.Text(), nullable=True),
        sa.Column("received_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column(
            "is_unread",
            sa.Boolean(),
            server_default=sa.text("false"),
            nullable=False,
        ),
        sa.Column(
            "has_attachments",
            sa.Boolean(),
            server_default=sa.text("false"),
            nullable=False,
        ),
        sa.Column("matched_supplier_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("matched_tender_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.CheckConstraint(
            "direction IN ('inbound', 'outbound')",
            name="email_direction_valid",
        ),
        sa.ForeignKeyConstraint(
            ["account_id"],
            ["connected_email_accounts.id"],
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["matched_supplier_id"],
            ["suppliers.id"],
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["matched_tender_id"],
            ["tenders.id"],
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "account_id",
            "provider_message_id",
            name="uq_email_messages_account_provider_message",
        ),
    )
    op.create_index("ix_email_messages_account_id", "email_messages", ["account_id"])
    op.create_index(
        "ix_email_messages_received_at",
        "email_messages",
        ["received_at"],
    )
    op.create_index(
        "ix_email_messages_matched_supplier_id",
        "email_messages",
        ["matched_supplier_id"],
    )
    op.create_index(
        "ix_email_messages_matched_tender_id",
        "email_messages",
        ["matched_tender_id"],
    )
    op.create_index(
        "ix_email_messages_account_received",
        "email_messages",
        ["account_id", "received_at"],
    )
    op.create_index(
        "ix_email_messages_supplier_tender",
        "email_messages",
        ["matched_supplier_id", "matched_tender_id"],
    )


def downgrade() -> None:
    op.drop_index("ix_email_messages_supplier_tender", table_name="email_messages")
    op.drop_index("ix_email_messages_account_received", table_name="email_messages")
    op.drop_index("ix_email_messages_matched_tender_id", table_name="email_messages")
    op.drop_index("ix_email_messages_matched_supplier_id", table_name="email_messages")
    op.drop_index("ix_email_messages_received_at", table_name="email_messages")
    op.drop_index("ix_email_messages_account_id", table_name="email_messages")
    op.drop_table("email_messages")

    op.drop_index("ix_connected_email_accounts_default", table_name="connected_email_accounts")
    op.drop_index("ix_connected_email_accounts_status", table_name="connected_email_accounts")
    op.drop_index(
        "ix_connected_email_accounts_email_address",
        table_name="connected_email_accounts",
    )
    op.drop_table("connected_email_accounts")
