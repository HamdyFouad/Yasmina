# Inference Notes — Domain & Service Assumptions

Sections 5–8 of `docs/DETAILED_SPEC.md` are seeded skeletons (scope, invariants
and authoritative implementation pointers) and will be expanded as the
remaining specification is published. This file records the contract inferred
for the P0 foundation and the P1 parsers/pricing/matching services so it can be
reconciled with the authoritative spec later.

## Conventions

- All domain models: `ConfigDict(strict=True, extra="forbid", validate_assignment=True, validate_default=True)`.
- `Decimal` is the only accepted numeric type (no `int`/`float`/`str` coercion).
- Money: 4 decimal places for unit prices, 2 for totals, `ROUND_HALF_UP`.
- Immutable timestamps are timezone-aware UTC (`AwareDatetime`).
- Enums are stored in PostgreSQL as `VARCHAR` values; membership is enforced by
  Pydantic, not by native PostgreSQL enum types.
- IDs are UUIDv4 generated application-side with `gen_random_uuid()` fallback.

## Inferred field groups

| Entity | Assumed fields |
|---|---|
| `Tender` | tender number, title, client, procedure, source format, CPV codes, publication/deadline, currency, status, VAT rate, items, metadata |
| `TenderItem` | position/lot, short/long text, quantity & unit, glove size, material, colour, thickness (mm), dimensions, pack data, delivery location/date, CPV, alternative flag |
| `SupplierQuote` | supplier identity, quote reference, tender link, status, validity, payment/Incoterms/delivery days, lines, total, raw extraction |
| `SupplierQuoteLine` | line number, description, tender item link, material/colour/size, quantity/unit, unit price, MOQ, volume tiers, pack, GTIN, delivery days |
| `CustomerOffer` | offer number, customer, tender link, status, lines, margin, net/VAT/gross, validity, terms, Ed25519 approval, ERPNext reference, GAEB export path |

## Service assumptions (P1)

- **Pricing:** volume tier price applies to the whole line quantity; the highest
  qualifying tier wins. MOQ/pack rounding is opt-in (`round_to_moq=True`) because
  the customer-facing quantity usually stays at the tendered amount. Margin is a
  fraction (0.1500 = 15 %), stored with at most four decimal places; unit prices
  round half-up to 4 dp, totals to 2 dp.
- **Matching:** stage 1 rejects only when both sides expose a conflicting
  material/colour/glove size/unit — missing catalogue attributes are not
  penalized. `PgVectorCatalogRepository` filters in SQL and orders by pgvector
  cosine distance; stage 2 uses 40 % lexical / 60 % embedding cosine by default,
  with a small exact-attribute bonus. A query embedding must come from an
  embedding provider; the API currently accepts one embedding per match request.
- **GAEB parsing:** full OZ is used as `position_number`; missing quantities,
  unknown units and duplicate positions are reported as warnings. Missing dates
  fall back to `now + 30 days`; missing clients use a placeholder.
- **GAEB writing:** only approved offers with an Ed25519 signature and payload
  hash may produce `.x84`. Position prices are matched by full OZ, falling back
  to the leaf OZ.
- **GAEB validation:** penny reconciliation compares item and document totals
  with a one-cent threshold. XSD validation requires an explicit `xsd_dir`; the
  official schemas are not bundled with the project.
- **PDF parsing:** Docling table rows are mapped through German header aliases;
  rows without a position, description or positive quantity are skipped with a
  warning.
- **PDF attachment text:** mailbox/tender PDFs are read by
  `src/services/pdf_text.py` — the `pypdf` text layer, `pdfplumber` tables
  rendered as pipe-separated rows and an optional OCR pass (only when
  `pytesseract` and a Tesseract binary are importable, cached per process).
  Password-protected or corrupt PDFs report an extraction error instead of
  raising; OCR output quality depends on the host's Tesseract language data and
  is never used to invent prices.

## Agent and approval assumptions (P1.2/P1.3)

- The LangGraph workflow is single-pass and sync: enrich → match → price →
  approval gate → X84 export. A resumed pass can carry a signed offer and skip
  re-pricing. Statuses are `pending_approval`, `approved`, `approval_invalid`,
  `exported` and `failed`.
- DeepSeek is used only to fill missing material/colour/size/thickness/pack
  hints. Its output is normalized before merge; LLM failures are warnings, not
  hard failures.
- The approval payload is canonical JSON (sorted keys, compact separators,
  UTF-8) covering the offer, its lines, totals, approver and approval timestamp.
  The Ed25519 signature signs those bytes; the stored SHA-256 hash is a separate
  integrity value. Private keys never belong on the application server.
- The X84 writer requires a configured `ApprovalService` and verifies the offer
  signature cryptographically before writing; the orchestration layer supplies
  the public-key verifier.

## API assumptions (P1)

- JWT uses HS256 with a configurable secret/issuer and roles `admin`, `sales`,
  `approver`, `viewer`. Only the single admin credential can obtain a token from
  `/auth/token`; sales/approver tokens must be minted by an external identity
  layer for now.
- Uploaded tenders and positions are persisted in PostgreSQL via
  `TenderRepository`; the original bytes are stored in the MinIO bucket
  (`MINIO_BUCKET`) under `tenders/{upload_id}/{filename}` and the object key plus
  source filename are retained in tender metadata so a GAEB document can be
  rehydrated for later X84 export. Uploads are therefore portable across API
  workers as long as they share the same object store.
- Uploads are limited by `MAX_UPLOAD_SIZE_MB` and pass a ClamAV INSTREAM scan
  before parsing. Scanning fails closed: if clamd is unavailable the upload is
  rejected with 503. Every completed scan outcome (`clean` or `infected`,
  including signature/engine data) is appended to `audit_logs` before parsing,
  so rejected uploads remain auditable.
- `POST /tenders/{id}/workflow` returns `pending_approval` for an unsigned offer
  and `approved` once a correctly signed offer is supplied. `export_path` is
  restricted to `GAEB_EXPORT_DIR`.
- `POST /approvals/{offer_number}/approve` verifies the signature via
  `ApprovalService`; when the payload carries an `invoice` block it renders
  XRechnung UBL and ZUGFeRD/Factur-X CII bytes, stores them in MinIO under
  `offers/{offer_number}/`, and returns their object keys and download URLs.
  `GET /approvals/{offer_number}/documents/{format}` streams the artefacts back.
  Approval and invoice generation are currently in-memory operations (no offer
  row is written yet); generation or storage failures return 422.

## ERPNext / n8n assumptions (P1.4)

- ERPNext uses Frappe's `/api/resource` REST API with token authentication.
  Items are upserted by `item_code`, Suppliers by `supplier_name`; UOM names map
  to the standard site fixtures (`Nos`, `Box`, `Carton`, `Pallet`, `Roll`, `Kg`,
  `Litre`, `Meter`, `Square Meter`). A deployment that renamed or deleted those
  UOM records must seed them first.
- ERPNext 15 has no customer-reference field on `Quotation`. The deterministic
  `title` (`Yasmina <offer-number> | <customer>`) is therefore the quotation
  idempotency key. A quotation is never created unless the offer carries a
  valid Ed25519 approval (verified when the public key is configured).
- `Item` and `Supplier` sync is read-before-write and safe to retry. HTTP
  429/5xx and transport failures are retried; 4xx validation errors are not.
- n8n outbound and inbound requests use the same HMAC scheme:
  `sha256=HMAC_SHA256(secret, "<unix-timestamp>." + raw_body)`. The secret is
  shared by both directions. Callbacks outside
  `N8N_CALLBACK_MAX_AGE_SECONDS` are rejected.
- Idempotency keys are stored in `integration_idempotency` with the request
  SHA-256 and cached response. A replay with the same key and body returns the
  cached response; a different body or operation is rejected with 409.
- A dispatch reservation is committed as `pending` before the webhook call.
  A failed dispatch is marked `failed` and may be retried with the same key.
  A stale `pending` reservation older than
  `N8N_DISPATCH_PENDING_TTL_SECONDS` is reclaimed by the next matching request
  (same operation and request hash); `yasmina-admin reclaim-dispatch-reservations`
  also marks all older rows as `failed` for scheduled operational cleanup.
- Inbound callbacks expect already-normalized canonical `SupplierQuote` JSON;
  `n8n` is responsible for German-text normalization before signing the body.
  Quote ingestion and the idempotency success marker share one transaction.

## Portal scraper assumptions (P2.2)

- Portal discoveries use the added `TenderSourceFormat.PORTAL` value and
  `TenderStatus.PUBLISHED`; the detail URL is stored in `source_reference`.
- CPV filtering is exact on the eight-digit CPV base. A missing check digit is
  accepted, but codes outside `33760000`, `19520000`, `33141420` and `39830000`
  are never persisted, even if they share a prefix.
- The generic HTML parser accepts article/search-result/list rows. Complete
  listing cards need no detail request; cards without a CPV, deadline or client
  are enriched from the detail page before filtering. Metadata that cannot be
  verified is skipped rather than guessed.
- `vergabe.bayern.de` embeds its publication list in an iframe; the scraper
  follows that iframe only when the landing page contains no cards. The federal
  UI is a JavaScript application, so production deployments may point
  `start_url` at a rendered HTML search export while using the same parser.
