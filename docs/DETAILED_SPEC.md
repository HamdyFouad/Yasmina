# Project Yasmina — Sections 4-8: Domain, Workflow, Operations & Deployment Specification
*(File Target: `docs/DETAILED_SPEC.md` — Referenced by root `AGENTS.md`; Sections 5-8 are seeded skeletons pending field-by-field expansion)*

---

## 4.0 Architectural Separation & Pre-Validation Normalization Layer

### 1. Document Separation (`AGENTS.md` vs. `docs/DETAILED_SPEC.md`)
To optimize context-window efficiency for **OpenCode / DeepSeek Harness**:
- **`AGENTS.md` (Root Directory):** Contains concise operational rules, build/test commands, directory pointers, and strict coding guardrails (< 150 lines).
- **`docs/DETAILED_SPEC.md` (This Document):** Serves as the authoritative engineering reference containing full schemas, enums, SQL filter rules, and cryptographic specifications.

### 2. Mandatory Pre-Validation Normalization Layer (`src/parsers/normalizers.py`)
Because all domain schemas enforce `ConfigDict(strict=True, extra="forbid")`, passing raw German strings extracted by `Docling`, `pygaeb`, or an LLM (e.g., `"Nitril"`, `"Gr. 8"`, `"19%"`, `"transparent/klar"`, `"Karton à 1000 Stk"`) directly into Pydantic constructors will immediately raise a `ValidationError`.

**Strict Architectural Rule:** Parsers (`pdf_parser.py`, `gaeb_parser.py`) and LLM structured-output nodes **must never instantiate domain models directly from raw text**. All raw extraction dictionaries must pass through `src/parsers/normalizers.py` first:

```python
# Conceptual flow in src/parsers/normalizers.py
from decimal import Decimal
from src.models.enums import GloveSize, MaterialType, StandardizedColor, UnitOfMeasure

GLOVE_SIZE_EN420_MAP: dict[str, GloveSize] = {
    "5": GloveSize.XS, "5.5": GloveSize.XS, "6": GloveSize.XS, "6.0": GloveSize.XS, "xs": GloveSize.XS,
    "6.5": GloveSize.S, "7": GloveSize.S, "7.0": GloveSize.S, "s": GloveSize.S, "klein": GloveSize.S,
    "7.5": GloveSize.M, "8": GloveSize.M, "8.0": GloveSize.M, "m": GloveSize.M, "mittel": GloveSize.M,
    "8.5": GloveSize.L, "9": GloveSize.L, "9.0": GloveSize.L, "l": GloveSize.L, "groß": GloveSize.L, "gross": GloveSize.L,
    "9.5": GloveSize.XL, "10": GloveSize.XL, "10.0": GloveSize.XL, "xl": GloveSize.XL,
    "10.5": GloveSize.XXL, "11": GloveSize.XXL, "11.0": GloveSize.XXL, "xxl": GloveSize.XXL,
}

GERMAN_COLOR_MAP: dict[str, StandardizedColor] = {
    "blau": StandardizedColor.BLUE,
    "schwarz": StandardizedColor.BLACK,
    "gelb": StandardizedColor.YELLOW,
    "rot": StandardizedColor.RED,
    "grün": StandardizedColor.GREEN, "gruen": StandardizedColor.GREEN,
    "grau": StandardizedColor.GREY, "anthrazit": StandardizedColor.GREY,
    "braun": StandardizedColor.BROWN,
    "orange": StandardizedColor.ORANGE,
    "rosa": StandardizedColor.PINK, "pink": StandardizedColor.PINK,
    "violett": StandardizedColor.PURPLE, "lila": StandardizedColor.PURPLE,
    "weiß": StandardizedColor.WHITE, "weiss": StandardizedColor.WHITE, "hochweiß": StandardizedColor.WHITE,
    "transparent": StandardizedColor.TRANSPARENT, "transluzent": StandardizedColor.TRANSPARENT,
    "klar": StandardizedColor.CLEAR, "glasklar": StandardizedColor.CLEAR,
    "natur": StandardizedColor.NATURAL,
    "bedruckt": StandardizedColor.PRINTED_MULTICOLOR, "mehrfarbig": StandardizedColor.PRINTED_MULTICOLOR,
}

def normalize_glove_size(raw: str | int | float | None) -> GloveSize:
    if raw is None:
        return GloveSize.NOT_APPLICABLE
    cleaned = str(raw).lower().replace("größe", "").replace("gr.", "").replace(",", ".").strip()
    return GLOVE_SIZE_EN420_MAP.get(cleaned, GloveSize.NOT_APPLICABLE)
```

