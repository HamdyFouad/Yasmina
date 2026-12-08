"""private opportunity qualification scoring

Revision ID: 0033_private_qualification
Revises: 0032_email_attachments
Create Date: 2026-12-09 10:00:00.000000

"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "0033_private_qualification"
down_revision: str | None = "0032_email_attachments"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "private_opportunities",
        sa.Column("qualification_score", sa.Integer(), nullable=True),
    )
    op.add_column(
        "private_opportunities",
        sa.Column("fit_verdict", sa.String(length=16), nullable=True),
    )
    op.add_column(
        "private_opportunities",
        sa.Column(
            "fit_reasons",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'[]'::jsonb"),
        ),
    )
    op.add_column(
        "private_opportunities",
        sa.Column(
            "risk_flags",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'[]'::jsonb"),
        ),
    )
    op.add_column(
        "private_opportunities",
        sa.Column("qualification_summary", sa.Text(), nullable=True),
    )
    op.add_column(
        "private_opportunities",
        sa.Column(
            "qualification_json",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=True,
        ),
    )
    op.add_column(
        "private_opportunities",
        sa.Column("qualification_profile_version", sa.Integer(), nullable=True),
    )
    op.add_column(
        "private_opportunities",
        sa.Column("qualified_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_check_constraint(
        "private_qualification_score_range",
        "private_opportunities",
        "qualification_score IS NULL OR (qualification_score >= 1 AND qualification_score <= 10)",
    )
    op.create_index(
        "ix_private_opportunities_qualification_score",
        "private_opportunities",
        ["qualification_score"],
    )
    op.create_index(
        "ix_private_opportunities_fit_verdict",
        "private_opportunities",
        ["fit_verdict"],
    )
    op.create_index(
        "ix_private_opportunities_fit_verdict_score",
        "private_opportunities",
        ["fit_verdict", "qualification_score"],
    )


def downgrade() -> None:
    op.drop_index("ix_private_opportunities_fit_verdict_score", table_name="private_opportunities")
    op.drop_index("ix_private_opportunities_fit_verdict", table_name="private_opportunities")
    op.drop_index("ix_private_opportunities_qualification_score", table_name="private_opportunities")
    op.drop_constraint(
        "private_qualification_score_range",
        "private_opportunities",
        type_="check",
    )
    op.drop_column("private_opportunities", "qualified_at")
    op.drop_column("private_opportunities", "qualification_profile_version")
    op.drop_column("private_opportunities", "qualification_json")
    op.drop_column("private_opportunities", "qualification_summary")
    op.drop_column("private_opportunities", "risk_flags")
    op.drop_column("private_opportunities", "fit_reasons")
    op.drop_column("private_opportunities", "fit_verdict")
    op.drop_column("private_opportunities", "qualification_score")