- `robots.txt` is cached per origin/User-Agent. HTTP 401/403/429/5xx fail closed;
  ordinary 4xx responses (including the portals' current 404 robots.txt) mean
  no restrictions. Request spacing is the larger of the configured delay and
  robots `Crawl-delay`.
- Raw response bytes are archived to MinIO as
  `scrapers/<portal>/<date>/<sha256>.<html|json|bin>` before parsing. Archival
  failure aborts the request instead of silently parsing unarchived data.
- `PortalIngestionBridge` saves metadata through `TenderRepository` and is
  idempotent by `tender_number`; an existing row is not re-ingested. A pipeline
  hook must be injected to hand the committed tender to the processing graph or
  a queue. Portal notifications currently contain no positions or attachments,
  so the pipeline is responsible for fetching and parsing those documents. A
  hand-off failure after the repository commit therefore leaves a persisted row
  for operational review instead of deleting it.

## Live AI, conversions & scheduling assumptions (P3)

- The production API context has no mock LLM. `DEEPSEEK_ENABLED=true` with a
  non-empty `DEEPSEEK_API_KEY` constructs the real OpenAI-compatible client;
  otherwise enrichment is skipped deterministically. Triage is called at the
  start of the LangGraph workflow, before spec extraction. Triage/spec API
  failures are warnings, not fatal exceptions; a negative triage stops the
  workflow with `triage_rejected`.
- PDF uploads call `parse_pdf()` without an injected converter, so production
  uses Docling's real `DocumentConverter` when the `parsing` extra is installed.
  Test doubles remain confined to dependency-injected tests.
- Unit conversion uses explicit packaging facts only. `SupplierQuoteLine.pack_size`
  is interpreted as pieces per source `PACK`/`KARTON`; additional factors can be
  supplied in `attributes` (`units_per_pack`, `packs_per_carton`,
  `units_per_carton`, `cartons_per_palette`, `units_per_palette`,
  `meters_per_roll`). Weight, volume and area units are only converted to the
  same unit; no density or sheet-count assumptions are invented. Missing
  factors raise `UnitConversionError`.
- The scheduler is a dependency-free five-field cron implementation in
  `APP_TIMEZONE`. The default `0 2 * * *` runs `ingest_scraper()` daily through
  `src.worker`. Job failures are logged without terminating the loop. The
  worker exposes an immediate `scrape` command and a long-running `schedule`
  command; production still injects the pipeline hook when a real ingestion
  queue/graph should be triggered.

## Offer persistence & workflow memory assumptions (P4.1)

- `customer_offers` now stores `owner` and `invoice_artifacts` (MinIO object
  metadata). `CustomerOffer` exposes the same fields; the Ed25519 signature
  deliberately excludes them, so artifact/ERP updates do not invalidate an
  approval.
- Approval is idempotent by `offer_number`. The first request persists the
  approved state before invoice/ERP side effects. A replay with the same
  signature and payload hash returns the stored offer and artifacts; a
  different signature/hash returns `409`. A failed invoice/ERP call leaves the
  approved row in place so the client can retry the missing side effect.
- The approval payload accepts an optional `owner` (sales subject). If omitted,
  the signed offer's `owner` is used, then the authenticated approver. Sales
  users can only read offers where `owner == JWT subject`; viewers and admins
  can read all. Approvers are not granted the read routes by default.
- LangGraph uses `SqlAlchemyCheckpointSaver`, a local equivalent of
  `AsyncPostgresSaver`, with checkpoint header/blob/write tables. Project
  Pydantic models, enums and workflow dataclasses are explicitly registered
  with the serializer. The API thread key is
  `tender:<tender_id>:<offer_number>`.
- The two live PostgreSQL tests are skipped unless
  `YASMINA_TEST_DATABASE_URL` is set; CI without a provisioned database still
  runs the mocked offer/checkpoint behaviour tests.

## Portal attachment & ingestion-outbox assumptions (P4.2)

- Attachment harvesting is on by default (`SCRAPER_HARVEST_ATTACHMENTS`) because
  most portals only expose GAEB/PDF files on the detail page. Only links whose
  path/extension looks like PDF, GAEB/XML or ZIP are fetched; at most
  `SCRAPER_MAX_ATTACHMENTS` (10) files of `SCRAPER_MAX_ATTACHMENT_MB` (25) MiB
  are archived per tender. Downloads reuse the robots/rate-limit/User-Agent
  guardrails and are stored under
  `scrapers/<portal>/attachments/<sha256>.<ext>`.
- Attachment metadata (`url`, `filename`, `object_name`, `content_type`, `kind`)
  is copied into tender metadata and into `tender_ingestion_jobs.attachments`,
  so the worker can parse without fetching the portal again.
- The tender row and its one `TenderIngestionJob` are committed in a single
  transaction. `tender_id` is unique, making re-discovery idempotent; when an
  outbox repository is supplied the ingestion bridge does not run the pipeline
  inline.
- Job statuses are `pending`, `processing`, `completed`, `skipped` and `failed`.
  Claims use `FOR UPDATE SKIP LOCKED`; a `processing` lease older than 900
  seconds is treated as a crashed worker and reclaimed. Transient parse/AI
  failures retry with exponential backoff up to `max_attempts` (5) before the
  row becomes `failed`. Missing tenders, unsupported attachments, no extracted
  positions and non-relevant DeepSeek triage results finish as `skipped`.
- `ScraperState.last_scraped_at` records the start of a run for observability;
  the incremental watermark is `last_success_at`, passed as `since` on the next
  run. `last_error` is retained on failure without moving the watermark.
- The four live PostgreSQL outbox tests are skipped unless
  `YASMINA_TEST_DATABASE_URL` is set; the mocked repository/processor tests cover
  enqueue, claim, retry and completion semantics.

## Worker hardening & observability assumptions (P4.3)

- Portal serialisation uses PostgreSQL session-level advisory locks rather than
  a lock table. The key is a deterministic signed 64-bit BLAKE2b digest of
  `yasmina:portal-lock:<lowercase portal>`. Each scrape checks out a dedicated
  connection, calls `pg_try_advisory_lock`, and keeps that connection open until
  the scrape finishes. A competing worker receives `False`, records a `skipped`
  run and continues with the next portal. A crashed process releases the lock
  automatically when PostgreSQL closes the connection.
- SIGINT and SIGTERM only set a cooperative `asyncio.Event`. The current portal
  scrape and the current DeepSeek/Docling job are allowed to finish; the worker
  then releases locks, returns claimed-but-unstarted outbox rows to `pending`
  (decrementing the speculative attempt), and exits. Scheduler idle waits wake
  immediately instead of sleeping until the next cron minute. A second signal
  is treated the same way; there is no hard-cancel path.
- `worker_runs` stores one row per portal scrape and one row per ingestion
  batch, with `run_type` (`scrape`/`ingestion`), resource, status
  (`running`/`succeeded`/`failed`/`skipped`/`cancelled`), start/finish,
  `duration_ms`, `items_processed`, `errors_count`, an error summary and a JSONB
  detail payload. `items_processed` counts successfully parsed/ingested jobs;
  retryable failures increment `errors_count` without incrementing the item
  count. `GET /healthz/worker` reports `degraded` (HTTP 200) for a failed latest
  run or a non-empty dead-letter queue and 503 only if metrics cannot be read.
- Telegram alerting is optional and enabled only when both
  `TELEGRAM_BOT_TOKEN` and `TELEGRAM_APPROVAL_CHAT_ID` are set. A scheduled
  scrape exception sends one alert after the run is recorded; an ingestion job
  that reaches the terminal `failed` state sends one dead-letter alert. Delivery
  is best-effort, retries transient HTTP failures, and never changes the job or
  run status.
- Worker locking, run history and Telegram tests add two live PostgreSQL tests
  alongside the existing outbox/offer checks; the identity task adds three more,
  for a live PostgreSQL suite of twelve tests, all skipped unless
  `YASMINA_TEST_DATABASE_URL` is set.

## Production invoice & billing assumptions (P4.4)

- A `CustomerOffer` has at most one `invoices` row (`offer_id` unique). The
  invoice is linked by `offer_id`; the artifact object keys remain under the
  offer prefix for backward-compatible download URLs.
- Invoice numbers are allocated from `invoice_number_sequences` using a row lock
  (`SELECT … FOR UPDATE`) in the same transaction as the invoice/line inserts.
  An invoice rollback also rolls back the counter, so `INV-YYYY-0001`,
  `INV-YYYY-0002`, … contain no gaps. The yearly counter is capped at `9999`
  and numbering is scoped to the invoice issue date's year.
- `CustomerOfferLine` now carries its own `vat_rate`; `CustomerOffer.total_vat`
  is validated against the line-rate split rather than a single global rate.
  Migration 0007 backfills existing lines from `customer_offers.vat_rate`, so
  legacy single-rate approvals continue to validate and verify.
  `invoices.vat_breakdown` stores an exact string snapshot and
  `invoice_vat_splits` stores one row per rate. Line rates and split rates use
  `Numeric(6, 4)`; monetary values remain `Decimal` with two places.
- Payment and credit state is derived only through repository methods
  (`record_payment`, `record_credit`, `mark_overdue`) with bounded amounts.
  Full payment sets `PAID`; partial payment `PARTIALLY_PAID`; full credit
  `CREDITED`; partial credit `PARTIALLY_CREDITED`. Credit notes never reuse an
  invoice number and are referenced by `credit_note_number`.
- KoSIT validation executes the vendored official XSLT rule sets for both
  EN16931 and XRechnung 3.0.2 CIUS, using Saxon-HE (`saxonche`) locally. Only
  `fatal`/`error` findings block generation; warnings and informational findings
  remain visible in `KoSITValidationReport`. The release and attribution are in
  `src/generators/schematron/kosit/NOTICE`.
- The branded carrier PDF is rendered by `pdf_template.build_branded_pdf` with
  OneEuro, Wolfsburg, DE defaults, German address /
  line / VAT / totals blocks, PDF/A-3 XMP identification and an sRGB output
  intent. Factur-X embedding preserves the XMP metadata and output intent in
  the generated hybrid PDF. A caller may still pass `base_pdf=` for an
  externally certified PDF/A-3 carrier.
- Official invoice/e-invoice generation is guarded by the seller identity:
  `COMPANY_NAME`, `COMPANY_STREET`, `COMPANY_POSTAL_CODE` and `COMPANY_CITY`
  must be non-blank. A missing value returns `422` with the exact missing
  environment variables before any invoice row or XRechnung/ZUGFeRD artifact is
  written; the approved offer remains persisted so the operator can fix `.env`,
  restart the API and retry. `GET /invoices/seller-profile` exposes the same
  readiness state and missing fields for the dashboard warning banner.
- KoSIT requires seller contact name, telephone and e-mail plus buyer/seller
  electronic endpoints; `COMPANY_EMAIL`, `COMPANY_PHONE`, the buyer e-mail and a
  payment account (IBAN) must therefore be configured in production.
- Invoice integration tests create records under the isolated year 2099 and
  clean them up, so they never consume production invoice numbers.

## Identity, RBAC & security assumptions (P4.5)

- `users.roles` is a JSONB list of canonical role values (`admin`, `sales`,
  `approver`, `viewer`). Passwords are hashed with Argon2id (time cost 3,
  64 MiB, parallelism 4) and must contain at least 12 characters by default.
  Raw passwords are never stored or logged. Five failed logins lock the account
  for 15 minutes; the counter resets on success or lock.
- Access tokens are short-lived (15 minutes by default), carry `sub`, `roles`,
  `jti`, `iat`, `exp`, `iss` and `type=access`. Every authenticated request
  checks the `token_blocklist` for the token's `jti`; logout inserts the JTI
  with its expiry so the token cannot be replayed even before `exp`.
- Refresh tokens are opaque 48-byte URL-safe random values. Only their SHA-256
  hex digest is stored. Each refresh rotates the token in the same
  `family_id`; the prior token is marked revoked and linked to its replacement.
  Presenting an already-rotated token is treated as reuse and revokes the whole
  family. Logout can revoke the supplied refresh token. The configured admin
  bootstrap login remains available for local/emergency access and receives an
  access token only; database users receive both tokens.
- The ownership rule is: a sales user may only read/use tenders and offers they
  own. `tenders.owner` is set from the authenticated uploader; `offers.owner` is
  set from the authenticated workflow creator. Admins bypass ownership checks;
  viewers retain documented read access. An existing persisted/tender owner
  takes precedence over client-supplied `owner` fields for the four-eyes check.
- Four-eyes: an approval is rejected when the authenticated subject equals the
  effective owner, or when the signed `approved_by` equals the owner. This is
  enforced in the approval endpoint and in the workflow persistence path; it
  applies even to a user holding both `sales` and `approver` roles.
- Rate limiting uses an in-process token bucket keyed by client IP and scope:
  `/api/v1/auth` (20/min), `/api/v1/tenders/upload` (30/min) and other
  `/api/v1` routes (300/min). A denied request returns `429` with `Retry-After`
  and rate-limit headers. This is intentionally dependency-free; horizontal
  deployments should move the bucket store to Redis for a shared budget.
- Startup calls `validate_security_configuration` before serving: the JWT secret
  must have at least 32 characters, staging/production reject placeholder
  secrets and short admin passwords, Argon2 must be importable, and only
  `argon2id` is accepted. The same check is part of `python -m src.preflight`.
- The three live PostgreSQL identity tests cover user auth, refresh
  rotation/reuse and JTI blocklisting. At the P4.5 milestone this brought the
  live suite to twelve and the default suite to 315; P4.6 adds catalogue and
  service coverage (320 defaults, thirteen live DB tests).

## CI, catalogue seeding & eval assumptions (P4.6)

- The quality job runs `ruff check .`, `ruff format --check .` and `mypy src`
  under the strict configuration in `pyproject.toml`. FastAPI's intentional
  `Depends`/`File`/`Query` calls in argument defaults are exempted from B008;
  external packages without type metadata (lxml, facturx, saxonche, docling,
  asyncpg, sentence-transformers, reportlab, langchain-openai) have explicit
  mypy import overrides rather than broad `Any` suppressions. langchain-openai is
  only imported lazily inside `DeepSeekClient`, so it stays an optional `ai`
  extra while the type checker tolerates its absence.
- The test job uses `pgvector/pgvector:pg16` and `clamav/clamav:stable` services
  plus a MinIO server container. Upstream MinIO stopped serving anonymous Docker
  Hub pulls, so both CI and `docker-compose.yml` use the pinned `pgsty/minio`
  mirror of the official release binaries. The job applies Alembic, creates the
  MinIO bucket, runs `python -m src.preflight --skip n8n` against the real
  services and then the full pytest suite with `YASMINA_TEST_DATABASE_URL`, so
  the live DB tests are mandatory in CI.
- Catalogue files accept CSV/TSV/JSON with at least `article_number` and
  `description`; `supplier` may come from a column or `--supplier`. German
  material/colour/size/unit/package strings pass through the same normalizers as
  tenders before persistence. Upserts key on `(supplier_id, article_number)`.
- `auto` embeddings use an OpenAI-compatible `/embeddings` endpoint when
  `EMBEDDING_API_KEY` or `DEEPSEEK_API_KEY` is configured; otherwise the CLI
  refuses hashing vectors unless `--allow-hash-embeddings` is explicit. `local`
  uses sentence-transformers BGE-M3 via the `catalogue` extra. Hashing vectors
  are deterministic test fixtures, never a semantic production model.
- The embedding text concatenates description, normalized attributes, pack size
  and extra catalogue fields. Vectors must match `EMBEDDING_DIMENSIONS` (1024 by
  default) before any upsert.
- The DeepSeek eval loads four German golden snippets. It always checks dataset
  integrity offline and, when `DEEPSEEK_API_KEY` is present, calls the live
  client and fails below the 85 % field-accuracy baseline. Without a key the
  live accuracy test is skipped, matching the CI secret policy.
- P4.6 adds catalogue unit/live tests, the eval and MinIO/ClamAV smoke tests,
  bringing the default suite to 320 tests and the live PostgreSQL suite to
  thirteen tests; the two service smoke tests run in CI with
  `YASMINA_TEST_SERVICES=1` and the live eval remains key-gated.

## Billing completion & PDF/A-3 conformance assumptions (P4.7)

- `pdf_template.build_branded_pdf` draws the carrier with ReportLab and embeds
  the DejaVu Sans/Bold TrueType faces vendored in `src/generators/fonts/`
  (Bitstream Vera / public-domain license, see `LICENSE_DEJAVU`). Base-14 fonts
  are never referenced, so the document renders identically on every host and
  the PDF/A-3 validator finds a `/FontFile2` for every font resource.
- pypdf post-processing adds `/Lang`, `/MarkInfo`, an sRGB output intent, PDF/A-3
  XMP (`pdfaid:part=3`, `pdfaid:conformance=B`) and trailer file identifiers,
  which veraPDF requires. The CI quality job renders
  `scripts/generate_sample_invoice.py` and runs `verapdf/cli:latest -f 3b`; the
  build fails unless the report's `isCompliant` attribute is `"true"`. This is a
  hard conformance gate, not a warning.
- Invoice lifecycle events live in `invoice_events` and are appended by the
  repositories, never by callers: `ISSUED`, `PAYMENT_RECORDED`, `CREDIT_ISSUED`,
  `STATUS_CHANGED` and `CANCELLED`. Each row carries `(invoice_id, sequence)` as
  a unique key, an optional `amount`, `reference` and JSONB `payload`.
- The event chain hashes canonical JSON of the event fields plus `prev_hash`
  with SHA-256, starting from 64 zeros. `InvoiceEventRepository.verify_chain`
  re-derives every hash, and `GET /invoices/{id}` exposes the resulting
  `event_chain_valid` flag. PostgreSQL triggers block `UPDATE`, `DELETE` and
  `TRUNCATE`, so the log is append-only in the GoBD sense; deletion for tests
  must disable `trg_invoice_events_append_only` explicitly.
- Credit notes have their own gapless `GS-YYYY-XXXX` sequence
  (`credit_note_number_sequences`, yearly, capped at `9999`). They are separate
  from the `INV-` invoice series so a credit note never consumes an invoice
  number, and they reuse the invoice's VAT buckets: the credited amount is
  allocated across rates, and the resulting per-rate corrections are stored on
  the credit note.
- The billing API is intentionally narrow: `GET /invoices` and invoice detail /
  events / credit-note reads are owner-scoped for `sales` and global for
  `viewer`/`admin`; `POST /invoices/{id}/payments` and
  `POST /invoices/{id}/credits` are admin-only because they mutate legal
  payment/credit state. Credit notes have their own gapless `GS-` number and
  receive a ZUGFeRD PDF/A-3 plus XRechnung UBL CreditNote, exposed through the
  credit-note document route (implemented in P7.10).
- The billing tests create records under the isolated year 2099, disable the
  append-only triggers only for teardown and re-enable them before returning, so
  a failed test cannot leave the compliance guard off.
- P4.7 brings the default suite to 323 tests and the live PostgreSQL suite to
  fourteen tests.

## Account lifecycle, MFA & auth-audit assumptions (P4.8)

- TOTP follows RFC 6238 with SHA-1, six digits and a 30-second step; the ±1 step
  window, digits and interval are configurable (`MFA_TOTP_*`). The implementation
  is stdlib-only (`hmac`/`hashlib`) and is validated against the RFC 6238 test
  vectors, so no additional runtime dependency is introduced.
- Enrolled secrets are sealed with Fernet using a key derived from
  `APP_SECRET_KEY` (`sha256(app_secret_key)`). Losing or rotating that key makes
  existing enrolments undecryptable; the account then has to re-enrol, which is
  safer than silently accepting an unusable second factor.
- `users.mfa_last_step` stores the highest accepted time step. A code whose step
  is not strictly greater is rejected even if the HMAC still matches, so a
  captured code cannot be replayed inside its validity window. The same counter
  drives `POST /auth/mfa/verify` and the login challenge.
- MFA stays disabled between `POST /auth/mfa/setup` and
  `POST /auth/mfa/verify`, so an interrupted enrolment cannot lock a user out.
  `POST /auth/mfa/disable` requires both the account password and a live code
  and revokes every refresh session afterwards.
- The bootstrap admin (`API_ADMIN_*`) is configuration, not a database row, so it
  cannot enrol MFA, change its password through the API or hold refresh tokens.
  It remains an emergency access path and its password is managed by the
  deployment configuration.
- Password reset tokens are `secrets.token_urlsafe(32)` values stored only as
  SHA-256 hashes, with `expires_at`, `used_at`, `issued_by` and `requested_ip`.
  Issuing a new token invalidates the previous unused token for that account.
  Consumption is atomic (`SELECT … FOR UPDATE`), single-use, and revokes all
  refresh sessions. The new password is validated before the token is burned.
- `POST /auth/password/reset/request` always returns `202` without a token to
  avoid account enumeration. Delivery uses the existing Telegram notifier
  (`TELEGRAM_BOT_TOKEN` + `TELEGRAM_APPROVAL_CHAT_ID`); when that channel is not
  configured the token is issued but not delivered, and an operator uses the
  admin endpoint instead. No SMTP/email integration exists yet.
- `POST /auth/users/{username}/password/reset` is admin-only and returns the raw
  token once for out-of-band handover. This is equivalent to the existing
  privilege of creating users with a chosen password, and it is audited.
- Authentication audit events are written through the existing hash-chained
  `audit_logs` service: `USER_LOGIN_SUCCEEDED`, `USER_LOGIN_FAILED`,
  `USER_LOGOUT`, `USER_LOGGED_OUT_ALL_DEVICES`, `USER_CREATED`,
  `USER_PASSWORD_CHANGED`, `USER_PASSWORD_RESET_REQUESTED`,
  `USER_PASSWORD_RESET_COMPLETED`, `USER_MFA_ENABLED`, `USER_MFA_DISABLED` and
  `SYSTEM_TOKEN_CLEANUP`. Passwords, reset tokens and TOTP secrets are never
  included in payloads. A failed audit append surfaces as a server error rather
  than succeeding the request, so identity events are not silently dropped.
- `yasmina-admin purge-auth-tokens` deletes refresh tokens whose `expires_at` has
  passed and revoked sessions older than `AUTH_TOKEN_RETENTION_DAYS` (7), expired
  `token_blocklist` rows and used/expired password reset tokens. `--dry-run`
  counts the same predicates without deleting. Each real run appends a
  `SYSTEM_TOKEN_CLEANUP` audit entry with the counts.
- P4.8 brings the default suite to 339 tests and the live PostgreSQL suite to
  twenty tests.

## Deployment & observability assumptions (P5.1)

- The production image is a two-stage build on `python:3.12-slim`. The builder
  resolves the selected extras into `/opt/venv`; the runtime stage keeps the
  virtualenv, `/app/src`, Alembic files and `libpq5`/`postgresql-client`/`curl`/
  `tini`. The application runs as UID/GID `10001` (`yasmina`) with `tini` as
  PID 1.
- `INSTALL_EXTRAS` defaults to `ai,e-invoicing,parsing` so the image supports
  DeepSeek, Factur-X/XRechnung, Docling and pyGAEB out of the box. Because
  Docling pulls PyTorch, the default image is large; the CI Docker job builds
  `ai,e-invoicing` to keep the gate fast, and operators can drop `parsing` when
  PDF/GAEB ingestion is not required.
- Bytecode is compiled at build time (`compileall`) for both `src` and
  site-packages; the runtime sets `PYTHONDONTWRITEBYTECODE=1` so the root
  filesystem can be mounted read-only. Uvicorn runs with `--no-access-log`
  because `RequestContextMiddleware` already emits one structured JSON access
  line per request, avoiding duplicates.
- `docker-compose.prod.yml` intentionally keeps secrets in a git-ignored
  `.env.prod` (`env_file:`) rather than Docker secrets: the stack is designed
  for a single-host Compose deployment, and Docker secrets require Swarm or
  external secret drivers. The file also feeds `docker compose --env-file`, so
  interpolation of `API_HOST_PORT` and `INSTALL_EXTRAS` works.
- Only the API binds a host port (`127.0.0.1:8000` by default). PostgreSQL,
  MinIO and ClamAV have no published ports and share the `internal: true`
  `backend` network. Resource limits use `deploy.resources`, which `docker
  compose up` honours for non-Swarm deployments (Compose v2).
- The API container applies migrations before starting uvicorn. That is
  convenient for single-host deployments but means a failed migration keeps the
  API down (fail closed); multi-replica deployments should run
  `alembic upgrade head` once as a separate job instead.
- Logging defaults to JSON (`LOG_FORMAT=json`) with `timestamp`, `level`,
  `logger`, `message` and any structured `extra=` fields. `X-Request-ID` is
  honoured from incoming proxies or generated, echoed on the response and
  included in the access log together with method, matched route template,
  status, duration and client address. `LOG_FORMAT=text` remains available for
  local terminals.
- Metrics use the `prometheus-client` default registry, so the Python process
  and platform collectors are exposed alongside the application metrics.
  HTTP labels use the matched route template to bound cardinality (unmatched
  paths become `unmatched`), and `/metrics` is excluded from its own counters.
  The endpoint is unauthenticated like standard Prometheus scrape targets; it
  must be restricted at the network/proxy layer. `METRICS_ENABLED=false` removes
  both the middleware and the endpoint.
- LangGraph metrics are recorded per workflow HTTP execution with a normalized
  status (`pending_approval`, `approved`, `rejected`, `error`, `other`). They
  cover end-to-end workflow duration, not individual node timings; per-node
  tracing remains the job of the LangGraph checkpointer and application logs.
- Backups use `pg_dump --format=custom` and encrypt the archive with Fernet
  (AES-128-CBC + HMAC-SHA256) derived directly from `BACKUP_ENCRYPTION_KEY`, so
  the key must be a valid Fernet key (`python -m src.admin generate-backup-key`).
  Rotating the key makes old objects undecryptable unless the previous key is
  retained out-of-band; there is deliberately no key hierarchy in this task.
- The backup object key contains the UTC date and a random suffix; retention
  deletes objects older than `BACKUP_RETENTION_DAYS` only after the new upload
  succeeds, and prune failures are logged without failing the run. The dedicated
  `BACKUP_BUCKET` is created by `minio-init` in the prod stack and on demand by
  the storage client (`put_bytes` ensures the bucket exists).
- A successful backup appends `SYSTEM_BACKUP_COMPLETED` to the audit log. If the
  audit insert fails, the backup object is already stored; the CLI logs the
  audit failure and still reports the upload, because the backup artifact is the
  primary outcome.
- `pg_dump`/`pg_restore` must match the PostgreSQL major version. The runtime
  image installs Debian's `postgresql-client` (16 on `python:3.12-slim`), which
  matches the pinned `pgvector/pgvector:pg16` server. Restores require
  decrypting the object first and running `pg_restore` against a
  `postgresql://` DSN.
- P5.1 brings the default suite to 359 tests; the live PostgreSQL suite remains
  at twenty tests, and CI additionally builds the production image and verifies
  the non-root UID, importability and precompiled bytecode.

## Catalogue operations & seeding assumptions (P5.2)

- `catalog_articles.manual_overrides` is a JSONB list of field names an operator
  pinned (for example `["description", "unit_price_net"]`). A seed import writes
  only fields it actually supplies and never overwrites a pinned field unless
  `--ignore-manual-overrides` is passed; that repair mode also removes the pins
  it rewrote, so subsequent imports behave normally again.
- Omitted import fields never clear existing data. `NULL` material/colour/unit,
  a missing pack size and the implicit `NOT_APPLICABLE` glove size are treated as
  "not supplied". Explicitly clearing a value is an administrative edit, not an
  import side effect.
- `attributes` merge key-by-key (existing keys retained, incoming keys win on
  collision) unless `attributes` itself is pinned, in which case the whole map
  is protected. Identity fields `supplier`/`article_number` are immutable in the
  merge: changing them creates a new article, which is why the database unique
  constraint is the final duplicate guard.
- Duplicate rows inside one file collapse to the last occurrence and are
  reported as `duplicates`; this keeps a single `INSERT … ON CONFLICT` target per
  article. Supplier names are matched case-insensitively for duplicate detection
  but stored exactly as supplied for existing suppliers.
- `catalog_articles.last_imported_at` and `embedding_model` record provenance for
  operators; the merge does not use them to decide updates.
- Embedding batches are executed by `src/services/embedding_pipeline.py`, which
  owns retry/backoff and progress reporting. Providers classify HTTP 429 as
  `EmbeddingRateLimitError` (with `Retry-After` in seconds when present) and
  timeouts/transport/5xx errors as `EmbeddingTransientError`; the pipeline
  retries those (`EMBEDDING_MAX_RETRIES`) with exponential backoff capped at 30
  seconds, then fails with the batch index. Non-retryable errors fail immediately.
- Progress is written to stderr: an in-place line on a TTY, structured log
  records otherwise, so `--json` command output on stdout stays machine-readable.
  Hashing embeddings remain refused without `--allow-hash-embeddings`, including
  during reindex; a reindex `--dry-run` only counts candidates and therefore does
  not require provider credentials.
- `reindex-catalog` pages by primary key (`id > last_id`) and updates only
  `embedding`, `embedding_model` and `updated_at`. It never inserts or deletes
  rows, commits per page, and is restartable. With an unchanged product text the
  new vector is deterministic for local/openai providers; upgraded models
  naturally produce different vectors for every row. `--only-missing` restricts
  the pass to rows whose embedding is `NULL`; `--respect-overrides` skips rows
  whose `embedding` field is manually pinned. Each successful run appends
  `SYSTEM_CATALOG_REINDEXED` with processed/skipped/model counts.
- The golden extraction dataset now holds 19 German snippets across paper towels,
  gloves (nitrile and latex) and garbage bags. The offline integrity test asserts
  category coverage (at least four per category), unique ids and enum-valid
  expectations; the live DeepSeek accuracy gate remains at 85 % field accuracy.
- P5.2 brings the default suite to 376 tests and the live PostgreSQL suite to
  twenty-four tests.

## Security hardening, Redis & load-testing assumptions (P5.3)

- Distributed rate limiting keeps the token-bucket semantics but evaluates the
  bucket atomically in Redis with a Lua script (`HGET`/`HSET` on `tokens` and
  `updated_at`, `PEXPIRE` of one window). All replicas therefore share one
  budget per `scope:client`; keys are prefixed `yasmina:ratelimit:`.
- The Redis limiter uses `time.time()` (wall clock) rather than `monotonic()`
  because the timestamp must be comparable across processes/hosts. Small clock
  skew between API replicas can shift refill by milliseconds, which is
  acceptable for rate limiting; NTP-synchronised hosts are assumed.
- Backend selection: `RATE_LIMIT_BACKEND=auto` (default) uses Redis when
  `REDIS_URL` is set and the in-process bucket otherwise. Explicit `redis`
  without a URL fails Settings validation, and the production compose sets
  `RATE_LIMIT_BACKEND=redis` with a password-protected Redis service.
- Redis failures are handled explicitly: `RATE_LIMIT_FAIL_OPEN=true` (default)
  allows traffic and logs a warning when Redis is unreachable; `false` returns
  429/1s. This is a deliberate availability/security trade-off, configurable per
  environment.
- `TRUST_PROXY_HEADERS` defaults to `false`. When enabled, the left-most valid
  address in `X-Forwarded-For` wins, with `X-Real-IP` as fallback; invalid or
  missing values fall back to the socket peer. Operators must only enable it
  when the API is not directly reachable, otherwise clients can spoof their
  identity and evade per-IP budgets. The prod example enables it because the API
  is published on loopback behind a proxy.
- The API builds the Redis client lazily on the first rate-limited request so
  the async connection pool binds to the serving event loop; the application
  lifespan closes it on shutdown.
- CI's `security` job runs Bandit over `src` with a medium/high threshold
  (`-ll`). Low-severity observations (asserts, B105 false positives on audit
  event names, an intentional `try/except/pass` fallback in PDF extraction) stay
  in the report but do not fail the build; raising the gate to `-l` would
  require individual `# nosec` annotations.
- Trivy scans the built image for OS and Python package vulnerabilities and
  fails on fixable CRITICAL/HIGH findings. The runtime image removes `pip`,
  `setuptools` and `wheel` from both the base interpreter and the virtualenv,
  which removes the fixable `setuptools` CVE and reduces the attack surface; no
  `pip install` is possible inside the running container.
- The load test is an operator tool, not part of the default suite. It uses the
  optional `performance` extra (`locust`), authenticates a database user with MFA
  disabled, and requires `YASMINA_LOAD_TENDER_ID` to exercise the pgvector match
  endpoint. Credentials are supplied via environment variables and never
  committed. The scenario asserts nothing automatically; it produces Locust
  HTML/CSV reports plus `/metrics`, `pg_stat_activity` and Redis
  `INFO commandstats` for interpretation.
- P5.3 brings the default suite to 390 tests; the live PostgreSQL suite stays at
  twenty-four tests and CI additionally runs two live Redis rate-limit tests
  (`YASMINA_TEST_REDIS_URL`).

## Operations dashboard assumptions (P5.4–P5.5)

- The dashboard is a separate Vite SPA in `frontend/`, not bundled into the API
  image. In development it uses the Vite `/api` proxy to `127.0.0.1:8000`, so
  the browser stays same-origin. For separate hosting, `VITE_API_BASE_URL`
  points at the backend, `CORS_ALLOWED_ORIGINS` must list the dashboard origin
  and `CORS_ALLOW_CREDENTIALS` is enabled because the refresh token is a cookie.
  Both hosts should share a site (for example `ops.example.com` and
  `api.example.com`) because the cookie is `SameSite=Strict`; serve them over
  HTTPS and set `REFRESH_COOKIE_SECURE=true`.
- React 18 is pinned although the Vite template ships React 19; Tailwind is
  pinned to v3 so the classic `tailwind.config.ts` and shadcn/ui token setup stay
  explicit. shadcn primitives are vendored under `src/components/ui` (Radix
  primitives + `class-variance-authority`) instead of running the interactive
  `shadcn` CLI, keeping the build reproducible in CI.
- Strict TypeScript is enforced (`strict`, `noUncheckedIndexedAccess`,
  `exactOptionalPropertyTypes`). Decimal money fields arrive as strings from
  Pydantic/v1 serializers and are typed as strings; the UI formats them with
  `Intl.NumberFormat`. No `any` is used in application code.
- Access tokens are kept in memory only. The refresh token is an `HttpOnly`,
  `SameSite=Strict`, optionally `Secure` cookie scoped to
  `REFRESH_COOKIE_PATH` (default `/api/v1/auth`); it is never returned in JSON.
  `/auth/refresh` rotates the cookie and `/auth/logout` clears it. A page reload
  restores the session by calling `/auth/refresh` with `withCredentials: true`.
  The request-body `refresh_token` fallback is retained for tests and non-browser
  clients, with the cookie taking precedence when both are present. Cross-site
  cookies are out of scope; document that deployments must be same-site.
- The Axios interceptor performs a single-flight refresh on `401`, retries the
  original request once, and emits a session-expiry event when refresh fails.
  `403` and `429` (with `Retry-After`) surface as Sonner toasts; FastAPI
  validation `detail` arrays are flattened into one message.
- MFA is detected from the `X-Yasmina-MFA-Required` response header on the login
  `401`, so the header is explicitly exposed by CORS. The login form then
  submits `totp_code` with the same credentials.
- The overview reads `GET /ops/summary` (owner-scoped for sales) and
  `GET /ops/activity` (admin/viewer only, newest 25 audit rows by default). Sales
  users therefore see KPI cards and billing totals for their own data, while the
  global audit stream stays hidden. `/ops/summary` returns money as strings
  (`gross_invoiced`, `gross_paid`, `currency`) to preserve decimal precision.
- The tender board uses `GET /tenders` (pagination + status filter, owner-scoped
  for sales) and the detail sheet uses `GET /tenders/{id}` plus
  `GET /tenders/{id}/document` for the original GAEB/PDF stream. Matching runs
  on demand through `POST /tenders/{id}/match`; results include lexical,
  semantic and hybrid scores and are not cached server-side.
- Linked pricing offers are found with `GET /offers?tender_id=...` (new optional
  filter) so the dashboard does not have to page the entire offer list. Totals
  shown in the UI are the server-computed net/VAT/gross values; the client never
  recalculates prices. Freight and pallet surcharges are now modelled by the
  deterministic pricing engine as zero-margin offer lines and are included in
  the VAT split and invoice line items; the UI labels them as surcharges.
- Invoice documents are served directly by
  `GET /invoices/{id}/documents/{zugferd|xrechnung}`; the API resolves
  `invoice.offer_id` to the offer number internally, so the browser does not
  chain offer lookups. PDF/A-3 and XRechnung generation still happens during the
  approval workflow, and a missing artifact returns `404`.
- The "Mark as paid" action is only rendered for admin accounts and posts to
  `POST /invoices/{id}/payments`; the server remains the authority on RBAC and
  overpayment validation.
- React Query retries once for transient errors but never for 401/403/404/429.
  Query keys are namespaced by resource; server state is cached for 30 seconds.
- The frontend CI job runs `npm ci`, `oxlint`, `tsc -b && vite build` and the
  Playwright suite (PostgreSQL/MinIO/ClamAV, migrations, seeded API and Vite). It
  does not deploy a production static host.
- The suite runs with live PostgreSQL, Redis, MinIO and ClamAV enabled in CI.

## E-invoicing assumptions (P2.1)

- Invoice lines use the shared `UnitOfMeasure`; UBL/CII unit codes are mapped to
  UN/ECE `C62`, `KGM`, `LTR`, `MTR` and `MTK`.
- XRechnung buyer reference (BT-10) is validated as a Leitweg-ID: 5–46
  characters, coarse/fine/check segments and ISO 7064 MOD 97-10 check digits.
  Private B2B references can bypass the Leitweg check explicitly.
- ZUGFeRD/Factur-X CII XML is validated against the Factur-X EN16931 XSD bundled
  with the `factur-x` library. The default carrier is now the branded PDF/A-3
  template from `src/generators/pdf_template.py`; `base_pdf` remains available
  for an externally certified carrier (see P4.4).
- VAT is grouped per rate; the invoice model enforces line, net, VAT and gross
  reconciliation.

## Resolved questions for spec reconciliation (P7.9)

The six questions left open in earlier phases are now decided and enforced by
Pydantic schemas, database constraints and/or documented service rules:

1. **Source-format naming.** The canonical `TenderSourceFormat` values are
   `GAEB_X83`, `GAEB_D83`, `GAEB_X84`, `PDF_DOCLING`, `PORTAL`, `API` and
   `MANUAL`. They are stored verbatim in `tenders.source_format`, and migration
   `0015` adds `ck_tenders_source_format_valid` so a non-canonical string cannot
   reach the database even outside the API.
2. **Supplier-quote shape.** Both modes are supported and intentional:
   `tender_id IS NULL` marks a free-standing/catalogue quote, while a quote with
   `tender_id` may link each line to a `tender_item_id`. `tender_item_id` stays
   nullable so a tender-bound quote can still include a catalogue substitute; the
   workflow only consumes lines whose `tender_item_id` matches a tender position.
3. **Margin semantics.** The header `margin_rate` is the requested/default
   margin; each offer line carries its own effective `margin_rate` (products use
   the request value, freight/pallet use `0.0000`). The schema therefore does
   not require line margins to equal the header. Margins are decimal fractions
   with at most four decimal places (`0.1500` = 15 %), enforced by
   `MarginRate`/`OfferRequestPayload` and `NUMERIC(6,4)` columns.
4. **Thickness units.** Every `TenderItem` stores `thickness_mm` in
   millimetres, regardless of product family. Parser/LLM inputs accept `mm` or
   `µm` and convert to mm; the field is bounded to `0.001–2.000` mm with three
   decimal places. Migration `0015` renames the old µm column and converts
   existing values by dividing by 1000.
5. **Approval roles and four-eyes.** Only the `approver` or `admin` role may
   call `POST /approvals/approve`; `approved_by` is always the authenticated
   principal (server-side signing), never a client-supplied name. The approver
   must differ from the offer owner/tender creator (case-insensitive), enforced
   in the route and as a `CustomerOffer` schema invariant. `admin` can approve,
   but not their own offer; `sales` and `viewer` cannot approve at all.
6. **Embedding model and dimension.** Production uses `BAAI/bge-m3` at `1024`
   dimensions, matching the pgvector `vector(1024)` column and HNSW index. The
   setting remains overridable for tests/alternative providers, but changing it
   for a production database requires a schema migration; it is not a per-request
   option. The catalogue records the embedding model per article.

## Hash-chained audit log

`audit_logs` is append-only (UPDATE/DELETE/TRUNCATE blocked by triggers) and
chained with SHA-256 over canonical JSON including `occurred_at`, `event_type`,
`actor`, `entity_type`, `entity_id`, `payload` and `prev_hash` (the database
`id` is deliberately excluded so the hash is stable before insert). Appends are
serialized with a PostgreSQL advisory lock inside the same transaction, so the
chain remains linear across concurrent writers. `audit_entry_hash` is exposed
for deterministic fixture and chain-verification tests.

## Portal expansion assumptions (P6.3)

- `config/portals.yaml` is the source of truth for the verified nationwide
  catalogue: the 16 state portals plus the federal Bekanntmachungsservice
  (`bund`) and TED (`ted`), 18 targets in total. Each target names an engine
  (`cosinex`, `netserver`, `rib`, `sh`, `thueringen`, `standard`) or an API
  adapter and may add `region`, `portal_code`, `domain`,
  `request_delay_seconds`, `max_pages` and an optional `api` block. Duplicate
  ids and non-HTTP(S) URLs are rejected at load time. The 102 stale city,
  university, ministry and commercial entries live in
  `config/portals.legacy.yaml`, are not loaded and are not counted as coverage.
- Fifteen targets are enabled: 13 state portals plus `bund` and `ted`. The three
  disabled states are settled policy decisions rather than untested discovery
  targets: Hessen and Brandenburg are `robots_restricted`, and Sachsen-Anhalt is
  `browser_required_deferred`. Enabling any of them later requires a new
  explicit decision, not merely a successful probe. All other targets carry
  `metadata.verified: true`.
- Engine classes share the generic HTML parser but tune card selectors, detail
  hints and iframe handling. Portal-specific class identity is derived
  dynamically from the target, so no Python class is required per municipality.
- The API preference supports configured JSON/XML feeds, the Bund
  Bekanntmachungsservice POST API (paginated), the TED v3 POST search API and
  the Hamburg supplier-portal token/session API. If an API fails and
  `fallback_to_html` is true, the worker scrapes the HTML engine and records the
  API error in the scrape report; Bund, TED and Hamburg otherwise stay on their
  structured APIs.
- Cross-portal deduplication hashes `v1|normalized title|normalized client|
  UTC deadline date`. The date (not the exact minute) is deliberate because
  syndicated feeds often round or shift the deadline time. `tenders.dedup_hash`
  has a unique constraint; the migration backfills existing rows and leaves
  historical duplicates with a null hash (the first row is canonical).
  Portal-specific `tender_number` remains the first-line check.
- Per-domain spacing and locks use Redis when `REDIS_URL` is set:
  `yasmina:scrape:domain:*` for request spacing and
  `yasmina:scrape:domain-lock:*` for one in-flight scrape per domain. Without
  Redis, process-local versions preserve the same semantics for local use.
  PostgreSQL advisory locks still prevent the same portal from being scraped
  twice across workers.
- Discovery runs in batches of `SCRAPER_MAX_CONCURRENT_PORTALS` (default 6).
  Network/attachment work is concurrent across domains, while database
  persistence and outbox writes stay sequential on one session. A portal
  failure is isolated and logged; other targets and the ingestion pass continue.
- Attachment harvesting remains enabled by default but scraped files are not
  passed through ClamAV (only `POST /tenders/upload` is scanned). This remained
  a P6.3 follow-up and is closed by P6.4 below.

## Ingestion security and ERP hardening assumptions (P6.4)

- Scraped PDF/GAEB attachments are downloaded into memory, streamed through
  ClamAV INSTREAM, and only then written to the ingestion work directory. A
  scanner/connection error fails closed and leaves the job retryable; a
  positive scan discards the bytes before Docling/pyGAEB, marks the
  `TenderIngestionJob` terminal `failed` with `quarantined=true`,
  `quarantine_reason` and a `SECURITY:` error, and appends
  `SYSTEM_SECURITY_ALERT` to the hash-chained audit log. The audit payload
  contains the filename/object key/signature/job/portal, never file bytes.
- Malware rejections count as hard failures for the run record so operators
  notice them; they are not retried.
- Approval no longer calls ERPNext inline. It writes one unique
  `quotation_sync_jobs` row per offer and returns `erpnext.status = "queued"`
  with the job id. The background worker claims with
  `FOR UPDATE SKIP LOCKED`, retries `ERPNextError` with exponential backoff
  (`QUOTATION_SYNC_BACKOFF_SECONDS`, capped at one hour) and moves the job to
  `failed` after `QUOTATION_SYNC_MAX_ATTEMPTS`. Missing credentials leave the
  queue untouched; jobs that become unconfigured are marked `skipped`.
- The offer's `erpnext_quotation_name` is only updated after a successful
  quotation creation. The worker stages the offer update and
  `ERP_QUOTATION_CREATED` audit event in the same transaction as the job
  completion; a failure rolls back and retries. The deterministic ERPNext
  quotation title keeps retries idempotent.
- Admin catalogue overrides are exposed at
  `GET/POST /api/v1/admin/catalog/overrides`. The POST payload resolves the
  article by `(supplier_name, article_number)`, validates fields against
  `MERGEABLE_FIELDS`, and supports `add`, `replace` and `clear` modes. An
  empty `clear` removes every pin. Responses include the current override list
  and article metadata.

## ERPNext multi-document outbox assumptions (Phase 4)

- Migration `0036_phase4_erpnext_outbox` generalizes `quotation_sync_jobs`
  instead of adding five parallel tables: rows gain `doctype`, `reference_type`,
  `reference_id` (backfilled from `offer_id`) and a JSONB `payload`, `offer_id`
  becomes nullable, and the unique `offer_id` constraint is replaced by
  `(doctype, reference_type, reference_id)`. `quotation_name` is reused as the
  generic created-document name; no per-entity ERPNext columns were added to
  offers, purchase orders or invoices.
- Only `Quotation` rows keep the offer foreign key. Sales Order rows carry
  `reference_type=customer_offer` plus the offer id in both `reference_id` and
  `offer_id`; Purchase Order rows use `purchase_order`, supplier invoices use
  `supplier_invoice`, and Sales Invoice/Payment Entry use `customer_invoice`.
- `ERPNextClient` idempotency keys are deterministic natural keys, so a worker
  crash after ERPNext created the document but before the job completed cannot
  duplicate it: Sales Order `po_no=YAS-<offer_number>`, Purchase Order
  `remarks="Yasmina PO <po_number>"`, Sales Invoice
  `remarks="Yasmina invoice <invoice_number>"`, Purchase Invoice
  `bill_no=<invoice_number>` + `supplier`, Payment Entry
  `reference_no=<payment reference|invoice number>` + `party`. A duplicate
  response (`409`/`417`) falls back to looking the document up by the same
  filters.
- HTTP requests never call ERPNext. Offer acceptance, invoice issuance (manual
  and approval-time), payment recording, PO send and supplier-invoice approval
  only commit an outbox row through `queue_erpnext_document`; the response adds
  an `erpnext` object (`status="queued"`, `doctype`, `job_id`, `created`,
  `reference`). Repeating the action is idempotent because the job lookup is by
  document reference.
- Payment Entries take `paid_amount` from the queued `payload["amount"]`
  (the amount actually recorded), falling back to the stored invoice
  `paid_amount` and then its gross total; the payment `reference` is forwarded
  as `reference_no`.
- The worker dispatches per doctype, resolves the source row through the offer,
  invoice or procurement repository, skips rows that disappeared or an
  unsupported doctype, and audits
  `ERP_SALES_ORDER_CREATED`/`ERP_PURCHASE_ORDER_CREATED`/
  `ERP_SALES_INVOICE_CREATED`/`ERP_PURCHASE_INVOICE_CREATED`/
  `ERP_PAYMENT_ENTRY_CREATED` with the reference, document name, job id and
  attempt. Retry/backoff, stale-lease reclaiming and the terminal Telegram alert
  are unchanged.
- `/ops/outbox` exposes `doctype`, `reference_type`, `reference_id`,
  `document_name` (alias of `quotation_name`), a `doctype` filter and
  `doctype_counts`; `/ops/outbox-status` adds `doctypes`. The dashboard labels
  each row with its document type, shows the ERPNext document name, links only
  offer-backed rows into `/offers`, and offers the same retry action for every
  document type.
- `ERPNEXT_ENABLED=false` disables the client globally (outbox rows stay
  pending); the worker still leaves the queue untouched when the client is not
  configured. Optional Payment Entry ledger accounts are configured through
  `ERPNEXT_PAYMENT_PAID_FROM`/`ERPNEXT_PAYMENT_PAID_TO`; all other document
  types reuse the configured company and price lists.

## Frontend admin parity and local edge assumptions (P6.5)

- The dashboard Catalogue Admin page is restricted to the `admin` role in both
  the navigation and the route guard. The backend remains the authority and
  returns `403` for every non-admin request.
- The override dialog posts the exact backend contract
  (`supplier_name`, `article_number`, `fields`, `mode`) and treats an empty
  field list in `clear` mode as "remove every pin". The UI shows the backend
  validation error for unknown fields or missing articles.
- `/ops/outbox-status` is admin/viewer only and returns
  `{quotation_sync: {pending, processing, succeeded, failed, skipped}, total}`.
  Sales users do not receive the widget because ERPNext connectivity is a
  platform-operator concern.
- `Dockerfile.frontend` builds the Vite bundle with Node 22 and copies `dist/`
  into a Caddy 2.10 image. Caddy serves the SPA with history fallback and
  reverse-proxies `/api/*`, `/docs*`, `/openapi.json` and `/redoc*` to the
  Compose network alias `yasmina-api:8000`.
- Local HTTPS uses `localhost` + `tls internal`. The certificate is signed by
  Caddy's local CA and stored in the `caddy_data` volume. Browsers must accept
  the certificate once (or the CA can be imported into the host trust store).
  HSTS is still sent, so use `https://localhost` after accepting it.
- `REFRESH_COOKIE_SECURE=true` remains enabled for the production compose
  profile; the SPA and API are same-origin through Caddy, so the
  `SameSite=Strict` cookie flows normally. `CORS_ALLOWED_ORIGINS=https://localhost`
  is only needed for direct API access.
- Caddy exposes ports `80`/`443`; the API remains bound to
  `127.0.0.1:8000` for local debugging. Caddy runs read-only with a
  `NET_BIND_SERVICE` capability and no-new-privileges. Replacing `localhost`
  with the public hostname and removing `tls internal` is the production
  deployment change.

## Offer & approval workspace assumptions (P7.4)

- Offer reads are owner-scoped only for *pure* sales users. A principal holding
  `approver` (or `admin`/`viewer`) sees every offer, including a dual-role
  `sales` + `approver` user; enforcing owner scoping there would make four-eyes
  approval impossible. The approval endpoint remains the authority on the
  four-eyes rule.
- `GET /offers` accepts an optional exact-match `owner` filter for
  approver/viewer/admin. Pure sales users have the filter ignored and are always
  scoped to their own subject, so a crafted `?owner=` cannot escape ownership.
- `GET /offers/{id}` adds a server-computed `vat_breakdown` (`rate`,
  `taxable_amount`, `tax_amount`) built from the offer lines with the same
  `Decimal`/`q2` rounding as `CustomerOffer.total_vat`. The dashboard never
  re-derives financial values from string fields.
- The `/offers` workspace pages 25 rows with status and owner filters, a
  container-query stacked table and a detail side panel (server VAT breakdown,
  signature state, line items). `?offer=<id>` deep-links the panel and is used by
  the Outbox row link.
- The approval dialog is the project's pinned Radix dialog primitive, which
  supplies the native-`<dialog>` contract (top layer, inert page, focus
  containment and return, Esc/overlay dismissal). It is named by `DialogTitle`
  and described by `DialogDescription`, focuses Cancel as the safe action, and
  never hand-rolls a focus trap or `aria-modal`. A four-eyes rejection is shown
  inline with `role="alert"` while the dialog stays open; success closes the
  dialog, toasts and invalidates the offer list, detail and ops widgets.
- The Approve action is offered for `DRAFT`/`PENDING_APPROVAL` rows to
  approver/admin only. Self-owned rows keep the action enabled but warn that the
  server will reject the signature, so the documented 403 path is reachable and
  displayed rather than hidden by client-side logic.
## Invoice issuance from the approval console (P7.5)

- The approve dialog exposes a collapsed "Generate e-invoice" section. Collapsed
  (the default) keeps the previous behaviour: sign and queue ERPNext without an
  invoice. Enabling it builds an `InvoiceRequestPayload` and appends it to the
  same `POST /approvals/approve` request, so the operator performs signing and
  invoicing as one action even though the backend persists the approval before
  generating artifacts.
- Client validation only mirrors cheap UX constraints (required buyer
  street/city/postal code, two-letter country, 5-46 character buyer reference,
  due date, e-mail shape, field max length). Leitweg-ID MOD-97-10 checks,
  KoSIT/Schematron rules and all tax math stay server-side; the browser
  validation is never a security boundary.
- Validation timing follows the pinned guidance: errors appear after `blur` or a
  submit attempt, clear as soon as the field becomes valid, `aria-invalid` and
  the error entry in `aria-describedby` exist only while the message is visible,
  and a failed submit moves focus to the first invalid field plus a form-level
  `role="alert"` summary. The form uses `noValidate` so the custom messages (not
  browser bubbles) are what users see; `required`, `type="email"`, `maxLength`
  and `autocomplete` remain on the controls for assistive tech and autofill.
- A `422` whose detail contains `e-invoice generation failed` means the approval
  was persisted: the dialog stays open, invalidates offers/invoices/`ops`, explains that
  the offer is approved, and permits resubmission, which the replay path uses to
  retry artifact generation. Any other 422/403 is shown without the "saved"
  claim.
- On success the toast includes the returned artifact object keys and download
  URLs, and `['invoices']` plus `['ops']` are invalidated so the invoice list and
  dashboard widgets refresh.
## Playwright golden-path E2E assumptions (P7.6)

- `scripts/seed_e2e.py` refuses non-test databases: the target name must contain `test`, `e2e`, `ci`, `mig` or `tmp`, or match `YASMINA_TEST_DATABASE_URL`; otherwise it exits 2 before writing rows. This prevents Playwright fixtures from polluting the dev, staging or production database. It writes users, a published
  tender, a `PENDING_APPROVAL` offer (owner `e2e-sales`), a second DRAFT offer
  and one terminal `FAILED` quotation-sync job, then emits
  `frontend/tests/e2e/.fixtures.json`. It never calls the API, MinIO, the
  outbox worker or the scheduler; it only uses the existing repositories/ORM.
- Every run gets a unique suffix (default UTC timestamp, CI uses
  `run_id-run_attempt`) so usernames, tender numbers, offer numbers and the
  tender `dedup_hash` cannot collide on reruns. The fixture file and Playwright
  artefacts are git-ignored.
- The golden path uses two browser contexts: the seeded `approver` performs the
  four-eyes approval, then the seeded `admin` verifies the invoice, records the
  payment and retries the outbox job. This mirrors the real RBAC boundary
  (approvers cannot read invoices; payments are admin-only) instead of giving
  the approver an admin role.
- Playwright runs chromium only, with one worker and no retries because the test
  consumes seeded state (approval/invoice/retry); a retry would need a fresh
  database. Vite is started by Playwright's `webServer` (reusing a local server
  outside CI) and proxies `/api` to `127.0.0.1:8000`.