### 3. Implementation Notes (Authoritative)
- The production implementation lives in `src/parsers/normalizers.py` and extends the conceptual excerpt above with:
  - umlaut/ß folding (`grün` / `gruen`, `weiß` / `weiss`, `groß` / `gross`);
  - compound colour handling (`"transparent/klar"`, `"blau/weiß"` → first resolvable token);
  - `GERMAN_MATERIAL_MAP` (`"Nitril"` → `MaterialType.NITRILE`) and `GERMAN_UNIT_MAP` (`"Karton à 1000 Stk"` → `UnitOfMeasure.KARTON`);
  - deterministic `decimal.Decimal` parsing for German number formats (`"1.234,56"`), percentages (`"19%"` → `0.19`) and pack contents (`"à 1000 Stk"` → `1000`).
- Normalizers are **pure functions**: no I/O, no network, no LLM calls. Unmappable values raise `NormalizationError` (a `ValueError`) instead of silently producing defaults, except where the domain explicitly defines a fallback (`GloveSize.NOT_APPLICABLE`, `StandardizedColor.UNKNOWN`, `MaterialType.NOT_APPLICABLE`, `UnitOfMeasure.NOT_APPLICABLE`).
- Every raw extraction dictionary is passed through `normalize_raw_extraction()` before Pydantic validation; parsers and LLM nodes never instantiate domain models from raw text.

---

## Section 5 — Commercial Workflow & Lifecycle (skeleton)

**Status:** seeded skeleton. The authoritative implementation is the Pydantic
schemas, repositories and route handlers named below; this section will be
expanded field-by-field once the source specification is published.

**Scope:** tender intake → normalized positions → supplier quotes/RFQ →
deterministic pricing → four-eyes approval → GAEB `.x84` export → ERPNext
quotation outbox → invoice/credit-note lifecycle.

**Invariants to preserve while expanding:**

- `Tender`/`TenderItem` and `CustomerOffer` are strict Pydantic models; no raw
  German extraction enters them before the normalizer layer.
- Pricing is deterministic `Decimal` code in `src/services/pricing_service.py`;
  margin, freight, pallet surcharge, MOQ rounding and VAT never depend on an LLM.
- Approval, `.x84` export and ERPNext quotation creation require a valid Ed25519
  signature and enforce four-eyes ownership rules.
- Every lifecycle transition that affects billing is appended to the GoBD
  invoice event chain; outbox work is durable and retryable.
- Supplier and customer master data are separate from transactional snapshots:
  deactivation hides a record from new RFQs/invoices but never rewrites historical
  quotes, offers or invoices.
- Manual worker commands are durable rows with queued/running/succeeded/failed/
  cancelled states; cancellation is recorded before the process signal.

**Authoritative code:** `src/models/schemas.py`, `src/repositories/tender_repository.py`,
`src/repositories/offer_repository.py`, `src/services/pricing_service.py`,
`src/api/routes/tenders.py`, `src/api/routes/approvals.py`,
`src/api/routes/offers.py`, `src/api/routes/invoices.py`,
`src/repositories/quotation_sync_repository.py`.

---

## Section 6 — API, Identity & Operations Contracts (skeleton)

**Status:** seeded skeleton.

**Scope:** `/api/v1` route contracts, RBAC/ownership rules, four-eyes approval,
ingestion/quarantine operations, worker-run history, manual worker commands and
the public health surface.

**Current contract highlights:**

- Business routes require a bearer access token; refresh tokens are HttpOnly,
  rotating, same-site cookies with a PostgreSQL JTI blocklist.
- Sales users are owner-scoped for tenders/offers/invoices; approvers can read
  offers; admin-only surfaces include users, catalogue overrides and the
  Workers & Ingestion console.
- `/ops/worker-runs` and `/healthz/worker_runs` are admin-only and return the
  same paginated run payload. `/healthz/worker` remains the public snapshot.
- `/ops/ingestion` accepts `status`, `queue` and `quarantined` filters and returns
  filtered `count` plus global status/quarantine counts.
- Quarantine is the dedicated `quarantined`/`quarantine_reason` state; retry and
  discard are admin-only audited actions. Manual scrape/ingestion triggers spawn
  detached workers and return a PID; stale locks can be released with a bounded
  age threshold.
- Errors use FastAPI `detail` payloads; the SPA normalizes them through
  `src/lib/api-error.ts` and announces them with role=`alert`.
