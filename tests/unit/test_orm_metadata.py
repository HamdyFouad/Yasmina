"""ORM metadata tests: PostgreSQL DDL, pgvector index, audit log shape."""

from __future__ import annotations

from sqlalchemy.dialects import postgresql
from sqlalchemy.schema import CreateIndex, CreateTable

from src.models.orm import AuditLog, Base, CatalogArticle

EXPECTED_TABLES = {
    "suppliers",
    "supplier_contacts",
    "customers",
    "tenders",
    "tender_items",
    "company_profiles",
    "tender_documents",
    "tender_qualifications",
    "supplier_quotes",
    "supplier_quote_lines",
    "supplier_quote_tiers",
    "customer_offers",
    "customer_offer_lines",
    "catalog_articles",
    "audit_logs",
    "integration_idempotency",
    "workflow_checkpoints",
    "workflow_checkpoint_blobs",
    "workflow_checkpoint_writes",
    "tender_ingestion_jobs",
    "scraper_states",
    "worker_runs",
    "worker_commands",
    "purchase_orders",
    "purchase_order_lines",
    "supplier_invoices",
    "supplier_invoice_lines",
    "quotation_sync_jobs",
    "invoice_number_sequences",
    "invoices",
    "invoice_lines",
    "invoice_vat_splits",
    "users",
    "refresh_tokens",
    "token_blocklist",
    "password_reset_tokens",
    "mfa_recovery_codes",
    "credit_note_number_sequences",
    "credit_notes",
    "invoice_events",
    "connected_email_accounts",
    "email_messages",
    "awarded_contracts",
    "private_opportunities",
    "private_sources",
}


def test_metadata_contains_all_domain_tables() -> None:
    assert set(Base.metadata.tables) == EXPECTED_TABLES


def test_all_tables_and_indexes_compile_for_postgresql() -> None:
    dialect = postgresql.dialect()

    for table in Base.metadata.sorted_tables:
        ddl = str(CreateTable(table).compile(dialect=dialect))
        assert "CREATE TABLE" in ddl
        for index in table.indexes:
            index_ddl = str(CreateIndex(index).compile(dialect=dialect))
            assert "CREATE INDEX" in index_ddl or "CREATE UNIQUE INDEX" in index_ddl


def test_identifiers_fit_postgresql_limit() -> None:
    names = []
    for table in Base.metadata.tables.values():
        names.extend(constraint.name for constraint in table.constraints if constraint.name)
        names.extend(index.name for index in table.indexes if index.name)

    too_long = [name for name in names if len(name) > 63]
    assert too_long == []


def test_catalog_embedding_is_pgvector_with_hnsw() -> None:
    table = CatalogArticle.__table__
    embedding = table.c.embedding

    assert embedding.type.dim == 1024
    hnsw = next(index for index in table.indexes if index.name == "ix_catalog_articles_embedding_hnsw")
    options = hnsw.dialect_options["postgresql"]

    assert options["using"] == "hnsw"
    assert options["ops"] == {"embedding": "vector_cosine_ops"}
    assert options["with"] == {"m": 16, "ef_construction": 64}
    assert table.c.manual_overrides.nullable is False
    assert table.c.manual_overrides.type.__class__.__name__ == "JSONB"
    assert "ck_catalog_articles_manual_overrides_array" in {
        constraint.name for constraint in table.constraints
    }
    assert table.c.last_imported_at.nullable is True
    assert table.c.embedding_model.type.length == 128


def test_audit_log_is_hash_chained_and_constrained() -> None:
    table = AuditLog.__table__
    constraint_names = {constraint.name for constraint in table.constraints}

    assert "uq_audit_logs_entry_hash" in constraint_names
    assert "ck_audit_logs_entry_hash_format" in constraint_names
    assert "ck_audit_logs_prev_hash_format" in constraint_names
    assert "ck_audit_logs_signature_format" in constraint_names
    assert table.c.prev_hash.nullable is True
    assert table.c.entry_hash.nullable is False
    assert {index.name for index in table.indexes} == {
        "ix_audit_logs_entity",
        "ix_audit_logs_occurred_at",
    }


