"""company capability, tender documents and bid qualification

Revision ID: 0023_tender_qualification
Revises: 0022_supplier_categories
Create Date: 2026-11-21 12:00:00.000000

"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "0023_tender_qualification"
down_revision: str | None = "0022_supplier_categories"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

DEFAULT_PROFILE_ID = "00000000-0000-4000-8000-000000000023"


def upgrade() -> None:
    op.add_column(
        "tenders",
        sa.Column(
            "document_access_status",
            sa.String(length=32),
            server_default=sa.text("'not_checked'"),
            nullable=False,
        ),
    )
    op.create_index(
        "ix_tenders_document_access_status",
        "tenders",
        ["document_access_status"],
        unique=False,
    )

    op.create_table(
        "company_profiles",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            server_default=sa.text("gen_random_uuid()"),
            nullable=False,
        ),
        sa.Column("version", sa.Integer(), server_default=sa.text("1"), nullable=False),
        sa.Column(
            "company_stage",
            sa.String(length=32),
            server_default=sa.text("'startup'"),
            nullable=False,
        ),
        sa.Column(
            "years_in_operation",
            sa.Integer(),
            server_default=sa.text("0"),
            nullable=False,
        ),
        sa.Column("annual_revenue_eur", sa.Numeric(18, 2), nullable=True),
        sa.Column("max_contract_value_eur", sa.Numeric(18, 2), nullable=True),
        sa.Column(
            "has_public_sector_references",
            sa.Boolean(),
            server_default=sa.text("false"),
            nullable=False,
        ),
        sa.Column(
            "reference_count",
            sa.Integer(),
            server_default=sa.text("0"),
            nullable=False,
        ),
        sa.Column("max_single_reference_eur", sa.Numeric(18, 2), nullable=True),
        sa.Column(
            "certifications",
            postgresql.ARRAY(sa.Text()),
            server_default=sa.text("'{}'::text[]"),
            nullable=False,
        ),
        sa.Column(
            "target_regions",
            postgresql.ARRAY(sa.Text()),
            server_default=sa.text("'{}'::text[]"),
            nullable=False,
        ),
        sa.Column(
            "core_product_categories",
            postgresql.ARRAY(sa.Text()),
            server_default=sa.text("'{}'::text[]"),
            nullable=False,
        ),
        sa.Column(
            "can_use_subcontractors_or_consortium",
            sa.Boolean(),
            server_default=sa.text("true"),
            nullable=False,
        ),
        sa.Column("capability_notes", sa.Text(), nullable=True),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.Column("updated_by", sa.String(length=128), nullable=True),
        sa.CheckConstraint(
            "company_stage IN ('startup', 'growing', 'established')",
            name="company_stage_valid",
        ),
        sa.CheckConstraint(
            "years_in_operation >= 0",
            name="years_non_negative",
        ),
        sa.CheckConstraint(
            "reference_count >= 0",
            name="reference_count_non_negative",
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.execute(
        sa.text(
            """
            INSERT INTO company_profiles (
                id, version, company_stage, years_in_operation,
                has_public_sector_references, reference_count,
                certifications, target_regions, core_product_categories,
                can_use_subcontractors_or_consortium, capability_notes, updated_by
            ) VALUES (
                CAST(:id AS uuid), 1, 'startup', 0,
                false, 0,
                '{}'::text[], ARRAY['DE']::text[],
                ARRAY['toilet_paper','paper_towels','hygiene_paper','napkins','waste_bags']::text[],
                true,
                'New German trading company with strong EU hygiene paper manufacturer network; no direct public-sector references yet.',
                'system:migration'
            )
            """
        ).bindparams(id=DEFAULT_PROFILE_ID)
    )

    op.create_table(
        "tender_documents",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            server_default=sa.text("gen_random_uuid()"),
            nullable=False,
        ),
        sa.Column("tender_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("parent_document_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("filename", sa.String(length=512), nullable=False),
        sa.Column("mime_type", sa.String(length=128), nullable=False),
        sa.Column("byte_size", sa.Integer(), nullable=False),
        sa.Column("sha256", sa.String(length=64), nullable=False),
        sa.Column("minio_object_key", sa.String(length=512), nullable=False),
        sa.Column(
            "source",
            sa.String(length=32),
            server_default=sa.text("'manual_upload'"),
            nullable=False,
        ),
        sa.Column(
            "clamav_status",
            sa.String(length=32),
            server_default=sa.text("'clean'"),
            nullable=False,
        ),
        sa.Column(
            "extraction_status",
            sa.String(length=32),
            server_default=sa.text("'pending'"),
            nullable=False,
        ),
        sa.Column("extracted_text", sa.Text(), nullable=True),
        sa.Column(
            "extraction_metadata",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column("extraction_error", sa.Text(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.CheckConstraint(
            "source IN ('portal_auto', 'manual_upload', 'zip_extracted')",
            name="source_valid",
        ),
        sa.CheckConstraint(
            "clamav_status IN ('clean', 'quarantined', 'skipped_dev')",
            name="clamav_status_valid",
        ),
        sa.CheckConstraint(
            "extraction_status IN ('pending', 'extracted', 'unsupported', 'failed')",
            name="extraction_status_valid",
        ),
        sa.ForeignKeyConstraint(
            ["tender_id"],
            ["tenders.id"],
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["parent_document_id"],
            ["tender_documents.id"],
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_tender_documents_tender_id", "tender_documents", ["tender_id"])
    op.create_index(
        "ix_tender_documents_parent_document_id",
        "tender_documents",
        ["parent_document_id"],
    )
    op.create_index(
        "ix_tender_documents_tender_created",
        "tender_documents",
        ["tender_id", "created_at"],
    )

    op.create_table(
        "tender_qualifications",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            server_default=sa.text("gen_random_uuid()"),
            nullable=False,
        ),
        sa.Column("tender_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("profile_version", sa.Integer(), nullable=False),
        sa.Column("documents_hash", sa.String(length=64), nullable=False),
        sa.Column("fit_score", sa.Integer(), nullable=False),
        sa.Column("verdict", sa.String(length=32), nullable=False),
        sa.Column(
            "hard_blockers",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'[]'::jsonb"),
            nullable=False,
        ),
        sa.Column(
            "soft_risks",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'[]'::jsonb"),
            nullable=False,
        ),
        sa.Column(
            "strengths",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'[]'::jsonb"),
            nullable=False,
        ),
        sa.Column(
            "extracted_requirements",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column(
            "matched_supplier_count",
            sa.Integer(),
            server_default=sa.text("0"),
            nullable=False,
        ),
        sa.Column("summary", sa.Text(), nullable=False),
        sa.Column(
            "analysis_mode",
            sa.String(length=32),
            server_default=sa.text("'heuristic_fallback'"),
            nullable=False,
        ),
        sa.Column(
            "evaluated_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.CheckConstraint(
            "fit_score BETWEEN 1 AND 10",
            name="fit_score_range",
        ),
        sa.CheckConstraint(
            "verdict IN ('RECOMMENDED', 'CONSIDER', 'SKIP', 'NEEDS_DOCUMENTS')",
            name="verdict_valid",
        ),
        sa.CheckConstraint(
            "analysis_mode IN ('deepseek_llm', 'heuristic_fallback')",
            name="analysis_mode_valid",
        ),
        sa.ForeignKeyConstraint(["tender_id"], ["tenders.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("tender_id", name="uq_tender_qualifications_tender_id"),
    )
    op.create_index(
        "ix_tender_qualifications_fit_score",
        "tender_qualifications",
        ["fit_score"],
    )
    op.create_index(
        "ix_tender_qualifications_verdict",
        "tender_qualifications",
        ["verdict"],
    )


def downgrade() -> None:
    op.drop_index("ix_tender_qualifications_verdict", table_name="tender_qualifications")
    op.drop_index("ix_tender_qualifications_fit_score", table_name="tender_qualifications")
    op.drop_table("tender_qualifications")

    op.drop_index("ix_tender_documents_tender_created", table_name="tender_documents")
    op.drop_index("ix_tender_documents_parent_document_id", table_name="tender_documents")
    op.drop_index("ix_tender_documents_tender_id", table_name="tender_documents")
    op.drop_table("tender_documents")

    op.drop_table("company_profiles")

    op.drop_index("ix_tenders_document_access_status", table_name="tenders")
    op.drop_column("tenders", "document_access_status")