- The E2E CI job provisions PostgreSQL and ClamAV services plus a MinIO
  container, applies Alembic, seeds fixtures, generates a throwaway Ed25519 key
  pair (never a committed private key), starts uvicorn behind a `/healthz` wait
  loop and installs Playwright Chromium before running `npm run test:e2e`.
  Traces, screenshots, the HTML report and the API log are uploaded on failure.
- ERPNext is intentionally unconfigured in CI, so the approval toast reports
  "signed (ERPNext is not configured)" and the only outbox job is the seeded
  failed one; the spec asserts the `signed` prefix rather than the ERP status.
- Locators are role/label based (`getByRole`, `getByLabel`) so the suite fails
  on real accessibility regressions instead of CSS churn.

## Security & user administration assumptions (P7.7)

- **Recovery codes** are ten codes generated when TOTP enrolment succeeds (and
  replaced on re-enrolment or disable). Each is 8 random bytes rendered as
  uppercase hex grouped in fours; only `SHA-256` digests are stored in
  `mfa_recovery_codes`, with a unique `(user_id, code_hash)` constraint and an
  index on `(user_id, used_at)`. Consuming a code marks `used_at`, counts
  towards the shared brute-force lockout on failure, and appends
  `USER_MFA_RECOVERY_CODE_USED`; the login response and `/auth/me` expose only
  the remaining count. Recovery codes are never written to the audit payload.