def test_offer_approval_constraints_exist() -> None:
    table = Base.metadata.tables["customer_offers"]
    constraint_names = {constraint.name for constraint in table.constraints}

    assert {
        "ck_customer_offers_approval_required",
        "ck_customer_offers_approval_required_for_export",
        "ck_customer_offers_totals_consistent",
        "ck_customer_offers_approval_signature_format",
        "ck_customer_offers_approval_hash_format",
    } <= constraint_names


def test_hitl_signature_column_is_wide_enough_for_ed25519() -> None:
    signature = Base.metadata.tables["customer_offers"].c.ed25519_approval_signature

    assert signature.type.length == 128  # 64-byte signature, lowercase hex


def test_integration_idempotency_shape() -> None:
    table = Base.metadata.tables["integration_idempotency"]
    constraint_names = {constraint.name for constraint in table.constraints}

    assert table.c.key.primary_key is True
    assert table.c.request_hash.type.length == 64
    assert table.c.response.nullable is True
    assert {
        "ck_integration_idempotency_status_valid",
        "ck_integration_idempotency_request_hash_format",
    } <= constraint_names


def test_offer_persistence_and_workflow_checkpoint_columns() -> None:
    offers = Base.metadata.tables["customer_offers"]
    checkpoints = Base.metadata.tables["workflow_checkpoints"]
    blobs = Base.metadata.tables["workflow_checkpoint_blobs"]
    writes = Base.metadata.tables["workflow_checkpoint_writes"]

    assert offers.c.owner.type.length == 128
    assert offers.c.invoice_artifacts.nullable is False
    assert "ix_customer_offers_owner" in {index.name for index in offers.indexes}
    assert checkpoints.c.checkpoint_blob.type.__class__.__name__ == "LargeBinary"
    assert {"thread_id", "checkpoint_ns", "checkpoint_id"} <= {
        column.name for column in checkpoints.primary_key.columns
    }
    assert {"thread_id", "checkpoint_ns", "channel", "version"} == {
        column.name for column in blobs.primary_key.columns
    }
    assert {"thread_id", "checkpoint_ns", "checkpoint_id", "task_id", "idx"} == {
        column.name for column in writes.primary_key.columns
    }


def test_ingestion_outbox_and_watermark_shape() -> None:
    jobs = Base.metadata.tables["tender_ingestion_jobs"]
    states = Base.metadata.tables["scraper_states"]

    assert jobs.c.tender_id.unique is True
    assert jobs.c.attachments.nullable is False
    assert {
        "ck_tender_ingestion_jobs_status_valid",
        "ck_tender_ingestion_jobs_attempts_non_negative",
    } <= {constraint.name for constraint in jobs.constraints}
    assert "ix_tender_ingestion_jobs_status_available" in {index.name for index in jobs.indexes}
    assert states.c.portal_name.primary_key is True
    assert states.c.last_success_at.nullable is True


def test_quotation_sync_outbox_shape() -> None:
    jobs = Base.metadata.tables["quotation_sync_jobs"]

    assert jobs.c.offer_id.nullable is True
    assert jobs.c.doctype.nullable is False
    assert jobs.c.reference_type.nullable is False
    assert jobs.c.payload.nullable is False
    assert jobs.c.status.nullable is False
    assert jobs.c.max_attempts.server_default is not None
    assert {
        "ck_quotation_sync_jobs_status_valid",
        "ck_quotation_sync_jobs_attempts_non_negative",
        "uq_quotation_sync_jobs_document",
    } <= {constraint.name for constraint in jobs.constraints}
    assert "ix_quotation_sync_jobs_status_available" in {index.name for index in jobs.indexes}


def test_worker_run_history_shape() -> None:
    runs = Base.metadata.tables["worker_runs"]

    assert {
        "ck_worker_runs_run_type_valid",
        "ck_worker_runs_status_valid",
        "ck_worker_runs_items_non_negative",
        "ck_worker_runs_errors_non_negative",
    } <= {constraint.name for constraint in runs.constraints}
    assert runs.c.details.nullable is False
    assert runs.c.duration_ms.nullable is True
    assert {"ix_worker_runs_started_at", "ix_worker_runs_type_status"} == {
        index.name for index in runs.indexes
    }