- `/suppliers` and `/customers` expose paginated/searchable master data to
  authenticated roles; writes (including soft deactivation and contact
  reconciliation) are admin-only and audit every change. Supplier bulk import is
  admin-only: `GET /suppliers/import/template` returns an XLSX template and
  `POST /suppliers/import` validates every row before committing the batch
  atomically. Suppliers carry a website and structured `product_categories`
  alongside address, terms and contacts. `GET /suppliers` filters by
  `country_code`, `city` and repeatable/comma-separated `category` (any-match by
  default, `category_mode=all` for containment); `GET /suppliers/facets` returns
  the country/category counts that drive the UI. The curated 40-supplier tissue
  set is loaded idempotently by `scripts/seed_tissue_suppliers.py`, while
  `scripts/reset_suppliers.py` owns the audited supplier-only reset.
- Manual worker commands are created before process launch, guarded by a partial
  unique index per active command type, and cancellable through
  `/ops/worker-commands/{id}/cancel`.
- Supplier quotes are accepted explicitly (`POST /supplier-quotes/{id}/accept`);
  only accepted quote lines can generate a draft purchase order, and a quote can
  own at most one PO.
- Purchase orders follow the guarded lifecycle `DRAFT → SENT → CONFIRMED →
  DELIVERED`, with `CANCELLED` allowed from the first three states. Delivery
  fills line `received_quantity` and stamps `delivered_at`.
- Supplier invoices are matched deterministically against PO quantities
  (`0.0001`), unit prices (`0.0001`), line and header totals (`0.01`) and the
  expected delivery date. Deviations persist as stable exception codes and feed
  the Procurement exception queue.
- Margin reporting compares the approved customer offer's quoted cost/margin
  with non-rejected supplier invoices booked against its POs; actual margin is
  unavailable until the first invoice exists.
- `/reporting/summary`, `/reporting/margins` and `/reporting/aging` return
  server-side aggregates for pipeline/win-loss, conversion, quoted margin
  dimensions and invoice aging; pure sales users are owner-scoped.
- The audit chain is exposed admin-only through `/audit/logs` with event/actor/
  entity/payload/date filters. CSV and XLSX exports stream from the same filtered
  chain and append `SYSTEM_AUDIT_EXPORTED`.
- The daily scheduler marks invoices overdue, then sends at most one dunning
  reminder per invoice per run using `DUNNING_REMINDER_1_DAYS` and
  `DUNNING_REMINDER_2_DAYS`. Successful sends stamp the invoice's dunning level
  and append a GoBD `EMAIL_SENT` event with `kind=dunning`.
- Official invoice and XRechnung/ZUGFeRD generation requires non-blank
  `COMPANY_NAME`, `COMPANY_STREET`, `COMPANY_POSTAL_CODE` and `COMPANY_CITY`.
  Missing values block generation with a `422` naming the environment variables
  before any invoice row or artifact is persisted. `GET /invoices/seller-profile`
  exposes the readiness state, missing fields and configured sender identity for
  the dashboard warning banner shown on `/invoices` and in the approval dialog.
- `/ops/notifications` is the live alert source for the header notification
  center: procurement exceptions, ClamAV quarantines, dead-letter/outbox failures
  and overdue invoices.
- Tender bid qualification is profile-driven and deterministic at its core:
  `GET/PUT /company-profile` read or version the single-tenant capability
  profile, `POST /tenders/{id}/qualify` evaluates one tender,
  `POST /tenders/qualify-batch` refreshes stale/unscored tenders, and
  `POST /tenders/{id}/documents` accepts manual ZIP/PDF/XLSX/XLS/CSV/DOCX/GAEB
  uploads. Every uploaded/downloaded file passes ClamAV before ZIP expansion or
  parsing; archives reject traversal, symlinks, bombs and excessive nesting.
  `GET /tenders` accepts `q` (tender number/title/client substring),
  `recommendation` (recommended/consider/skip/needs_documents/unscored),
  `min_score`, `max_score`, `hide_hard_blockers` and `sort_by=fit_score_desc`;
  sales users remain owner-scoped. Gated portals are
  marked `portal_login_required` and are never bypassed by the scraper.
- Qualification emits a 1-10 fit score and one of RECOMMENDED/CONSIDER/SKIP/
  NEEDS_DOCUMENTS. `Ausschlusskriterien` are hard blockers and cap the score at 4;
  soft risks stay separate so the UI can filter for recommended bids without
  hiding uncertainty. DeepSeek may add narrative/risks but cannot remove a hard
  blocker or raise a capped score.
