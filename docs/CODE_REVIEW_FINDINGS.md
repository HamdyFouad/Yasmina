# Yasmina — OCR-assisted code review and staging-readiness fixes

- **Scope:** complete working tree (`810` changed files, `386` reviewable files).
- **Target:** One Euro staging (`https://staging.yasmina.oneeuro.net`).
- **Reviewer:** host agent using `alibaba/open-code-review` v1.14.12 in **delegation mode**.
- **OCR evidence:** `ocr scan --preview`, `ocr delegate preview`, `ocr delegate rule`,
  `var/review/rules-security.json`, `var/review/ocr-scan-preview.txt`.
- **Why delegation mode:** the workspace has no OCR LLM provider/API credentials, so
  `ocr scan` could inventory files but could not produce a native LLM review. The
  host agent loaded the resolved OCR rule sets and performed the line-level analysis;
  no native OCR findings are invented here.

## Review method

1. Inventory and priority triage with OCR (`auth/RBAC`, API routes, integrations,
   scrapers/fetchers, document ingestion, financial repositories, frontend, CI/deploy).
2. Read the implementation and tests for each high-risk path; report only defects
   confirmed by code or a failing/absent test (precision over recall, per the OCR
   security rule).
3. Fix in small batches, add regression tests, run targeted tests, then the full gates.
4. Re-check the staging edge and deployment configuration against the One Euro host.

## Prioritized findings

| ID | Severity | Status | Finding | Primary files |
|---|---|---|---|---|
| YAS-001 | **Major** | Fixed | Staging host still pointed at `staging.yasmina.bayerclean.net` | `Caddyfile.staging`, `deploy/staging.env.example`, `scripts/smoke_test.sh`, `.github/workflows/deploy-staging.yml`, `README.md`, `AGENTS.md` |
| YAS-002 | **Major** | Fixed | SSRF through external document discovery and DNS/redirect hostnames | `src/scrapers/base_scraper.py`, `src/services/portal_fetcher.py`, `src/services/private_procurement.py`, tests |
| YAS-003 | **Major** | Fixed | Cancel/credit → reissue flow was impossible at the database layer | `alembic/versions/0037_invoice_reissue_unique.py`, `src/models/orm.py`, `tests/integration/test_invoices_db.py` |
| YAS-004 | **Major** | Fixed | Pure-sales users could dispatch RFQs for another owner's tender | `src/api/routes/integrations.py`, `tests/integration/test_integrations_api.py` |
| YAS-005 | Minor | Fixed | Multipart uploads were buffered in full before the size check | `src/api/uploads.py`, `src/api/routes/tenders.py`, `src/api/routes/master_data.py`, `src/api/routes/private_purchases.py`, `tests/unit/test_upload_limits.py` |
| YAS-006 | Minor | Open (product decision) | Client-supplied `owner` can influence the four-eyes check for an unpersisted offer | `src/api/routes/approvals.py`, `src/api/schemas.py`, `src/models/schemas.py` |

### YAS-001 — Staging host mismatch (Major, fixed)

**Root cause.** The staging edge, CORS allow-list, smoke-test default and deploy
workflow all referenced the old `staging.yasmina.bayerclean.net` name while the
target is `staging.yasmina.oneeuro.net`. A deployment would have requested a
certificate for, and smoke-tested, the wrong host.

**Fix.** Replaced the host in `Caddyfile.staging`, `deploy/staging.env.example`,
`scripts/smoke_test.sh`, `.github/workflows/deploy-staging.yml`, `README.md` and
`AGENTS.md`.

**Verification.** No deployment/configuration reference to
`staging.yasmina.bayerclean.net` remains (only this report and unrelated legacy
invoice-test e-mail fixtures); `caddy validate --adapter caddyfile` reports a valid
configuration for both Caddyfiles.

### YAS-002 — SSRF in document discovery (Major, fixed)

**Root cause.** `PortalDocumentFetcher` follows links found in third-party portal
HTML (including external buyer document pages) through `BaseScraper`, which only
checked the URL scheme and relied on `robots.txt`. A link could target `localhost`,
an RFC1918 address or a hostname resolving to one. The private-sector source guard
rejected literal private hosts but not DNS answers, and redirect hops were not
examined.

**Fix.**
- Added `is_public_host()` / `assert_public_url()` to `src/scrapers/base_scraper.py`.
  The async guard resolves **every** A/AAAA answer and rejects any loopback,
  link-local, private, reserved, multicast or unspecified address.
- Added `BaseScraper(public_only=True)`, which validates the requested URL before
  each request and validates every redirect hop in `response.history` before the
  response is returned or archived.
- `PortalDocumentFetcher` now creates its on-demand scraper with
  `public_only=True`; `WebPrivateDiscoverySource` uses the same shared guard for
  its initial and final URLs.
- Added a regression test proving a private DNS answer is rejected **before** the
  HTTP transport is called.

**Residual risk.** `httpx` follows redirects internally, so a redirect request can
still be sent before the post-response history check; the private response content
is rejected and never ingested. A fully connection-pinned transport would be the
next hardening step if the threat model requires preventing the outbound packet
itself.

### YAS-003 — Invoice reissue blocked by an unconditional unique constraint (Major, fixed)

**Root cause.** Migration `0007` created `uq_invoices_offer_id` (unique
`invoices.offer_id`) and the ORM mirrored it. The Phase 3 code intentionally calls
`InvoiceRepository.create(..., allow_reissue=True)` after a cancellation/credit to
allocate a fresh gapless number. The second insert therefore raised
`IntegrityError`; `POST /invoices` returned `422` even though the UI/documentation
promised a reissue. The existing fake-repository API test did not exercise the
database constraint.