def test_procurement_tables_shape() -> None:
    orders = Base.metadata.tables["purchase_orders"]
    order_lines = Base.metadata.tables["purchase_order_lines"]
    invoices = Base.metadata.tables["supplier_invoices"]
    invoice_lines = Base.metadata.tables["supplier_invoice_lines"]

    assert orders.c.po_number.unique is True
    assert orders.c.supplier_quote_id.unique is True
    assert orders.c.status.nullable is False
    assert "ix_purchase_orders_status" in {index.name for index in orders.indexes}
    assert "uq_purchase_order_line_number" in {constraint.name for constraint in order_lines.constraints}
    assert order_lines.c.supplier_quote_line_id.nullable is False
    assert invoices.c.total_net.nullable is False
    assert invoices.c.exception_codes.nullable is False
    assert "uq_supplier_invoice_reference" in {constraint.name for constraint in invoices.constraints}
    assert "uq_supplier_invoice_po_line" in {constraint.name for constraint in invoice_lines.constraints}
    assert invoice_lines.c.purchase_order_line_id.nullable is False
    assert "ck_purchase_orders_delivery_date_after_order" in {
        constraint.name for constraint in orders.constraints
    }


def test_invoice_and_vat_tables_shape() -> None:
    invoices = Base.metadata.tables["invoices"]
    lines = Base.metadata.tables["invoice_lines"]
    splits = Base.metadata.tables["invoice_vat_splits"]
    sequences = Base.metadata.tables["invoice_number_sequences"]

    assert invoices.c.offer_id.unique is None
    active_offer_index = next(index for index in invoices.indexes if index.name == "uq_invoices_active_offer")
    assert active_offer_index.unique is True
    assert "status NOT IN ('CANCELLED', 'CREDITED')" in str(
        active_offer_index.dialect_options["postgresql"]["where"]
    )
    assert invoices.c.vat_breakdown.nullable is False
    assert invoices.c.status.nullable is False
    assert {
        "ck_invoices_invoice_number_format",
        "ck_invoices_totals_consistent",
        "ck_invoices_payment_plus_credit_bounded",
    } <= {constraint.name for constraint in invoices.constraints}
    assert {"uq_invoice_year_sequence"} <= {constraint.name for constraint in invoices.constraints}
    assert lines.c.vat_rate.nullable is False
    assert "uq_invoice_line" in {constraint.name for constraint in lines.constraints}
    assert "uq_invoice_vat_rate" in {constraint.name for constraint in splits.constraints}
    assert sequences.c.last_value.nullable is False
    assert sequences.c.year.primary_key is True
    assert invoices.c.dunning_level.nullable is False
    assert "ck_invoices_dunning_level_range" in {constraint.name for constraint in invoices.constraints}
    assert "ix_invoices_dunning_due" in {index.name for index in invoices.indexes}


def test_customer_offer_line_has_vat_rate() -> None:
    lines = Base.metadata.tables["customer_offer_lines"]

    assert lines.c.vat_rate.nullable is False
    assert "ck_customer_offer_lines_vat_rate_range" in {constraint.name for constraint in lines.constraints}


def test_identity_and_refresh_token_tables_shape() -> None:
    users = Base.metadata.tables["users"]
    refresh_tokens = Base.metadata.tables["refresh_tokens"]
    blocklist = Base.metadata.tables["token_blocklist"]
    tenders = Base.metadata.tables["tenders"]

    assert users.c.username.unique is True
    assert users.c.email.unique is True
    assert users.c.roles.nullable is False
    assert users.c.password_hash.type.length == 512
    assert "ck_users_failed_attempts_non_negative" in {constraint.name for constraint in users.constraints}
    assert refresh_tokens.c.token_hash.unique is True
    assert refresh_tokens.c.token_hash.type.length == 64
    assert "ck_refresh_tokens_token_hash_format" in {
        constraint.name for constraint in refresh_tokens.constraints
    }
    assert blocklist.c.jti.primary_key is True
    assert "ix_token_blocklist_expires" in {index.name for index in blocklist.indexes}
    assert users.c.mfa_enabled.nullable is False
    assert users.c.mfa_secret.type.length == 512
    assert "ck_users_mfa_last_step_non_negative" in {constraint.name for constraint in users.constraints}
    assert tenders.c.owner.nullable is True
    assert "ix_tenders_owner" in {index.name for index in tenders.indexes}
    assert tenders.c.dedup_hash.nullable is True
    assert tenders.c.dedup_hash.type.length == 64
    assert "uq_tenders_dedup_hash" in {constraint.name for constraint in tenders.constraints}