- `RFQ_DISPATCH_TRANSPORT=n8n` (default) keeps the signed webhook envelope and
  idempotency ledger unchanged. `RFQ_DISPATCH_TRANSPORT=smtp` sends one
  bilingual German/English RFQ e-mail per supplier through the existing
  `SMTP_*` relay, including tender number/title/client, positions and
  quantities, submission/response deadlines, notes, reply instructions and
  sender company details. Every tender/date/company value is rendered from the
  runtime context; an absent response deadline omits the deadline section and
  its date clause, and empty notes omit the notes section. The sender block
  reads `COMPANY_*` with clean OneEuro/Wolfsburg/`sales@oneeuro.net` defaults.
  SMTP success records `status=sent`/`dispatch_status=SENT`;
  per-recipient SMTP failures persist a clear error, return 502 and keep the
  failed reservation retryable. The dashboard derives its success/error copy
  from the response transport rather than assuming n8n.
- `RFQ_DISPATCH_TRANSPORT=zoho_oauth` sends the same bilingual RFQ through the
  connected Zoho Mail default sender. The outbound message is stored in
  `email_messages` with `direction=outbound`, linked to the tender, and the
  response reports `transport=zoho_oauth`. It requires a connected, active
  `sales@oneeuro.net` account; otherwise dispatch fails with actionable setup
  guidance instead of falling back to a password prompt.
- Passwordless mail uses OAuth 2.0 only. `POST /email-accounts/zoho/authorize`
  returns the Zoho consent URL, and the public
  `GET /email-accounts/zoho/callback` validates the one-time signed `state`
  (Redis TTL when configured, in-memory locally), exchanges the code at the
  regional Zoho accounts domain and seals access/refresh tokens with Fernet
  before persistence. Operators never type a mailbox password in Yasmina.
- Zoho Mail defaults to the EU data centres
  (`https://accounts.zoho.eu`, `https://mail.zoho.eu`). The account list exposes
  provider account id, address, scopes, sync cursor, status and default-sender
  flag but never token material. Disconnect revokes the refresh token at Zoho
  and marks the account disconnected; a failed refresh marks it
  `reauth_required` and audits `EMAIL_ACCOUNT_REAUTH_REQUIRED`.
- `GET /email-accounts/messages` supports account, tender, direction,
  `supplier_replies` and `linked` filters. Inbound supplier replies are matched
  deterministically by normalized sender address (exact contact, supplier
  address, then domain) and by tender number/thread in the subject or body;
  every match stores `supplier_id`, `tender_id` or both without AI.
- `python -m src.worker email-sync [--account-id ID] [--json]` and the daily
  scheduler sync Inbox and Sent through one account-wide
  `messages/view?includesent=true` call, page at most
  `EMAIL_SYNC_PAGE_SIZE` messages up to `EMAIL_SYNC_MAX_MESSAGES`, deduplicate
  by provider message id and advance the cursor to the newest `received_at`.
  Zoho epoch-millisecond strings, string booleans, missing folder ids and empty
  recipient fields are normalized defensively; message content and attachments
  use the folder-scoped endpoint. A 401 triggers one token refresh and retry;
  any remaining Zoho error persists `last_error` and returns a structured 502
  instead of an unhandled 500.
- Attachment syncing fetches `.pdf`, `.xlsx`, `.xls`, `.csv` and `.docx` from
  Zoho, rejects oversized files, scans every byte with ClamAV and extracts
  bounded text/tables. PDFs use `src/services/pdf_text.py`: the `pypdf` text
  layer per page, `pdfplumber` table rows rendered as `cell | cell` lines and an
  optional Tesseract OCR pass for scanned pages when the OCR toolchain is
  installed; extraction metadata records `page_count`, `table_count`,
  `ocr_pages` and truncation. The deterministic supplier-quote parser combines
  the e-mail body and attachment text, extracts line items, net EUR unit/total
  prices, lead time, MOQ, payment terms, validity and confidence/evidence, and
  optionally enriches missing fields through DeepSeek structured output when
  `DEEPSEEK_API_KEY` is configured. Attachment evidence is attributed as
  `PDF attachment: <filename>` (or `Attachment: <filename>`). Results are stored
  in `email_messages.parsed_quote_json`/`quote_parse_status`.
