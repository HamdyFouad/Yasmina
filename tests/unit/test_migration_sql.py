"""Alembic offline-render test: the initial migration must produce valid PostgreSQL SQL."""

from __future__ import annotations

import io
from pathlib import Path

from alembic.config import Config

from alembic import command
from src.config import reset_settings_cache

ALEMBIC_INI = Path(__file__).resolve().parents[2] / "alembic.ini"


def test_initial_migration_renders_offline(monkeypatch) -> None:  # type: ignore[no-untyped-def]
    monkeypatch.setenv("DATABASE_URL", "postgresql+asyncpg://yasmina:secret@localhost:5432/yasmina")
    reset_settings_cache()

    buffer = io.StringIO()
    config = Config(str(ALEMBIC_INI), output_buffer=buffer)
    command.upgrade(config, "head", sql=True)
    sql = buffer.getvalue()

    assert "CREATE EXTENSION IF NOT EXISTS vector" in sql
    assert "CREATE TABLE tenders" in sql
    assert "CREATE TABLE audit_logs" in sql
    assert "CREATE TABLE integration_idempotency" in sql
    assert "CREATE TABLE workflow_checkpoints" in sql
    assert "CREATE TABLE workflow_checkpoint_blobs" in sql
    assert "CREATE TABLE workflow_checkpoint_writes" in sql
    assert "CREATE TABLE tender_ingestion_jobs" in sql
    assert "CREATE TABLE quotation_sync_jobs" in sql
    assert "CREATE TABLE scraper_states" in sql
    assert "CREATE TABLE worker_runs" in sql
    assert "CREATE TABLE worker_commands" in sql
    assert "CREATE TABLE supplier_contacts" in sql
    assert "CREATE TABLE customers" in sql
    assert "CREATE TABLE purchase_orders" in sql
    assert "CREATE TABLE purchase_order_lines" in sql
    assert "CREATE TABLE supplier_invoices" in sql
    assert "CREATE TABLE supplier_invoice_lines" in sql
    assert "CREATE TABLE invoice_number_sequences" in sql
    assert "CREATE TABLE invoices" in sql
    assert "CREATE TABLE invoice_lines" in sql
    assert "CREATE TABLE invoice_vat_splits" in sql
    assert "CREATE TABLE users" in sql
    assert "CREATE TABLE refresh_tokens" in sql
    assert "CREATE TABLE token_blocklist" in sql
    assert "CREATE TABLE credit_note_number_sequences" in sql
    assert "CREATE TABLE credit_notes" in sql
    assert "CREATE TABLE invoice_events" in sql
    assert "CREATE TABLE password_reset_tokens" in sql
    assert "CREATE TABLE mfa_recovery_codes" in sql
    assert "ALTER TABLE users ADD COLUMN mfa_enabled" in sql
    assert "ALTER TABLE catalog_articles ADD COLUMN manual_overrides" in sql
    assert "ALTER TABLE catalog_articles ADD COLUMN embedding_model" in sql
    assert "ALTER TABLE tender_items ADD COLUMN thickness_mm" in sql
    assert "ALTER TABLE invoices ADD COLUMN dunning_level" in sql
    assert "ck_invoices_dunning_level_range" in sql
    assert "ALTER TABLE suppliers ADD COLUMN website" in sql
    assert "ALTER TABLE suppliers ADD COLUMN product_categories" in sql
    assert "product_categories TEXT[]" in sql
    assert "USING gin (product_categories)" in sql
    assert "CREATE INDEX ix_suppliers_country_code" in sql
    assert "CREATE TABLE company_profiles" in sql
    assert "CREATE TABLE tender_documents" in sql
    assert "CREATE TABLE tender_qualifications" in sql
    assert "ALTER TABLE tenders ADD COLUMN document_access_status" in sql
    assert "ck_tender_qualifications_fit_score_range" in sql
    assert "ck_company_profiles_company_stage_valid" in sql
    assert "ALTER TABLE tenders ADD COLUMN documents_url" in sql
    assert "ALTER TABLE tenders ADD COLUMN published_at" in sql
    assert "ALTER TABLE tenders ADD COLUMN questions_deadline_at" in sql
    assert "ALTER TABLE tenders ADD COLUMN bid_opening_at" in sql
    assert "ALTER TABLE tenders ADD COLUMN contract_start_at" in sql
    assert "ALTER TABLE tenders ADD COLUMN contract_end_at" in sql
    assert "ALTER TABLE tender_documents ADD COLUMN document_group" in sql
    assert "ALTER TABLE tender_documents ADD COLUMN relative_path" in sql
    assert "ck_tender_documents_document_group_valid" in sql
    assert "CREATE TABLE connected_email_accounts" in sql
    assert "CREATE TABLE email_messages" in sql
    assert "uq_email_messages_account_provider_message" in sql
    assert "ix_connected_email_accounts_email_address" in sql
    assert "ALTER TABLE email_messages ADD COLUMN parsed_quote_json" in sql
    assert "ALTER TABLE email_messages ADD COLUMN quote_parse_status" in sql
    assert "ALTER TABLE email_messages ADD COLUMN draft_offer_id" in sql
    assert "ck_email_messages_email_quote_parse_status_valid" in sql
    assert "uq_email_messages_draft_offer_id" in sql
    assert "ALTER TABLE customer_offers ADD COLUMN supplier_id" in sql
    assert "fk_customer_offers_supplier_id" in sql
    assert "ix_customer_offers_supplier_id" in sql
    assert "ALTER TABLE tenders ADD COLUMN document_access_reason" in sql
    assert "CREATE TABLE awarded_contracts" in sql
    assert "CREATE TABLE private_opportunities" in sql
    assert "CREATE TABLE private_sources" in sql
    assert "ALTER TABLE email_messages ADD COLUMN attachments_json" in sql
    assert "uq_private_sources_url" in sql
    assert "ALTER TABLE private_opportunities ADD COLUMN private_source_id" in sql
    assert "fk_private_opportunities_private_source_id" in sql
    assert "ALTER TABLE private_opportunities ADD COLUMN linked_tender_id" in sql
    assert "fk_private_opportunities_linked_tender_id" in sql
    assert "ALTER TABLE email_messages ADD COLUMN supplier_quote_id" in sql
    assert "fk_email_messages_supplier_quote_id" in sql
    assert "ALTER TABLE email_messages ALTER COLUMN account_id DROP NOT NULL" in sql
    assert "ALTER TABLE supplier_quotes ADD COLUMN notes" in sql
    assert "uq_awarded_contracts_portal_notice" in sql
    assert "uq_private_opportunities_source_url" in sql
    assert "ALTER TABLE suppliers ADD COLUMN relationship_type" in sql
    assert "ROUND(thickness_um / 1000.0, 3)" in sql
    assert "ALTER TABLE customer_offers ALTER COLUMN margin_rate TYPE NUMERIC(6, 4)" in sql
    assert "ALTER TABLE quotation_sync_jobs ADD COLUMN doctype" in sql
    assert "ALTER TABLE quotation_sync_jobs ADD COLUMN reference_type" in sql
    assert "ALTER TABLE quotation_sync_jobs ADD COLUMN reference_id" in sql
    assert "ALTER TABLE quotation_sync_jobs ADD COLUMN payload" in sql
    assert "uq_quotation_sync_jobs_document" in sql
    assert "ALTER TABLE quotation_sync_jobs ADD COLUMN payload" in sql
    assert "fk_customer_offers_parent_offer_id" in sql
    assert "ck_customer_offer_lines_margin_mode_valid" in sql
    assert "ck_customer_offer_lines_discount_rate_range" in sql
    assert "uq_invoices_active_offer" in sql
    assert "ck_tenders_source_format_valid" in sql
    assert "ck_customer_offers_four_eyes" in sql
    assert "EMAIL_SENT" in sql
    assert "CREATE TRIGGER trg_invoice_events_append_only" in sql
    assert "CREATE TRIGGER trg_invoice_events_no_truncate" in sql
    assert "ALTER TABLE tenders ADD COLUMN owner" in sql
    assert "ALTER TABLE tenders ADD COLUMN dedup_hash" in sql
    assert "uq_tenders_dedup_hash" in sql
    assert "invoice_artifacts" in sql
    assert "USING hnsw (embedding vector_cosine_ops)" in sql
    assert "CREATE TRIGGER trg_audit_logs_append_only" in sql
    assert "CREATE TRIGGER trg_audit_logs_no_truncate" in sql
    assert "INSERT INTO alembic_version" in sql
    assert sql.rstrip().endswith("COMMIT;")

    # Every domain table is created exactly once.
    assert sql.count("CREATE TABLE ") == 46  # 45 domain tables + alembic_version

    reset_settings_cache()