def test_password_reset_token_shape() -> None:
    tokens = Base.metadata.tables["password_reset_tokens"]

    assert tokens.c.token_hash.unique is True
    assert tokens.c.token_hash.type.length == 64
    assert tokens.c.used_at.nullable is True
    assert "ck_password_reset_tokens_password_reset_token_hash_format" in {
        constraint.name for constraint in tokens.constraints
    }
    assert {index.name for index in tokens.indexes} >= {
        "ix_password_reset_tokens_user_id",
        "ix_password_reset_tokens_expires",
    }


def test_finalized_thickness_margin_and_source_format_shape() -> None:
    items = Base.metadata.tables["tender_items"]
    offers = Base.metadata.tables["customer_offers"]
    lines = Base.metadata.tables["customer_offer_lines"]
    tenders = Base.metadata.tables["tenders"]

    assert items.c.thickness_mm.type.precision == 6
    assert items.c.thickness_mm.type.scale == 3
    assert "ck_tender_items_thickness_range" in {constraint.name for constraint in items.constraints}
    assert offers.c.margin_rate.type.precision == 6
    assert offers.c.margin_rate.type.scale == 4
    assert lines.c.margin_rate.type.precision == 6
    assert lines.c.margin_rate.type.scale == 4
    assert lines.c.margin_mode.nullable is False
    assert lines.c.discount_rate.type.precision == 6
    assert lines.c.discount_rate.type.scale == 4
    assert {
        "ck_customer_offer_lines_margin_mode_valid",
        "ck_customer_offer_lines_gross_margin_valid",
        "ck_customer_offer_lines_discount_rate_range",
    } <= {constraint.name for constraint in lines.constraints}
    assert "ix_quotation_sync_jobs_reference_id" in {
        index.name for index in Base.metadata.tables["quotation_sync_jobs"].indexes
    }
    assert "fk_customer_offers_parent_offer_id" in {constraint.name for constraint in offers.constraints}
    assert "ck_tenders_source_format_valid" in {constraint.name for constraint in tenders.constraints}
    four_eyes = next(
        constraint for constraint in offers.constraints if constraint.name == "ck_customer_offers_four_eyes"
    )
    assert "self_approved IS TRUE" in str(four_eyes.sqltext)


def test_billing_event_and_credit_note_shape() -> None:
    events = Base.metadata.tables["invoice_events"]
    notes = Base.metadata.tables["credit_notes"]
    sequences = Base.metadata.tables["credit_note_number_sequences"]

    assert events.c.prev_hash.type.length == 64
    assert events.c.entry_hash.unique is True
    assert "ck_invoice_events_event_type_valid" in {constraint.name for constraint in events.constraints}
    assert notes.c.credit_note_number.unique is True
    assert "ck_credit_notes_credit_note_number_format" in {
        constraint.name for constraint in notes.constraints
    }
    assert "uq_credit_note_year_sequence" in {constraint.name for constraint in notes.constraints}
    assert sequences.c.year.primary_key is True


def test_email_quote_and_draft_offer_shape() -> None:
    messages = Base.metadata.tables["email_messages"]

    assert messages.c.parsed_quote_json.nullable is True
    assert messages.c.quote_parse_status.type.length == 32
    assert messages.c.draft_offer_id.nullable is True
    constraint_names = {constraint.name for constraint in messages.constraints}
    assert "ck_email_messages_email_quote_parse_status_valid" in constraint_names
    assert "uq_email_messages_draft_offer_id" in constraint_names
    foreign_keys = {constraint.name: constraint for constraint in messages.constraints}
    assert foreign_keys["fk_email_messages_draft_offer_id"].ondelete == "SET NULL"