- Every extracted inbound quote linked to a tender creates one `DRAFT` customer
  offer (zero-margin, review required) with a deterministic
  `DRAFT-<message>` number, `supplier_id`, source notes and an
  `OFFER_DRAFT_CREATED_FROM_EMAIL` audit event. Messages are parsed
  individually and oldest-first within a sync pass, so a later thread reply with
  an updated PDF creates the newest draft (PDF-first parsing, evidence prefixed
  `PDF attachment: <filename>`) and records `Quoted from PDF attachment: …` plus
  `Supersedes draft offer <earlier>` in its notes; the earlier draft stays
  unchanged for history. The offer detail/list DTOs expose `supplier_id`,
  `supplier_name`, `supplier_email`, `source_email_id` and
  `source_email_subject`; the source e-mail is derived from the unique
  `email_messages.draft_offer_id`, so the mailbox row stays the single owner of
  that link. Migration `0027` adds `customer_offers.supplier_id` (FK
  `suppliers.id`, `ON DELETE SET NULL`, indexed). Re-sync and manual re-parse
  reuse the same draft per message; messages without quantities use tender
  quantities where possible and otherwise set quantity 1 with a review warning.
- The `/email-accounts` admin page has no password fields. It shows a setup
  guide when OAuth client settings are missing, account cards with status,
  default-sender and sync controls, throttled auto-sync on open when
  `last_synced_at` is older than two minutes, message filters, extracted-quote
  summary cards, draft-offer deep links, re-parse actions and a reply drawer;
  the tender workspace renders its linked e-mail thread and quote/draft cards.
  All dialogs are native `<dialog>` elements with labelled controls and focus
  restoration.
- Market intelligence exposes `GET /market-intelligence/years`,
  `/winners`, `/awards` and `/analytics` to admin/sales/approver/viewer. The
  winner analytics compute tenders, unique winners, net volume, count/value
  shares, top authorities, Bundesland and year breakdowns and a deterministic
  `small|medium|large` tier from all-time winner stats while the filtered scope
  drives KPIs and shares. Winners sort by wins, share, value, latest award or
  name; awarded tenders sort by date, value, winner, Bundesland or title.
  `POST /market-intelligence/sync` (admin/sales) runs the TED award ingestion for
  the rolling five-year window or an explicit additive `year`. The TED query
  combines `can-standard`, `can-social` and `can-tran`, a publication-date range,
  `buyer-country = DEU` and CPV prefixes such as `9091*`
  (cleaning/hygiene/medical/textile/facility supplies), plus an optional
  title/winner keyword; the same job runs through
  `python -m src.worker award-sync`. Each response year reports available
  notices, pages, parsed/skipped counts and warnings, and the structured logs
  include the query and page totals. Upserts key on
  `(source_portal, source_notice_id)` so backfills never delete or duplicate
  rows, and are written in bounded 500-row batches to respect asyncpg's bind
  parameter limit. TED's search index only exposes winners for modern eForms;
  legacy 2022/2023 notices without a searchable winner are reported as skipped
  with a warning rather than stored with a fabricated winner. `POST /market-intelligence/{award_id}/promote-supplier` (admin) creates
  or links the winner in the supplier directory with
  `subcontracting_partner|supplier|competitor` and links all of that winner's
  awards. `POST|PUT /market-intelligence/{award_id}/draft-outreach` create and
  persist a German (or `de_en`) congratulations + company-introduction +
  partnership-invitation draft from `COMPANY_*`, optionally saving it to Zoho
  Drafts; sending is a separate `POST …/draft-outreach/send` that requires
  `confirm: true`. Nothing is ever sent automatically.
- The `/market-intelligence` page renders the KPI strip and Bundesland
  distribution, year/Bundesland/size/search/sort filters, **Sync Last 5 Years**
  or a year/keyword backfill, **By winner company** and **By awarded tender**
  views with size badges and count-share bars, a winner profile drawer with
  state/year/authority breakdowns and its awarded tenders, and the outreach
  review dialog (editable To/Subject/Body, language switch, Save Draft, Save to
  Zoho Drafts and a two-step Send Now). The dialog is a native `<dialog>` and
  uses a native `<select>` for the language because a portaled Radix Select
  would render beneath the dialog's top layer.
