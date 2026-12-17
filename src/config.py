"""Application settings for Project Yasmina.

Settings are loaded from environment variables and, when present, a local
``.env`` file (see ``.env.example``). Secrets use :class:`pydantic.SecretStr`
so they never leak into logs or tracebacks.
"""

from __future__ import annotations

import os
import re
import shutil
from functools import lru_cache
from pathlib import Path
from typing import Any, Literal, Self
from urllib.parse import quote_plus, urlsplit

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

__all__ = ["Settings", "ensure_env_file", "get_settings", "reset_settings_cache"]

_HEX64_RE = re.compile(r"^[0-9a-f]{64}$")
_SUPPORTED_DB_SCHEMES = {"postgresql", "postgresql+asyncpg"}


class Settings(BaseSettings):
    """Typed, validated configuration for the whole application."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
        validate_default=True,
    )

    # --- Application -------------------------------------------------------
    app_env: Literal["local", "test", "staging", "production"] = "local"
    app_debug: bool = False
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"] = "INFO"
    app_timezone: str = "Europe/Berlin"
    app_secret_key: SecretStr = SecretStr("change-me-app-secret")

    # --- API / JWT ---------------------------------------------------------
    jwt_secret_key: SecretStr = SecretStr("change-me-jwt-secret-change-me-now")
    jwt_algorithm: Literal["HS256", "HS384", "HS512"] = "HS256"
    jwt_expiry_minutes: int = Field(default=15, ge=1, le=1440)
    refresh_token_expiry_days: int = Field(default=30, ge=1, le=365)
    jwt_issuer: str = "yasmina"
    api_admin_username: str = "admin"
    api_admin_password: SecretStr = SecretStr("change-me-admin-password")
    password_min_length: int = Field(default=12, ge=8, le=128)
    password_hash_algorithm: Literal["argon2id"] = "argon2id"
    password_reset_token_expiry_minutes: int = Field(default=15, ge=1, le=1440)
    # Refresh token cookie: HttpOnly, SameSite=Strict by default. Secure must be
    # enabled behind HTTPS (set REFRESH_COOKIE_SECURE=true in production).
    refresh_cookie_name: str = Field(default="yasmina_refresh_token", min_length=1, max_length=64)
    refresh_cookie_secure: bool = False
    refresh_cookie_samesite: Literal["lax", "strict", "none"] = "strict"
    refresh_cookie_path: str = "/api/v1/auth"
    max_upload_size_mb: int = Field(default=25, ge=1, le=200)

    # --- MFA / TOTP --------------------------------------------------------
    mfa_issuer: str = Field(default="Yasmina", min_length=1, max_length=64)
    mfa_totp_interval_seconds: int = Field(default=30, ge=10, le=300)
    mfa_totp_digits: int = Field(default=6, ge=6, le=8)
    mfa_totp_window: int = Field(default=1, ge=0, le=10)

    # --- Token maintenance -------------------------------------------------
    auth_token_retention_days: int = Field(default=7, ge=0, le=365)

    # --- API rate limiting -------------------------------------------------
    rate_limit_enabled: bool = True
    rate_limit_backend: Literal["auto", "memory", "redis"] = "auto"
    rate_limit_fail_open: bool = True
    rate_limit_auth_per_minute: int = Field(default=20, ge=1, le=10000)
    rate_limit_upload_per_minute: int = Field(default=30, ge=1, le=10000)
    rate_limit_business_per_minute: int = Field(default=300, ge=1, le=100000)
    redis_url: str | None = None
    redis_timeout_seconds: float = Field(default=2.0, gt=0, le=30)
    # Only enable behind a reverse proxy that overwrites X-Forwarded-For.
    trust_proxy_headers: bool = False

    # --- Browser CORS (operations dashboard) -------------------------------
    # Comma-separated origins, e.g. "http://localhost:5173,https://ops.example.com".
    cors_allowed_origins: str = ""
    # Browser destination after the OAuth callback completes.
    frontend_base_url: str = "http://127.0.0.1:5173"

    # --- Observability -----------------------------------------------------
    log_format: Literal["json", "text"] = "json"
    metrics_enabled: bool = True

    # --- Company / invoice seller -----------------------------------------
    company_name: str = "OneEuro"
    company_street: str | None = None
    company_city: str | None = "Wolfsburg"
    company_postal_code: str | None = None
    company_country_code: str = "DE"
    company_vat_id: str | None = None
    company_iban: str | None = None
    company_email: str | None = "sales@oneeuro.net"
    company_phone: str | None = "+49 177 1815223"

    # --- Database ----------------------------------------------------------
    postgres_user: str = "yasmina"
    postgres_password: SecretStr = SecretStr("yasmina")
    postgres_db: str = "yasmina"
    postgres_host: str = "localhost"
    postgres_port: int = Field(default=5432, ge=1, le=65535)
    database_url: str | None = None
    database_echo: bool = False
    database_pool_size: int = Field(default=10, ge=1, le=50)

    # --- MinIO -------------------------------------------------------------
    minio_endpoint: str = "localhost:9000"
    minio_access_key: SecretStr = SecretStr("yasmina-minio")
    minio_secret_key: SecretStr = SecretStr("change-me-minio")
    minio_bucket: str = "yasmina"
    minio_secure: bool = False

    # --- ClamAV ------------------------------------------------------------
    clamav_host: str = "localhost"
    clamav_port: int = Field(default=3310, ge=1, le=65535)
    clamav_timeout_seconds: float = Field(default=30.0, gt=0, le=300)
    preflight_timeout_seconds: float = Field(default=5.0, gt=0, le=60)

    # --- Encrypted PostgreSQL backups --------------------------------------
    backup_bucket: str = "yasmina-backups"
    backup_prefix: str = "postgres"
    backup_encryption_key: SecretStr | None = None
    backup_retention_days: int = Field(default=14, ge=0, le=3650)
    backup_timeout_seconds: int = Field(default=1800, ge=30, le=14400)
    pg_dump_binary: str = "pg_dump"

    # --- LLM / embeddings --------------------------------------------------
    deepseek_enabled: bool = True
    deepseek_api_key: SecretStr | None = None
    deepseek_base_url: str = "https://api.deepseek.com/v1"
    deepseek_chat_model: str = "deepseek-chat"
    deepseek_reasoner_model: str = "deepseek-reasoner"
    deepseek_temperature: float = Field(default=0.0, ge=0.0, le=2.0)
    qualification_auto_enabled: bool = True
    qualification_auto_evaluate: bool = True
    qualification_batch_limit: int = Field(default=100, ge=1, le=1000)
    qualification_context_chars: int = Field(default=60000, ge=5000, le=500000)
    document_max_download_mb: int = Field(default=50, ge=1, le=500)
    document_max_uncompressed_mb: int = Field(default=100, ge=1, le=1000)
    document_max_files: int = Field(default=100, ge=1, le=1000)
    document_max_zip_depth: int = Field(default=2, ge=1, le=5)
    document_text_limit: int = Field(default=200000, ge=1000, le=2_000_000)
    embedding_model: str = "BAAI/bge-m3"
    embedding_dimensions: int = Field(default=1024, ge=1, le=8192)
    embedding_base_url: str | None = None
    embedding_api_key: SecretStr | None = None
    embedding_timeout_seconds: float = Field(default=30.0, gt=0, le=120)
    embedding_batch_size: int = Field(default=32, ge=1, le=256)
    embedding_max_retries: int = Field(default=4, ge=0, le=10)
    embedding_retry_backoff_seconds: float = Field(default=1.0, ge=0.0, le=60.0)

    # --- n8n ---------------------------------------------------------------
    n8n_webhook_base_url: str = "http://localhost:5678"
    n8n_webhook_hmac_secret: SecretStr | None = None
    n8n_rfq_webhook_path: str = "/webhook/yasmina/rfq"
    # ``n8n`` keeps the signed webhook envelope; ``smtp`` sends the RFQ directly
    # through the same SMTP relay used for invoices and dunning; ``zoho_oauth``
    # uses the default connected Zoho Mail account.
    rfq_dispatch_transport: Literal["n8n", "smtp", "zoho_oauth"] = "n8n"
    n8n_callback_url: str = "http://localhost:8000/api/v1/integrations/n8n/supplier-quotes"
    n8n_timeout_seconds: float = Field(default=10.0, gt=0, le=120)
    n8n_max_retries: int = Field(default=2, ge=0, le=5)
    n8n_retry_backoff_seconds: float = Field(default=0.5, ge=0, le=10)
    n8n_callback_max_age_seconds: int = Field(default=300, ge=30, le=3600)
    # The lower bound is intentionally permissive for local/E2E TTL recovery
    # tests; production keeps the default of 900 seconds.
    n8n_dispatch_pending_ttl_seconds: int = Field(default=900, ge=1, le=86400)

    # --- ERPNext -----------------------------------------------------------
    erpnext_base_url: str = "http://localhost:8080"
    erpnext_enabled: bool = True
    erpnext_api_key: SecretStr | None = None
    erpnext_api_secret: SecretStr | None = None
    erpnext_company: str = "Yasmina"
    erpnext_item_group: str = "Products"
    erpnext_selling_price_list: str = "Standard Selling"
    erpnext_buying_price_list: str = "Standard Buying"
    erpnext_quotation_series: str = "SAL-QTN-.YYYY.-"
    erpnext_sales_order_series: str = "SAL-ORD-.YYYY.-"
    erpnext_purchase_order_series: str = "PUR-ORD-.YYYY.-"
    erpnext_sales_invoice_series: str = "SINV-.YYYY.-"
    erpnext_purchase_invoice_series: str = "PINV-.YYYY.-"
    erpnext_payment_entry_series: str = "ACC-PAY-.YYYY.-"
    erpnext_payment_paid_from: str | None = None
    erpnext_payment_paid_to: str | None = None
    erpnext_output_tax_account: str = "VAT"
    erpnext_input_tax_account: str = "Input VAT"
    erpnext_timeout_seconds: float = Field(default=10.0, gt=0, le=120)
    erpnext_max_retries: int = Field(default=2, ge=0, le=5)
    erpnext_retry_backoff_seconds: float = Field(default=0.5, ge=0, le=10)
    quotation_sync_max_attempts: int = Field(default=6, ge=1, le=20)
    quotation_sync_backoff_seconds: int = Field(default=60, ge=1, le=3600)
    quotation_sync_batch_size: int = Field(default=10, ge=1, le=100)

    # --- Telegram alerts ---------------------------------------------------
    telegram_bot_token: SecretStr | None = None
    telegram_chat_id: str | None = None
    telegram_approval_chat_id: str | None = None
    telegram_alerts_enabled: bool = True
    telegram_timeout_seconds: float = Field(default=10.0, gt=0, le=60)
    telegram_max_retries: int = Field(default=2, ge=0, le=5)
    telegram_retry_backoff_seconds: float = Field(default=0.5, ge=0, le=10)

    # --- SMTP password-reset delivery -------------------------------------
    smtp_host: str | None = None
    smtp_port: int = Field(default=587, ge=1, le=65535)
    smtp_username: str | None = None
    smtp_password: SecretStr | None = None
    smtp_from_email: str | None = None
    smtp_from_name: str = "Yasmina"
    smtp_starttls: bool = True
    smtp_ssl: bool = False
    smtp_timeout_seconds: float = Field(default=10.0, gt=0, le=60)

    # --- Zoho Mail OAuth2 --------------------------------------------------
    zoho_oauth_client_id: str | None = None
    zoho_oauth_client_secret: SecretStr | None = None
    zoho_oauth_redirect_uri: str = "http://127.0.0.1:8000/api/v1/email-accounts/zoho/callback"
    zoho_accounts_domain: str = "https://accounts.zoho.eu"
    zoho_mail_api_base: str = "https://mail.zoho.eu/api"
    # Fernet material is derived from this value; APP_SECRET_KEY is a local-only
    # fallback when the dedicated key is not configured.
    email_token_encryption_key: SecretStr | None = None
    email_oauth_state_ttl_seconds: int = Field(default=600, ge=60, le=3600)
    email_sync_page_size: int = Field(default=50, ge=1, le=200)
    email_sync_max_messages: int = Field(default=200, ge=1, le=2000)
    email_sync_attachment_max_bytes: int = Field(default=10_000_000, ge=1, le=100_000_000)
    email_sync_attachment_text_limit: int = Field(default=50_000, ge=1_000, le=200_000)
    zoho_mail_timeout_seconds: float = Field(default=20.0, gt=0, le=120)

    # --- Automated dunning -------------------------------------------------
    dunning_reminder_1_days: int = Field(default=3, ge=0, le=365)
    dunning_reminder_2_days: int = Field(default=14, ge=1, le=730)

    # --- Portal scrapers ---------------------------------------------------
    scraper_request_delay_seconds: float = Field(default=2.0, ge=0.0, le=120.0)
    scraper_timeout_seconds: float = Field(default=20.0, gt=0.0, le=120.0)
    scraper_max_retries: int = Field(default=2, ge=0, le=5)
    scraper_retry_backoff_seconds: float = Field(default=1.0, ge=0.0, le=30.0)
    scraper_robots_cache_seconds: int = Field(default=3600, ge=0, le=86400)
    scraper_max_pages: int = Field(default=5, ge=1, le=100)
    scraper_archive_raw: bool = True
    scraper_archive_prefix: str = "scrapers"
    scraper_user_agents: list[str] = Field(default_factory=list)
    scraper_schedule_cron: str = "0 2 * * *"
    scraper_harvest_attachments: bool = True
    scraper_max_attachments: int = Field(default=10, ge=0, le=100)
    scraper_max_attachment_mb: int = Field(default=25, ge=1, le=500)
    portal_config_file: str = "config/portals.yaml"
    source_registry_file: str = "config/sources.yaml"
    scraper_max_concurrent_portals: int = Field(default=6, ge=1, le=50)
    # Empty defaults mean Select All. Set comma-separated slugs/codes (or CLI
    # arguments) to narrow portal ingestion to specific product families.
    scraper_cpv_categories: str = ""
    scraper_cpv_codes: str = ""
    scraper_cpv_select_all: bool = True

    # --- Market intelligence / awarded contracts ---------------------------
    market_intelligence_sync_years: int = Field(default=5, ge=1, le=20)
    market_intelligence_cpv_codes: str = "3983*,3376*,3377*,3314*,3951*,9091*,3929*,3019*"
    market_intelligence_page_size: int = Field(default=250, ge=1, le=250)
    market_intelligence_max_pages: int = Field(default=20, ge=1, le=50)
    market_intelligence_large_min_wins: int = Field(default=5, ge=1)
    market_intelligence_large_min_value_eur: float = Field(default=1_000_000.0, ge=0)
    market_intelligence_large_min_states: int = Field(default=3, ge=1, le=16)
    market_intelligence_medium_min_wins: int = Field(default=2, ge=1)
    market_intelligence_medium_min_value_eur: float = Field(default=150_000.0, ge=0)
    ted_award_api_url: str = "https://api.ted.europa.eu/v3/notices/search"
    ted_api_key: SecretStr | None = None
    scraper_domain_lock_ttl_seconds: int = Field(default=1800, ge=60, le=86400)
    scraper_prefer_api: bool = True
    worker_run_retention_days: int = Field(default=90, ge=1, le=3650)

    # --- Private-sector purchases discovery --------------------------------
    private_discovery_search_url: str = "https://html.duckduckgo.com/html/"
    private_discovery_search_param: str = "q"
    private_discovery_user_agent: str = (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
    )
    private_discovery_max_queries: int = Field(default=14, ge=1, le=40)
    private_discovery_max_results_per_query: int = Field(default=10, ge=1, le=50)
    private_discovery_max_fetches: int = Field(default=60, ge=1, le=200)
    private_discovery_excluded_domains: str = (
        "bund.de,ted.europa.eu,europa.eu,service.bund.de,evergabe-online.de"
    )
    private_discovery_request_delay_seconds: float = Field(default=1.5, ge=0.0, le=60.0)
    # Operator-added custom sources (budget: pages followed per source and the
    # maximum number of enabled sources touched by one run).
    private_source_max_pages: int = Field(default=4, ge=0, le=20)
    private_source_max_sources: int = Field(default=100, ge=1, le=500)
    # Deterministic Go/No-Go scoring is refreshed after discovery/import/fetch
    # and through the qualify endpoints; this caps one batch evaluation.
    private_qualification_batch_limit: int = Field(default=500, ge=1, le=2000)

    # --- HITL approval -----------------------------------------------------
    # The API signs approvals with the private key held server-side; the public
    # key verifies signatures (and is derived automatically when only the
    # private key is configured).
    ed25519_approval_public_key: str | None = None
    ed25519_approval_private_key: SecretStr | None = None
    approval_signature_required: bool = True
    # Explicit solo-operator opt-in. The default keeps the four-eyes separation
    # (approver != owner); enabling this lets a single operator sign their own
    # offers and marks the approval as self-approved in the signed payload/audit.
    allow_self_approval: bool = False

    # --- Pricing -----------------------------------------------------------
    default_currency: str = "EUR"
    default_vat_rate: float = Field(default=0.19, ge=0.0, le=1.0)
    default_margin_rate: float = Field(default=0.15, ge=0.0, le=5.0)
    offer_validity_days: int = Field(default=30, ge=1, le=365)

    # --- Storage / audit ---------------------------------------------------
    gaeb_export_dir: Path = Path("var/exports/gaeb")
    audit_hash_algorithm: Literal["sha256"] = "sha256"

    # ------------------------------------------------------------------
    # Validators
    # ------------------------------------------------------------------

    @field_validator("database_url", mode="before")
    @classmethod
    def _empty_to_none(cls, value: object) -> object:
        if isinstance(value, str) and not value.strip():
            return None
        return value

    @field_validator("mfa_totp_digits")
    @classmethod
    def _validate_totp_digits(cls, value: int) -> int:
        if value not in (6, 8):
            raise ValueError("MFA_TOTP_DIGITS must be 6 or 8")
        return value

    @field_validator("database_url")
    @classmethod
    def _validate_database_url(cls, value: str | None) -> str | None:
        if value is None:
            return None
        parts = urlsplit(value)
        if parts.scheme not in _SUPPORTED_DB_SCHEMES:
            raise ValueError(f"unsupported database scheme {parts.scheme!r}; expected postgresql+asyncpg")
        if parts.scheme == "postgresql":
            value = "postgresql+asyncpg://" + value.split("://", 1)[1]
        if not parts.hostname or not parts.path.strip("/"):
            raise ValueError("database URL must include a host and a database name")
        return value

    @field_validator("ed25519_approval_public_key")
    @classmethod
    def _validate_public_key(cls, value: str | None) -> str | None:
        if value is None or not value.strip():
            return None
        normalized = value.strip().lower()
        if not _HEX64_RE.fullmatch(normalized):
            raise ValueError("ed25519 public key must be 32 bytes encoded as 64 lowercase hex characters")
        return normalized

    @field_validator("ed25519_approval_private_key")
    @classmethod
    def _validate_private_key(cls, value: SecretStr | None) -> SecretStr | None:
        if value is None:
            return None
        text = value.get_secret_value().strip()
        if not text:
            return None
        if "BEGIN" in text:
            # Allow single-line PEM values in .env files.
            return SecretStr(text.replace("\\n", "\n"))
        normalized = text.lower()
        if not _HEX64_RE.fullmatch(normalized):
            raise ValueError("ed25519 private key must be a 32-byte seed (64 hex characters) or PEM encoded")
        return SecretStr(normalized)

    @model_validator(mode="after")
    def _validate_smtp_transport(self) -> Self:
        if self.smtp_starttls and self.smtp_ssl:
            raise ValueError("SMTP_STARTTLS and SMTP_SSL are mutually exclusive")
        if self.dunning_reminder_2_days <= self.dunning_reminder_1_days:
            raise ValueError("DUNNING_REMINDER_2_DAYS must be greater than DUNNING_REMINDER_1_DAYS")
        return self

    @model_validator(mode="after")
    def _validate_approval_keypair(self) -> Self:
        private_key = self.ed25519_approval_private_key
        if private_key is None:
            return self

        from src.services.approval_service import ApprovalError, public_key_from_private

        try:
            derived = public_key_from_private(private_key.get_secret_value())
        except ApprovalError as exc:
            raise ValueError(f"ED25519_APPROVAL_PRIVATE_KEY is invalid: {exc}") from exc
        if self.ed25519_approval_public_key is None:
            object.__setattr__(self, "ed25519_approval_public_key", derived)
        elif self.ed25519_approval_public_key != derived:
            raise ValueError("ED25519_APPROVAL_PRIVATE_KEY does not match ED25519_APPROVAL_PUBLIC_KEY")
        return self

    @field_validator("jwt_secret_key")
    @classmethod
    def _validate_jwt_secret(cls, value: SecretStr, info: Any) -> SecretStr:
        secret = value.get_secret_value()
        if not secret.strip():
            raise ValueError("JWT_SECRET_KEY must not be empty")
        environment = info.data.get("app_env", "local")
        if environment in {"staging", "production"} and len(secret) < 32:
            raise ValueError("JWT_SECRET_KEY must contain at least 32 characters in staging/production")
        return value

    @field_validator("default_currency")
    @classmethod
    def _validate_currency(cls, value: str) -> str:
        normalized = value.strip().upper()
        if normalized not in {"EUR", "USD", "CHF"}:
            raise ValueError(f"unsupported currency {value!r}")
        return normalized

    @field_validator("redis_url")
    @classmethod
    def _validate_redis_url(cls, value: str | None) -> str | None:
        if value is None or not value.strip():
            return None
        parts = urlsplit(value.strip())
        if parts.scheme not in {"redis", "rediss"}:
            raise ValueError("REDIS_URL must use the redis:// or rediss:// scheme")
        if not parts.hostname:
            raise ValueError("REDIS_URL must include a host")
        return value.strip()

    @model_validator(mode="after")
    def _validate_rate_limit_backend(self) -> Self:
        if self.rate_limit_backend == "redis" and not self.redis_url:
            raise ValueError("RATE_LIMIT_BACKEND=redis requires REDIS_URL")
        return self

    @model_validator(mode="after")
    def _validate_email_oauth_security(self) -> Self:
        if (
            self.zoho_oauth_configured
            and self.email_token_encryption_key is None
            and self.app_env in {"staging", "production"}
        ):
            raise ValueError(
                "EMAIL_TOKEN_ENCRYPTION_KEY is required when Zoho OAuth is configured in staging/production"
            )
        return self

    @model_validator(mode="after")
    def _assemble_database_url(self) -> Self:
        if self.database_url:
            return self

        user = quote_plus(self.postgres_user)
        password = quote_plus(self.postgres_password.get_secret_value())
        database = quote_plus(self.postgres_db)
        url = f"postgresql+asyncpg://{user}:{password}@{self.postgres_host}:{self.postgres_port}/{database}"
        object.__setattr__(self, "database_url", url)
        return self

    @model_validator(mode="after")
    def _check_production_guardrails(self) -> Self:
        if self.app_env == "production":
            if self.app_secret_key.get_secret_value() == "change-me-app-secret":
                raise ValueError("APP_SECRET_KEY must be changed in production")
            if self.jwt_secret_key.get_secret_value() == "change-me-jwt-secret-change-me-now":
                raise ValueError("JWT_SECRET_KEY must be changed in production")
            if self.api_admin_password.get_secret_value() == "change-me-admin-password":
                raise ValueError("API_ADMIN_PASSWORD must be changed in production")
            if (
                self.n8n_webhook_hmac_secret is not None
                and self.n8n_webhook_hmac_secret.get_secret_value()
                in {
                    "",
                    "change-me-n8n-hmac",
                }
            ):
                raise ValueError("N8N_WEBHOOK_HMAC_SECRET must be changed in production")
        return self

    # ------------------------------------------------------------------
    # Derived helpers
    # ------------------------------------------------------------------

    @property
    def is_production(self) -> bool:
        return self.app_env == "production"

    @property
    def zoho_oauth_configured(self) -> bool:
        return bool(
            (self.zoho_oauth_client_id or "").strip()
            and self.zoho_oauth_client_secret is not None
            and self.zoho_oauth_client_secret.get_secret_value().strip()
        )

    @property
    def cors_origins(self) -> list[str]:
        """Parse the comma-separated CORS origin allow-list."""

        return [
            origin.strip().rstrip("/") for origin in self.cors_allowed_origins.split(",") if origin.strip()
        ]

    @property
    def asyncpg_dsn(self) -> str:
        """Database URL in the plain ``postgresql://`` form asyncpg expects."""

        assert self.database_url is not None  # guaranteed by validator
        return self.database_url.replace("postgresql+asyncpg://", "postgresql://", 1)

    @property
    def database_dsn_safe(self) -> str:
        """Database URL with the password masked, suitable for logs."""

        assert self.database_url is not None  # guaranteed by validator
        parts = urlsplit(self.database_url)
        if parts.password is None:
            return self.database_url
        masked = parts._replace(netloc=f"{parts.username}:***@{parts.hostname}:{parts.port}")
        return masked.geturl()


def ensure_env_file(
    env_path: Path | None = None,
    template_path: Path | None = None,
) -> bool:
    """Create a local ``.env`` from ``.env.example`` when it is missing.

    Returns ``True`` when a file was created. Production is deliberately
    excluded: production deployments must inject real secrets through the
    environment instead of silently copying development placeholders.
    """

    env = env_path if env_path is not None else Path(".env")
    template = template_path if template_path is not None else Path(".env.example")

    if env.exists() or not template.is_file():
        return False
    if os.getenv("APP_ENV", "").strip().lower() == "production":
        return False

    shutil.copyfile(template, env)
    return True


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return the process-wide settings singleton."""

    return Settings()


def reset_settings_cache() -> None:
    """Clear the settings cache (used by tests after mutating the environment)."""

    get_settings.cache_clear()
