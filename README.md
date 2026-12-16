# Project Yasmina

[![CI](https://github.com/HamdyFouad/Yasmina/actions/workflows/ci.yml/badge.svg)](https://github.com/HamdyFouad/Yasmina/actions/workflows/ci.yml)

**AI-orchestrated B2B sourcing, pricing and tender-bidding engine for the German
cleaning & hygiene supplies sector** — paper towels, nitrile/latex gloves, and
waste bags across all thicknesses, volumes and colour standards.

> **Status:** P0 foundation, P1 core, durable PostgreSQL tender/offer/invoice
> persistence, MinIO object storage, ClamAV-scanned/audited uploads, Ed25519
> approval with automatic XRechnung/ZUGFeRD generation, KoSIT Schematron
> validation, gapless `INV-YYYY-XXXX` numbering, branded PDF/A-3 carrier
> invoices with multi-rate VAT, user identity with Argon2id, short-lived access
> tokens, rotating refresh sessions, token revocation, four-eyes approval,
> API rate limiting, CI quality gates with real PostgreSQL/MinIO/ClamAV,
> pgvector catalogue seeding, AI extraction evals, ERPNext quotation sync,
> HMAC-authenticated n8n RFQ/quote flows, compliant portal scrapers with
> attachment harvesting and durable ingestion outbox, live DeepSeek/Docling
> paths, deterministic unit conversion, PostgreSQL LangGraph checkpoints,
> the production-hardened scrape/ingestion worker (advisory locks, graceful
> shutdown, run metrics and Telegram alerts), a billing REST API with payments
> and credit notes, embedded-font PDF/A-3 output gated by veraPDF, a
> GoBD-compliant append-only invoice event log, and an account-lifecycle layer
> with TOTP MFA, password resets, global logout, hashed reset tokens and a
> token-retention CLI are complete. P5 adds a hardened multi-stage production
> image, an isolated compose stack, structured JSON logging with Prometheus
> metrics, and encrypted PostgreSQL backups uploaded to MinIO. Catalogue
> operations add merge-safe re-imports with manual-override protection, batched
> retrying embeddings, a safe pgvector reindex command and a broader German
> extraction golden set. Security hardening adds Redis-backed distributed rate
> limiting, trusted-proxy client IPs, Bandit/Trivy CI scanning and a Locust load
> profile for authentication and pgvector matching. A React/TypeScript
> operations dashboard (Vite, Tailwind, shadcn/ui, TanStack Query) now provides
> the branded MFA login, cookie-based JWT sessions, the tender pipeline with
> matching/pricing detail, and the invoice table with ZUGFeRD/XRechnung
> downloads and admin payment recording. P6.5 adds the admin catalogue-override
> workspace, ERPNext outbox observability, and a Caddy-based local HTTPS edge
> that serves the SPA and proxies the API with strict security headers. P8.1 adds
> dashboard tender intake (GAEB/PDF upload with ClamAV feedback and parser
> warnings), owner assignment, server-previewed offer creation with supplier
> costs and freight/pallet assumptions, and approved GAEB `.x84` bid downloads.
> P8.2 closes the sourcing loop with supplier-quote APIs and comparison,
> dashboard quote entry, RFQ dispatch, persisted-quote offer pricing, and a
> sales → approver → `.x84` browser flow. P8.2b verifies the cryptographic n8n
> handshake in CI with a signed mock relay, covers pending-TTL recovery, and
> ships the deployable n8n RFQ → supplier-quote workflow template. P8.3 adds the
> admin-only Workers & Ingestion console (run history, quarantine/DLQ queues,
> retry/discard and a read-only portal probe); P8.4 hardens it with a dedicated
> quarantine state, HTML position counts, server-side pagination/filtering, run
> detail drawers, manual worker triggers, stale-lock recovery, the
> `/healthz/worker_runs` alias and worker-run retention. P8.5 makes manual
> worker commands durable with a concurrency guard and cancellation, clamps
> pagination after row removal, and runs retention from the daily scheduler.
> P9.1 adds supplier/customer master data with contacts, CRUD APIs, a Master Data
> workspace, RFQ address-book selection and customer-prefilled e-invoices. P9.2
> adds procurement execution: accepted supplier quotes generate purchase orders
> with a guarded DRAFT→SENT→CONFIRMED→DELIVERED lifecycle, supplier invoices are
> matched against PO quantities/prices/totals/delivery, and actual invoice margin
> is compared with the approved customer offer in a responsive Procurement
> workspace and exception queue. P9.3 adds pipeline/conversion/margin/aging
> reporting, an admin GoBD audit viewer with streaming CSV/XLSX exports,
> scheduled SMTP dunning reminders and an in-app notification center. Market
> intelligence adds TED award-notice ingestion, winner/tender market analytics,
> supplier promotion and reviewable outreach drafts.

---

## What it does

Yasmina ingests public and private tenders (GAEB `.x83`/`.d83`/`.x84`, PDF tables,
and portal notices), normalizes messy German source text such as `"Nitril"`,
`"Gr. 8"`, `"19 %"` or `"Karton à 1000 Stk"`, matches positions against supplier
catalogues, prices offers deterministically, and prepares ERPNext quotations /
GAEB bids and ZUGFeRD/XRechnung invoices.

Core principles:

- **LLMs extract, Python decides.** DeepSeek models are limited to extraction,
  matching assistance and summarization. All margins, tiered discounts, MOQ
  rounding, VAT and totals run in deterministic `Decimal` code.
- **Normalize before validation.** Every Pydantic model is
  `strict=True, extra="forbid"`; raw extraction text must pass through
  `src/parsers/normalizers.py` first.
- **Scan uploads and scraped attachments first.** ClamAV is the mandatory
  virus-scanning gate before any parser or LLM sees an uploaded document or a
  harvested portal attachment. A positive scan quarantines the ingestion job,
  emits `SYSTEM_SECURITY_ALERT` and never invokes Docling/pyGAEB.
- **Human-in-the-loop is cryptographic.** An offer cannot be approved, exported
  to GAEB, or pushed to ERPNext without an Ed25519 human approval signature.
- **Audit everything.** `audit_logs` is append-only and hash-chained; the
  database rejects `UPDATE`, `DELETE` and `TRUNCATE` on it.

### Architecture

```text
 Docling / pygaeb / LLM
          │
          ▼
 src/parsers/normalizers.py ──► strict Pydantic schemas ──► deterministic services
          │                         (src/models)                (src/services)
          │                                                        │
          ▼                                                        ▼
 PostgreSQL + pgvector  ◄── audit_logs (SHA-256 chain)      ERPNext / GAEB / ZUGFeRD
```

---

## Repository layout

```text
src/
  config.py              # pydantic-settings configuration
  db.py                  # async SQLAlchemy engine/session factory
  main.py                # FastAPI app + startup preflight lifespan
  admin.py               # yasmina-admin catalogue/backup/retention CLI
  preflight.py           # startup checks (config, DB, MinIO, ClamAV, n8n)
  logging_config.py      # JSON log formatter + handler configuration
  api/
    security.py          # JWT jti issuance/validation + RBAC roles
    rate_limit.py        # token-bucket auth/upload/business rate limiter
    observability.py     # X-Request-ID + structured access logging
    metrics.py           # Prometheus counters/histograms + ASGI middleware
    deps.py              # auth, DB, ClamAV and repository dependencies
    schemas.py           # API request DTOs and payload parsers
    routes/
      auth.py            # login, refresh, logout, users
      tenders.py         # upload (scanned), owner-scoped match/price/workflow
      approvals.py       # four-eyes approval, offer persistence, ERPNext + invoices
      offers.py          # owner-aware offer retrieval
      invoices.py        # invoice list/detail, payments, credit notes, event chain
      integrations.py    # n8n RFQ dispatch + signed quote callback
      ops.py             # worker/ingestion operations, health snapshot + outbox metrics
      master_data.py     # supplier/customer CRUD and contact master data
      procurement.py     # purchase orders, supplier-invoice matching and margins
      reporting.py       # pipeline, conversion, margin and invoice-aging aggregates
      audit.py           # GoBD audit viewer + streaming CSV/XLSX exports
  repositories/
    tender_repository.py # PostgreSQL tender/position persistence + owner
    offer_repository.py  # offer lines, artifacts and ERPNext names
    invoice_repository.py # gapless invoice numbers, VAT splits, payment/credit status
    credit_note_repository.py # gapless GS-YYYY-XXXX credit notes + VAT allocation
    invoice_event_repository.py # GoBD append-only hash-chained invoice events
    user_repository.py   # users, Argon2id auth, refresh rotation, JTI blocklist,
                         # password-reset tokens and MFA state
    catalog_repository.py # supplier catalogue + embedding upserts
    ingestion_repository.py # outbox jobs + scraper watermarks
    quotation_sync_repository.py # durable ERPNext quotation outbox
    worker_run_repository.py # run history for scrapes and ingestion batches
    procurement_repository.py # POs, supplier invoices, matching and margin reads
    reporting_repository.py # efficient commercial/reporting SQL aggregates
    audit_repository.py  # paged/filterable audit chain + batch export iterator
    notification_repository.py # live critical-alert counts for the header panel
    integration_repository.py # durable idempotency-key ledger
    supplier_quote_repository.py # inbound n8n quote persistence
  models/
    enums.py             # canonical StrEnums
    schemas.py           # strict Pydantic v2 domain models
    orm.py               # SQLAlchemy 2.0 mappings + pgvector
  parsers/
    normalizers.py       # German text → enums / Decimal
    gaeb_parser.py       # pyGAEB .x83/.d83 reader, approved .x84 writer
    gaeb_validator.py    # XSD + penny reconciliation
    pdf_parser.py        # Docling LV table extraction
  services/
    pricing_service.py   # pure-Decimal tiers, MOQ, margin, VAT
    unit_converter.py    # auditable CARTON/PACK/PIECE/ROLL conversions
    password_service.py  # Argon2id hashing and password policy
    embedding_service.py # OpenAI-compatible / local / hashing embeddings
    embedding_pipeline.py # batching, 429/5xx retries and progress reporting
    ingestion_processor.py # ClamAV gate + PDF/GAEB parsing/triage worker
    quotation_sync.py    # durable ERPNext quotation outbox worker
    worker_lock.py       # PostgreSQL portal + Redis per-domain locks
    worker_metrics.py    # worker health snapshot aggregation
    matching_service.py  # pgvector retrieval + lexical/embedding ranking
    approval_service.py  # canonical payload, Ed25519 sign/verify/apply
    mfa_service.py       # RFC 6238 TOTP, sealed secrets and otpauth URIs
    token_maintenance.py # expired refresh/JTI/reset-token retention job
    dunning.py           # overdue reminder ladder + SMTP escalation
    audit_export.py      # streaming CSV and dependency-free XLSX writer
    backup_service.py    # encrypted pg_dump → MinIO backups + retention
  scheduler.py           # dependency-free five-field cron scheduler
  worker.py              # scrape/process CLI, signals, locks, alerts
  agents/
    graph.py             # LangGraph workflow and routing
    checkpoint.py        # SQLAlchemy-backed checkpoint saver
    nodes.py             # enrich, match, price, approval gate, export
    state.py             # typed state, dependencies and offer request
    deepseek.py          # DeepSeek structured extraction client
  integrations/          # ClamAV, MinIO, ERPNext, n8n and Telegram clients
  scrapers/
    base_scraper.py      # robots.txt, rate limit, UA rotation, MinIO raw archive
    html_portal.py       # generic listing/detail card parser + CPV filtering
    bayern_vergabe.py    # vergabe.bayern.de scraper
    oeffentlichevergabe.py # oeffentlichevergabe.de scraper
    ingestion.py         # TenderRepository persistence + pipeline hand-off
    models.py            # DiscoveredTender, CPV/date normalization
  generators/
    invoice_models.py    # shared invoice/party/line models
    leitweg.py           # Leitweg-ID format + MOD-97-10 validation
    pdf_template.py      # branded PDF/A-3 carrier with embedded TrueType fonts
    fonts/               # DejaVu Sans/Bold TrueType faces + license
    schematron/          # vendored KoSIT EN16931 + XRechnung CIUS rules
    zugferd_generator.py # Factur-X/ZUGFeRD 2.2 CII + PDF embedding
    xrechnung_generator.py # XRechnung 3.0 UBL XML + KoSIT validation
alembic/                 # async migrations (… 0020 procurement, 0021 dunning)
config/
  portals.yaml           # 18-target verified nationwide catalogue
  portals.legacy.yaml    # 102 stale discovery targets, research only (not loaded)
docker/                  # PostgreSQL bootstrap (pgvector, n8n database)
docs/
  DETAILED_SPEC.md       # authoritative engineering specification
  ASSUMPTIONS.md         # inferred fields / open spec questions
.github/workflows/       # CI gates + staging deploy (GHCR build, SSH rollout)
deploy/n8n/              # importable RFQ → supplier-quote relay workflow + setup notes
scripts/
  bootstrap.py           # one-command fresh-clone install/migrate/seed/diagnostics
  seed_tissue_suppliers.py # idempotent supplier seed (built-in + data/suppliers_seed.csv)
  seed_private_purchases.py # idempotent private-sector lead seed
  generate_sample_invoice.py # representative invoice PDF for the veraPDF CI gate
  deploy_staging.sh      # VPS rollout: GHCR pull, pg_dump, migrate, smoke, rollback
  smoke_test.sh          # /healthz + authenticated /auth/me staging probe
data/
  private_purchases_seed.csv # curated 199-row private-sector source directory
  suppliers_seed.csv     # cleaned public 74-supplier B2B directory (no personal contacts)
deploy/
  staging.env.example    # staging secrets template (copy to VPS .env.staging)
Dockerfile               # multi-stage, non-root production API image
Dockerfile.frontend      # Node build + Caddy static/proxy edge image
Caddyfile                # local HTTPS, security headers and API reverse proxy
Caddyfile.staging        # Let's Encrypt TLS, docs hidden, SPA + API reverse proxy
docker-compose.yml       # local infrastructure (PostgreSQL, MinIO, ClamAV, n8n)
docker-compose.prod.yml  # production stack (API, Caddy, workers, services, backup)
docker-compose.staging.yml # staging stack (API, edge, workers, services)
.env.prod.example        # production environment template
frontend/                # React 18 + TypeScript operations dashboard (Vite)
  src/lib/               # Axios client, token store, typed API wrappers
  src/features/          # auth, dashboard and view modules
tests/                   # unit tests (no database required)
  integration/           # live PostgreSQL/MinIO/identity/catalogue tests
  evals/                 # DeepSeek extraction golden dataset + accuracy gate
```

---

## Quickstart

### Fresh Clone Setup (100% Feature Parity)

A fresh GitHub clone is intentionally small (~24 MB) because `frontend/node_modules`, `var/`, `.mypy_cache` and `.env` are generated/ignored. All tracked source code and public seed data are already in `origin/main`. Run the idempotent bootstrap from the repository root to install every Python extra, migrate, seed baseline data and build the dashboard:

```powershell
git clone https://github.com/HamdyFouad/Yasmina.git
cd Yasmina
python scripts/bootstrap.py --with-seed --generate-dev-keys
```

`scripts/bootstrap.py` verifies `git rev-parse --short HEAD`, Python ≥ 3.11, Node/npm and Docker, installs `python -m pip install -e ".[dev,parsing,ai,e-invoicing]"` when extras are missing, creates `.env` from `.env.example` without overwriting existing values, optionally generates local-only Ed25519 approval and `EMAIL_TOKEN_ENCRYPTION_KEY` values (`--generate-dev-keys`), prints the **Feature Readiness Matrix**, runs `python -m alembic upgrade head`, seeds `data/private_purchases_seed.csv` + `data/suppliers_seed.csv` + the default Company Profile, and runs `npm ci`/`npm run build` in `frontend/`. Use `--check-only` to inspect prerequisites/extras/feature readiness without changing anything, or `--skip-frontend` to skip the Node build.

After bootstrap, copy the non-local secrets securely from the existing machine or vault into `.env` (never commit `.env`):

- Zoho OAuth: `ZOHO_OAUTH_CLIENT_ID`, `ZOHO_OAUTH_CLIENT_SECRET`, `EMAIL_TOKEN_ENCRYPTION_KEY`
- DeepSeek AI: `DEEPSEEK_API_KEY` (and `DEEPSEEK_ENABLED=true`)
- Company invoice profile: `COMPANY_NAME`, `COMPANY_STREET`, `COMPANY_POSTAL_CODE`, `COMPANY_CITY`, `COMPANY_VAT_ID`, `COMPANY_IBAN`
- Production approval keys: `ED25519_APPROVAL_PRIVATE_KEY` / `ED25519_APPROVAL_PUBLIC_KEY`
- Optional integrations: `ERPNEXT_API_KEY`/`ERPNEXT_API_SECRET`, `SMTP_*`, `N8N_WEBHOOK_HMAC_SECRET`

The bootstrap/API startup log prints a concise `feature readiness` summary, and admins can call `GET /api/v1/ops/system-info` to see the current commit/version, Alembic head sync state and boolean flags (`zoho_oauth_configured`, `deepseek_configured`, `ed25519_configured`, `seller_profile_complete`, `parsing_extras_installed`, `einvoicing_extras_installed`, `alembic_head_synced`, plus ERPNext/SMTP/n8n extras). No secret values are exposed.

When running the containerized production stack, always rebuild local images so Docker never silently serves a stale cache:

```powershell
docker compose -f docker-compose.prod.yml up -d --build
```

### Prerequisites

- Python **3.11+**
- Docker Desktop (for PostgreSQL, MinIO and ClamAV; tests do not need it)
- ClamAV needs roughly 2 GB of RAM and downloads its signature database on the
  first container start.

### 1. Install

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
python -m pip install -e ".[dev,parsing,ai,e-invoicing]"
```

`parsing` installs Docling for live PDF table extraction; `ai` installs the
LangChain OpenAI adapter used by the real DeepSeek client. Both are optional for
the deterministic core, but required for the corresponding live execution path.

### 2. Configure

The first preflight or API startup copies `.env.example` to `.env` when the file
is missing (local/test only; production must inject environment variables).
Copying manually is optional:

```powershell
Copy-Item .env.example .env
```

Replace every `change-me` placeholder before using shared infrastructure. `.env`
is git-ignored and must never be committed.

### 3. Start infrastructure

```powershell
docker compose up -d postgres minio clamav
# optional automation stack:
# docker compose --profile automation up -d
```

The PostgreSQL container enables the `vector` extension and creates a separate
`n8n` database on first start. MinIO's upstream registries no longer allow
anonymous pulls, so Compose pins the `pgsty/minio` mirror of the official
release; review that pin when upgrading. ERPNext is intentionally **not** part
of this compose stack — it runs as an isolated external system.

### 4. Apply migrations

```powershell
python -m alembic upgrade head
python -m alembic current
```

Without a database you can inspect the exact SQL:

```powershell
python -m alembic upgrade head --sql
```

### 5. Run preflight checks

```powershell
python -m src.preflight
python -m src.preflight --json
python -m src.preflight --skip n8n --skip clamav
```

The preflight verifies configuration guardrails, the writable export directory,
PostgreSQL connectivity plus schema (pgvector, Alembic revision, audit triggers,
HNSW index), MinIO authentication and bucket access, the ClamAV daemon and n8n
reachability. It exits non-zero on a failed required check; `n8n` only warns
unless `--require-n8n` is passed. The installed console script is
`yasmina-preflight`.

### 6. Run the API

```powershell
python -m uvicorn src.main:app --host 127.0.0.1 --port 8000 --reload
```

The FastAPI lifespan runs the full preflight before accepting requests. If
PostgreSQL, pgvector, MinIO authentication or ClamAV fail, startup aborts with a
`Startup preflight failed` error.

- `GET /healthz` — process liveness
- `GET /healthz/worker` — latest scrape/ingestion run, duration, item/error counts and outbox queue state
- `GET /readyz` — startup preflight results
- `GET /api/v1/ops/system-info` — admin-only commit/version, Alembic sync and non-secret feature flags
- `GET /docs` — OpenAPI UI

### 6b. Run the operations dashboard

The `frontend/` workspace is a React 18 + TypeScript SPA (Vite, Tailwind,
shadcn/ui-style Radix components, TanStack Query) that talks to the API through
the Vite dev proxy.

```powershell
cd frontend
Copy-Item .env.example .env.local   # optional; defaults to /api/v1
npm install
npm run dev
```

Open <http://localhost:5173> and sign in with the admin credentials from your
`.env` (or a database user). MFA-enabled accounts get the TOTP step
automatically. The dashboard ships the branded login, protected shell,
cookie-based JWT/refresh interceptor, a live overview with KPIs and the audit
activity feed, the tender board with a detail sheet (source upload/download,
supplier-quote comparison and manual entry, RFQ dispatch, catalogue matching,
linked offer pricing and an offer-creation workflow with live server pricing),
the paginated invoice table with ZUGFeRD/XRechnung
downloads plus the admin-only payment dialog, an invoice detail sheet with
authoritative totals, VAT breakdown, credit notes, document downloads and the
verified GoBD event timeline, the admin-only credit-note
dialog, the Operations → Outbox console where admins/approvers retry failed ERPNext
quotation jobs and jump to the linked offer, and the admin-only Operations →
Workers & Ingestion console with paginated/filterable worker-run history,
ingestion queue health, server-side quarantine/dead-letter tables, retry/discard
confirmations, run-detail drawers, durable worker-command history with
cancel-run, manual scrape/ingestion triggers, stale-lock release and a read-only
portal probe with HTML position diagnostics. Admin → Master Data provides
responsive supplier/customer directories with contacts and billing defaults; the
RFQ dialog selects saved suppliers and the e-invoice approval selects saved
customers. Sales → Procurement converts accepted supplier quotes into purchase
orders, tracks delivery and container-query exception queues, records supplier
invoices, re-runs deterministic matching and compares actual invoice margin with
the approved customer offer. Sales → Reporting aggregates pipeline, win/loss,
tender conversion, margin by customer/supplier/tender and paid-vs-overdue invoice
aging with accessible bar/donut visualisations. Admin → Audit Logs exposes the
full hash-chained audit stream with filters and streaming CSV/XLSX exports. A
header notification bell surfaces procurement exceptions, ClamAV quarantines,
dead-letter spikes, outbox failures and overdue invoices. The Offers workspace with
status/owner filters, VAT and line-item detail, and the four-eyes approval
dialog that can optionally issue the ZUGFeRD/XRechnung invoice in the same
step. Security → Settings enrols or disables TOTP MFA with a QR/manual key and
one-time recovery codes, and admins get an Operations → Users console for
creating accounts, editing roles, issuing reset tokens and locking/unlocking
accounts. See `frontend/README.md` for the view-by-view scope.

If the dashboard is hosted on another origin, set `VITE_API_BASE_URL` to the
absolute backend URL, allow the origin via `CORS_ALLOWED_ORIGINS` on the API, and
serve both origins from the same site (for example `ops.example.com` and
`api.example.com`): the refresh cookie is `SameSite=Strict`. Set
`REFRESH_COOKIE_SECURE=true` behind HTTPS.

### 7. Business API

All business routes live under `/api/v1` and require a JWT bearer token.

| Method | Path | Role |
|---|---|---|
| POST | `/auth/token` | username/password login (+ `totp_code` or a one-time `recovery_code` when MFA is enabled); sets the refresh cookie |
| POST | `/auth/refresh` | rotates the HttpOnly refresh cookie and returns a new access token |
| POST | `/auth/logout` | clears the refresh cookie and revokes the access JTI |
| POST | `/auth/logout/all` | authenticated user; revokes every refresh session |
| GET | `/auth/me` | any authenticated role; includes MFA state and remaining recovery codes |
| GET | `/auth/users` | admin only; users with roles, MFA and lockout state |
| POST | `/auth/users` | admin only |
| PATCH | `/auth/users/{username}/roles` | admin only; replaces roles (self-change rejected) |
| POST | `/auth/users/{username}/lock` | admin only; deactivates the account and revokes its refresh sessions |
| POST | `/auth/users/{username}/unlock` | admin only; reactivates and clears lockout counters |
| POST | `/auth/password/change` | authenticated user (current password required) |
| POST | `/auth/password/reset/request` | public; always `202`, token delivered out-of-band |
| POST | `/auth/password/reset` | public; single-use reset token + new password |
| POST | `/auth/users/{username}/password/reset` | admin only; returns a one-time reset token |
| POST | `/auth/mfa/setup` | authenticated user; returns secret + otpauth URI |
| POST | `/auth/mfa/verify` | authenticated user; enables MFA with a live code |
| POST | `/auth/mfa/disable` | authenticated user; password + live code required |
| POST | `/tenders/upload` | sales/admin; scans, parses and stores a GAEB/PDF tender |
| GET | `/tenders` | sales (own), viewer/admin (all); paginated + status filter |
| GET | `/tenders/{id}` | sales (own), viewer/admin (all); tender + document metadata |
| PATCH | `/tenders/{id}/owner` | admin only; reassign to another active account |
| GET | `/tenders/{id}/document` | sales (own), viewer/admin (all); original GAEB/PDF stream |
| POST | `/tenders/{id}/match` | sales (own), admin |
| POST | `/tenders/{id}/price` | sales (own), admin |
| POST | `/tenders/{id}/workflow` | sales (own), admin |
| GET | `/supplier-quotes?tender_id={id}` | sales (own tender), viewer/approver/admin |
| GET | `/supplier-quotes/{id}` | sales (own tender), viewer/approver/admin |
| POST | `/supplier-quotes` | sales (own tender), admin; dashboard-entered manual quote |
| POST | `/supplier-quotes/{id}/accept` | sales (own tender), admin; accept all quote lines for PO generation |
| POST | `/approvals/verify` | viewer/approver/admin |
| POST | `/approvals/approve` | approver/admin, four-eyes enforced; optional `invoice` block issues ZUGFeRD/XRechnung artifacts |
| GET | `/approvals/{offer_number}/documents/{format}` | viewer/approver/admin |
| GET | `/offers` | sales (own subject only), approver/viewer/admin (all); supports `tender_id`, `status` and `owner` |
| GET | `/offers/{id}` | sales (own subject only), approver/viewer/admin (all); includes a server-computed `vat_breakdown` |
| GET | `/offers/{id}/x84` | sales (own), viewer/approver/admin; download an exported `.x84` bid |
| POST | `/offers/{id}/x84` | sales (own), approver/admin; generate (or reuse) and download the approved `.x84` bid |
| GET | `/invoices` | sales (own), viewer/admin (all) |
| GET | `/invoices/{id}` | sales (own), viewer/admin (all); includes line items and buyer e-mail |
| GET | `/invoices/{id}/documents/{zugferd\|xrechnung}` | sales (own), viewer/admin (all) |
| GET | `/invoices/{id}/events` | sales (own), viewer/admin (all) |
| GET | `/invoices/{id}/credit-notes` | sales (own), viewer/admin (all) |
| GET | `/invoices/{id}/credit-notes/{note_id}/documents/{zugferd\|xrechnung}` | sales (own), viewer/admin (all) |
| GET | `/ops/summary` | sales (owner-scoped), viewer/admin (global) |
| GET | `/ops/activity` | admin/viewer only |
| GET | `/ops/outbox-status` | admin/viewer only; ERPNext quotation outbox counts |
| GET | `/ops/system-info` | admin only; commit/version, Alembic sync and non-secret feature readiness flags |
| GET | `/ops/outbox` | admin/approver/viewer; paginated jobs with `last_error` and status filter |
| POST | `/ops/outbox/{job_id}/retry` | admin/approver; reset a failed job to pending with 0 attempts |
| GET | `/ops/worker-runs` | admin only; paginated scrape/ingestion run history with type/status filters |
| GET | `/healthz/worker_runs` | admin-only compatibility alias for `/ops/worker-runs` |
| POST | `/ops/worker-runs/scrape` | admin only; queue a durable scrape command and launch its worker |
| POST | `/ops/worker-runs/ingestion` | admin only; queue a durable ingestion command and launch its worker |
| GET | `/ops/worker-commands` | admin only; queued/running/terminal command history with PID and errors |
| POST | `/ops/worker-commands/{id}/cancel` | admin only; cancel a queued/running command and signal its process |
| GET | `/ops/ingestion` | admin only; paginated queue, counts, quarantine and DLQ rows (`status`, `queue`, `quarantined`) |
| POST | `/ops/ingestion/{job_id}/retry` | admin only; requeue a failed/quarantined job |
| POST | `/ops/ingestion/{job_id}/discard` | admin only; terminally skip a failed/quarantined job |
| POST | `/ops/ingestion/release-stale` | admin only; reset processing jobs older than the lock threshold |
| GET | `/suppliers` | authenticated; paginated/searchable supplier address book with contacts |
| POST | `/suppliers` | admin only; create a supplier and contacts |
| GET/PUT/DELETE | `/suppliers/{id}` | authenticated read; admin update/soft-deactivate |
| GET | `/customers` | authenticated; paginated/searchable customer billing directory |
| POST | `/customers` | admin only; create a customer |
| GET/PUT/DELETE | `/customers/{id}` | authenticated read; admin update/soft-deactivate |
| GET | `/procurement/purchase-orders` | authenticated; paginated PO tracking with status/search filters |
| POST | `/procurement/purchase-orders` | sales/admin; generate a draft PO from an accepted supplier quote |
| GET | `/procurement/purchase-orders/{id}` | authenticated; PO header and lines |
| POST | `/procurement/purchase-orders/{id}/status` | sales/admin; guarded DRAFT→SENT→CONFIRMED→DELIVERED/CANCELLED transition |
| GET | `/procurement/supplier-invoices` | authenticated; paginated matching queue (`exception_only`, status, PO/search filters) |
| POST | `/procurement/supplier-invoices` | sales/admin; record invoice and run deterministic matching |
| GET | `/procurement/supplier-invoices/{id}` | authenticated; invoice, line matching details and exception codes |
| POST | `/procurement/supplier-invoices/{id}/rematch` | sales/admin; re-run matching against the current PO |
| GET | `/procurement/margins[/{offer_id}]` | authenticated; quoted vs actual supplier-invoice margin |
| GET | `/procurement/accepted-quotes` | authenticated; accepted quotes still waiting for a PO |
| GET | `/procurement/health` | authenticated; PO and exception counters for the workspace header |
| GET | `/reporting/summary` | authenticated; KPIs, pipeline, win/loss and tender conversion (sales owner-scoped) |
| GET | `/reporting/margins` | authenticated; quoted margin by customer, supplier and tender |
| GET | `/reporting/aging` | authenticated; paid/outstanding/overdue invoice aging buckets |
| GET | `/market-intelligence/years` | authenticated; stored award years for the filter |
| GET | `/market-intelligence/winners` | authenticated; filtered winner KPIs, shares, tiers and breakdowns |
| GET | `/market-intelligence/awards` | authenticated; paginated/sorted awarded tenders |
| GET | `/market-intelligence/analytics` | authenticated; KPI summary and Bundesland/size distributions |
| POST | `/market-intelligence/sync` | admin/sales; TED CAN sync for the rolling five years or an explicit additive year |
| POST | `/market-intelligence/{award_id}/promote-supplier` | admin; create/link the winner in the supplier directory |
| POST/PUT | `/market-intelligence/{award_id}/draft-outreach` | admin/sales; generate/save a German or bilingual outreach draft |
| POST | `/market-intelligence/{award_id}/draft-outreach/send` | admin/sales; operator-confirmed send through the default Zoho mailbox |
| GET | `/market-intelligence/export?format=xlsx\|pdf&scope=winners\|awards` | authenticated; full filtered winner/award dataset as XLSX or PDF |
| GET | `/suppliers/export?format=xlsx\|pdf` | authenticated; all filtered suppliers as XLSX or PDF |
| GET | `/customers/export?format=xlsx\|pdf` | authenticated; all filtered customers as XLSX or PDF |
| GET | `/tenders/export?format=xlsx\|pdf` | sales/viewer/admin; all visible filtered tenders as XLSX or PDF |
| GET | `/ops/notifications` | admin/approver/viewer; live critical-alert counts for the header panel |
| GET | `/audit/event-types` | admin only; selectable audit event vocabulary |
| GET | `/audit/logs` | admin only; paginated/filterable hash-chained audit viewer |
| GET | `/audit/logs/export?format=csv\|xlsx` | admin only; streaming GoBD audit export |
| GET | `/ops/portals` | admin only; configured portal targets for the read-only probe |
| POST | `/ops/portals/{portal_id}/probe` | admin only; read-only P7.3 portal diagnostic with position counts |
| GET | `/admin/catalog/overrides` | admin only; list pinned catalogue fields |
| POST | `/admin/catalog/overrides` | admin only; add/replace/clear pins |
| POST | `/invoices/{id}/payments` | admin only |
| POST | `/invoices/{id}/credits` | admin only; also generates the credit-note PDF/XML |
| POST | `/invoices/{id}/cancel` | admin only; unpaid/uncredited invoices |
| POST | `/invoices/{id}/email` | admin only; SMTP delivery of invoice PDF/XML |
| POST | `/integrations/rfq/dispatch` | sales/admin |
| POST | `/integrations/n8n/supplier-quotes` | n8n HMAC signature |

```powershell
# -SessionVariable keeps the HttpOnly refresh cookie in this PowerShell session.
$login = Invoke-RestMethod -Method Post -Uri http://127.0.0.1:8000/api/v1/auth/token `
  -ContentType "application/json" -SessionVariable web `
  -Body '{"username":"admin","password":"change-me-admin-password"}'
$token = $login.access_token

$headers = @{ Authorization = "Bearer $token" }
Invoke-RestMethod -Method Post -Uri http://127.0.0.1:8000/api/v1/tenders/upload `
  -Headers $headers -WebSession $web -Form @{ file = Get-Item .\tender.x83 }
```

The login and refresh JSON responses contain only the access token
(`access_token`, `token_type`, `expires_in`, `roles`). The refresh token is a
`HttpOnly`, `SameSite=Strict`, optionally `Secure` cookie scoped to
`REFRESH_COOKIE_PATH` (default `/api/v1/auth`). API tests and non-browser clients
may still send `{"refresh_token": "..."}` to `/auth/refresh` as a fallback, but
the cookie takes precedence when both are present.

`/auth/refresh` rotates the refresh cookie and invalidates the previous token. Reusing
a rotated token revokes the entire token family. `/auth/logout` revokes the
refresh token from the cookie (or fallback body), adds the current access-token
`jti` to `token_blocklist` and clears the cookie. Approval of an offer whose
owner is the authenticated principal
(or whose signed `approved_by` equals the owner) is rejected with `403` by the
four-eyes rule. Rate limits return `429` with `Retry-After` for `/auth` (20/min),
`/tenders/upload` (30/min) and other `/api/v1` routes (300/min) by default.
Buckets are in-process by default; set `REDIS_URL` (and optionally
`RATE_LIMIT_BACKEND=redis`) to share one atomic token bucket across all API
replicas. Behind a reverse proxy, set `TRUST_PROXY_HEADERS=true` so the client
identity comes from `X-Forwarded-For`/`X-Real-IP` instead of the proxy address.
Requests carry an `X-Request-ID` (honoured when supplied by a proxy) and are
logged as structured JSON. `GET /metrics` (outside `/api/v1`) exposes Prometheus
metrics for scraping; see [Production deployment & observability](#production-deployment--observability).

#### Account lifecycle, MFA and auth auditing

- **Password change** (`POST /auth/password/change`) verifies the current
  password, enforces the Argon2id policy, stamps `password_changed_at`, and
  revokes every refresh token of the account.
- **Password reset** is a two-step, single-use flow. An admin can mint a reset
  token with `POST /auth/users/{username}/password/reset` and hand it over
  out-of-band; `POST /auth/password/reset/request` is the public self-service
  variant and always returns `202` (no account enumeration), delivering the raw
  token by SMTP to the account e-mail when configured, with the Telegram
  notifier as fallback. Only the SHA-256 hash is stored in
  `password_reset_tokens`, tokens expire after
  `PASSWORD_RESET_TOKEN_EXPIRY_MINUTES` (15), only the newest token per account
  stays usable, and consuming a token revokes all refresh sessions. The
  dashboard exposes `/forgot-password` and `/reset-password?token=…`, password
  change and “sign out everywhere” in Account settings.
- **Logout everywhere** (`POST /auth/logout/all`) revokes every live refresh
  token for the caller and blocklists the current access-token `jti`.
- **TOTP MFA** follows RFC 6238 (SHA-1, 6 digits, 30-second step, ±1 step skew)
  and is implemented without an extra dependency. `/auth/mfa/setup` returns a
  base32 secret and an `otpauth://totp/...` provisioning URI; the secret stays
  inactive until `/auth/mfa/verify` proves a live code, and it is sealed with
  Fernet using a key derived from `APP_SECRET_KEY` before storage. When MFA is
  enabled, `/auth/token` returns `401` with `X-Yasmina-MFA-Required: true` until
  a valid `totp_code` (or a one-time `recovery_code`) is supplied; the accepted
  time step is persisted so a code cannot be replayed. `/auth/mfa/verify`
  returns ten recovery codes (only their SHA-256 hashes are stored in
  `mfa_recovery_codes`), and `/auth/mfa/disable` requires both the password and
  a live code.
- **User administration** (`GET/POST /auth/users`, `PATCH
  /auth/users/{username}/roles`, `POST /auth/users/{username}/lock|unlock`) is
  admin-only. Admins cannot change their own roles or lock themselves; locking
  sets `is_active=false`, clears lockout counters and revokes every refresh
  session. Role, lock and unlock changes append `USER_ROLES_CHANGED`,
  `USER_LOCKED` and `USER_UNLOCKED` audit entries.
- **Audit logging.** Login success/failure (including failures caused by a bad
  TOTP or recovery code), logout, logout-all, user creation, password change,
  reset request and completion, MFA enable/disable, recovery-code use, role
  changes, lock/unlock and the token-retention job append hash-chained entries
  to `audit_logs`. Raw passwords, reset tokens, recovery codes and TOTP secrets
  are never written to the audit payload.

```powershell
# expire old rows: expired refresh tokens, stale revoked sessions, expired JTIs
python -m src.admin purge-auth-tokens --dry-run --json
python -m src.admin purge-auth-tokens --retention-days 14

# keep worker run history bounded (default WORKER_RUN_RETENTION_DAYS=90)
python -m src.admin purge-worker-runs --dry-run --json
python -m src.admin purge-worker-runs --retention-days 30
```

The matching route retrieves candidates directly from `catalog_articles` using
pgvector cosine distance. The workflow route runs the LangGraph state machine;
it returns `pending_approval` until a signed offer is supplied, then
`approved`. Uploads are ClamAV-scanned (INSTREAM) before parsing and fail closed
if the scanner is unavailable; every scan outcome is written to the hash-chained
audit log. Raw uploads are stored in MinIO, while tenders and positions are
persisted in PostgreSQL through `TenderRepository`.

Approving an offer with an `invoice` block generates both XRechnung XML and
ZUGFeRD PDF and stores them under `offers/{offer_number}/` in MinIO. The invoice
row receives a transactionally allocated `INV-YYYY-XXXX` number, line-level VAT
rates, persisted VAT splits and payment/credit status. The download endpoint
serves `format=xrechnung|zugferd`. If ERPNext credentials are configured,
approval persists the offer and enqueues a durable `quotation_sync_jobs` row;
the background worker creates (or returns) the matching ERPNext Quotation
asynchronously, then records its name on the offer and audits
`ERP_QUOTATION_CREATED`. The approval response reports
`erpnext.status = "queued"` and the job id.

Approval is now idempotent by `offer_number`: the approved state is persisted
before invoice/ERP side effects, retries return the same offer and artifacts,
and reusing an offer number with a different signature/payload returns `409`.
Workflow runs persist their generated drafts as well, so the pending offer can
be resumed and approved after a worker restart. The optional `owner` field in
the approval payload assigns the sales owner (default: the signed offer's
owner, then the authenticated approver).
`GET /offers` and `GET /offers/{id}` expose durable offers; sales users are
limited to their own `owner`, while viewers and admins can read all. LangGraph
checkpoints are stored in PostgreSQL (`workflow_checkpoint*`) with the workflow
thread key `tender:<id>:<offer_number>`, so a worker restart can resume the
state machine.

#### Billing, credit notes and GoBD events

- `GET /invoices` pages and filters issued invoices; `GET /invoices/{id}` returns
  the invoice with its lifecycle events and an `event_chain_valid` flag. Sales
  users only see invoices they own; viewers and admins see everything.
- `POST /invoices/{id}/payments` records a payment against the invoice. The
  invoice row is locked with `SELECT … FOR UPDATE`, the amount is validated
  against the outstanding balance, and the status moves to `PARTIALLY_PAID` or
  `PAID` in the same transaction.
- `POST /invoices/{id}/credits` issues a credit note with its own gapless
  `GS-YYYY-XXXX` sequence (a separate row-locked yearly counter, not the invoice
  `INV-` series) and applies it to the invoice: the credited amount is allocated
  across the invoice VAT buckets and the status moves to `PARTIALLY_CREDITED` or
  `CREDITED`. `GET /invoices/{id}/credit-notes` lists the issued notes, and each
  note has generated ZUGFeRD/XRechnung documents with an `InvoiceTypeCode`/
  `CreditNoteTypeCode` of `381` and a preceding-invoice reference.
- `POST /invoices/{id}/cancel` cancels an unpaid, uncredited invoice and appends
  a `CANCELLED` event with the operator reason. `POST /invoices/{id}/email`
  sends the invoice PDF and XML through SMTP to the buyer and appends an
  `EMAIL_SENT` event only after successful delivery.
- Every issuance, payment, credit, status change and cancellation appends a row
  to `invoice_events`. Rows carry a sequence number, event type, actor, amount,
  reference and payload, and are chained with SHA-256 over canonical JSON
  (`prev_hash` → `entry_hash`), mirroring the `audit_logs` design. PostgreSQL
  triggers reject `UPDATE`, `DELETE` and `TRUNCATE`, so the log is append-only
  and GoBD-compliant; `GET /invoices/{id}` re-verifies the chain on read.
- Freight and pallet costs are deterministic surcharges: a flat net freight fee
  per offer plus a per-pallet fee multiplied by the operator-supplied pallet
  count. `PricingService.price_offer` includes them in the net, VAT and gross
  totals, and the workflow represents them as zero-margin `FREIGHT`/`PALLET`
  lines so they flow into the offer, invoice line items and VAT breakdown.
- The dashboard renders that contract directly: the invoices table opens a
  detail sheet with the server totals, VAT split, paid/credited/outstanding
  amounts, e-invoice downloads and the `GS-` credit-note history. The event
  timeline shows actor, timestamp, sequence, amount, reference and the
  `prev_hash`/`entry_hash` pair, with a verified/broken chain badge. Admins issue
  partial or full credits from the sheet through a validated amount/reason
  dialog; the cache updates in place, so the invoice status and credited total
  change without a page reload.

#### ERPNext and n8n integration

- `ERPNextClient` synchronizes Items by `item_code` and Suppliers by
  `supplier_name`; quotations are looked up by the deterministic
  `Yasmina <offer-number> | <customer>` title before creation. Transient HTTP
  429/5xx responses are retried with exponential backoff.
- Approval writes one `quotation_sync_jobs` row per offer (unique `offer_id`), so
  a slow or unavailable ERPNext never blocks the HTTP request. The worker claims
  jobs with `FOR UPDATE SKIP LOCKED`, retries with exponential backoff
  (`QUOTATION_SYNC_BACKOFF_SECONDS`, capped at one hour, max
  `QUOTATION_SYNC_MAX_ATTEMPTS`), updates the offer only after success, and records
  `ERP_QUOTATION_CREATED` in the audit chain. Re-approval returns the existing job.
- `POST /integrations/rfq/dispatch` requires an `Idempotency-Key` header. The
  key, request hash and cached response are persisted in
  `integration_idempotency`, so a replay returns the original result without
  sending a second webhook. A crashed dispatch leaves a `pending` row; the next
  matching request reclaims it after `N8N_DISPATCH_PENDING_TTL_SECONDS` (default
  900), and `python -m src.admin reclaim-dispatch-reservations` performs the same
  cleanup for scheduled operations.
- `POST /integrations/n8n/supplier-quotes` is called by n8n (no JWT). Every
  request must carry `X-Yasmina-Timestamp`, `X-Yasmina-Signature:
  sha256=HMAC_SHA256(secret, "<timestamp>." + raw_body)` and an
  `Idempotency-Key`. Signatures outside `N8N_CALLBACK_MAX_AGE_SECONDS` are
  rejected, and quote ingestion is transactional with the idempotency row.

```powershell
$body = '{"tender_id":"...","suppliers":[{"name":"Hygiene Gross GmbH","email":"sales@example.com"}]}'
Invoke-RestMethod -Method Post `
  -Uri http://127.0.0.1:8000/api/v1/integrations/rfq/dispatch `
  -Headers @{ Authorization = "Bearer $token"; "Idempotency-Key" = "rfq-2026-0001" } `
  -ContentType "application/json" -Body $body
```

### Procurement execution API

Accepting a supplier quote (`POST /supplier-quotes/{id}/accept`) flips the quote
to `ACCEPTED`, stamps every line as accepted and makes it available to
`GET /procurement/accepted-quotes`. `POST /procurement/purchase-orders` then
snapshots the supplier, quote lines, tender and — when exactly one approved
customer offer exists for the tender — that offer, into a draft PO. The PO number
is stable (`PO-YYYY-XXXXXXXX`) and duplicate POs for the same quote are rejected.

The PO state machine is enforced server-side: `DRAFT → SENT → CONFIRMED →
DELIVERED`, with cancellation allowed from DRAFT/SENT/CONFIRMED. Delivery stamps
`delivered_at` and fills each line's `received_quantity`. Supplier invoices are
matched in the same transaction against PO line quantities (`0.0001` tolerance),
unit prices (`0.0001`), line totals (`0.01`), header totals (`0.01`) and the PO
expected delivery date. Deviations persist as `EXCEPTION` with stable codes
(`QUANTITY_MISMATCH`, `PRICE_MISMATCH`, `LINE_TOTAL_MISMATCH`,
`TOTAL_MISMATCH`, `DELIVERY_LATE`, `UNKNOWN_PO_LINE`, `DUPLICATE_PO_LINE`) and
surface in the Procurement exception queue.

`GET /procurement/margins` compares the approved offer's quoted cost/margin with
non-rejected supplier invoices booked against its POs. Actual margin, absolute
and rate variance, invoice coverage, and exception counts are returned as
decimal strings; the UI shows "Awaiting invoice" until the first invoice exists.

### Reporting, GoBD audit and dunning

`GET /reporting/summary` runs grouped aggregate queries for offer-stage pipeline,
win/loss counts and values, tender/offer conversion and invoice totals; pure sales
users are owner-scoped. `GET /reporting/margins` returns quoted margin by
customer, supplier (through the supplier-quote chain) and tender.
`GET /reporting/aging` buckets issued invoices by due date and returns paid,
outstanding and overdue totals. The Reporting page renders these as accessible
CSS bars/donut plus text/table-equivalent labels.

`GET /audit/logs` is admin-only and exposes the entire `audit_logs` chain with
event-type, actor, entity, payload search and date filters. `GET
/audit/logs/export?format=csv|xlsx` streams the filtered chain. CSV is generated
in batches with formula-injection neutralisation; XLSX is written to a spooled
ZIP/XML workbook and streamed in chunks without an extra spreadsheet dependency.
Exports append `SYSTEM_AUDIT_EXPORTED` to the chain.

The daily scheduler marks invoices overdue, then runs the dunning ladder.
Reminder 1 fires after `DUNNING_REMINDER_1_DAYS` (default 3) and reminder 2 after
`DUNNING_REMINDER_2_DAYS` (default 14). SMTP delivery records `dunning_level`,
`dunning_last_sent_at` and an `EMAIL_SENT` invoice event with `kind=dunning`;
manual runs use `python -m src.worker dunning [--dry-run] [--json]`. The header
notification bell polls `/ops/notifications` for procurement exceptions, ClamAV
quarantines, dead-letter/outbox failures and overdue invoices.

### Market intelligence and awarded contractors

`python -m src.worker award-sync [--year YYYY] [--keyword TEXT] [--json]` ingests
TED contract-award notices (`can-standard`, `can-social`, `can-tran`) for the
rolling five-year window (`MARKET_INTELLIGENCE_SYNC_YEARS`), filtered by the
configured cleaning, hygiene, medical, textile, facility and general-supply CPV
prefixes (`9091*`, `3376*`, …) plus an optional keyword. Awards upsert on
`(source_portal, source_notice_id)` in bounded batches, so an explicit year is
an additive backfill that never deletes or duplicates earlier rows. The sync
returns per-year availability/skip diagnostics and warnings; TED exposes winners
only for modern eForms, so legacy 2022/2023 notices without searchable winner
data are reported as skipped instead of being stored incorrectly. Migration
`0029` owns `awarded_contracts` and `suppliers.relationship_type`.

`GET /market-intelligence/winners` and `/analytics` return awarded-tender KPIs,
unique winners, disclosed net volume, count/value market shares, deterministic
`small|medium|large` tiers (large: ≥5 wins or ≥€1m or ≥3 Bundesländer; medium:
≥2 wins or ≥€150k), Bundesland/year breakdowns, top authorities and a ranked
winner list. `GET /market-intelligence/awards` backs the tender-level view with
date/value/winner/state/title sorting. The Market Winners page exposes the KPI
strip, Bundesland distribution, year/Bundesland/size/search filters, award sync
controls, both views, a winner profile drawer and promotion/outreach actions.
Promotion creates or links a supplier with
`subcontracting_partner|supplier|competitor` and links the winner's awards.
Outreach drafts are generated deterministically in German (or German + English),
saved as `draft`/`pending_review`, optionally copied to Zoho Drafts, and never
sent automatically: `…/draft-outreach/send` requires an explicit operator
confirmation. Audit events are `AWARD_NOTICES_SYNCED`,
`WINNER_PROMOTED_TO_SUPPLIER`, `OUTREACH_DRAFT_CREATED` and
`OUTREACH_DRAFT_SENT`. See `docs/ASSUMPTIONS.md` for normalization, geography and
tiering decisions.

### Full-dataset exports

The Market Winners, Suppliers, Customers and Tenders action bars expose **Export
Excel (.xlsx)** and **Export PDF**. The server exports every row matching the
active filters, not just the current page: Market Winners streams the filtered
winner summary plus all awarded contracts, and the three master-data/tender
screens export their complete filtered directories. XLSX files use clean headers,
German/EUR number and date formats, auto-sized columns, metadata (title,
generation time, total count, filters) and guard text cells against formula
injection. PDFs are landscape multi-page reports with repeated table headers.
Responses carry a timestamped `Content-Disposition`, the correct media type and
`X-Content-Type-Options: nosniff`, and every generation appends
`SYSTEM_EXPORT_GENERATED` to the GoBD audit chain.

### Catalogue override API

Operators no longer need the CLI to pin catalogue values. Both routes require
`admin`:

- `GET /api/v1/admin/catalog/overrides?supplier=Bayer&article_number=ART-100`
  lists articles with non-empty `manual_overrides` and paginates the result.
- `POST /api/v1/admin/catalog/overrides` accepts
  `{supplier_name, article_number, fields, mode}` where `mode` is `add`,
  `replace` or `clear`. Fields are validated against the mergeable catalogue
  columns; clearing without `fields` removes all pins for that article.

### Portal scrapers (config-driven engine catalogue)

`src/scrapers/` no longer needs one class per portal. `config/portals.yaml`
contains the verified nationwide catalogue (16 state gateways plus Bund and TED),
each selecting one of the underlying portal engines. The audited city, university,
ministry and commercial research backlog lives in `config/portals.legacy.yaml` and
is **not** loaded by the application:

| Engine | Used for | Behaviour |
|---|---|---|
| `cosinex` | Many state, city and utility portals | project tables and detail-page enrichment |
| `netserver` | Vergabe@Net state portals (BW, Bremen, MV, Sachsen, Saarland) | `publicationDetail` rows, synthetic `PublicationControllerServlet` detail URLs |
| `thueringen` | Thuringia Liferay eVergabe table | publication/date/title/deadline columns |
| `sh` | e-vergabe.Schleswig-Holstein TYPO3 form | POSTs product search terms and parses `data-table__row` cards |
| `rib` | RIB iTWO portals, including Bavaria | follows the publication iframe |
| `standard` / `xvergabe` / `dtvp` | Federal, municipal and XVergabe/DTVP portals | standard HTML notice cards and attachments |

A target entry looks like this:

```yaml
portals:
  - id: nrw
    name: Vergabemarktplatz Nordrhein-Westfalen
    start_url: https://www.evergabe.nrw.de/VMPCenter/company/welcome.do
    engine: cosinex
    portal_code: NW
    region: Nordrhein-Westfalen
    enabled: true
    api:                       # optional; preferred over HTML when present
      type: xvergabe
      url: https://example.test/xvergabe.xml
      format: xml
      fallback_to_html: true
```

When `api.query` is present the adapter sends it as a JSON `POST` (rather than
`GET`) and requests subsequent pages until `max_pages`. The optional `mapping`
block maps the feed's field names onto the normalized tender fields. The federal
`bund` target uses the official Bekanntmachungsservice search API this way:

```yaml
api:
  type: feed
  url: https://oeffentlichevergabe.de/bkmk/searches
  format: json
  fallback_to_html: false
  mapping:
    items: elements
    id: noticeIdentifier
    title: noticeTitle.0.value
    client: buyers.0.name
    deadline: deadlineReceiptTenders
    cpv: mainCpvCode
    publication_date: publicationDate
  query:
    SELECT: ALL
    FROM: lots
    PAGE: {number: 0, size: 100}
```

`ted` uses the keyless TED v3 search API with contract notices for German buyers
(`buyer-country=DEU AND notice-type=cn-standard`) and the same CPV families. The
`TEDApiScraper` pages through the API's `page` cursor and maps multilingual
`notice-title` / `buyer-name` objects.

### Current state coverage

The catalogue contains all sixteen German state procurement gateways plus the
federal and EU sources. Fifteen are enabled and live-tested:

| Source | Status |
|---|---|
| `bund` | official Bekanntmachungsservice search API — working |
| `ted` | official TED v3 search API, German supply notices — working |
| `bremen` | Vergabe@Net `NetServer` — delivered matching tenders |
| `hamburg` | public supplier-portal JSON API — delivered matching tenders |
| `thueringen` | Liferay publication table — delivered a matching notice |
| `berlin` | official announcements RSS feed — working |
| `bw`, `mv`, `sachsen`, `saarland` | Vergabe@Net `NetServer` — enabled |
| `nrw`, `niedersachsen`, `rlp` | Cosinex project tables — enabled |
| `bayern` | RIB publication iframe — enabled |
| `sh` | TYPO3 `NcEvergabe` search form — enabled |
| `hessen` | disabled: `robots.txt` disallows the search endpoint; use an official export |
| `brandenburg` | disabled: `robots.txt` disallows the whole portal |
| `sachsen-anhalt` | disabled: results are rendered by a session-bound browser UI; needs a browser/API adapter |

The 102 stale city, university, ministry and commercial targets were moved to
`config/portals.legacy.yaml`. They are kept as a research backlog only; most were
checked and are dead, duplicated by a state gateway, or barred by `robots.txt`, so
they are **not** treated as live coverage.

Run the read-only coverage audit against every enabled source:

```bash
python scripts/audit_portals.py
python scripts/audit_portals.py --all --output var/all-portals.json
python scripts/audit_portals.py --fail-on-zero
```

The audit uses the same API/HTML discovery path as the worker but disables raw
archival, attachment harvesting and detail enrichment. It writes a machine-readable
report with per-source `ok` / `zero_results` / `error`, found tender count, pages
and notes. A source is not considered live merely because its YAML entry exists.
The current source-by-source status is recorded in
`docs/PORTAL_COVERAGE.md`.

Discovery guardrails are shared by every engine:

- `robots.txt` is fetched and cached per origin/User-Agent; 401/403/429/5xx
  fail closed, while a normal 4xx (including the portals' 404 robots.txt)
  means no restrictions.
- Requests are spaced **per HTTP domain** using a Redis-backed atomic limiter
  (`SCRAPER_REQUEST_DELAY_SECONDS`, raised to the robots `Crawl-delay`). Different
  domains can be scraped concurrently, while every replica shares the spacing.
- A rotating User-Agent pool is used; every raw response is archived to MinIO
  under `scrapers/<portal>/<date>/<sha256>.html` before parsing.
- Listings are matched by the CPV families for hygiene paper (`3376`, `3377`),
  cleaning/polishing products (`3981`, `3982`, `3983`), refuse sacks (`1964`),
  disposable/surgical gloves (`184243`, `331414`), household cleaning tools
  (`392243`), cleaning cloths (`395258`) and plastic products (`1952`). German
  national portals often omit CPV codes, so a product-keyword fallback
  (`Reinigungsmittel`, `Hygienepapier`, `Handschuhe`, `Müllsäcke`, …) keeps those
  notices instead of silently dropping them. The matched keywords are stored in
  `tender.metadata.matched_keywords`.
- `NetServer` portals search a configurable `metadata.search_terms` list and merge
  the result sets; this is required because their plain listings contain mostly
  construction notices.
- Detail pages are harvested for GAEB/PDF/ZIP attachments
  (`SCRAPER_HARVEST_ATTACHMENTS`, on by default). Each file is downloaded with
  the same robots/rate-limit/User-Agent guardrails, capped at
  `SCRAPER_MAX_ATTACHMENTS` files of `SCRAPER_MAX_ATTACHMENT_MB` MiB, and
  archived to MinIO under
  `scrapers/<portal>/attachments/<sha256>.<ext>`.
- Every PDF/GAEB attachment is streamed through ClamAV **before** Docling or
  pyGAEB sees it. A positive result discards the bytes, moves the
  `TenderIngestionJob` to terminal `failed` with a `SECURITY:` error, and appends
  a hash-chained `SYSTEM_SECURITY_ALERT` (filename, object key, signature, job,
  portal) to `audit_logs`. A scanner outage fails closed and retries the job.
- If a target has an `api` block, the worker tries the JSON/XML feed first
  (TED, XVergabe/DTVP or a portal's open-data export) and falls back to the
  selected HTML engine only when the feed fails and `fallback_to_html` is true.
- `PortalIngestionBridge` persists mapped metadata through `TenderRepository`.
  A tender is skipped when its `tender_number` exists **or** its cross-portal
  fingerprint (`tenders.dedup_hash`) matches an existing row. With the outbox
  enabled it commits the tender and one `TenderIngestionJob` in a single
  transaction instead of calling the pipeline inline.

```python
from src.scrapers import PortalIngestionBridge, build_engine_scraper, load_portal_targets

target = next(item for item in load_portal_targets() if item.id == "bayern")
scraper = build_engine_scraper(target, settings, storage)
bridge = PortalIngestionBridge(repository, pipeline=pipeline, audit=audit)
report, results = await bridge.ingest_scraper(scraper, max_pages=2)
```

Cross-portal deduplication hashes the normalized title, client and submission
date. `tenders.dedup_hash` has a unique constraint; an existing row from
`vergabe.muenchen.de` therefore suppresses the same notice arriving from DTVP or
TED under a different portal id. Historical duplicates are left with a null hash
by the migration and the first row remains canonical.

#### Durable ingestion outbox

Attachment metadata, MinIO object keys and the tender row are written
transactionally; the worker owns the expensive DeepSeek triage and Docling
parsing that follows:

- `tender_ingestion_jobs` has one row per `tender_id` (`unique`), with an
  attempt counter, `available_at` backoff, `locked_at`/`locked_by` leases and a
  `last_error` column. Statuses are `pending`, `processing`, `completed`,
  `skipped` and `failed`.
- `TenderIngestionJobRepository.claim_pending()` uses
  `SELECT ... FOR UPDATE SKIP LOCKED`, so several workers can drain the queue
  without double-processing. A `processing` row whose lease is older than 900
  seconds is reclaimed after a crash.
- `TenderIngestionProcessor` downloads the archived PDF/GAEB bytes, runs the
  default PDF parser (`Docling`) or GAEB parser, deduplicates positions, runs
  DeepSeek triage plus spec enrichment and replaces the tender's line items.
  Transient failures retry with exponential backoff up to `max_attempts`;
  documents with no extractable positions finish as `skipped`.
- `scraper_states` stores a per-portal watermark: `last_scraped_at` is written
  when a run starts and `last_success_at` when it completes. The next run passes
  that timestamp as `since`, so listings are only re-fetched from the watermark
  onward while rate limits still apply.

#### Daily scrape worker

`yasmina-worker` (or `python -m src.worker`) runs the configured targets once or on
a five-field cron schedule in `APP_TIMEZONE`, then drains the ingestion outbox:

```powershell
# one immediate run for a verified target (or --portal all)
python -m src.worker scrape --portal bayern --max-pages 2

# long-running daily scheduler (default SCRAPER_SCHEDULE_CRON=0 2 * * *)
# each scheduled run first marks past-due invoices OVERDUE, then scrapes/processes
python -m src.worker schedule --portal all

# run only the overdue transition now (also available to cron/operations)
python -m src.worker overdue --json

# pilot the disabled catalogue entries once (does not affect the scheduler)
python -m src.worker scrape --portal all --include-unverified --max-pages 1

# drain queued ingestion jobs once or continuously
python -m src.worker process --limit 20
python -m src.worker process --interval 30
```

#### Port pilot probe (read-only)

Before enabling a catalogue entry, dry-run its engine without touching any
system of record:

```powershell
# first listing page, human-readable report
python -m src.worker probe --portal nrw

# machine-readable report for piping (JSON on stdout, logs on stderr)
python -m src.worker probe --portal nrw --max-pages 2 --json
```

The probe fetches `robots.txt`, the listing and (when selectors need them)
detail pages through the configured engine with archival and attachment
harvesting forced off and a storage stub that raises on any write. It never
opens a database session, never writes MinIO and never enqueues ingestion or
outbox jobs. It accepts disabled entries (`enabled: false`), which is what makes
the remaining disabled state targets safe to test.

The report distinguishes **notices discovered** (listing cards recognised) from
**notices parsed** (cards that produced a complete tender) and lists extraction
issues by code (`missing_deadline`, `missing_title`, `missing_client`,
`missing_cpv`, `missing_publication_date`, `detail_failed`, `no_cards`). When
the engine succeeds but parses zero notices, the report prints an explicit
**Zero-Result Warning** pointing at a dead `start_url`, an API-first change or a
modified layout. Exit codes: `0` parsed at least one notice, `2` zero results or
a configuration error, `1` an unexpected fetch/engine failure.

The scheduler is dependency-free and logs job failures without terminating.
Network discovery runs in batches of `SCRAPER_MAX_CONCURRENT_PORTALS` (default 6)
across different domains; persistence and outbox writes remain sequential. Each
scheduled scrape is followed by one `process_jobs_once()` pass and one
`process_quotation_sync_jobs_once()` pass, so discovery, document parsing and
ERPNext quotation syncing all advance from a single cron entry. A failed portal
does not block the remaining targets or the ingestion pass.

#### Production hardening and observability

- **Distributed portal locks:** every worker opens a dedicated connection and
  takes `pg_try_advisory_lock(<stable portal key>)` before scraping a portal. A
  second worker gets `False`, records the portal as `skipped` and moves on; the
  lock is released in `finally` (and by PostgreSQL if the connection dies).
- **Per-domain locks and spacing:** Redis locks
  (`yasmina:scrape:domain-lock:*`) prevent two replicas from hammering one
  domain at once, while an atomic Redis spacing script
  (`yasmina:scrape:domain:*`) enforces the robots/configured delay per domain.
  Different domains still scrape concurrently. Without `REDIS_URL`, both
  mechanisms fall back to process-local implementations for development.
- **Graceful shutdown:** SIGINT/SIGTERM set a cooperative stop event. The
  current scrape portal and current DeepSeek/Docling job finish, their locks are
  released, unstarted claims return to `pending`, and the process exits without
  cancelling an in-flight API call.
- **Run history:** `worker_runs` records `run_type`, portal/resource, status,
  start/finish times, duration, processed items, error counts and details for
  each scrape and each ingestion batch. `GET /healthz/worker` returns the latest
  run per type, status counts, outbox queue counts and the ten most recent runs;
  it returns 503 only when the metrics query itself fails. The admin-only
  `/healthz/worker_runs` alias and `/ops/worker-runs` expose the same paginated
  run list with type/status filters. Retention defaults to
  `WORKER_RUN_RETENTION_DAYS=90`; `purge-worker-runs` prunes old rows.
- **Manual operations:** admins can launch a detached scrape or ingestion worker
  from the Workers & Ingestion console (or `POST /ops/worker-runs/{scrape,ingestion}`)
  and reset stale `processing` jobs with `POST /ops/ingestion/release-stale`.
  Every trigger creates a durable `worker_commands` row (`queued` → `running` →
  `succeeded`/`failed`) with PID/timestamps; a partial unique index prevents
  duplicate active commands of the same type, and admin cancellation marks the
  row `cancelled` and sends SIGTERM to the process. Portal/domain advisory locks
  still prevent overlapping runs; every action is audited. The daily scheduler
  also runs worker-run retention before overdue maintenance.
- **Telegram alerts:** set `TELEGRAM_BOT_TOKEN` and
  `TELEGRAM_APPROVAL_CHAT_ID` to receive alerts after a scheduled scrape
  exception or when an ingestion job exhausts `max_attempts` and reaches the
  dead-letter `failed` state. Delivery is best-effort and never breaks the
  worker.

### 8. Run tests

```powershell
python -m pytest -q
```

The current 394 tests pass (plus twenty-nine optional tests — twenty-six live
PostgreSQL/Redis tests, two MinIO/ClamAV smoke tests and the DeepSeek eval — that are
skipped unless their environment variables are set) and cover normalizers, settings, strict schemas,
ORM metadata, pgvector/HNSW configuration, GAEB parsing/validation, PDF table
extraction, pricing, unit conversion, hybrid matching, LangGraph
triage/enrichment and checkpointing, Ed25519 approval, offer
persistence/idempotency, gapless invoice and credit-note numbering, multi-rate
VAT, KoSIT Schematron validation, embedded-font PDF/A-3 invoices, the
append-only invoice event chain, billing/payment/credit API routes, Argon2id
users, RFC 6238 TOTP vectors, MFA enrolment/login challenges, password reset
tokens and token retention, refresh-token rotation/reuse detection, JWT
blocklisting, four-eyes
approval, tender/offer ownership, rate limiting, catalogue CSV/JSON seeding,
merge-safe re-imports, manual-override protection, batched embedding retries,
catalogue reindexing, extraction evals, durable ingestion outbox
claiming/retry,
attachment harvesting and watermarking, advisory locking, signal-driven
shutdown, worker run metrics, Telegram delivery, ClamAV scanning and audit
chaining, MinIO object flows, ERPNext retries/payload mapping, n8n HMAC
callbacks and idempotency, portal robots/rate/UA/artifact handling,
CPV-filtered HTML extraction, cron scheduling, FastAPI business routes, RBAC,
tender persistence, e-invoicing, JSON logging, Prometheus metrics, encrypted
backups and offline migration rendering.

```powershell
# optional live PostgreSQL/Redis offer/checkpoint, outbox/lock, invoice, identity,
# catalogue, billing, account-lifecycle and distributed rate-limit tests
$env:YASMINA_TEST_DATABASE_URL = "postgresql+asyncpg://yasmina:yasmina@localhost:5432/yasmina"
$env:YASMINA_TEST_REDIS_URL = "redis://127.0.0.1:6379/15"
python -m pytest -q tests/integration/test_offer_workflow_db.py tests/integration/test_ingestion_outbox_db.py tests/integration/test_invoices_db.py tests/integration/test_identity_db.py tests/integration/test_catalog_seed_db.py tests/integration/test_billing_db.py tests/integration/test_account_lifecycle_db.py tests/integration/test_rate_limit_redis.py
# with local MinIO/ClamAV:
$env:YASMINA_TEST_SERVICES = "1"
python -m pytest -q tests/integration/test_services_smoke.py
```

### Parsing, pricing and matching

```python
from decimal import Decimal

from src.parsers.gaeb_parser import parse_gaeb, write_x84
from src.services.pricing_service import PricingService
from src.services.matching_service import HybridMatchingService

parsed = parse_gaeb("tender.x83")
pricing = PricingService().price_offer(
    quote.lines,
    margin_rate=Decimal("0.15"),
    freight_flat_net=Decimal("25.00"),
    pallet_unit_net=Decimal("12.50"),
    pallet_count=2,
)
matches = HybridMatchingService().rank(tender_item, catalog_candidates)
```

GAEB validation supports optional XSD schemas (point `xsd_dir` at the official
GAEB 2021-05 schemas) and always runs deterministic penny reconciliation. The
X84 writer requires an approved offer plus an `ApprovalService` that verifies
the Ed25519 signature.

### Live AI, Docling and unit conversion

- `DEEPSEEK_ENABLED=true` plus `DEEPSEEK_API_KEY` activates the real
  OpenAI-compatible DeepSeek client in `build_agent_context()`; there is no mock
  in the production path. The LangGraph workflow calls `triage_tender()` before
  enrichment and uses `extract_item_specs()` for missing item attributes.
  Triaged-irrelevant tenders stop with `triage_rejected`; LLM/network failures
  add a warning and fall back to deterministic processing.
- PDF uploads call `parse_pdf()` without an injected converter, so the real
  Docling `DocumentConverter` is used when the `parsing` extra is installed.
- `UnitConverter` converts mismatched supplier/tender units using auditable
  packaging factors from `SupplierQuoteLine.pack_size` or attributes such as
  `units_per_carton`, `packs_per_carton` and `meters_per_roll`. It rewrites
  prices, tiers, MOQ and quantities before deterministic pricing; missing
  factors raise an explicit conversion error instead of guessing.

```python
from decimal import Decimal

from src.models.enums import UnitOfMeasure
from src.services.pricing_service import PricingService
from src.services.unit_converter import UnitConverter

converted = UnitConverter().convert_line(quote_line, UnitOfMeasure.STUECK)
priced = PricingService().price_line(converted, quantity=Decimal("5000"))
```

### Catalogue seeding, merging and reindexing

```powershell
# CSV: article_number, description, supplier, material, color, glove_size, unit,
# unit_price_net, pack_size, attributes (JSON)
python -m src.admin seed-catalog --file catalog.csv
python -m src.admin seed-catalog --file catalog.json --embedding-provider local
python -m src.admin seed-catalog --file catalog.csv --dry-run
# let the file win over pinned manual overrides
python -m src.admin seed-catalog --file catalog.csv --ignore-manual-overrides

# recompute pgvector embeddings in place (after a model upgrade)
python -m src.admin reindex-catalog --dry-run --json
python -m src.admin reindex-catalog --batch-size 64
python -m src.admin reindex-catalog --only-missing
```

The CLI (`yasmina-admin seed-catalog`) validates each row, maps German material /
colour / size / unit text through the normalizers, generates embeddings and
upserts `catalog_articles` by `(supplier, article_number)`.

- **Merge, don't clobber.** Re-importing a supplier file updates prices and specs
  but never clears fields the file omits. Rows can pin fields via
  `catalog_articles.manual_overrides` (for example `["description",
  "unit_price_net"]`); those fields survive imports until
  `--ignore-manual-overrides` is used, which writes the file values and clears
  the pins it repaired. Unknown attribute keys are merged, not replaced.
- **Duplicates collapse.** Repeated `(supplier, article_number)` rows inside one
  file are reduced to the last occurrence and reported as `duplicates`; the
  database unique constraint still guarantees a single row per pair.
- **Batched, retrying embeddings.** Imports embed in
  `EMBEDDING_BATCH_SIZE` batches with exponential backoff for HTTP 429/5xx
  responses (`EMBEDDING_MAX_RETRIES`, `EMBEDDING_RETRY_BACKOFF_SECONDS`), honour
  `Retry-After`, and print per-batch progress (`created`/`updated`/`duplicates`
  plus batch and retry counts in `--json` output).
- **Safe reindex.** `reindex-catalog` pages through existing rows by primary key,
  recomputes the embedding text and updates `embedding`/`embedding_model` in
  place — no rows are deleted, batches commit independently, and an interrupted
  run can simply be restarted. `--only-missing` backfills NULL embeddings,
  `--respect-overrides` skips rows whose embedding is manually pinned, and each
  run appends `SYSTEM_CATALOG_REINDEXED` to the audit log.
- `auto` uses an OpenAI-compatible embeddings endpoint when
  `EMBEDDING_API_KEY` or `DEEPSEEK_API_KEY` is configured, otherwise hashing
  vectors are refused unless `--allow-hash-embeddings` is explicit.
- `--embedding-provider local` uses sentence-transformers / BGE-M3 (install the
  `catalogue` extra).
- `--embedding-provider hashing` is deterministic and intended for offline tests
  and CI only; it is not a semantic model.
- `--dry-run` validates rows (and reports duplicate counts/batch estimates)
  without calling an embedding endpoint or writing the database.

### AI extraction evals

`tests/evals/golden/extraction_cases.json` holds 19 German tender snippets across
paper towels, nitrile/latex gloves and garbage bags with expected material,
colour, glove-size and pack-size values. The offline integrity test always runs
and asserts the three product categories stay covered; when `DEEPSEEK_API_KEY`
is set, the eval calls the live client and fails if field accuracy drops below
the 85 % baseline:

```powershell
$env:DEEPSEEK_API_KEY = "..."
python -m pytest -q tests/evals/test_extraction_eval.py -s
```

### E-invoicing (ZUGFeRD / XRechnung)

```python
from datetime import date
from decimal import Decimal

from src.generators import Invoice, InvoiceLine, InvoiceParty
from src.generators import XRechnungGenerator, ZUGFeRDGenerator

invoice = Invoice(
    invoice_number="INV-2026-0001",
    issue_date=date(2026, 1, 15),
    due_date=date(2026, 2, 14),
    seller=seller,
    buyer=buyer,
    buyer_reference="991-03730-19",  # Leitweg-ID
    lines=[line],
    total_net=Decimal("100.00"),
    total_vat=Decimal("19.00"),
    total_gross=Decimal("119.00"),
)

XRechnungGenerator().generate(invoice, "invoice.xml")
ZUGFeRDGenerator().generate(invoice, "invoice.pdf")
```

- XRechnung 3.0 is emitted as UBL 2.1 with the XRechnung customization ID and
  validated against **both** the official EN16931 rules and the KoSIT
  XRechnung 3.0.2 CIUS Schematron (vendored under
  `src/generators/schematron/kosit/`). Validation runs locally through Saxon-HE;
  fatal/error findings abort generation instead of producing a merely
  XSD-valid document.
- Leitweg-ID validation enforces 5–46 characters, segment structure and the
  MOD-97-10 check number.
- Invoice numbers are allocated by `InvoiceRepository` from a row-locked yearly
  counter in the same transaction as the invoice insert. A failed insert rolls
  the counter back, so `INV-YYYY-0001`, `0002`, … remain gapless. The counter
  refuses to exceed `9999`.
- `invoices` stores the seller/buyer address blocks, line items, multi-rate VAT
  splits (19 %, 7 %, 0 %), `paid_amount`, `credited_amount`, credit-note number
  and status (`ISSUED`, `PARTIALLY_PAID`, `PAID`, `OVERDUE`,
  `PARTIALLY_CREDITED`, `CREDITED`, `CANCELLED`).
- Credit notes are issued by `CreditNoteRepository` from their own gapless
  `GS-YYYY-XXXX` counter. A credit note stores its reason, net/VAT/gross totals
  and per-rate VAT allocation, and is applied to the invoice in the same
  transaction.
- ZUGFeRD/Factur-X embeds valid EN 16931 CII XML in a dynamically rendered
  branded PDF/A-3 carrier. The layout uses BayerClean, Reithmayrstraße 52,
  93055 Regensburg, an address block, line table, VAT split and totals.
  `pdf_template.py` draws with ReportLab and embeds the DejaVu Sans/Bold TrueType
  faces from `src/generators/fonts/`, so no Base-14 font is referenced; pypdf
  then adds `/Lang`, `/MarkInfo`, an sRGB output intent, PDF/A-3 XMP
  identification and trailer file identifiers. Pass `base_pdf=` to supply an
  externally certified PDF/A-3 carrier instead.
- The CII XML is XSD-validated by the `factur-x` package; the UBL invoice is
  checked against UBL 2.1 plus KoSIT Schematron in the test suite.
- `saxonche` is required for production XRechnung validation and is part of the
  `e-invoicing` extra. `XRechnungGenerator.build(validate_schematron=False)` is
  available only for controlled offline diagnostics.

### Agent workflow and HITL approval

```python
from src.agents.graph import build_agent_graph
from src.agents.state import AgentContext, OfferRequest, initial_state
from src.services.approval_service import ApprovalService

context = AgentContext(
    approval=ApprovalService(settings.ed25519_approval_public_key),
    llm=deepseek_client,  # optional; None disables LLM enrichment
)
graph = build_agent_graph(context)
result = graph.invoke(
    initial_state(
        tender=tender,
        supplier_quotes=quotes,
        catalog=candidates,
        request=OfferRequest(customer_name="Stadt Muster", offer_number="AN-2026-1", valid_until=deadline),
    )
)
```

The graph enriches missing specs with DeepSeek, matches the catalogue, prices
deterministically, and stops at `pending_approval` with an unsigned
`CustomerOffer`. `POST /api/v1/approvals/approve` signs the canonical payload
server-side with `ED25519_APPROVAL_PRIVATE_KEY` on behalf of the authenticated
`approver`; the four-eyes rule still rejects an approver who owns the offer.
Clients never send a signature. The public half verifies signatures for
`/approvals/verify`, the ERPNext client and the CLI, and is derived from the
private key when omitted.

```powershell
# one-time key generation on the server
python -m src.admin generate-approval-key

# server / CI verification of a signed offer
yasmina-approval verify --offer signed.json --public-key $env:ED25519_APPROVAL_PUBLIC_KEY
```

`yasmina-approval sign` remains available for offline tooling, but the API
ignores client signatures and re-signs with the custody key.

GitHub Actions (`.github/workflows/ci.yml`) has six gates:

- **quality** — `ruff check .`, `ruff format --check .`, `mypy src` (strict),
  byte compilation, offline migration rendering, compose validation and the
  `.env` tracked-file guard. The same job renders
  `scripts/generate_sample_invoice.py` to a PDF and runs the
  [veraPDF](https://verapdf.org/) CLI (`verapdf/cli:latest -f 3b`) against it,
  failing the build unless the report contains `isCompliant="true"` for the
  PDF/A-3b profile.
- **tests** — Python 3.11 and 3.12 jobs with `pgvector/pgvector:pg16`, ClamAV
  and Redis services plus a `pgsty/minio` server container (MinIO no longer
  serves anonymous Docker Hub pulls). The workflow applies Alembic, creates the
  MinIO bucket, runs the real-service preflight, then runs the full pytest suite
  with `YASMINA_TEST_DATABASE_URL` and `YASMINA_TEST_REDIS_URL` so the live
  PostgreSQL and distributed rate-limit tests execute.
- **docker** — builds the production API image (slim extras for speed), verifies
  the non-root UID, imports, precompiled bytecode and backup-key CLI, then builds
  the Caddy edge image and validates its configuration.
- **security** — Bandit over `src/` (medium/high gate) and a Trivy
  CRITICAL/HIGH OS/package scan of the freshly built image.
- **frontend** — `npm ci`, `oxlint` and the strict TypeScript/Vite production
  build of the operations dashboard.
- **e2e** — a Playwright golden-path run against a live stack: PostgreSQL,
  MinIO and ClamAV services, Alembic migrations, `scripts/seed_e2e.py` fixtures
  (approver, admin and sales users; tender; pending offer; failed outbox job), a
  throwaway Ed25519 custody key, uvicorn on `127.0.0.1:8000`, Vite on
  `127.0.0.1:5173` and a signed mock n8n relay on `127.0.0.1:5678`. The suite
  covers the four-eyes approval with an e-invoice, invoice payment/credit note,
  outbox retry, account recovery, admin users, and the commercial loop: sales
  uploads a GAEB `.x83`, records a manual supplier quote, dispatches an RFQ,
  prices the offer from the returned n8n quote, and hands it off; an approver
  signs it and downloads the generated `.x84`. The mock relay verifies the
  outbound HMAC and tender/supplier envelope, then signs the callback.
  `rfq-pending.spec.ts` holds the relay to prove the `409` pending state and
  recovery after a 2-second TTL; `upload-errors.spec.ts` covers malformed GAEB
  parsing and a mocked ClamAV rejection. The operations page is covered by
  `operations.spec.ts`: an admin pages/filters worker runs, opens the run-detail
  drawer, sees the quarantine and dead-letter rows, renders a mocked read-only
  portal-probe report with position counts, triggers scrape/ingestion/release
  actions against mocked endpoints, and confirms retry/discard with cancel-first
  focus; a sales user and an approver get no nav link and are redirected away
  from `/ops/workers`. `master-data.spec.ts` creates/deactivates suppliers and
  customers and verifies saved-supplier RFQ prefill. The n8n production
  equivalent is `deploy/n8n/rfq-supplier-workflow.json`. Traces, screenshots and
  the Playwright HTML report are uploaded on failure.

CI uses `.[dev,e-invoicing]`; local installations may also add
`.[catalogue]` for local BGE-M3 embeddings.

### End-to-end browser tests

The Playwright suite lives in `frontend/tests/e2e/` and expects a seeded
database plus a running API. Locally:

```powershell
docker compose up -d postgres minio clamav
python -m alembic upgrade head
# create the MinIO bucket once, then seed fixture rows and a fixture file
python scripts/seed_e2e.py --suffix local --output frontend/tests/e2e/.fixtures.json
python -m uvicorn src.main:app --host 127.0.0.1 --port 8000

cd frontend
npx playwright install chromium
npm run test:e2e
```

The API needs `ED25519_APPROVAL_PRIVATE_KEY` (a throwaway key is fine) and the
`COMPANY_*` invoice-seller values; `python -m src.admin generate-approval-key`
prints a pair. For the RFQ specs, start the API with
`N8N_WEBHOOK_BASE_URL=http://127.0.0.1:5678`,
`N8N_WEBHOOK_HMAC_SECRET=e2e-n8n-secret`,
`N8N_CALLBACK_URL=http://127.0.0.1:8000/api/v1/integrations/n8n/supplier-quotes`
and `N8N_DISPATCH_PENDING_TTL_SECONDS=2`. Playwright starts the mock relay from
`frontend/tests/e2e/mock-n8n-server.mjs`. The seed script only writes PostgreSQL
rows; it never calls the API, MinIO or the outbox worker. Fixtures and Playwright
reports are git-ignored. The suite covers the admin-only Users console, the
manual-cost intake path (`tender-intake.spec.ts`), the supplier-quote → RFQ →
approval → `.x84` path (`tender-to-export.spec.ts`), the pending-TTL path
(`rfq-pending.spec.ts`), and the admin-only Workers & Ingestion console
(`operations.spec.ts`, including server filters, the run-detail drawer, mocked
manual-trigger actions and Sales/Approver denial). `master-data.spec.ts` covers
supplier/customer creation, deactivation and RFQ address-book prefill;
`procurement.spec.ts` accepts a seeded supplier quote and converts it into a
purchase order through the Procurement workspace. `reporting.spec.ts` opens the
notification panel, checks the Reporting sections, filters the audit chain,
opens an event detail and downloads CSV/XLSX exports. The golden path selects
the seeded customer to prefill the e-invoice.
`upload-errors.spec.ts` uses `invalid-tender.x83` plus a Playwright-mocked
ClamAV rejection.

---

## Production deployment & observability

### Container image

```powershell
docker build -t yasmina-api:prod .
# slimmer image without Docling/pyGAEB parsing
docker build --build-arg INSTALL_EXTRAS="ai,e-invoicing" -t yasmina-api:slim .
```

- Multi-stage build on `python:3.12-slim`: the builder resolves wheels into a
  virtualenv, the runtime stage keeps only the virtualenv, the application and
  `libpq5`/`postgresql-client`/`curl`/`tini`.
- Runs as the fixed non-root user `yasmina` (UID/GID `10001`) with `tini` as PID 1.
- `pip`, `setuptools` and `wheel` are removed from both the base interpreter and
  the virtualenv in the runtime stage, so the image ships no package manager and
  no unused build tooling (this also clears the fixable setuptools CVE reported
  by Trivy).
- Bytecode is pre-compiled with `compileall` during the build and
  `PYTHONDONTWRITEBYTECODE=1` prevents runtime writes, so a read-only root
  filesystem is safe.
- The image healthcheck polls `/healthz`; the default command runs uvicorn with
  `--no-access-log` because the structured request logger already emits access
  log lines.
- `INSTALL_EXTRAS` selects the installed extras. The default
  `ai,e-invoicing,parsing` is the full feature set; drop `parsing` for a much
  smaller image when PDF/Docling and GAEB ingestion are not needed.

### Staging deployment (Hetzner + GitHub Actions)

The staging rollout is defined in `.github/workflows/deploy-staging.yml`. It runs
after a green `CI` workflow on `main` (or manually via **Actions → Deploy
staging → Run workflow**) and:

1. builds the API image and tags the same immutable image as `yasmina-worker`
   and `yasmina-sync-worker`;
2. builds `yasmina-edge` with `Caddyfile.staging`;
3. pushes all four tags to GHCR with the commit SHA;
4. copies `docker-compose.staging.yml`, `scripts/deploy_staging.sh` and
   `scripts/smoke_test.sh` to the VPS;
5. logs in to GHCR, writes a compressed `pg_dump`, pulls the SHA images,
   applies Alembic migrations, restarts Compose and runs the smoke test;
6. on smoke failure, pulls and restarts the previous image tag. Database
   migrations are **not** reversed automatically; the pre-deploy dump is the
   recovery point.

Until the staging secrets exist, a `guard` job reports a skipped run instead of
failing every push to `main`.

`Caddyfile.staging` uses the real domain
`staging.yasmina.oneeuro.net`, automatic Let's Encrypt TLS (no `tls internal`)
and returns `404` for `/docs*`, `/openapi.json` and `/redoc*`. DNS must point
the name at the VPS and ports 80/443 must be open. Caddy joins the Docker `edge`
network for ACME egress while the databases stay on the internal `backend`
network.

#### GitHub repository secrets

Create these under **Settings → Secrets and variables → Actions**. The
`staging` environment can additionally require a reviewer before deployment.

| Secret | Example / purpose |
|---|---|
| `STAGING_HOST` | `203.0.113.10` or `staging.yasmina.oneeuro.net` |
| `STAGING_USER` | `deploy` |
| `STAGING_SSH_KEY` | Private key whose public half is in `deploy@HOST:~/.ssh/authorized_keys` |
| `STAGING_SSH_PORT` | `22` (optional; defaults to 22) |
| `STAGING_SSH_FINGERPRINT` | `SHA256:...` from `ssh-keyscan` |
| `STAGING_DEPLOY_DIR` | `/opt/yasmina/staging` |
| `STAGING_BASE_URL` | `https://staging.yasmina.oneeuro.net` |
| `STAGING_SMOKE_USERNAME` | A staging operator account (bootstrap admin is fine) |
| `STAGING_SMOKE_PASSWORD` | Password for that account; at least 12 characters |
| `GHCR_READ_TOKEN` | GitHub PAT with `read:packages` for the VPS to pull private images |

`GITHUB_TOKEN` is automatic and needs the workflow permissions already declared
in the workflow (`packages: write`). Create `GHCR_READ_TOKEN` as a classic PAT
with `read:packages` (or a fine-grained token with package read access). The
VPS deploy user must be in the `docker` group.

Generate and install the SSH material:

```powershell
ssh-keygen -t ed25519 -f yasmina-staging -C yasmina-staging-deploy
ssh-copy-id -i yasmina-staging.pub deploy@YOUR_HOST
ssh-keyscan -H YOUR_HOST | ssh-keygen -lf -
```

Put the **private** `yasmina-staging` file in `STAGING_SSH_KEY`; put the printed
`SHA256:...` value in `STAGING_SSH_FINGERPRINT`.

#### VPS preparation

```bash
sudo apt update && sudo apt install -y docker.io docker-compose-plugin curl python3
sudo usermod -aG docker deploy
sudo ufw allow 22/tcp
sudo ufw allow 80/tcp
sudo ufw allow 443/tcp

sudo mkdir -p /opt/yasmina/staging/backups
sudo chown -R deploy:deploy /opt/yasmina/staging
```

`curl` and `python3` are used by `scripts/smoke_test.sh`; both ship with a stock
Ubuntu image.

Copy `deploy/staging.env.example` to `/opt/yasmina/staging/.env.staging`, fill
every `REPLACE_WITH_*` value, and `chmod 600 .env.staging`. The template includes
the Postgres/MinIO/Redis credentials, JWT and Fernet secrets, the Ed25519 public
key, ERPNext sandbox credentials, CORS origin and the image variables that the
deploy script updates.

The first deploy has no previous tag, so a failed first smoke test cannot roll
back. Run the workflow manually first, verify the certificate and smoke test,
then enable automatic deployment after green CI.

### Production compose stack

```powershell
cp .env.prod.example .env.prod    # fill every change-me secret
docker compose --env-file .env.prod -f docker-compose.prod.yml up --build
```

Open **<https://localhost>**. Caddy uses `tls internal`, so the first visit shows
a certificate warning for its local CA. Click **Advanced → Proceed to localhost**
(or trust the CA once):

```powershell
docker compose --env-file .env.prod -f docker-compose.prod.yml cp `
  caddy:/data/caddy/pki/authorities/local/root.crt .\yasmina-local-ca.crt
# Windows: import yasmina-local-ca.crt into Trusted Root Certification Authorities
# Optional daily encrypted backups:
docker compose --env-file .env.prod -f docker-compose.prod.yml --profile backup up -d
```

The root certificate is kept in the `caddy_data` volume, so trusting it once is
enough until that volume is removed.

- Caddy (`Dockerfile.frontend`) builds the Vite bundle with
  `VITE_API_BASE_URL=/api/v1`, serves it from `/srv`, and reverse-proxies
  `/api/*`, `/docs*`, `/openapi.json` and `/redoc*` to `yasmina-api:8000`.
  Caddy owns ports `80`/`443`; the API is also reachable directly on
  `127.0.0.1:8000` for debugging only.
- Security headers are applied by Caddy:
  `Strict-Transport-Security`, `X-Frame-Options: DENY`,
  `X-Content-Type-Options: nosniff`, `Referrer-Policy` and `-Server`.
- The dashboard and API share `https://localhost`, so the
  `Secure; HttpOnly; SameSite=Strict` refresh cookie is same-origin and CORS is
  not exercised. `CORS_ALLOWED_ORIGINS` in `.env.prod.example` is set to
  `https://localhost` for direct-API use.
- PostgreSQL, MinIO, ClamAV and Redis live exclusively on the `internal: true`
  `backend` network with no host ports.
- Every service has a healthcheck and `restart: unless-stopped`; the API waits
  for PostgreSQL, MinIO (plus bucket bootstrap), ClamAV and Redis.
- A `worker` service runs `python -m src.worker schedule --portal all` after the
  API is healthy, and a `sync-worker` service drains ingestion/quotation jobs
  every 30 seconds. Both use the same image, the internal network, Redis
  per-domain locks/spacing and the `config/portals.yaml` catalogue; scale them
  only when the per-domain/durable locks are active. Each worker has a writable
  `/app/var/ingestion` tmpfs for PDF/GAEB parsing.
- Redis runs with `--appendonly yes` and password authentication
  (`REDIS_PASSWORD`), and the API connects through `REDIS_URL` with
  `RATE_LIMIT_BACKEND=redis` so all replicas share one token bucket.
- `TRUST_PROXY_HEADERS=true` in the prod environment makes rate limiting and
  access logs use `X-Forwarded-For`/`X-Real-IP`. Only enable it when the API is
  not directly reachable, because a direct client could spoof those headers.
- Resource limits/reservations are declared under `deploy.resources`, logs are
  rotated by the `json-file` driver, and the API runs with a read-only root
  filesystem, `tmpfs` for `/tmp`, `cap_drop: [ALL]` and
  `no-new-privileges:true`.
- The API container runs `alembic upgrade head` before starting uvicorn.
- The optional `backup` service loops `backup-postgres` every
  `BACKUP_INTERVAL_SECONDS` (default one day).
- Set `RATE_LIMIT_FAIL_OPEN=true` (default) to keep serving traffic if Redis is
  unreachable; set it to `false` to fail closed and reject requests while the
  shared limiter is down.

### Structured logging

- `LOG_FORMAT=json` (default) emits one JSON object per line with `timestamp`,
  `level`, `logger`, `message` plus structured extras. `LOG_FORMAT=text` keeps
  the human-readable format for local terminals.
- Every HTTP request is logged with `request_id`, `method`, `path`, matched
  route template, `status`, `duration_ms` and client metadata. Incoming
  `X-Request-ID` values are honoured; generated ids are returned in the
  response header so traces can be correlated across services.
- uvicorn's own loggers are wired to the same JSON handler, so startup and error
  messages use the same schema as application logs.

### Prometheus metrics

`GET /metrics` exposes the Prometheus text format:

| Metric | Type | Labels |
|---|---|---|
| `yasmina_http_requests_total` | counter | `method`, `route`, `status` |
| `yasmina_http_errors_total` | counter | `method`, `route`, `status` |
| `yasmina_http_request_duration_seconds` | histogram | `method`, `route` |
| `yasmina_workflow_runs_total` | counter | `status` (`pending_approval`, `approved`, `rejected`, `error`, `other`) |
| `yasmina_workflow_duration_seconds` | histogram | `status` |
| `yasmina_workflow_errors_total` | counter | – |

HTTP labels use the matched route template (for example
`/api/v1/invoices/{invoice_id}`) rather than raw paths, keeping cardinality
bounded; unmatched requests are folded into `unmatched`. The `/metrics` scrape
itself is excluded from the counters. The endpoint is unauthenticated by design
(Prometheus scrapers rarely carry JWTs) and should be reachable only from the
monitoring network; set `METRICS_ENABLED=false` to remove it entirely.

### Encrypted backups

```powershell
python -m src.admin generate-backup-key            # store the value as BACKUP_ENCRYPTION_KEY
python -m src.admin backup-postgres --dry-run --json
python -m src.admin backup-postgres --json
```

- `pg_dump --format=custom` streams a consistent archive; it is encrypted with
  Fernet (AES-128-CBC + HMAC-SHA256) in memory before upload, so plaintext dumps
  never touch disk or the object store.
- Objects are written to the dedicated `BACKUP_BUCKET` (default
  `yasmina-backups`) under
  `postgres/YYYY/MM/DD/yasmina-<UTC timestamp>-<random>.dump.fernet`; the
  SHA-256 of the ciphertext is returned and audited.
- Retention keeps `BACKUP_RETENTION_DAYS` (default 14) of backups and prunes
  older objects only after a successful upload. Every run appends a
  `SYSTEM_BACKUP_COMPLETED` entry to the hash-chained audit log.
- Restore by downloading the object, decrypting it with the same
  `BACKUP_ENCRYPTION_KEY` (`src.services.backup_service.decrypt_backup`) and
  running `pg_restore --clean --if-exists --no-owner --dbname <postgresql://…>`.

### Security scanning

The CI `security` job runs two independent gates:

- **Bandit** over the application AST:
  `python -m bandit -r src -c pyproject.toml -ll`. The `-ll` threshold fails on
  medium/high findings; low-severity notes (for example B105 false positives on
  audit event names such as `USER_PASSWORD_CHANGED`) stay visible in the report.
- **Trivy** over the freshly built production image (`aquasecurity/trivy-action`):
  CRITICAL/HIGH findings in operating-system and Python packages fail the build,
  `--ignore-unfixed` keeps it actionable. The base image is hardened by removing
  `pip`/`setuptools`/`wheel` from the runtime, which also removes the fixable
  `setuptools` CVE-2025-47273 finding.

Run the same checks locally with `pip install -e ".[dev]"`:
`python -m bandit -r src -c pyproject.toml -ll` and
`docker run --rm -v "$PWD:/work" aquasecurity/trivy image yasmina-api:prod`.

### Load & performance testing

`tests/performance/locustfile.py` simulates authenticated users that log in,
poll `/auth/me`/`/healthz` and execute the pgvector-backed
`POST /api/v1/tenders/{id}/match`. See
[`tests/performance/README.md`](tests/performance/README.md) for the full run
book. In short:

```powershell
python -m pip install -e ".[performance]"
$env:YASMINA_LOAD_USERNAME = "loadtest"
$env:YASMINA_LOAD_PASSWORD = "Load-Test-Password-42!"
$env:YASMINA_LOAD_TENDER_ID = "<tender-uuid>"
locust -f tests/performance/locustfile.py --host http://127.0.0.1:8000 `
  --users 50 --spawn-rate 5 --run-time 5m --headless --html load-report.html
```

While it runs, watch `/metrics`
(`yasmina_http_request_duration_seconds`, `yasmina_http_errors_total` for 429s),
`pg_stat_activity` for connection saturation, and `redis-cli INFO commandstats`
for the shared limiter's `eval` throughput. The load-test user must not have MFA
enabled.

---

## Configuration

All settings live in `src/config.py` and are documented in `.env.example`.

| Group | Examples |
|---|---|
| Application | `APP_ENV`, `APP_DEBUG`, `APP_SECRET_KEY`, `APP_TIMEZONE` |
| API / JWT | `JWT_SECRET_KEY`, `JWT_ALGORITHM`, `JWT_EXPIRY_MINUTES`, `REFRESH_TOKEN_EXPIRY_DAYS`, `API_ADMIN_*`, `PASSWORD_MIN_LENGTH`, `PASSWORD_HASH_ALGORITHM`, `PASSWORD_RESET_TOKEN_EXPIRY_MINUTES`, `MAX_UPLOAD_SIZE_MB` |
| Browser / CORS | `CORS_ALLOWED_ORIGINS` (comma-separated dashboard origins), `REFRESH_COOKIE_NAME`, `REFRESH_COOKIE_SECURE`, `REFRESH_COOKIE_SAMESITE`, `REFRESH_COOKIE_PATH` |
| MFA / retention | `MFA_ISSUER`, `MFA_TOTP_INTERVAL_SECONDS`, `MFA_TOTP_DIGITS`, `MFA_TOTP_WINDOW`, `AUTH_TOKEN_RETENTION_DAYS` |
| Rate limiting | `RATE_LIMIT_ENABLED`, `RATE_LIMIT_BACKEND` (`auto`/`memory`/`redis`), `RATE_LIMIT_FAIL_OPEN`, `RATE_LIMIT_AUTH_PER_MINUTE`, `RATE_LIMIT_UPLOAD_PER_MINUTE`, `RATE_LIMIT_BUSINESS_PER_MINUTE`, `REDIS_URL`, `REDIS_TIMEOUT_SECONDS`, `TRUST_PROXY_HEADERS` |
| Observability | `LOG_LEVEL`, `LOG_FORMAT` (`json`/`text`), `METRICS_ENABLED` |
| Backups | `BACKUP_BUCKET`, `BACKUP_PREFIX`, `BACKUP_ENCRYPTION_KEY`, `BACKUP_RETENTION_DAYS`, `BACKUP_TIMEOUT_SECONDS`, `PG_DUMP_BINARY` |
| Invoice seller | `COMPANY_NAME`, `COMPANY_STREET`, `COMPANY_CITY`, `COMPANY_POSTAL_CODE`, `COMPANY_VAT_ID`, `COMPANY_IBAN`, `COMPANY_EMAIL`, `COMPANY_PHONE` |
| PostgreSQL | `POSTGRES_*`, optional `DATABASE_URL`, `DATABASE_ECHO` |
| MinIO | `MINIO_*` |
| ClamAV | `CLAMAV_HOST`, `CLAMAV_PORT`, `CLAMAV_TIMEOUT_SECONDS` |
| Preflight | `PREFLIGHT_TIMEOUT_SECONDS` |
| DeepSeek | `DEEPSEEK_ENABLED`, `DEEPSEEK_API_KEY`, `DEEPSEEK_CHAT_MODEL`, `DEEPSEEK_REASONER_MODEL` |
| Embeddings | `EMBEDDING_MODEL`, `EMBEDDING_DIMENSIONS`, `EMBEDDING_BASE_URL`, `EMBEDDING_API_KEY`, `EMBEDDING_TIMEOUT_SECONDS`, `EMBEDDING_BATCH_SIZE`, `EMBEDDING_MAX_RETRIES`, `EMBEDDING_RETRY_BACKOFF_SECONDS` |
| Embeddings | `EMBEDDING_MODEL`, `EMBEDDING_DIMENSIONS` (BGE-M3, 1024) |
| n8n | `N8N_WEBHOOK_BASE_URL`, `N8N_WEBHOOK_HMAC_SECRET`, `N8N_RFQ_WEBHOOK_PATH`, `N8N_CALLBACK_URL`, `N8N_CALLBACK_MAX_AGE_SECONDS`, `N8N_DISPATCH_PENDING_TTL_SECONDS` |
| Telegram | `TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID`, `TELEGRAM_APPROVAL_CHAT_ID`, `TELEGRAM_ALERTS_ENABLED`, `TELEGRAM_TIMEOUT_SECONDS`, `TELEGRAM_MAX_RETRIES`, `TELEGRAM_RETRY_BACKOFF_SECONDS` |
| SMTP | `SMTP_HOST`, `SMTP_PORT`, `SMTP_USERNAME`, `SMTP_PASSWORD`, `SMTP_FROM_EMAIL`, `SMTP_FROM_NAME`, `SMTP_STARTTLS`, `SMTP_SSL`, `SMTP_TIMEOUT_SECONDS` |
| Dunning | `DUNNING_REMINDER_1_DAYS`, `DUNNING_REMINDER_2_DAYS` |
| ERPNext | `ERPNEXT_BASE_URL`, `ERPNEXT_API_KEY`, `ERPNEXT_API_SECRET`, `ERPNEXT_COMPANY`, `ERPNEXT_ITEM_GROUP`, `ERPNEXT_SELLING_PRICE_LIST`, `ERPNEXT_QUOTATION_SERIES`, `QUOTATION_SYNC_MAX_ATTEMPTS`, `QUOTATION_SYNC_BACKOFF_SECONDS`, `QUOTATION_SYNC_BATCH_SIZE` |
| Portal scrapers | `PORTAL_CONFIG_FILE`, `SCRAPER_REQUEST_DELAY_SECONDS`, `SCRAPER_ROBOTS_CACHE_SECONDS`, `SCRAPER_MAX_PAGES`, `SCRAPER_MAX_CONCURRENT_PORTALS`, `SCRAPER_DOMAIN_LOCK_TTL_SECONDS`, `SCRAPER_PREFER_API`, `SCRAPER_ARCHIVE_RAW`, `SCRAPER_ARCHIVE_PREFIX`, `SCRAPER_USER_AGENTS`, `SCRAPER_HARVEST_ATTACHMENTS`, `SCRAPER_MAX_ATTACHMENTS`, `SCRAPER_MAX_ATTACHMENT_MB`, `SCRAPER_SCHEDULE_CRON` |
| Worker history | `WORKER_RUN_RETENTION_DAYS` (`purge-worker-runs` CLI) |
| HITL | `ED25519_APPROVAL_PRIVATE_KEY`, `ED25519_APPROVAL_PUBLIC_KEY`, `APPROVAL_SIGNATURE_REQUIRED` |
| Pricing | `DEFAULT_VAT_RATE`, `DEFAULT_MARGIN_RATE`, `OFFER_VALIDITY_DAYS` |

Secrets use `SecretStr` and are masked in logs. Startup validates the JWT secret
(minimum 32 characters), rejects default application/JWT/API-admin/n8n HMAC
secrets in production, and verifies that Argon2id password hashing is available.

---

## Domain model

- **Tender / TenderItem** — tender metadata and normalized positions (quantity,
  unit, glove size, material, colour, thickness in mm, packaging); portal
  discoveries use `source_format=PORTAL` and retain the raw artifact key.
- **SupplierQuote / SupplierQuoteLine / PriceTier** — supplier pricing with MOQ
  and volume breaks.
- **CustomerOffer / CustomerOfferLine** — derived selling prices, net/VAT/gross
  totals and the Ed25519 approval envelope.
- **CatalogArticle** — supplier catalogue with a pgvector embedding and HNSW
  cosine index for semantic matching.
- **WorkerRun** — start/finish, duration, item/error counts and details for every
  scrape portal run and ingestion batch.
- **Invoice / InvoiceLine / InvoiceVatSplit** — legally issued invoice linked to
  one offer, gapless yearly `INV-YYYY-XXXX` number, line-level VAT rates,
  persisted VAT buckets, payment/credit amounts and artifact keys.
- **CreditNote** — gapless `GS-YYYY-XXXX` correction document with reason,
  totals, per-rate VAT allocation and JSONB line snapshot.
- **InvoiceEvent** — append-only, hash-chained lifecycle log (`ISSUED`,
  `PAYMENT_RECORDED`, `CREDIT_ISSUED`, `STATUS_CHANGED`, `CANCELLED`) with
  sequence, actor, amount, reference and payload.
- **User / RefreshToken / TokenBlocklist** — Argon2id identities with optional
  TOTP MFA (sealed secret, enrolment timestamp, last accepted step), hashed
  rotating refresh sessions and revoked access-token JTIs.
- **PasswordResetToken** — single-use, SHA-256-hashed reset token with expiry,
  issuer, requester IP and a `used_at` stamp.
- **AuditLog** — append-only, hash-chained compliance trail.

### Database guarantees

| Concern | Enforcement |
|---|---|
| HITL approval | Pydantic validators + PostgreSQL `CHECK` constraints |
| Offer totals | Pydantic validators + `total_gross = total_net + total_vat` |
| Ed25519 format | 128 lowercase hex characters (64-byte signature) |
| Audit immutability | `BEFORE UPDATE/DELETE/TRUNCATE` triggers raising an exception |
| Offer idempotency | unique `offer_number` + approval signature/payload comparison |
| Workflow durability | PostgreSQL checkpoint header/blob/write tables |
| Portal serialisation | PostgreSQL session-level advisory locks per portal |
| Worker observability | `worker_runs` history + `/healthz/worker` snapshot |
| Invoice numbering | row-locked yearly counter updated in the invoice transaction |
| Credit-note numbering | separate row-locked `GS-YYYY-XXXX` yearly counter |
| Multi-rate VAT | per-line rate + `invoice_vat_splits` rows and JSONB snapshot |
| Billing event log | append-only `invoice_events` + SHA-256 `prev_hash` chain |
| Event immutability | `BEFORE UPDATE/DELETE/TRUNCATE` triggers raising an exception |
| Identity | unique username/email + Argon2id password hashes |
| MFA replay guard | `mfa_last_step` monotonic check on every accepted TOTP code |
| Password reset | single-use SHA-256 token hashes + expiry + `used_at` |
| Refresh sessions | SHA-256 token hashes, rotation families, reuse detection |
| Access revocation | `token_blocklist` JTI rows checked on every authenticated request |
| Vector search | `vector(1024)` + HNSW `vector_cosine_ops` (`m=16`, `ef_construction=64`) |

---

## Security

- Never commit `.env`, API keys, private keys or exported customer documents.
- The Ed25519 **private** key belongs to the human approver, not the server; the
  application only stores the public key for verification.
- Database users are hashed with Argon2id. Raw passwords never enter logs or
  database columns; the password minimum length is 12 by default.
- JWT secrets are validated at startup (minimum 32 characters, no `change-me`
  values in staging/production). Access tokens live 15 minutes by default and
  carry a `jti`; logout adds that JTI to `token_blocklist`.
- Refresh tokens are opaque random values stored only as SHA-256 hashes. Every
  refresh rotates the token within a family; reuse of a rotated token revokes
  the complete family.
- TOTP secrets are sealed with Fernet under a key derived from `APP_SECRET_KEY`
  before they touch the database, and an accepted time step is recorded per
  account so a captured code cannot be replayed. A lost `APP_SECRET_KEY` forces
  re-enrolment rather than silently disabling the second factor.
- Password reset tokens are 256-bit random values stored only as SHA-256 hashes,
  expire after 15 minutes by default, are single-use and invalidate older
  outstanding tokens for the same account. They are never returned by the
  self-service endpoint and never written to logs or audit payloads.
- The four-eyes rule blocks the offer/tender owner (or signed `approved_by`
  matching the owner) from approving the offer. Sales users can only access
  tenders and offers they own; admins and viewers retain the documented wider
  read access.
- Rate limits protect `/auth` (brute force), `/tenders/upload` and the wider
  business API. The token bucket is held in Redis when `REDIS_URL` is set, so
  replicas share the same budget; without Redis it falls back to an in-process
  bucket for local development.
- Rotate all `change-me` values before any non-local deployment.
- `audit_logs` entries are chained with SHA-256 over canonical JSON; changing a
  historical row requires rewriting the entire chain.

## Roadmap

- [x] P0.1 — tooling, environment, Docker services (PostgreSQL/pgvector, MinIO,
      ClamAV, n8n), configuration, preflight checks
- [x] P0.2 — strict schemas, ORM, pgvector, Alembic, audit log
- [x] P1 — GAEB/PDF parsers, XSD/penny validation, pricing and hybrid matching
- [x] P1 — FastAPI health/readiness endpoints and startup preflight lifespan
- [x] P1 — LangGraph orchestration and DeepSeek extraction client
- [x] P1 — Ed25519 approval payload, signing, verification and approval gate
- [x] P1 — pgvector catalogue retrieval, JWT/RBAC FastAPI business API and API integration tests
- [x] P1 — PostgreSQL tender repository and ClamAV-scanned uploads
- [x] P1 — MinIO upload/artifact storage, audit-chained scans and invoice download endpoints
- [x] P1.4 — ERPNext quotation sync and HMAC-signed n8n RFQ/quote integration
- [x] P2.1 — ZUGFeRD 2.2/Factur-X and XRechnung 3.0 generators with Leitweg-ID validation
- [x] P2.2 — robots-compliant Bayern/Bund portal scrapers, raw artifacts, CPV filter and ingestion bridge
- [x] P3 — live DeepSeek triage/spec extraction, real Docling PDF path, unit conversion and daily scrape worker
- [x] P4.1 — durable offer persistence, idempotent approvals, owner-aware offer API and PostgreSQL LangGraph checkpoints
- [x] P4.2 — portal attachment download to MinIO, durable ingestion outbox, watermark-based incremental scraping and queued DeepSeek/Docling processing
- [x] P4.3 — PostgreSQL advisory portal locks, SIGINT/SIGTERM graceful shutdown, persisted worker run history, `/healthz/worker` metrics and Telegram failure/dead-letter alerts
- [x] P4.4 — invoice ORM with gapless `INV-YYYY-XXXX` numbering, KoSIT Schematron validation, branded PDF/A-3 carrier invoices and multi-rate VAT records
- [x] P4.5 — Argon2id users, short-lived JWTs, rotating refresh-token families, JTI blocklist, four-eyes approval, ownership-scoped APIs and token-bucket rate limiting
- [x] P4.6 — CI real-service containers (PostgreSQL/pgvector, MinIO, ClamAV), ruff/mypy quality gates, pgvector catalogue seeding CLI and DeepSeek extraction evals
- [x] P4.7 — embedded-font PDF/A-3 with a veraPDF CI gate, `GET /invoices` + payment and credit-note REST endpoints, gapless `GS-YYYY-XXXX` credit notes and a GoBD append-only hash-chained invoice event log
- [x] P4.8 — password change/reset flows, TOTP MFA with replay protection, logout-all, identity audit events and a refresh-token/token-blocklist retention CLI
- [x] P5.1 — multi-stage non-root production image, isolated compose stack with resource limits, structured JSON logging, Prometheus `/metrics` (HTTP latency/errors and LangGraph durations), encrypted `pg_dump` backups to MinIO and a CI Docker build gate
- [x] P5.2 — merge-safe catalogue re-imports with manual-override protection and duplicate collapsing, batched embedding pipeline with 429/5xx retries and progress reporting, safe `reindex-catalog` backfill and a 19-case German extraction golden set
- [x] P5.3 — Redis-backed distributed token-bucket rate limiting with trusted `X-Forwarded-For` handling, Bandit + Trivy CI security gates, a hardened no-package-manager runtime image, and a Locust load profile for authentication and pgvector matching
- [x] P5.4 — operations dashboard foundation: Vite/React 18/TypeScript/Tailwind/shadcn shell, branded MFA login, Axios JWT + single-flight refresh interceptors, typed API layer, RBAC-aware user menu and live overview counts
- [x] P5.5 — dashboard views: owner-scoped tender board with a detail sheet (document download, hybrid catalogue matching, linked-offer pricing), paginated invoice table with ZUGFeRD/XRechnung downloads and an admin-only payment dialog, plus the ops KPI/activity feed; backend adds tender read/document routes, `/ops/summary`, `/ops/activity`, `/offers?tender_id=`, invoice document downloads and HttpOnly refresh cookies
- [x] P6.3 — config-driven portal expansion: verified `portals.yaml` (16 state gateways + Bund/TED) with a separate 102-target legacy backlog, engine-based cosinex/NetServer/RIB/TYPO3/Liferay scrapers, JSON/XML/TED API preference with HTML fallback, cross-portal `dedup_hash` (title + client + deadline), Redis per-domain spacing/locks and bounded concurrent portal scraping
- [x] P6.4 — ingestion security and ERP hardening: mandatory ClamAV scanning of scraped attachments with terminal job quarantine + `SYSTEM_SECURITY_ALERT`, durable `quotation_sync_jobs` ERPNext outbox with exponential-backoff worker, and admin catalogue override GET/POST APIs
- [x] P6.5 — frontend admin parity and local-first production edge: admin Catalogue Overrides table/dialog, ERPNext outbox dashboard widget and `/ops/outbox-status`, plus a Caddy image serving the Vite bundle over local HTTPS with strict security headers and API/docs reverse proxying
- [x] P7.1 — staging deployment: GHCR-built SHA images, SSH rollout with `pg_dump`, Alembic and smoke-tested rollback, plus a staging Caddy edge with real Let's Encrypt TLS
- [x] P7.2 — approval key custody and outbox operations: server-side Ed25519 signing from `ED25519_APPROVAL_PRIVATE_KEY` with four-eyes enforcement, paginated `/ops/outbox` + admin/approver retry, Telegram alerts for exhausted quotation jobs, and an accessible Outbox console in the dashboard
- [x] P7.3 — portal rollout factory: read-only `worker probe --portal <id>` dry run with discovered-vs-parsed counts, per-selector extraction diagnostics, zero-result warnings and JSON output for automation
- [x] P7.4 — offer & approval workspace: approver read access to offers with an optional owner filter and a server-computed VAT breakdown, a responsive `/offers` console with status/owner filters and a detail side panel, a server-signed four-eyes approval dialog with 403 handling, and outbox rows deep-linking to the linked offer
- [x] P7.5 — invoice issuance in the approval console: collapsed buyer/invoice section with inline validation (aria-invalid/aria-describedby, blur-then-submit timing), Leitweg reference, due date, IBAN and payment terms in the approval payload, artifact keys/links in the success toast, `['invoices']`/`['ops']` invalidation and a 422 invoice-failure path that keeps the signed approval
- [x] P7.6 — Playwright golden-path E2E: deterministic seed script (approver + admin users, tender, pending offer, failed outbox job), browser flow for four-eyes approval with e-invoice, invoice payment and outbox retry, and a CI job wiring PostgreSQL/MinIO/ClamAV, uvicorn and Vite
- [x] P7.7 — security & user administration: TOTP enrolment settings page with QR/manual key and ten single-use recovery codes (hashed, acknowledged before dismissal), recovery-code login, an admin Users console (responsive table, create account, role editing, reset tokens, lock/unlock with cancel-focused confirmations), `/auth/users` listing/roles/lock/unlock APIs with self-action guards and audit events, and Playwright coverage for the admin flow and RBAC redirect
- [x] P7.8 — billing completion UI: responsive container-query invoice table with an invoice detail sheet (authoritative totals, VAT split, paid/credited/outstanding, ZUGFeRD/XRechnung downloads, `GS-` credit-note history), an admin credit-note dialog with amount/reason validation, cancel-first focus and in-place status refresh, a verified GoBD hash-chain event timeline, and a Playwright credit-note → payment flow with the credit-note reason included in the API response
- [x] P7.9 — business logic & schema finalization: all six assumption questions decided (canonical source formats, dual supplier-quote modes, header/per-line margin semantics, millimetre thickness, approver/four-eyes rules, BGE-M3 at 1024 dimensions), strict margin/thickness validation and migration `0015`, deterministic freight/pallet surcharge lines in the offer, VAT and invoice views, SMTP password-reset delivery with Telegram fallback and `SMTP_*` settings, plus automatic n8n pending-dispatch TTL reclaim and the `reclaim-dispatch-reservations` admin command
- [x] P7.10 — account & billing operations completion: forgot-password and `/reset-password` pages, self-service password change and sign-out-everywhere, daily overdue transition in the worker schedule plus `worker overdue`, invoice cancellation, ZUGFeRD/XRechnung credit-note documents with download buttons, SMTP invoice delivery with an `EMAIL_SENT` GoBD event, and Playwright forgot/reset coverage
- [x] P8.1 — commercial workflow intake: dashboard GAEB/PDF tender upload with ClamAV/parse error and structural-warning feedback, parsed-position review and admin owner assignment, manual supplier-cost entry with deterministic `/tenders/{id}/price` previews, margin/freight/pallet controls, draft offer creation through `/tenders/{id}/workflow`, approved GAEB `.x84` export/download routes, and Playwright upload → pricing → offer intake coverage
- [x] P8.2 — sourcing and approval loop: supplier-quote list/detail/manual-create APIs, a tender comparison panel (price/validity/delivery/source), RFQ dispatch with idempotency/TTL error handling, persisted-quote offer pricing with manual fallback and coverage warnings, a sales → approver → `.x84` Playwright flow, and malformed-upload/ClamAV-rejection UI coverage
- [x] P8.2b — RFQ relay verification: deterministic signed mock n8n relay in the E2E stack, outbound HMAC + envelope assertions, signed supplier-quote callback into the comparison panel, stable idempotency keys with a 2-second pending-TTL recovery test, and a deployable `deploy/n8n/rfq-supplier-workflow.json` template
- [x] P8.3 — operations & ingestion console: admin-only Workers & Ingestion page with worker-run history, ingestion queue health, responsive quarantine/dead-letter tables, retry/discard confirmations with cancel-first focus and audit events, a read-only portal probe with parsed positions, warnings/errors and zero-result diagnostics, and Playwright admin plus Sales/Approver coverage
- [x] P8.4 — operations hardening: dedicated `quarantined`/`quarantine_reason` columns and migration `0017`, HTML position counts in probes, server-side pagination/filtering for runs and queue/DLQ tables, worker-run detail drawer, manual scrape/ingestion triggers, stale-lock release, `/healthz/worker_runs` alias, worker-run retention CLI and live PostgreSQL retry/discard/release tests
- [x] P8.5 — local reliability hardening: durable `worker_commands` lifecycle with concurrency guard and cancel-run, pagination clamping after row removal, scheduler-driven worker-run retention, migration `0018`
- [x] P9.1 — supplier & customer master data: extended supplier contacts and customer billing schema (migration `0019`), authenticated CRUD APIs, admin Master Data directories with responsive tables/dialogs, RFQ address-book selection and customer-prefilled e-invoice approval
- [x] P9.2 — procurement execution: accepted supplier quotes generate purchase orders with a guarded DRAFT/SENT/CONFIRMED/DELIVERED/CANCELLED lifecycle (migration `0020`), supplier-invoice matching for quantities/prices/totals/delivery, actual-vs-quoted margin tracking, container-query Procurement workspace with exception queues, live PostgreSQL lifecycle tests and a Playwright accepted-quote→PO journey
- [x] P9.3 — reporting, audit & notifications: efficient pipeline/win-loss/conversion/margin/aging aggregates with accessible CSS visualisations, admin GoBD audit viewer with filtered streaming CSV/XLSX exports, scheduled SMTP dunning ladder (migration `0021`), and a live in-app notification center for procurement, ClamAV, dead-letter, outbox and overdue alerts
- [x] P2 — Telegram notifier (failure/dead-letter alerts) and production ERPNext/n8n workflow templates

See `docs/DETAILED_SPEC.md` for the engineering contract and
`docs/ASSUMPTIONS.md` for inferred fields. Sections 5–8 are now seeded
skeletons with authoritative implementation pointers that will be expanded as
the remaining specification is published.

## License

Proprietary — all rights reserved. No license is granted for redistribution or
commercial use without written permission.