- Full-dataset exports are available at
  `GET /market-intelligence/export?format=xlsx|pdf&scope=winners|awards`,
  `GET /suppliers/export`, `GET /customers/export` and `GET /tenders/export`.
  Each endpoint ignores the UI page size and queries every row matching the
  active filters (the tender export keeps the sales owner scope). Market
  Winners writes a `Winners Summary` + `All Awarded Contracts` workbook (or an
  awards-only workbook) and a landscape PDF; the other screens write one
  sheet/report. Text cells beginning `=`, `+`, `-` or `@` are apostrophe-
  prefixed to prevent spreadsheet formula injection; money and dates use
  German/EUR display formats; columns auto-size; and every sheet/page carries
  the title, generation timestamp, total record count and filter summary.
  Responses set the XLSX/PDF media type, a timestamped `Content-Disposition`,
  `X-Content-Type-Options: nosniff` and `Cache-Control: no-store`. Each
  generation appends `SYSTEM_EXPORT_GENERATED` with format, scope, record count
  and filters to the GoBD audit chain. The four action bars share an accessible
  Export menu that shows preparation state and downloads the server filename.

**Authoritative code:** `src/api/security.py`, `src/api/deps.py`,
`src/api/schemas.py`, `src/api/routes/*.py`, `src/repositories/procurement_repository.py`,
`src/repositories/reporting_repository.py`, `src/repositories/audit_repository.py`,
`src/services/procurement_service.py`, `src/services/audit_export.py`,
`src/services/dunning.py`, `src/services/supplier_import.py`,
`src/services/tender_qualification.py`, `src/services/tender_documents.py`,
`src/repositories/tender_qualification_repository.py`,
`src/repositories/email_repository.py`, `src/services/email_oauth.py`,
`src/services/email_accounts.py`, `src/services/email_quote_parser.py`,
`src/services/email_quote_drafts.py`, `src/workers/email_sync.py`,
`src/services/award_intelligence.py`, `src/repositories/award_repository.py`,
`src/workers/award_sync.py`, `src/api/routes/market_intelligence.py`,
`src/services/data_exports.py`, `src/services/entity_exports.py`,
`src/api/exporting.py`, `src/api/routes/tenders.py`,
`src/api/routes/master_data.py`,
`src/api/routes/email_accounts.py`,
`frontend/src/lib/api-client.ts`,
`frontend/src/lib/ops-api.ts`, `frontend/src/lib/procurement-api.ts`,
`frontend/src/lib/reporting-api.ts`, `frontend/src/lib/audit-api.ts`,
`frontend/src/lib/tenders-api.ts`, `frontend/src/lib/company-profile-api.ts`,
`frontend/src/lib/email-accounts-api.ts`,
`frontend/src/lib/market-intelligence-api.ts`.

---

## Section 7 — Data, Compliance & Retention (skeleton)

**Status:** seeded skeleton.

**Scope:** PostgreSQL schema, migration discipline, audit/GoBD guarantees,
quarantine state, retention jobs and object/artifact ownership.

**Invariants:**

- Schema changes ship as Alembic revisions; the CI quality gate renders offline
  SQL and integration jobs run `alembic upgrade head` against PostgreSQL.
- `audit_logs` is append-only and SHA-256 hash-chained. PostgreSQL triggers block
  `UPDATE`, `DELETE` and `TRUNCATE`; secrets/tokens/recovery codes are never
  written to payloads.
- `invoice_events` is a separate GoBD hash chain with the same append-only
  protections; invoice/credit numbering is gapless.
- `tender_ingestion_jobs.quarantined` implies terminal `status = 'failed'` via a
  check constraint. `quarantine_reason` preserves the scanner reason; discard
  keeps the historical reason while clearing the active flag.
- `worker_runs` is retained for `WORKER_RUN_RETENTION_DAYS` (default 90) and
  pruned by `python -m src.admin purge-worker-runs` with an audit entry.
- MinIO objects are referenced by key; SQL deletion does not silently delete
  evidence, and backups remain encrypted under `BACKUP_ENCRYPTION_KEY`.
- Supplier contacts are cascade-owned by suppliers and limited to one primary row
  per supplier; customer/supplier names remain unique. Soft deactivation is the
  default lifecycle operation, preserving historical references. A supplier-only
  reset may delete master rows and dependent test quotes/POs, but never tenders,
  users, customers, worker runs or audit history; the cleanup is audited as
  `SYSTEM_MIGRATION`.
- `company_profiles` is single-tenant and versioned; every save increments
  `version` and updates `updated_by`. `tender_qualifications` is one row per tender
  with a `documents_hash`/`profile_version` freshness key, 1-10 score check,
  verdict/analysis-mode checks and JSONB findings. `tender_documents` stores the
  ClamAV verdict, extraction status/text, SHA-256, MinIO key and ZIP parent link;
  deleting a tender cascades its documents and qualification. `tenders.
  document_access_status` distinguishes downloaded, manual, no-attachment,
  login-gated and error states without ever bypassing portal authentication.