- The enrolment secret is regenerated by every `/auth/mfa/setup` call and any
  previous unused recovery codes are deleted, so an abandoned setup cannot leave
  stale codes valid. `/auth/mfa/disable` also deletes all recovery codes.
- **User administration** is admin-only. `GET /auth/users` returns at most 200
  rows ordered by username (the dashboard has no pagination because the target
  tenant is small); `PATCH .../roles` replaces the role set, and admins cannot
  change their own roles or lock their own account (`400`). Locking sets
  `is_active=false`, clears lockout counters and revokes every refresh session;
  access tokens issued before the lock stay valid until their 15-minute expiry,
  which the UI states explicitly. Unlocking reactivates the account and clears
  `failed_login_attempts`/`locked_until`. All three actions append
  `USER_ROLES_CHANGED`, `USER_LOCKED` or `USER_UNLOCKED`.
- The bootstrap admin (`API_ADMIN_*`) is not a database row, so it never appears
  in the Users table and the Settings page explains that MFA enrolment requires
  a database account.
- The frontend validates username (1–128), e-mail format when present, a
  minimum 12-character initial password and at least one role; the API remains
  the authority (Pydantic `strict` payloads and the configured password policy).
  Destructive lock and MFA-disable confirmations focus **Cancel** first, and
  lock/disable dialogs explain their consequences before the destructive
  button.
- The Playwright admin spec creates a uniquely suffixed account on each run
  (`e2e-ui-<base36 time>`), locks it through the confirmation dialog and asserts
  the Cancel focus. It does not delete the account: the CI database is
  disposable, and no user-delete API is exposed by design (accounts are locked,
  not removed, to preserve audit history).

## Billing completion UI assumptions (P7.8)

- The invoice detail sheet reads `GET /invoices/{id}` (invoice + lifecycle
  `events` + `event_chain_valid`) and `GET /invoices/{id}/credit-notes`; it never
  computes VAT or derives status locally. The outstanding amount is the only
  derived display value (`gross - paid - credited`, floored at zero) and is
  recomputed from the server snapshot on every render.