**Fix.**
- Migration `0037_invoice_reissue_unique` drops the unconditional constraint and
  creates the partial unique index `uq_invoices_active_offer` on `offer_id` where
  `status NOT IN ('CANCELLED', 'CREDITED')`.
- The ORM now declares the same partial unique index; `offer_id` is no longer
  `unique=True`.
- Added a live-PostgreSQL regression test that issues, cancels and reissues an
  invoice, asserting two historical rows, `INV-2099-0002`, and that
  `get_by_offer()` returns the new active invoice.

**Verification.** `tests/integration/test_invoices_db.py` passed 6/6 on a dedicated
migrated `yasmina_e2e_review_*` database; offline Alembic SQL and ORM metadata tests
also pass.

### YAS-004 — RFQ dispatch authorization gap (Major, fixed)

**Root cause.** `POST /integrations/rfq/dispatch` required `SALES` or `ADMIN` but
looked up the tender by ID without applying the owner rule used by the tender
workspace and supplier-quote routes. A pure-sales user could send supplier e-mails
using another sales user's tender.

**Fix.** Added `_ensure_tender_access()` and apply it immediately after loading the
tender. It permits admins and owners (and unassigned tenders, matching the existing
workspace rule) and returns `403` for another owner.

**Verification.** New integration test mutates the fixture tender owner to
`sales-b`, dispatches as `sales-user`, and asserts `403`, no n8n call and no
idempotency reservation side effect. Existing RFQ dispatch tests still pass.

### YAS-005 — Unbounded multipart buffering (Minor, fixed)

**Root cause.** The CSV/XLSX/tender upload routes called `await file.read()` and
only afterwards compared `len(data)` with the configured limit. An authenticated
caller could force the worker to buffer an arbitrarily large upload before the
`413`/per-file error was produced.

**Fix.** Added `src/api/uploads.py::read_upload_limited()`: reads in bounded chunks,
never buffers more than the limit plus the final one-byte probe, and raises
`UploadTooLargeError`. All three upload paths now use it, preserving the existing
per-file error format for tender documents.

**Verification.** New unit tests cover exact-limit, over-limit, empty and invalid
configuration cases; the affected route/integration tests pass.

### YAS-006 — Four-eyes owner is client-controllable for unpersisted offers (Minor, open)

**Observation.** `POST /approvals/approve` computes `effective_owner` from an
existing persisted offer, the linked tender, and then `payload.owner` /
`offer.owner` supplied in the request. For a new, unpersisted offer an approver can
therefore present a different `owner` and avoid the self-approval rejection. This
is not a remote privilege escalation (the caller already holds `APPROVER`), but it
weakens the documented four-eyes control.

**Why not changed in this pass.** The endpoint intentionally accepts externally
prepared offer payloads, and closing the gap requires a product decision: either
require a persisted offer/tender owner before signing, or introduce an explicit
server-side owner assertion. The safe recommendation is to derive the owner only
from an existing `customer_offers` row or the linked tender and reject approval
when neither exists (unless `ALLOW_SELF_APPROVAL` is enabled).

## Verification gates

| Gate | Result |
|---|---|
| `python -m ruff check .` | Pass |
| `python -m ruff format --check .` | Pass (`528 files already formatted`) |
| `python -m mypy src` | Pass (`159 source files`) |
| `python -m pytest -q` | Pass (968 passed, 74 skipped) |
| `python -m bandit -r src -c pyproject.toml -ll` | Pass (no medium/high findings) |
| Invoice PostgreSQL regression | Pass (6/6, dedicated test database) |
| `npm run lint` (frontend) | Pass (0 warnings, 0 errors) |
| `npm run build` (frontend) | Pass |
| Playwright E2E | 47 passed, 1 skipped locally; the skipped RFQ pending-TTL case requires `N8N_DISPATCH_PENDING_TTL_SECONDS <= 10` in the Playwright process (CI sets `2`) |

The local E2E run executed 48 tests and reported 47 passes; `rfq-pending.spec.ts`
was skipped because the Playwright process did not inherit the API's TTL override.
CI exports `N8N_DISPATCH_PENDING_TTL_SECONDS=2` to the whole job (see
`.github/workflows/ci.yml`), so the clean-database CI gate exercises that case. The
skipped case is unrelated to the changed code paths.
| `caddy validate` (both Caddyfiles) | Pass |

## Files changed

- Deployment/staging: `Caddyfile.staging`, `deploy/staging.env.example`,
  `scripts/smoke_test.sh`, `.github/workflows/deploy-staging.yml`, `README.md`,
  `AGENTS.md`.
- SSRF hardening: `src/scrapers/base_scraper.py`,
  `src/services/portal_fetcher.py`, `src/services/private_procurement.py`,
  `tests/unit/test_private_procurement.py`.
- Invoice reissue: `alembic/versions/0037_invoice_reissue_unique.py`,
  `src/models/orm.py`, `tests/integration/test_invoices_db.py`,
  `tests/unit/test_orm_metadata.py`, `tests/unit/test_migration_sql.py`.
- RFQ authorization: `src/api/routes/integrations.py`,
  `tests/integration/test_integrations_api.py`.
- Bounded uploads: `src/api/uploads.py`, `src/api/routes/tenders.py`,
  `src/api/routes/master_data.py`, `src/api/routes/private_purchases.py`,
  `tests/unit/test_upload_limits.py`.