- `tender_documents.document_group` is exactly `announcement` or
  `further_documents`; ZIP downloads preserve that grouping and exclude
  quarantined rows. `relative_path` keeps the portal folder structure for
  individual downloads and ZIP entries.
- `tenders.documents_url`, `published_at`, `questions_deadline_at`,
  `bid_opening_at`, `contract_start_at` and `contract_end_at` back the Important
  Links card and the six-milestone timeline. The next milestone is the earliest
  timestamp after `now()` in `Europe/Berlin`; missing dates render as
  `Not specified`. Timeline extraction is deterministic, runs after portal
  fetches and manual document uploads, and never guesses.
- Document discovery is a bounded two-hop HTTP fetch from the tender's public
  source URL (detail page → documents page → attachments). Robots rules, login
  walls, CAPTCHAs and non-HTTP references stop discovery; they never trigger
  authentication bypass. Every downloaded file passes ClamAV before storage,
  unpacking or parsing. Cosinex `/VMPSatellite/public/company/project/` notices
  use a dedicated cookie-backed adapter that follows the
  `Vergabeunterlagen` tab, accepts Wicket `ILinkListener`/`IResourceListener`
  links, reads the real filename/MIME from response headers, and prefers the
  portal `Alle Dokumente` ZIP with safe expansion and deduplication.
- Öffentliche Vergabe `/ui/.../search/details?noticeId=...` notices are
  resolved through the public BKMS `api/notices/{id}` eForms/OCDS/PDF endpoints;
  the OCDS/eForms documents URL becomes `documents_url`, the official notice PDF
  is stored as an announcement, and public DTVP/Cosinex links use the same
  stateful adapter.
- `GET /tenders/{id}/documents/{doc_id}/download` streams one clean document,
  `GET /tenders/{id}/documents/{doc_id}/view` streams the same bytes inline
  (`Content-Disposition: inline`, audited as `TENDER_DOCUMENT_VIEWED`),
  `GET /tenders/{id}/documents/{doc_id}/preview` classifies a document as
  `pdf|image|text|binary` and returns bounded extracted text plus API paths,
  `GET /tenders/{id}/documents/download-all` streams a grouped ZIP and
  `POST /tenders/{id}/documents/fetch` performs an on-demand multi-hop public
  harvest: it follows the notice, `documents_url`, external buyer/procurement
  pages linked from either page and finally the file/ZIP links, with redirects
  followed by the scraper and `robots.txt` enforced before every request. Login
  walls, 401/403, 404 and robots denials never bypass authentication; they keep
  the known `documents_url`, store the first failure in
  `tenders.document_access_reason` (migration `0028`) and set
  `document_access_status` to `portal_login_required` (with status and reason
  reported) or `error`. Publicly retrievable notice files are still ingested
  before any later hop fails. Hamburg's Healy Hudson eVergabe
  (`fbhh-evergabe.web.hamburg.de/.../subproject/<uuid>/details`) has a dedicated
  adapter: the public SPA shell exposes an anonymous anti-forgery token, which is
  sent as `__RequestVerificationToken` (with the session cookie) to
  `/evergabe.bieter/api/supplier/subproject/<uuid>/details/<tenant>`; the
  `projectAttachments` categories map `publication` to `announcement` and
  tender/further documents to `further_documents`, file IDs download from
  `/api/supplier/subproject/<uuid>/attachment/<fileId>` (notice via
  `/attachment/contractnotice`), and external share links are followed through
  the normal public-page harvest. The scanner stores the supplier-portal
  deeplink (`/api/supplier/external/deeplink/subproject/<uuid>`) as
  `source_reference`; the adapter and API payload resolve it to the canonical
  `/eva/supplierportal/<tenant>/subproject/<uuid>/details` page. After the
  submission deadline the portal closes anonymous access (details JSON and
  attachments return 401), reported as `portal_login_required` with a
  deadline-aware manual-upload instruction. NDA-gated files yield
  `portal_login_required`, never an authenticated bypass. All endpoints are
  authenticated, tender-scoped and audited; downloads, views and previews refuse
  quarantined or unscanned rows. The tender workspace opens the in-app viewer on
  double-click or through the explicit, keyboard-activatable `View` button (PDF
  via the browser's native embed when `navigator.pdfViewerEnabled`, otherwise a
  pdf.js canvas fallback so the file is never silently downloaded; images
  inline; office, spreadsheet and GAEB files as extracted text) with zoom, page
  and open-in-new-tab controls while single-file download and
  `Download all as ZIP` stay unchanged.