- **Credit notes** remain admin-only, matching the API. The dialog always sends
  an explicit two-decimal `amount` and a trimmed `reason` (minimum 3 characters,
  maximum 4000); a German comma is accepted in the input and normalised to a
  dot before submission. The API still supports an omitted amount for a full
  credit, but the UI prefills the outstanding balance and requires the operator
  to confirm the value. Partial credits move the invoice to
  `PARTIALLY_CREDITED`; a credit equal to the outstanding balance moves it to
  `CREDITED`.
- `StoredCreditNote.as_dict()` now includes the stored `reason` (additive API
  change) so the detail sheet can list the credit-note history with its
  justification. Credit-note documents are not generated by the repository yet
  (`artifacts` is empty), so the sheet only offers the invoice's ZUGFeRD/XRechnung
  downloads.
- After a credit succeeds, the response's invoice and event list seed the
  React Query cache and the `invoices`/`ops` prefixes are invalidated, so the
  sheet and table update in place without a reload. The credit dialog is
  rendered as a nested Radix dialog; it prevents Radix's initial field focus and
  focuses **Cancel** explicitly, because issuing a credit is a financial
  mutation. Validation errors are inline `role="alert"` messages tied to the
  fields with `aria-describedby`; submit moves focus to the first invalid field.
- The **GoBD timeline** is the invoice's `invoice_events` list, oldest first.
  Each entry shows sequence, event type, actor, timestamp, amount/reference and
  an expandable `prev_hash`/`entry_hash` plus payload; the chain badge comes from
  the server's `event_chain_valid` re-derivation. No separate audit endpoint is
  used, so the timeline and the invoice totals are always one consistent read.
- The invoices table now uses the same `.stacked-table` container-query pattern
  as offers/users: semantic table, caption naming the scrollable `region`,
  `tabindex="0"` for keyboard scrolling, sticky column headers and `data-label`
  cells in the stacked layout. The row header is the invoice number so the
  table remains understandable when the column header row is hidden.
- The Playwright golden path issues a €2.00 partial credit from the detail sheet
  before paying, verifying `Partially Credited`, the `GS-` number and the reason.
  The payment dialog then prefills the reduced outstanding balance, and the final
  `Paid` status proves the credited amount was applied consistently.

## Business logic & schema finalization assumptions (P7.9)

- **Thickness** is canonical millimetres everywhere: schema field
  `TenderItem.thickness_mm`, database `NUMERIC(6,3)`, range `0.001–2.000`, three
  decimal places. GAEB/PDF/LLM extraction accepts `mm` and `µm` and converts
  µm/1000; no density or product-family-specific unit switching is invented.
  Migration `0015` adds/converts `thickness_mm` and drops `thickness_um`.
- **Margin** is a per-line decimal fraction with four decimal places; the offer
  header carries the requested/default margin. Surcharge lines carry margin
  `0.0000`, so line margins may legitimately differ from the header. Migration
  `0015` narrows both margin columns from `NUMERIC(9,6)` to `NUMERIC(6,4)`;
  Pydantic rejects a fifth decimal place before the database sees it.
- **Source formats** use the existing canonical enum values (`GAEB_X83`,
  `GAEB_D83`, `GAEB_X84`, `PDF_DOCLING`, `PORTAL`, `API`, `MANUAL`), and the
  migration adds `ck_tenders_source_format_valid` as a database backstop. The
  six reconciliation questions are answered in the resolved-questions section
  above; supplier quotes remain valid in tender-bound and free-standing modes.
- **Four-eyes approval** is enforced twice: the API requires an `approver` or
  `admin` role and rejects an approver equal to the effective owner (casefold),
  while `CustomerOffer` rejects `approved_by == owner` for imported/constructed
  models. The API no longer auto-assigns an owner equal to the approver when a
  new offer has no owner; `approved_by` always comes from the authenticated
  principal rather than the request body.
- **Freight and pallet pricing** is deterministic: a flat net freight amount per
  offer plus `pallet_unit_net × pallet_count`. `OfferRequest`/`OfferRequestPayload`
  accept optional `freight_flat_net`, `pallet_unit_net` and `pallet_count`
  (defaults zero); `PricingService.calculate_charges` validates non-negative
  Decimals/counts and computes amounts with `q2`. The workflow appends
  zero-margin `FREIGHT` and `PALLET` `CustomerOfferLine`s (units `STUECK` and
  `PALETTE`) so the charges participate in line/VAT reconciliation and flow into
  the invoice lines. A zero count or zero rate produces no line.
- **SMTP reset delivery** uses `aiosmtplib` when `SMTP_HOST` and a sender address
  (or username) are configured; the message goes to `users.email`. `SMTP_STARTTLS`
  and `SMTP_SSL` are mutually exclusive. Delivery failures are logged without the
  token and fall back to the existing Telegram notifier; the audit entry records
  only a boolean `delivered` flag.
- **n8n dispatch TTL reclaim** is two-layered. `IntegrationRepository.reserve`
  atomically reclaims a `pending` row only when the operation and request hash
  match and `updated_at` is older than
  `N8N_DISPATCH_PENDING_TTL_SECONDS` (default 900); this lets the same request
  retry after a crash while still returning 409 for key reuse with a different
  body. `reclaim_stale_pending` (exposed as
  `yasmina-admin reclaim-dispatch-reservations`) marks all older `rfq.dispatch`
  rows `failed` for scheduled maintenance and audits
  `SYSTEM_DISPATCH_RECLAIMED`. A reclaimed key is safe to redeliver because n8n
  receives the same idempotency key and deduplicates it.
- The Playwright seed now includes a €25 freight line and a 2 × €12.50 pallet
  line, so the E2E detail sheet verifies the surcharge line items and invoice
  totals alongside the credit-note/payment flow. The invoice list/detail response
  includes `lines`, making the charges visible without recomputing them client-side.

## Account & billing operations assumptions (P7.10)

- **Password recovery.** `/forgot-password` calls the public reset-request
  endpoint and always shows the same confirmation; it never reveals whether the
  account exists. `/reset-password?token=…` accepts a token from the URL or a
  pasted value, requires at least 12 characters, confirms the new password and
  sends it to `POST /auth/password/reset`. The token is single-use and the reset
  revokes every refresh session. The login page links to both pages.
- **Authenticated password change** is available in Account settings and posts
  to `/auth/password/change`; the backend also revokes every refresh session for
  that account. The current browser keeps its short-lived access token until it
  expires, which is documented in the toast. “Sign out everywhere” posts to
  `/auth/logout/all`, clears the local access token and returns to `/login`.
- **Overdue automation.** Each run of the existing daily worker scheduler first
  calls `InvoiceRepository.mark_overdue_batch`, which locks eligible
  `ISSUED`/`PARTIALLY_PAID` rows with `SKIP LOCKED`, moves them to `OVERDUE` and
  appends a `STATUS_CHANGED` event. `python -m src.worker overdue` performs the
  same operation once for cron/operations. The overdue step is best-effort: a
  failure is logged but does not prevent the scrape/ingestion work.
- **Cancellation.** `POST /invoices/{id}/cancel` (admin) accepts a 3–512
  character reason. It is allowed only for `ISSUED`/`OVERDUE` invoices with no
  payments or credits; paid or credited invoices must be corrected with a credit
  note. The transition appends a `CANCELLED` event containing the reason.
- **Credit-note documents.** Issuing a credit note now also builds a ZUGFeRD
  PDF/A-3 and XRechnung UBL CreditNote (document type `381`, preceding invoice
  reference) with the same seller/buyer snapshot as the invoice. Files are stored
  under `credit-notes/<GS-number>/` and exposed through the credit-note document
  route. If document generation fails after the credit was persisted, the API
  returns 422 with a clear message; the credit itself remains applied.
- **Invoice delivery.** `POST /invoices/{id}/email` fetches the stored ZUGFeRD
  PDF and XRechnung XML, sends them through `SmtpNotifier.send_invoice` and only
  then appends an `EMAIL_SENT` event with recipient and artifact names. A
  missing buyer address returns 422, missing artifacts 404, unconfigured SMTP
  503 and a relay failure 502. The event is part of the same hash chain as
  issuance/payment/credit events (migration `0016`).
- **E2E recovery flow.** CI has no mail relay, so the account-recovery spec
  creates a viewer account through the admin API, exercises the public
  forgot-password page, obtains a token through the admin reset endpoint and
  completes the real `/reset-password` form. This still tests the browser flow
  and the single-use token semantics without a live mailbox.

## Commercial intake & offer-creation assumptions (P8.1)

- **Upload ownership.** `POST /tenders/upload` still assigns the authenticated
  uploader as owner. An admin can reassign the tender afterwards through
  `PATCH /tenders/{id}/owner`; the target must be an active account and the
  change is recorded as `TENDER_OWNER_ASSIGNED`. Sales users cannot reassign
  tenders they do not own.
- **Upload feedback.** The dashboard exposes ClamAV rejections, parse errors,
  unsupported/oversized files and structural parser warnings as separate
  accessible states. A successful upload is not discarded: the review panel
  shows every normalized position and keeps the dialog open for owner
  assignment before the operator opens the tender detail.
- **Manual supplier costs.** A parsed tender has no supplier quotation yet, so
  the offer dialog requires one net supplier cost per position. Those inputs are
  assembled into a single `SupplierQuote` whose lines carry the tender item IDs;
  the workflow therefore exercises the real `price_offer` mapping and unit
  conversion path rather than a client-side shortcut. Before inserting the
  offer, the workflow persists the supplier quote because every offer line
  keeps a foreign key to its `supplier_quote_lines` row.
- **Live preview.** Every valid form change is debounced and sent to
  `POST /tenders/{id}/price`. The preview's totals and per-rate VAT split are the
  API's authoritative values; the browser never computes the saved offer total
  from floating-point arithmetic. Saving posts the same payload to
  `POST /tenders/{id}/workflow`, which persists the draft through the existing
  LangGraph/offer repository path.
- **GAEB `.x84` export.** `POST /offers/{id}/x84` generates the bid from the
  stored GAEB source and the approved offer's line prices, persists
  `gaeb_export_path`, and streams the file. `GET /offers/{id}/x84` only serves a
  previously generated file. Both require an approved offer; a PDF-only tender
  or a draft returns `422`/`409`. The offer and tender detail views only show
  the download action for `APPROVED`/`SENT`/`ACCEPTED` offers, preserving the
  Ed25519 human-approval gate on GAEB export.
- **CI fixture.** `frontend/tests/e2e/fixtures/tender-intake.x83` is a small
  pyGAEB-generated GAEB file with one position. Its `award_no` is
  `E2E-INTAKE`, so the intake spec can assert the created tender/offer without
  depending on database-generated identifiers.

## Sourcing & approval loop assumptions (P8.2)

- **Supplier-quote reads.** `GET /supplier-quotes` requires a `tender_id` and is
  owner-scoped for pure sales users; approvers, viewers and admins can read all
  quotes. `GET /supplier-quotes/{id}` applies the same ownership rule by loading
  the linked tender. Quotes without a tender remain readable only by the wider
  roles.
- **Dashboard quotes.** `POST /supplier-quotes` creates a manual quote with a
  server-generated UUID, the tender currency, one line per submitted position
  and `raw_extraction.source = "dashboard"`. The response exposes a computed
  `source` (`DASHBOARD`/`N8N`) and `line_count`; n8n-created quotes keep their
  original source. A repeated supplier/reference pair returns `409` rather than
  silently replacing priced lines.
- **RFQ dispatch.** The dashboard sends the existing signed
  `POST /integrations/rfq/dispatch` envelope with a stable `Idempotency-Key`
  generated when the dialog opens. A `409` means the reservation is still inside
  `N8N_DISPATCH_PENDING_TTL_SECONDS`; retrying the same dialog after the TTL
  reclaims it. `503` means n8n is not configured and `502` is a relay failure.
  Event IDs and dispatch keys are shown after success; incoming quotes are
  surfaced by reference in the Supplier quotes panel once the callback lands.
- **Offer pricing.** The offer dialog can select a persisted quote; positions
  covered by one of its lines use that quote's unit price and existing line ID,
  so `price_offer`/the workflow can set `supplier_quote_line_id` without a
  synthetic quote. Uncovered positions require manual costs and are sent as a
  separate dashboard fallback quote. Coverage is shown before the debounced
  `/tenders/{id}/price` preview and missing positions are highlighted.
- **Approval-to-export E2E.** The seed now includes a sales user. The
  `tender-to-export` spec runs sales and approver in separate browser contexts:
  sales uploads/prices/submits, the approver signs, and the offer detail
  downloads the `.x84`. The download is asserted by filename and GAEB content;
  `write_x84` emits a valid DA84 document even when pyGAEB warns about optional
  source fields.
- **Upload error spec.** `frontend/tests/e2e/fixtures/invalid-tender.x83` is a
  syntactically valid XML document without usable GAEB positions, which exercises
  the real parse-error path. The ClamAV rejection is mocked at the network layer
  so CI does not need to ship or handle a malware sample.

## RFQ relay verification assumptions (P8.2b)

- **Deterministic mock relay.** CI starts
  `frontend/tests/e2e/mock-n8n-server.mjs` on `127.0.0.1:5678` via the Playwright
  `webServer` array. The API is configured with
  `N8N_WEBHOOK_BASE_URL=http://127.0.0.1:5678` and the shared
  `N8N_WEBHOOK_HMAC_SECRET=e2e-n8n-secret`. The relay verifies
  `HMAC-SHA256(secret, "<timestamp>." + raw_body)` against
  `X-Yasmina-Signature`, validates the RFQ envelope, signs the callback with the
  same secret, and POSTs a complete `SupplierQuote` to the envelope's
  `callback_url`.
- **Callback result.** The signed callback is delivered before the relay returns
  to the API, so the dispatch response and the quote panel observe the resulting
  quote in the same request/test step. The quote is tagged
  `raw_extraction.source = "n8n"` and appears with source `n8n`; the offer
  dialog can select it and maps its existing quote-line IDs into the offer.
- **Stable idempotency key.** The RFQ dialog derives its dispatch key from a
  normalized hash of tender + supplier contact rows + response deadline + notes.
  Reopening the dialog and entering the same payload reuses the key, which is
  what makes a pending retry meaningful. Changing any field creates a new
  dispatch identity.
- **Pending TTL.** CI sets `N8N_DISPATCH_PENDING_TTL_SECONDS=2` (the setting
  accepts a minimum of 1 for tests; production defaults to 900). The mock relay
  holds the first request for a key; `rfq-pending.spec.ts` closes the pending
  dialog, reopens it with the same payload, asserts the API `409` guidance,
  waits out the TTL, and retries to a successful dispatch. The held response is
  released in test teardown.
- **Production template.** `deploy/n8n/rfq-supplier-workflow.json` is the
  deployable n8n equivalent: Webhook (raw body) → Code HMAC verification and
  quote mapping → signed HTTP callback → Respond to Webhook. Operators must set
  `YASMINA_N8N_HMAC_SECRET` to the API's shared secret and replace the fixed
  sample unit price with their extraction/pricing logic.

## Operations & ingestion console assumptions (P8.3)

- **Worker-run source.** `GET /healthz/worker` remains the public, degraded-safe
  snapshot. The admin console reads the paginated
  `GET /ops/worker-runs?limit&offset&run_type&status` endpoint instead, so full
  run rows (resource, counters, error text) stay behind the `admin` role. Runs
  are newest-first; the page refreshes every 60 seconds and offers a manual
  Refresh. The worker-run table reuses the container-query `.stacked-table`
  pattern, so it becomes labelled cards inside a narrow container.
- **Ingestion state model.** The console requests the newest 20 jobs per table
  from `GET /ops/ingestion` (the endpoint default is 100) joined to their tender
  plus global `status_counts`, `count` and `quarantine_count`. P8.3 originally
  derived quarantine from terminal state plus a `SECURITY:` prefix; P8.4 replaces
  that with the dedicated flag/reason documented below. The console queries
  pending/processing (`queue=true`), quarantine (`quarantined=true`) and
  dead-letter (`status=failed&quarantined=false`) independently; the
  dead-letter KPI remains `status_counts.failed - quarantine_count` so it is not
  limited by the page size.
- **Retry semantics.** `POST /ops/ingestion/{job_id}/retry` accepts only a
  terminal `failed` job. It sets `pending`, `attempts = 0`, `available_at = now`,
  clears both lock fields and clears `last_error`, then audits
  `SYSTEM_INGESTION_RETRIED`. Retrying a malware quarantine deliberately
  downloads and rescans the attachment again; operators who do not want that
  must discard instead. Non-failed jobs return `409` and unknown IDs `404`.
- **Discard semantics.** `POST /ops/ingestion/{job_id}/discard` accepts the same
  terminal `failed` state, requires a 3–512 character reason (default
  “discarded by operator”), stores it in `last_error`, moves the job to
  `skipped`, clears locks and audits `SYSTEM_INGESTION_DISCARDED` with the
  reason. Both confirmation dialogs focus Cancel first and expose inline API
  errors; on success the console refreshes the queue immediately.
- **Read-only probe.** `GET /ops/portals` lists enabled **and disabled**
  configured targets (disabled ones are labelled) without exposing secrets. The
  probe dialog sends the selected ID and 1–5 pages to
  `POST /ops/portals/{portal_id}/probe`, which calls the existing P7.3
  `probe_portal` with `enabled_only=False`. It never writes tender rows, MinIO
  objects or ingestion jobs; it returns discovered/parsed/page/detail counts,
  CPV/invalid/stale skips, extraction issues, warnings, errors and
  `zero_results`. The call is audited as `SYSTEM_PORTAL_PROBED`; a fetch failure
  returns `502` and an unknown portal `404`.
- **Seed fixtures and E2E.** `scripts/seed_e2e.py` adds a quarantine-only tender
  (`E2E-QTN-<suffix>`), a failed malware job with
  `SECURITY: Eicar-Test-Signature` plus `quarantined=true`/reason, a dead-letter
  failed job for the existing tender (`E2E seeded dead-letter: parser failed`) and
  succeeded/failed worker runs. `operations.spec.ts` asserts the admin page,
  server-side run filtering/pagination, the run-detail drawer, quarantine/DLQ
  rows, cancel-first focus, the retry → queue and discard → closed-out
  transitions, mocked manual worker actions and the probe dialog (including
  Escape close). It then logs in as the seeded sales user and approver, asserts
  the nav link is absent and that `/ops/workers` redirects to `/` Overview in
  both contexts.

## Operations hardening assumptions (P8.4)

- **Dedicated quarantine state.** Migration `0017` adds `quarantined BOOLEAN
  NOT NULL DEFAULT false`, `quarantine_reason TEXT`, an index and the invariant
  `NOT quarantined OR status = 'failed'`. Existing failed rows with a
  `SECURITY:` error are backfilled, with the prefix stripped from the stored
  reason. `last_error` keeps the historical `SECURITY: ...` text for operator
  continuity. Retry clears the flag/reason/last error; discard keeps the reason
  as history, clears the active flag and moves the job to `skipped`.
- **Worker-run retention.** `WORKER_RUN_RETENTION_DAYS` defaults to 90.
  `python -m src.admin purge-worker-runs [--retention-days N] [--dry-run]
  [--json]` counts or deletes `worker_runs` older than the cutoff and audits
  `SYSTEM_WORKER_RUNS_PURGED` on a real purge. Deletion is by `started_at`;
  running rows are not special-cased.
- **Probe positions.** The probe still distinguishes listing cards from parsed
  notices, then fetches every parsed tender's detail page read-only and counts
  rows in an HTML table whose header has at least two position-like columns
  (`Position`, `Leistung`, `Menge`, `Einheit`, `Artikel`, `Preis`, ...). This is
  deliberately an HTML-visible count: attachment-only GAEB/PDF positions are not
  parsed without the mandatory ClamAV gate. `zero_positions` and a warning make
  that limitation explicit. `detail_pages_parsed`, `positions_parsed` and
  `notices_with_positions` are part of the JSON/CLI/UI contract.
- **Manual worker triggers.** `POST /ops/worker-runs/scrape` and
  `/ops/worker-runs/ingestion` validate the admin request, then spawn a detached
  `python -m src.worker ...` process (`start_new_session` on POSIX) and return
  the PID immediately. Portal advisory locks still prevent overlapping portal
  scrapes. Unknown portals return `404`, disabled targets `409`; spawn/catalogue
  failures return `503`. Both actions and
  `POST /ops/ingestion/release-stale` are audited.
- **Stale locks.** `POST /ops/ingestion/release-stale` resets `processing` jobs
  whose `locked_at` is NULL or older than `older_than_seconds` (default 900,
  range 60–86400), refunds one attempt, makes them pending and clears both lock
  fields. Portal/domain advisory locks release on connection close; this endpoint
  targets the durable ingestion row state, not Redis/PostgreSQL locks.
- **Pagination/filter contract.** `/ops/worker-runs` already filtered by
  `run_type` and `status`. `/ops/ingestion` adds `queue=true|false` so the UI can
  request pending+processing independently from quarantine (`quarantined=true`)
  and dead-letter (`status=failed&quarantined=false`) tables. Each response
  carries its filtered `count` plus global `status_counts` and
  `quarantine_count` for the KPI cards. The UI requests 20 rows per table and
  uses the response count for Previous/Next.
- **Compatibility alias.** Admin-only `GET /healthz/worker_runs` returns the same
  paginated payload as `/ops/worker-runs`. The public `/healthz/worker` snapshot
  remains unchanged for uptime probes; the alias does not expose run rows without
  authentication.
- **Live database coverage.** `tests/integration/test_ingestion_outbox_db.py`
  now verifies real PostgreSQL retry/discard commits, quarantine flag/reason
  transitions, stale-lock release and worker-run retention. `test_ops_workers_api`
  covers the admin alias, trigger audit events and release endpoint with mocked
  dependencies; E2E mocks the trigger endpoints so it never spawns a process.

## Durable worker-command assumptions (P8.5)

- **Lifecycle.** `worker_commands` stores `command_type` (`scrape`/`ingestion`),
  `status` (`queued` → `running` → `succeeded`/`failed`/`cancelled`), target
  options, PID, requesting admin, timestamps, error and details. Migration `0018`
  adds the table plus a partial unique index on `command_type` for active rows, so
  two queued/running commands of the same type are rejected even across replicas.
- **Durability boundary.** The API commits the queued row before spawning
  `python -m src.worker … --command-id <uuid>`. The child claims the row with its
  PID; a spawn failure marks it failed. A queued row whose process never starts
  remains visible and cancellable. A hard process crash can leave `running`;
  operators can cancel it (the UI/API are the recovery path).
- **Cancellation.** `POST /ops/worker-commands/{id}/cancel` moves queued/running
  rows to `cancelled`, records the reason and sends SIGTERM when a PID exists.
  The worker's terminal finish is conditional, so it cannot overwrite the
  cancelled state. Every cancellation appends
  `SYSTEM_WORKER_COMMAND_CANCELLED`.
- **Pagination clamping.** Retry/discard and supplier/customer deactivation
  decrement the current page in the mutation callback when the removed row was
  the only row on a non-zero page; no render-time state effect is used.
- **Retention schedule.** The daily scheduler runs `purge-worker-runs` before
  overdue maintenance, in addition to the manual CLI. Individual failures are
  logged and do not abort the scrape/ingestion cycle.

## Supplier & customer master-data assumptions (P9.1)

- **Supplier reuse.** The existing `suppliers` table (created for catalogue
  articles and ERPNext mapping) is extended rather than duplicated. New nullable
  address/terms fields, `country_code` default `DE`, contacts and notes coexist
  with the existing unique name and ERPNext supplier id.
- **Contacts.** `supplier_contacts` is owned by the supplier (cascade delete),
  supports name/role/e-mail/phone and exactly one primary contact via a partial
  unique index. Supplier create/update payloads reconcile the contact list by
  optional id; the first contact is promoted to primary when none is marked.
- **Customers.** `customers` stores the billing identity used by e-invoices:
  name/legal name, billing address, country, VAT ID, Leitweg-ID, payment terms and
  contact details. Names are unique. The address is required; optional fiscal
  fields are validated when present.
- **API roles.** Authenticated roles can read suppliers/customers so RFQ and
  invoice dialogs work for sales/approvers; create/update/delete (soft
  deactivation) is admin-only. Reads are paginated/searchable and writes append
  `SYSTEM_SUPPLIER_*`/`SYSTEM_CUSTOMER_*` audit events.
- **Integrations.** RFQ dispatch selects an active supplier and pre-fills its
  primary contact name/e-mail (falling back to the supplier e-mail). The
  e-invoice approval dialog selects an active customer and copies address, VAT ID,
  Leitweg-ID, contact e-mail and payment terms; due date/IBAN remain operator
  inputs.
- **Deactivation.** DELETE marks `is_active=false` rather than deleting history.
  Inactive suppliers/customers disappear from active RFQ/invoice selectors but
  remain visible in the admin directory and historical records.

## Procurement execution assumptions (P9.2)

- **Quote acceptance.** `SupplierQuoteStatus.ACCEPTED` is explicit. Accepting a
  quote stamps `accepted_at`/`accepted_by` and marks every line `is_accepted` with
  its own timestamp. A rejected/expired quote cannot be accepted; repeating the
  action is idempotent. Only accepted lines generate PO lines.
- **One PO per quote.** `purchase_orders.supplier_quote_id` is unique. The PO
  snapshots supplier name/contact, currency, tender, accepted lines and (when
  resolvable) the latest approved/SENT/ACCEPTED customer offer for the tender.
  The supplier quote itself remains the historical source.
- **PO numbering.** `PO-YYYY-XXXXXXXX` uses the order year and eight random hex
  characters. It is not a gapless legal sequence; invoices retain the gapless
  `INV-`/`GS-` numbering.
- **State machine.** `DRAFT → SENT → CONFIRMED → DELIVERED`; cancellation is
  allowed from DRAFT, SENT and CONFIRMED. DELIVERED/CANCELLED are terminal.
  Transitions stamp `sent_at`, `confirmed_at`, `delivered_at` or `cancelled_at`;
  DELIVERED sets each line's `received_quantity` to the ordered quantity.
- **Supplier invoices.** An invoice belongs to one PO and snapshots
  `po_number`/supplier. Supplier + invoice number is unique. VAT defaults to 19 %
  and totals are computed with `Decimal`; line totals must equal the header net
  within `0.01`.
- **Matching tolerances.** Quantities and unit prices use `0.0001`; line/header
  totals use `0.01`. Exception codes are `QUANTITY_MISMATCH`, `PRICE_MISMATCH`,
  `LINE_TOTAL_MISMATCH`, `TOTAL_MISMATCH`, `DELIVERY_LATE`, `UNKNOWN_PO_LINE` and
  `DUPLICATE_PO_LINE`. A matched invoice has no codes; otherwise status is
  `EXCEPTION`.
- **Margin.** Quoted cost is the sum of approved-offer line quantity × cost unit
  price. Actual cost is the sum of non-rejected supplier invoices for POs linked
  to that offer. Actual margin/rate and variance are unavailable until an invoice
  exists; rejected invoices are excluded. `coverage_rate` is actual cost divided
  by quoted cost.
- **Roles.** All authenticated roles may read procurement data; sales/admin may
  accept quotes, create/transition POs, record/re-match invoices. Every mutation
  is audited (`SUPPLIER_QUOTE_ACCEPTED`, `PURCHASE_ORDER_CREATED`,
  `PURCHASE_ORDER_STATUS_CHANGED`, `SUPPLIER_INVOICE_RECORDED`,
  `SUPPLIER_INVOICE_MATCHED`).
- **UI.** The Procurement workspace uses a container-query metric grid and
  exception-card grid in addition to the shared stacked-table container query, so
  it adapts to its pane rather than the viewport. Approvers/viewers see a
  read-only workspace.

## Reporting, audit and dunning assumptions (P9.3)

- **Win/loss definition.** Won means `ACCEPTED`; lost means `REJECTED` or
  `EXPIRED`. `win_rate = won / (won + lost)` and is null when no decision exists.
  Pipeline value includes `DRAFT`, `PENDING_APPROVAL`, `APPROVED` and `SENT`
  offer totals.
- **Conversion.** Tender coverage is tenders with an offer divided by all tenders.
  Offer conversion is accepted offers divided by all offers. Tender win rate is
  tenders with an accepted offer divided by tenders with any offer.
- **Margin dimensions.** Customer and tender margin use offer `total_net` versus
  the sum of line `quantity × cost_unit_price_net`. Supplier margin uses only
  lines linked through `customer_offer_lines.supplier_quote_line_id`; unlinked
  lines appear as `Unassigned`. Negative margins remain valid and are displayed.
- **Invoice aging.** Buckets are Current, 1–30, 31–60, 61–90 and 90+ days past
  due. Outstanding is gross less payments and credits; cancelled invoices are
  excluded. `paid_total` is the gross value of `PAID` invoices; `overdue_total`
  is the gross value of `OVERDUE` invoices.
- **Owner scope.** Pure sales accounts see reporting for their own tenders/offers;
  admin, approver and viewer accounts see global aggregates.
- **Audit export.** CSV uses batched RFC-4180-compatible output with formula
  injection neutralised by prefixing `'` for cells starting with `= + - @` or
  control whitespace. XLSX is a minimal dependency-free ZIP/XML workbook written
  to a spooled temp file and streamed in 64 KiB chunks. Exports audit their own
  format and filters as `SYSTEM_AUDIT_EXPORTED`.
- **Dunning.** Reminder 1 is due at `DUNNING_REMINDER_1_DAYS` (default 3) past
  due; reminder 2 at `DUNNING_REMINDER_2_DAYS` (default 14). At most one level is
  sent per invoice per run; a failed SMTP send does not advance the level. Only
  invoices with a buyer e-mail and `ISSUED`, `PARTIALLY_PAID` or `OVERDUE` status
  are candidates. If SMTP is not configured the scheduler logs and skips; the CLI
  reports the configuration error.
- **Notification center.** Alerts are computed live, not persisted. Operational
  roles (admin/approver/viewer) see procurement exceptions, ClamAV quarantine
  counts, dead-letter/outbox failures and overdue invoice counts; zero-count
  alerts are omitted.

## Final portal coverage decisions (2026-11-20)

These four decisions close the 16-state coverage review and are recorded in
`config/portals.yaml` and `docs/PORTAL_COVERAGE.md`. They supersede any earlier
exploratory assumption that a disabled or zero-match target is unfinished work.

- **Sachsen-Anhalt is deferred, not browser-automated.** The portal renders its
  results in a session-bound browser UI, so a plain HTTP adapter is not
  sufficient. Adding Python Playwright/Chromium to the backend was rejected: the
  scraper stack stays lean and HTTP-only. The target remains disabled with
  `metadata.status: browser_required_deferred` and
  `metadata.coverage: indirect_bund_ted`.
- **Hessen and Brandenburg remain disabled and robots-respecting.** Hessen's
  `robots.txt` disallows the `NetServer/PublicationSearchControllerServlet`
  search path and Brandenburg's disallows the whole procurement portal.
  Bypassing either restriction is out of scope. Both carry
  `metadata.status: robots_restricted` and
  `metadata.coverage: indirect_bund_ted`.
- **Bund/TED indirect coverage is accepted for the three disabled states.**
  Where Hessen, Brandenburg or Sachsen-Anhalt publish through the federal
  Bekanntmachungsservice or TED, those notices are in scope. This is explicitly
  indirect coverage and is labelled `indirect_bund_ted`; it is not claimed as a
  direct state adapter. The resulting direct coverage is 13 of 16 states, with
  Bund and TED as separate federal sources.
- **The eight enabled zero-match states stay enabled.** Bayern, Berlin,
  Baden-Württemberg (`bw`), Mecklenburg-Vorpommern (`mv`), Rheinland-Pfalz
  (`rlp`), Saarland, Sachsen and Schleswig-Holstein (`sh`) parse correctly but
  had no notice matching the product filter at audit time. Zero matches are
  temporal, so all eight remain enabled and are re-checked by
  `scripts/audit_portals.py`; disabling them would hide future matches.

The live audit after these decisions reports `ok=7`, `zero_results=8` and
`errors=0` (Bund 8, TED 40, Bremen 1, Hamburg 1, NRW 2, Niedersachsen 1,
Thuringia 1). A plain `python scripts/audit_portals.py` run exits `0` in this
state and writes `var/portal-audit.json`. `--fail-on-zero` is an optional
stricter regression gate and intentionally exits `1` while the eight temporal
zeros persist; it is not the default pass criterion.

## Supplier profile and curated directory assumptions (0022)

- Suppliers now carry a nullable `website` (`VARCHAR(500)`) and a non-null
  PostgreSQL `TEXT[]` `product_categories` with a GIN index. Categories are
  normalized to lowercase snake_case and deduplicated (20 entries, 64
  characters each); the database default is `{}` for existing rows.
  `country_code` has a btree index, and bulk import accepts semicolon- or
  comma-separated categories.
- `GET /suppliers` filters on ISO-2 `country_code`, case-insensitive `city`
  substring and repeatable/comma-separated `category`. Multiple categories use
  **any** semantics by default; `category_mode=all` switches to containment.
  `GET /suppliers/facets` returns the currently present countries and
  categories with counts. The supported slugs are open-ended, so future lines
  such as `commercial_textiles` or `cleaning_chemicals` need no migration.
- `scripts/seed_tissue_suppliers.py` is the curated 40-row tissue directory:
  39 active suppliers plus the deliberately inactive
  `WEPA Poland Office (Rzeszów)`. Every row has a website, categories and one
  primary contact. It is an idempotent upsert and can be rerun without
  duplicating suppliers.
- `scripts/reset_suppliers.py` is the supplier-only reset path. It deletes
  supplier master rows, contacts, quotes, POs and supplier invoices that block
  the FKs, leaves tenders/users/customers/worker runs untouched, and appends a
  `SYSTEM_MIGRATION` event to the existing hash chain. The full runbook is
  `docs/SUPPLIER_RESET.md`.