- `connected_email_accounts` stores one OAuth mailbox per provider account id:
  address, provider, region domains, granted scopes, Fernet-sealed access/refresh
  tokens, expiry, sync cursor, status and default-sender flag. Tokens and the
  encryption key are never logged, serialized to API responses or written to
  audit payloads. Deleting/disconnecting a supplier or tender never cascades the
  mailbox row; `email_messages.linked_supplier_id`/`linked_tender_id` are
  nullable `SET NULL` links so historical mail remains readable.
- `email_messages` stores provider message/thread ids, direction, subject,
  sender/recipient JSONB, preview/body, received/sent timestamps, read and reply
  flags and optional supplier/tender links. `(account_id, provider_message_id)`
  is unique for idempotent sync; direction is a 32-character enum and indexes
  cover account/date, tender/date and supplier replies. Migration `0026` adds
  `parsed_quote_json`, `quote_parse_status`
  (`extracted|no_quote_found|null`) and a unique nullable
  `draft_offer_id` FK to `customer_offers` (`SET NULL`), guaranteeing one draft
  offer per source message.
- `awarded_contracts` (migration `0029`) stores one row per official award
  notice: source portal/notice id, tender reference/title/description, raw and
  normalized winner identity, winner address/Bundesland/country/contact,
  contracting authority, CPV codes/category, award date/year, net value and
  currency, notice URL and the raw source payload. `(source_portal,
  source_notice_id)` is unique so re-syncs and additive year backfills upsert
  without deleting or duplicating rows; `linked_supplier_id` and
  `outreach_draft_json` are nullable and the former is `ON DELETE SET NULL`, so
  promoting or unlinking a winner never destroys award history. A check
  constraint bounds the award year and rejects negative net values.
  `suppliers.relationship_type` distinguishes promoted winners as
  subcontracting partners, suppliers or competitors without changing the
  existing supplier lifecycle.
- OAuth `state` is an HMAC-SHA256-signed nonce with a 600-second TTL and
  one-time consumption. Production requires a dedicated
  `EMAIL_TOKEN_ENCRYPTION_KEY`; local development derives a key from
  `APP_SECRET_KEY` but still never stores plaintext tokens.

**Authoritative code:** `src/models/orm.py`, `alembic/versions/*`,
`src/services/audit_service.py`, `src/repositories/invoice_event_repository.py`,
`src/repositories/ingestion_repository.py`, `src/repositories/award_repository.py`,
`src/services/award_intelligence.py`, `src/admin.py`.

---

## Section 8 — Deployment, Observability & Verification (skeleton)

**Status:** seeded skeleton.

**Scope:** container images, compose/Caddy edges, CI gates, staging rollout,
metrics/logging, E2E and live-service tests.

**Current contract highlights:**

- Production API image is multi-stage, non-root UID 10001 and removes package
  managers; workers share the API image with different commands.
- CI has seven jobs: quality, Python 3.11 tests, Python 3.12 tests, Docker,
  frontend, security and Playwright E2E. Tests use real PostgreSQL/pgvector,
  MinIO, ClamAV and Redis services.
- Playwright runs against uvicorn + Vite + a signed mock n8n relay; manual worker
  triggers are mocked so the browser suite never spawns a worker.
- Staging deploys SHA-tagged GHCR images, runs `alembic upgrade head`, smoke-tests
  `/healthz` + authenticated `/auth/me` and restores the previous tag on smoke
  failure. Missing `STAGING_*` secrets intentionally skip the rollout.
- `LOG_FORMAT=json`, `/metrics` and worker run history provide operational
  visibility; probes and manual triggers are audited.
- Live-service tests are opt-in with `YASMINA_TEST_DATABASE_URL`,
  `YASMINA_TEST_REDIS_URL` and `YASMINA_TEST_SERVICES`; the CI jobs set them.

**Authoritative code:** `.github/workflows/ci.yml`,
`.github/workflows/deploy-staging.yml`, `docker-compose*.yml`, `Caddyfile*`,
`Dockerfile*`, `scripts/deploy_staging.sh`, `scripts/smoke_test.sh`,
`frontend/playwright.config.ts`, `tests/integration/`.

---