## Tender qualification assumptions (0023)

- **The profile is single-tenant and versioned, not per-user.** `company_profiles`
  stores one active row; every `PUT /company-profile` increments `version` and
  writes `updated_by`. Qualifications key freshness on
  `(profile_version, documents_hash)`, so a profile save marks all existing
  scores stale without deleting their evidence.
- **Hard versus soft is a product rule, not an LLM choice.** Extracted
  `Ausschlusskriterien` that the profile cannot meet are stored in
  `hard_blockers`, cap the score at 4 and force `SKIP`. Deadline pressure,
  missing documents, absent categories and unverifiable turnover remain
  `soft_risks`. `NEEDS_DOCUMENTS` is reserved for a gated/unreadable evidence
  set; a hard blocker takes precedence.
- **Turnover and contract capacity are only hard when the profile stores a
  value.** A blank `annual_revenue_eur` or `max_contract_value_eur` produces a
  soft verification risk, never a fabricated exclusion.
- **Document text is bounded and cited.** PDF pages, Excel sheets and GAEB
  positions are labelled in extracted text; ZIP expansion enforces 50 MB
  download, 100 MB uncompressed, 100 files, a 200:1 compression-ratio limit and
  two nested levels. Zip-slip, absolute paths and symlinks are rejected. Text is
  capped at 200,000 characters and any truncation is recorded in
  `extraction_metadata`; the raw file remains in MinIO.
- **Portal authentication is never bypassed.** A gated portal is marked
  `portal_login_required`; the UI tells the operator to download manually and
  upload the file. `no_attachments`, `error` and `downloaded` are distinct
  states. Scraped attachments are scanned by ClamAV before they are stored or
  parsed; a scanner outage fails closed.
- **DeepSeek is optional.** With `DEEPSEEK_API_KEY` unset, qualification uses
  the deterministic heuristic only (`analysis_mode=heuristic_fallback`). When
  enabled, its structured findings may add risks/strengths and narrative, but
  deterministic guardrails always win and the mode is recorded as
  `deepseek_llm`.
- **Readiness is a list-level completeness filter, not a score.** `readiness=ready`
  requires at least one tender document and one position; `missing_documents`
  and `missing_positions` use `NOT EXISTS` subqueries. The same filter is
  applied to `count`, so pagination remains correct, and it is forwarded to the
  full-dataset export.
- **Bulk qualification is owner-scoped for sales.** `POST /tenders/qualify-batch`
  accepts sales and admins; sales callers only evaluate tenders they own
  (`list_tenders(owner=...)`), and explicit `tender_ids` outside that scope are
  returned as per-tender errors rather than scored. A batch with `force=false`
  only scores stale/unscored rows; the dashboard's **Qualify unscored** action
  then clears the bid-fit filter and switches to `fit_score_desc` so the new
  ranking is visible immediately.

## Tender links, documents & timeline assumptions (0024)

- **The source URL is the only discovery seed.** `portal_url` is derived from
  `source_reference`; only absolute `http(s)` URLs are followed. The public
  detail page may link once to a documents page, and that page may link to
  attachments (two hops total). Non-HTTP references and portals whose notice
  returns 404 are reported per tender instead of being guessed. TED is the one
  adapter that reads the public eForms XML notice
  (`/notice/{id}/xml`) instead of its JavaScript-only detail HTML; this yields
  the structured deadlines, the official PDF and, when present, the
  `CallForTendersDocumentReference` documents URL.
- **Cosinex VMPSatellite needs a real session.** Its `Vergabeunterlagen` links
  are often `/documents/address/...` or Wicket `ILinkListener`/
  `IResourceListener` URLs with `;jsessionid` path parameters and no usable file
  extension. The dedicated adapter keeps one cookie jar (`JSESSIONID`) across
  overview → documents → downloads, follows the tab in the same session,
  accepts those links without suffix filtering, and takes the actual filename
  and MIME type from `Content-Disposition`/`Content-Type`. A portal
  "Alle Dokumente" ZIP is preferred and expanded through the normal
  ClamAV + safe-unpack pipeline; repeated refreshes reuse an already expanded
  clean ZIP instead of adding duplicate parent rows. If a Cosinex hop fails
  (404, robots denial, transient timeout), the tender keeps its existing
  documents and external URL and records `error` instead of failing the fetch
  request.
- **Öffentliche Vergabe is an API-first source.** Its SPA detail URL does not
  contain the notice payload. The adapter reads the public
  `GET /api/notices/{noticeId}?format=eforms`, `?format=ocds` and
  `?format=pdf` endpoints under the normal robots/throttling policy, persists
  the OCDS/eForms document URL as `documents_url`, downloads the official
  notice PDF as an `announcement`, and delegates public DTVP/Cosinex links to
  the stateful Cosinex adapter. If the external documents page requires login,
  exposes no public file links, or is blocked by robots, the official notice PDF
  and the external URL are still retained with a clear access status/error.
- **Robots and login walls are terminal, not retryable.** `robots.txt`
  disallow rules, redirects to a login page, authentication forms, CAPTCHAs and
  password/paywall markers stop the hop, set `portal_login_required` and leave
  the manual upload path available. The fetcher never submits credentials,
  bypasses a wall or scrapes an authenticated area.
- **Timeline extraction is deterministic and additive.** German/ISO absolute
  dates, explicit times (including `24:00`), ranges and `Laufzeit` text are
  parsed in `Europe/Berlin`; ambiguous or relative phrases are ignored rather
  than fabricated. `published_at` is a timestamp derived from the publication
  date at local midnight; existing non-null milestones are never overwritten,
  and both portal fetch and manual document upload only fill blanks
  (`merge_missing_milestones`/`timeline_from_documents`).
- **The specified dates are distinct milestones.** `publication_date`/
  `published_at`, `submission_deadline`, `questions_deadline_at`,
  `bid_opening_at`, `contract_start_at` and `contract_end_at` are separate
  fields. A portal label such as `Submissionstermin` maps to
  `submission_deadline`, not bid opening. A date without a time becomes
  `00:00` except a contract end, which becomes `23:59` so the final day remains
  inclusive.
- **The next milestone is "next after now".** The UI highlights the earliest
  populated timestamp strictly after the current time; past milestones are
  de-emphasised. Once at least one date is known, all six milestones render so
  gaps are visible; unknown dates show `Not specified`. With no known dates the
  card shows an empty-state prompt rather than an invented schedule.
- **Grouping is stored, not inferred at render time.** New rows default to
  `further_documents`; announcement/notice PDFs detected from their names or
  paths become `announcement`. ZIP entries are named
  `announcement/...` and `Further documents/...`, deduplicate collisions with a
  numeric suffix, and omit quarantined/unscanned rows and outer ZIP containers
  whose extracted children are present.
- **Every file crosses ClamAV before use.** Individual download and ZIP routes
  are authenticated and tender-scoped; a non-clean row returns `409` instead of
  streaming. The on-demand fetch uses the same fail-closed scanner, 50 MB
  download cap and traversal/bomb-safe ZIP expansion as manual uploads, writes
  `TENDER_DOCUMENT_DOWNLOADED`, `TENDER_DOCUMENTS_ZIPPED` and
  `TENDER_DOCUMENTS_FETCHED` audit events, and deduplicates clean content by
  `(tender_id, sha256)`.
- **The 0024 migration is reversible and non-destructive.** Upgrade adds the
  tender document-URL/timeline columns and `tender_documents.document_group`/
  `relative_path` with a validated check constraint; downgrade drops exactly
  those additions. Backfilling uses
  `scripts/backfill_tender_documents.py` (idempotent, `--dry-run`, `--limit`,
  `--json`, `--no-qualify`) and never deletes tenders, suppliers or documents.
- **Existing document upload/qualification stays available.** The tender
  workspace's manual upload, qualification panel and source download are
  unchanged; the new Important Links, grouped documents and timeline cards
  surface the same persisted `tender_documents` rows.

## RFQ transport assumptions (SMTP fallback)

- `RFQ_DISPATCH_TRANSPORT` defaults to `n8n`, preserving the signed webhook,
  idempotency key, callback URL and existing response shape. `smtp` is an
  explicit opt-in and reuses `SMTP_HOST`, `SMTP_PORT`, `SMTP_USERNAME`,
  `SMTP_PASSWORD`, `SMTP_FROM_EMAIL`, `SMTP_FROM_NAME`, `SMTP_STARTTLS`,
  `SMTP_SSL` and `SMTP_TIMEOUT_SECONDS`.
- SMTP RFQs are plain-text bilingual German/English messages. They include the
  tender number/title/client, requested positions and quantities, submission
  and response deadlines, notes, reply instructions and the configured company
  sender block. No tender files are attached by default, so attachment size and
  scanner policy remain unchanged.
- Each supplier receives an individual message. If any recipient fails, the
  dispatch idempotency record is marked `failed` with the recipient-specific
  SMTP error and the API returns 502; retrying with the same key reopens the
  reservation. Recipients whose message already left the relay may receive a
  duplicate on retry, which is preferable to silently claiming full success.
- SMTP success stores the RFQ dispatch response with `status=sent` and
  `dispatch_status=SENT`; the integration ledger keeps its existing
  `succeeded` replay status so n8n and SMTP share one idempotency contract.
- RFQ e-mails are rendered entirely from the runtime tender/company context:
  number, title, client, submission deadline, positions or document reference,
  optional response deadline and optional notes. When no response deadline is
  passed, both the deadline section and the date clause in the prompt-response
  encouragement line are omitted; when notes are empty, the notes section is
  omitted. No tender/date/company sample is embedded in the formatter.
- The RFQ signature block reads `COMPANY_NAME`, `COMPANY_STREET`,
  `COMPANY_POSTAL_CODE`, `COMPANY_CITY`, `COMPANY_COUNTRY_CODE`,
  `COMPANY_EMAIL`, `COMPANY_PHONE` and optional `COMPANY_VAT_ID`. Its clean
  defaults are OneEuro, Wolfsburg, DE, `sales@oneeuro.net` and
  `+49 177 1815223`; no legacy company address is used as a formatter fallback.

## Zoho Mail OAuth assumptions (P8.3)

- **Passwordless only.** Yasmina never collects, stores or asks for a mailbox
  password. The operator configures `ZOHO_OAUTH_CLIENT_ID`,
  `ZOHO_OAUTH_CLIENT_SECRET` and the registered
  `ZOHO_OAUTH_REDIRECT_URI`, clicks **Connect Zoho Mail**, and consents on
  Zoho's hosted page. Without those settings the dashboard shows a setup guide
  and `POST /email-accounts/zoho/authorize` returns 503 instead of a broken
  redirect.
- **EU data centres by default.** `ZOHO_ACCOUNTS_DOMAIN` defaults to
  `https://accounts.zoho.eu` and `ZOHO_MAIL_API_BASE` to
  `https://mail.zoho.eu`. The account row records `region_domain=eu`; operators
  in another Zoho region must override both settings and register the matching
  redirect URI. Zoho does not allow mixing regions for one client.
- **Scopes.** The consent request asks for exactly `ZohoMail.accounts.READ` and
  `ZohoMail.messages.ALL`. The granted scope string is stored on the account and
  returned to the UI; missing scopes surface as a Zoho API error rather than
  being silently widened. No calendar, contacts or drive scopes are requested.
- **State and replay.** `state` is a random nonce plus an HMAC-SHA256 signature
  derived from `APP_SECRET_KEY`. The nonce is consumed once from Redis with the
  configured TTL (`EMAIL_OAUTH_STATE_TTL_SECONDS`, default 600) or from the
  in-process one-time store in local/CI runs. The callback is public because
  Zoho redirects the browser there without a bearer token; it trusts only a
  valid, unexpired, unconsumed state and always redirects back to
  `/email-accounts` with a short status query rather than rendering tokens.
- **Token handling.** Access and refresh tokens are sealed with Fernet using a
  key derived from `EMAIL_TOKEN_ENCRYPTION_KEY` (SHA-256 → urlsafe base64).
  Local development falls back to `APP_SECRET_KEY`; the production validator
  refuses to start with Zoho configured unless a dedicated encryption key is
  set. Tokens never appear in API responses, logs, audit payloads or database
  dumps rendered by the UI. Refresh happens lazily before a sync/send when the
  access token is within 60 seconds of expiry; a rejected refresh marks the
  account `reauth_required` and audits `EMAIL_ACCOUNT_REAUTH_REQUIRED`.
- **Account selection.** After consent, Yasmina lists the mailbox's Zoho
  accounts and prefers `sales@oneeuro.net` when present, otherwise the first
  account. The selected account becomes the default sender only when no other
  default exists. Multiple mailboxes may be connected; each row keeps its own
  provider account id, cursor and status.
- **Sync scope.** Only the `Inbox` and `Sent` folders are read. A run fetches at
  most `EMAIL_SYNC_PAGE_SIZE` (default 50, hard API cap 200) messages per page
  and at most `EMAIL_SYNC_MAX_MESSAGES` (default 200) per folder per run, newest
  first. New rows deduplicate on `(account_id, provider_message_id)`; the cursor
  stores the newest `received_at` seen. Full-body fetch failures fall back to the
  preview rather than dropping the message. Read state is mirrored from Zoho but
  never written back, so syncing does not mark mail read in the mailbox.
- **Linking.** Supplier matching is deterministic and offline: exact normalized
  contact address, then the supplier's own address, then a case-insensitive
  domain match excluding common public domains. Tender matching looks for the
  tender number or an existing thread subject/body reference. Ambiguous matches
  leave the link empty rather than guessing; unmatched mail remains visible in
  `/email-accounts`. No LLM participates in linking.
- **Sending and replies.** `POST /email-accounts/{id}/send` accepts validated
  recipient lists, subject, plain-text body, optional CC, optional reply
  reference and optional tender link. The reply path keeps the original subject
  (prefixing `Re:` once) and records `In-Reply-To`/thread metadata where Zoho
  supports it. Every successful send is stored as an outbound `email_messages`
  row before the API returns; a Zoho failure returns 502 and stores nothing
  falsely marked as sent. `zoho_oauth` RFQ dispatch uses the same path and is
  explicit opt-in; the default transport remains `n8n`.
- **Authorization.** `GET /email-accounts`, `POST .../authorize` and `DELETE`
  are admin-only. Message reads are available to admin/sales/approver/viewer so
  tender threads work for every authenticated role; sync and send are
  admin/sales. The `/email-accounts` page is admin-only in the dashboard
  navigation, while tender threads render for all roles that can open a tender.
- **Notifications.** There is no new notification table. The header count for
  `supplier-replies` is a live query of unread inbound messages that have both a
  supplier and a tender link; opening the message list does not clear it until
  the message is marked read by a subsequent sync.
- **Offline tests.** Unit and integration tests replace the Zoho HTTP clients
  with fakes; no test requires network access, a real Zoho tenant or real
  credentials. The migration test asserts the 0025 schema and the sync test
  exercises duplicate suppression, cursor advance, linking and notification
  counts against PostgreSQL.

## Mailbox sync, attachment and draft-offer assumptions (2026-11)

- **One account-wide message request.** Zoho's `/messages/view` accepts
  `includesent=true` without a folder id and returns Inbox and Sent in one
  newest-first stream. Yasmina uses that path so an existing connection does not
  need the separate `ZohoMail.folders.READ` scope. Message content, attachment
  info and attachment downloads still use the folder-scoped Zoho endpoints with
  the `folderId` returned by the list. Messages without a folder id keep their
  preview instead of failing sync.
- **Defensive Zoho coercions.** `receivedTime`/`sentDateInGMT` may be integer or
  string epoch milliseconds; both are converted to UTC. `hasAttachment`,
  `status` and explicit unread flags are normalized from `0/1`, `true/false`,
  `read/unread` and `Not Provided`. `ccAddress: "Not Provided"` and empty
  `toAddress` values become empty recipient tuples. Display names are recovered
  from `Name <email>` when no dedicated name field exists.
- **Token refresh and error contract.** Access tokens refresh when they are
  within the expiry window. A Zoho 401 on any mailbox call forces one refresh
  and retries the call once; a second failure is wrapped as
  `Mailbox sync failed: …`, persisted to `connected_email_accounts.last_error`
  and returned by the API as a structured `502`. Per-message failures roll back
  the database transaction and are logged without aborting the whole sync.
- **Cursor and linking.** The cursor is the newest processed `received_at`.
  Rows are deduplicated by `(account_id, provider_message_id)`; `threadId`,
  in-reply subject/body and normalized supplier e-mail/domain match the same
  deterministic linker used for sent RFQs.
- **Attachment boundary.** Only `.pdf`, `.xlsx`, `.xls`, `.csv` and `.docx` are
  downloaded. Files above `EMAIL_SYNC_ATTACHMENT_MAX_BYTES` are skipped, every
  accepted byte is scanned with ClamAV before extraction, and infected or
  scanner-error files are ignored (never parsed). Extracted text is bounded by
  `EMAIL_SYNC_ATTACHMENT_TEXT_LIMIT`; attachment binaries are not persisted.
- **Quote extraction.** HTML tables and pipe-delimited spreadsheet/CSV text are
  parsed deterministically for position, description, quantity, unit, unit
  price, total, MOQ and lead time. Metadata regexes extract quote reference,
  payment terms and validity. The parser tolerates German/English decimal
  formats. `quote_parse_status=extracted` requires at least one unit/total price;
  otherwise it is `no_quote_found` and no draft is created. DeepSeek enrichment
  is optional, only runs when `DEEPSEEK_API_KEY` is configured and deterministic
  fields are missing, and never overrides deterministic prices.
- **Draft offers.** One deterministic `DRAFT-<message-id>` customer offer is
  created per extracted inbound message linked to a tender. Supplier unit prices
  become zero-margin customer prices for review. Quantities use the extracted
  value, then the matching tender item, then `1` with an explicit review warning
  in the offer notes. Validity uses the extracted date or the configured offer
  validity window. The message stores `draft_offer_id` (unique), and an
  `OFFER_DRAFT_CREATED_FROM_EMAIL` audit entry records the source message,
  supplier, tender, line count, total and confidence.
- **Manual re-parse.** `POST /email-accounts/messages/{id}/reparse` re-fetches
  content/attachments when possible, falls back to stored text, updates the
  parsed JSON/status and reuses or creates the same draft offer. It never creates
  a second offer for the same message.
- **Thread replies with PDF quotes.** Each inbound message is parsed from its own
  body and attachments; a thread's earlier parse is never reused. A sync pass
  processes messages oldest-first so an older reply's draft exists before the
  newer reply is parsed; a later reply whose attachment yields a quote creates
  the next deterministic draft and notes `Quoted from PDF attachment: <filename>`
  and `Supersedes draft offer <number>`. The earlier draft is not mutated, which
  preserves history and keeps `email_messages.draft_offer_id` (unique) as the
  single source link. When a PDF is present its tables and metadata lead (the
  body follows and is de-duplicated), so an updated PDF supersedes older body
  prices; re-syncing the same `provider_message_id` and manual re-parse reuse the
  existing draft instead of creating another.
- **Freshness and UI.** Opening `/email-accounts` or a tender e-mail thread as
  admin/sales checks `/email-accounts/sync-status`; active accounts whose
  `last_synced_at` is absent or older than two minutes are synced once, with a
  per-account two-minute `sessionStorage` throttle. Manual **Sync Now** and the
  manual re-parse action remain available. Quote cards show confidence, total,
  lead time, MOQ, payment terms, validity and evidence, and link to the draft
  offer in `/offers?offer=<id>`.

## Supplier identity and document-viewer assumptions (2026-11)

- **Supplier on offers.** `customer_offers.supplier_id` is a nullable
  `suppliers.id` FK (`ON DELETE SET NULL`, indexed, migration `0027`). Email
  drafts set it from the message's matched supplier; workflow-priced offers leave
  it empty unless a caller supplies it. The offer DTO always carries
  `supplier_id`, `supplier_name`, `supplier_email`, `source_email_id` and
  `source_email_subject` (null when absent) so the dashboard never guesses.
- **One owner for the e-mail link.** Rather than adding a second,
  mutually-dependent FK, the offer derives its source e-mail from the unique
  `email_messages.draft_offer_id` through a view-only relationship. Deleting the
  message clears the link; deleting the offer clears `draft_offer_id` via
  `SET NULL`.
- **PDF attachment extraction.** The PDF reader uses the `pypdf` text layer as
  the primary source, adds `pdfplumber` table rows (rendered as `cell | cell`) so
  header-based quote parsing sees real columns, and only runs OCR on pages whose
  text layer is shorter than 24 characters. OCR is strictly opt-in by
  availability: it requires `pytesseract` plus a working Tesseract binary and
  falls back silently to the text layer when either is missing. At most 30 pages
  are processed and output is bounded by the existing text limit.
- **Quote attribution.** Attachment evidence is prefixed with the file type
  (`PDF attachment: <filename>`) so an operator can tell where a line came from;
  the draft-offer notes carry the same evidence list, truncated to 8,000
  characters.
- **Document viewer.** The viewer never triggers an automatic download: it fetches
  the file with the authenticated API client into a blob URL and renders it
  inline. Browsers that report `navigator.pdfViewerEnabled` use the native PDF
  embed; browsers without a PDF viewer (Chromium/Electron/headless, mobile Chrome)
  render pages through a lazily imported `pdfjs-dist` canvas so the file is never
  pushed to the download shelf. Office, spreadsheet and GAEB files show the text
  extracted during ingestion (already bounded); quarantined or unscanned rows are
  refused by all three document endpoints. `TENDER_DOCUMENT_VIEWED` records the
  inline view in the audit chain. Every row exposes both the double-click
  shortcut and an explicit `View <filename>` button, so keyboard users never need
  a pointer.

## External document discovery assumptions (2026-11)

- **Bounded multi-hop harvest.** `POST /tenders/{id}/documents/fetch` reads the
  tender notice, follows the discovered `documents_url` and up to three external
  buyer/procurement pages linked from either page, then downloads the file and
  ZIP links found there. Relative links resolve against the page that contained
  them; same-host pages are not duplicated, login/registration links and direct
  file links are excluded from the external-page set, and redirects are followed
  by the scraper.
- **Compliance.** `robots.txt` is checked for every fetched URL (including
  external hosts) before the request; robots denials are recorded as errors and
  never bypassed. No login wall, CAPTCHA or authenticated endpoint is circumvented.
- **Partial success and status.** Public files retrieved before a later hop fails
  are still stored. The known `documents_url` is always preserved (never cleared
  by a failed hop) and the first failure is persisted in
  `tenders.document_access_reason` (migration `0028`). A login/registration wall
  sets `document_access_status=portal_login_required`; 404, robots, network or
  unexpected failures without a login wall set `error`. The API response and the
  `TENDER_DOCUMENTS_FETCHED` audit payload carry the same reason, and the
  dashboard shows it under the Important Links card so the operator can open
  `Procurement documents` directly. `documents_url` also stays populated for the
  Hamburg eVergabe adapter (the public details page).
- **Hamburg eVergabe (Healy Hudson).** `fbhh-evergabe.web.hamburg.de` renders a
  JS shell, so the generic HTML harvest finds nothing. A dedicated adapter reads
  the anonymous anti-forgery token and session cookie from the shell and calls
  the public JSON endpoint
  `/evergabe.bieter/api/supplier/subproject/<uuid>/details/<tenant>` with
  `__RequestVerificationToken`. The JSON `projectAttachments` tree is mapped in
  order (`publication` → `announcement`, `tenderDocuments`,
  `attachmentToSpecificationOfServices`, `furtherDocuments` → `further
  documents`); public file IDs download from
  `/api/supplier/subproject/<uuid>/attachment/<fileId>` and the notice from
  `/attachment/contractnotice`, all through the robots-checked, throttled
  scraper and the normal ClamAV/ZIP ingestion pipeline. Synthetic names such as
  `Core.ContractNoticeFileName` become
  `Bekanntmachung-<projectNumber>.pdf`. External `externalLink` shares are
  fetched as public pages and their direct file links harvested; NDA-gated
  entries and 401/403 responses are reported as `portal_login_required` and are
  never bypassed. The 10-attachment cap applies, ordered so notice and tender
  documents are ingested first.
- **Hamburg deeplinks and the access window.** The Hamburg scanner persists the
  supplier-portal deeplink
  (`/api/supplier/external/deeplink/subproject/<uuid>`) as `source_reference`.
  That endpoint redirects to `ErrorMessage.aspx?ErrorMessageKey=SubProject.NotAvailable`,
  so both forms are recognised and the adapter (and the tender API's
  `portal_url`/`documents_url`) resolve to the canonical
  `/eva/supplierportal/<tenant>/subproject/<uuid>/details` page (`fhh` tenant
  default for deeplinks without a tenant segment). Public access ends at the
  submission deadline: the portal then returns 401 for the details JSON and all
  attachment endpoints. The adapter reports `portal_login_required` with the
  deadline in `Europe/Berlin` and a manual-upload instruction; it does not
  attempt an authenticated fetch. Before that deadline the public flow was
  live-verified against `08de713c-…` (15 attachments discovered, XLSX downloaded
  through the safety pipeline).

## Market intelligence & awarded contractors (0029)

- **Source and window.** TED contract-award notices are the first production
  source; the query includes `can-standard`, `can-social` and `can-tran` (not the
  invalid legacy alias `can`). `source_portal` keeps the enum open for
  `oeffentliche_vergabe`, `bund` and `manual` rows without a schema change. The
  default sync covers the rolling five calendar years
  (`MARKET_INTELLIGENCE_SYNC_YEARS=5`, so 2022–2026 in 2026). An explicit
  `year` fetches exactly that year and upserts additively: it never deletes or
  duplicates earlier rows, so historical backfills can be layered on the
  default window.
- **Legacy TED notices.** TED's search index exposes `winner-name` for modern
  eForms award notices (2024 onwards in practice) but many 2022/2023 legacy CAN
  XML notices carry the contractor only inside the notice XML. Those notices are
  counted and skipped rather than stored with an invented winner; the sync
  response reports `skipped_missing_winner` and a per-year warning, so a zero or
  low count is transparent. Fetching every legacy XML would add thousands of
  per-notice requests and is deliberately out of scope.
- **CPV scope.** The default CPV patterns are `3983*`, `3376*`, `3377*`,
  `3314*`, `3951*`, `9091*`, `3929*` and `3019*` (cleaning, hygiene, medical
  consumables, textiles, facility and general supplies), configurable as a CSV
  through `MARKET_INTELLIGENCE_CPV_CODES`. TED treats a trailing `*` as the CPV
  sub-tree, so `9091*` includes `90911200` building-cleaning services; a plain
  code remains an exact match. The optional keyword narrows the same query with
  a title/winner match. Results are normalized into the strict enums and
  upserted on `(source_portal, source_notice_id)`; malformed notices are skipped
  and reported in the sync result instead of aborting the whole run.
- **Winner identity and geography.** `winner_normalized_key` lowercases,
  strips umlauts/diacritics, punctuation and common German legal forms
  (`GmbH`, `mbH`, `AG`, `KG`, `OHG`, `GbR`, `e.K.`, `SE`, `UG`, …) so legal-form
  variants aggregate into one winner. Display names keep the most recent raw
  spelling. Bundesland is resolved from an explicit state/alias in the city,
  a curated city map, then the first two postal-code digits; unknown or foreign
  addresses stay `None` rather than being guessed. These maps are deliberately
  deterministic and can be extended without touching analytics.
- **Tiering and scope.** Size tiers are computed from the winner's all-time
  stats, not the active filter, so filtering to Bayern does not relabel a
  nationwide large winner as small: large when wins ≥5, net value ≥€1,000,000
  or ≥3 Bundesländer; medium when wins ≥2 or net value ≥€150,000; otherwise
  small. Thresholds are settings
  (`MARKET_INTELLIGENCE_LARGE_MIN_WINS`, `…_LARGE_MIN_VALUE_EUR`,
  `…_LARGE_MIN_STATES`, `…_MEDIUM_MIN_WINS`, `…_MEDIUM_MIN_VALUE_EUR`). KPIs,
  shares and Bundesland/year breakdowns use the filtered scope; count share is
  `winner wins / filtered tenders` and value share is
  `winner net value / filtered net value`, both rounded to one decimal.
- **Award values.** Only disclosed net award values feed volume and value share;
  missing values are stored as `NULL`, never zero-filled, so an undisclosed
  award still counts as a tender but not as volume. Negative TED placeholders
  are discarded as undisclosed. All money is `Decimal`/`NUMERIC(18,2)`; the UI
  formats with `de-DE`. The award date prefers TED's `winner-decision-date`,
  then `contract-conclusion-date`, and falls back to the publication date;
  over-long source strings are truncated to the column widths, and the raw
  source payload is retained for auditability.
- **Sync diagnostics and batching.** Each year reports `total_available`,
  `pages`, `notices`, `skipped`, `skipped_missing_winner` and
  `skipped_missing_id` alongside fetched/inserted/updated counts. The API also
  returns `warnings` for zero-result or legacy-only years, and the dashboard
  shows a warning/error toast instead of a misleading success. Upserts are
  committed in 500-row chunks because asyncpg rejects statements above 32,767
  bind parameters (a full year can contain thousands of notices).
- **Promotion.** `POST /market-intelligence/{award_id}/promote-supplier` is
  admin-only and accepts `relationship_type` =
  `subcontracting_partner|supplier|competitor` (default
  `subcontracting_partner` in the UI). It matches an existing supplier by the
  same normalized winner key, otherwise creates a supplier with the award's
  name/address/city/Bundesland/website/e-mail and a note listing won tenders and
  the tier, then links every award of that normalized winner. The supplier
  payload/API now carries the optional `relationship_type`.
- **Outreach drafts.** Drafts are deterministic German text (optionally a
  German + English block), using the award title, winner contact and `COMPANY_*`
  values (clean OneEuro/Wolfsburg/`sales@oneeuro.net`/`+49 177 1815223`
  fallbacks). They are stored in `outreach_draft_json` as `draft` or
  `pending_review`; saving to Zoho Drafts is best-effort, never sends, and
  returns the Zoho error alongside the locally saved draft. Sending is a
  separate operator action requiring `confirm: true`; it uses the default
  active Zoho mailbox and returns a clear conflict when none is connected.
  Audit events: `OUTREACH_DRAFT_CREATED`, `OUTREACH_DRAFT_SENT`.
- **TED limits.** TED is a documented JSON search API, so `robots.txt` does not
  apply; the adapter nevertheless paces pages with
  `SCRAPER_REQUEST_DELAY_SECONDS`, requests at most 250 notices per page (TED's
  maximum), caps pages at `MARKET_INTELLIGENCE_MAX_PAGES` (default 20), and
  requires `TED_API_KEY` only when the deployment protects the endpoint. The
  field list is limited to TED's supported search fields (`winner-post-code`,
  `result-value-notice`, `buyer-name`, `contract-tender-id`,
  `winner-decision-date`, …); unsupported field names would make TED return 400.
  If TED is unavailable the sync returns its per-year errors without corrupting
  previously stored awards; no partial year is deleted.
- **Live verification (2026-12-02).** The corrected query stored 5,805 awards
  from 1,734 winners over the default 2022–2026 run (2023: 159, 2024: 1,778,
  2025: 1,965, 2026: 1,903; 2022 returned 2,037 legacy notices without a
  search-index winner and is reported as a warning). The top winner was Wackler
  Service Group GmbH & Co. KG with 160 wins and €108,839,741.19 disclosed
  volume.
- **Migration numbering.** The originally requested `0028_awarded_contracts`
  name was already taken by `0028_document_access_reason`, so the revision is
  `0029_awarded_contracts` (down-revision `0028_document_access_reason`). The
  migration was verified both ways on `yasmina_test` and applied to the local
  main database.

## Full-dataset export assumptions (2026-12)

- **One query, no UI pagination.** The export routes accept the same filter
  query parameters as their list screens but use an internal export ceiling of
  1,000,000 rows and `offset=0`; they do not reuse the page `limit`. Market
  Winners exports the filtered winner aggregation and all filtered awarded
  contracts, so a 5,800-row dataset is never shortened to 25/50 rows.
- **Market workbook layout.** `scope=winners` writes both `Winners Summary` and
  `All Awarded Contracts`; `scope=awards` writes only the contracts sheet.
  The PDF uses landscape pages, repeats table headers, and includes both
  sections for `winners`. Winner address/contact fields are combined into
  readable columns; linked suppliers are shown as `Linked` / `Not linked`.
- **Master data fields.** Suppliers do not currently store a VAT/tax ID or a
  separate Bundesland column, so the export derives Bundesland from the postal
  code/city and leaves `VAT / tax ID` empty rather than inventing data. Customer
  VAT ID and Leitweg-ID come from the existing master record. Tender estimated
  value is read from the stored tender metadata keys (`estimated_value`,
  `estimated_value_net`, `estimated_value_eur`, `budget`, `contract_value`);
  absent values stay blank. Tender bid-fit/recommendation comes from the current
  qualification row, and documents count the stored tender documents.
- **Formula injection.** Every text cell starting with `=`, `+`, `-`, `@`, tab
  or carriage return is prefixed with an apostrophe before it reaches
  openpyxl. Numeric, currency, percent and date cells remain typed so Excel can
  format them. Column widths are computed from the displayed values (capped at
  60 characters) and dates/money are rendered in German notation in PDFs and
  with German-friendly number formats in XLSX.
- **Audit and transport.** Each successful export appends
  `SYSTEM_EXPORT_GENERATED` with the format, scope, record count and filters.
  The response uses the exact XLSX/PDF media type, a timestamped ASCII
  `Content-Disposition`, `X-Content-Type-Options: nosniff` and
  `Cache-Control: no-store`. CORS exposes `Content-Disposition` for separately
  hosted dashboards.
- **Performance.** Market Winners PDF generation for ~5,800 awards takes roughly
  80 seconds and ~2.4 MB locally; XLSX is roughly 0.9 MB/30 seconds. The
  dashboard shows a busy label and uses a 300-second timeout for the full sync
  and export requests; the ordinary API timeout remains 30 seconds. Smaller
  supplier/customer/tender datasets complete in under a second.