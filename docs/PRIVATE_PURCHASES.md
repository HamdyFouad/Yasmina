# Private Sector

The **Private Sector** workspace (`/private-sector`, with `/private-purchases`
kept as a backwards-compatible alias) discovers private-sector B2B
opportunities — custom portal/RFQ/supplier URLs and CPV-driven discovery —
without mixing them into public tenders or award notices.

## Data model

`private_opportunities` (migration `0030_private_purchases`) stores:

- `record_type`: `private_rfp`, `private_supplier`, `corporate_buyer_portal`
- source URL/domain/label with a unique normalized `source_url`
- company identity, type, address and public contact details
- CPV categories/codes and matched keywords
- deadline, estimated volume and currency
- workflow `status`, linked supplier/customer IDs and draft-only outreach JSON
- extraction metadata and `discovered_at`

The unique `source_url` plus company/domain canonicalization means repeated
discovery and filter changes update descriptive fields and never delete prior
records or reset `status`, customer/supplier links or saved drafts.

## CPV-driven discovery

`PrivateProcurementService.queries()` translates the shared 7-category / 49-code
CPV selection into German/English B2B queries:

- buyer queries: `Ausschreibung`, `Lieferantenportal`, `Bedarfsanfrage`,
  `Einkauf`, `RFP`, `Procurement`
- supplier queries: `Großhandel`, `Hersteller`, `B2B Lieferant`, `Wholesaler`,
  `Manufacturer`
- selected category keywords (`Müllsäcke`, `Stretchfolie`, `Klebeband`,
  `Planen`, `Schutzausrüstung`, `Reinigungsmittel`, `Hygienepapier`, …)
- optional Bundesland and custom keyword
- public-sector domains are excluded and results are filtered again by host

`WebPrivateDiscoverySource` uses the robots-aware `BaseScraper` (per-host
spacing, robots.txt, bounded retries). `PRIVATE_DISCOVERY_SEARCH_URL` can point
at a licensed/self-hosted search API; the HTML default is suitable for local
use but public search engines may return anti-bot challenges. When that happens
the run reports a precise error by query and the other queries continue.

Discovery extraction reads public page metadata, visible contact details,
postal code/city (resolving Bundesland), public CPV codes, deadlines and volume.
Private-sector pages are isolated per result; one failed fetch does not stop the
run.

## CSV import & seed dataset

The committed dataset `data/private_purchases_seed.csv` holds 199 private-sector
entries (34 private RFPs/B2B marketplaces, 65 corporate buyer portals and 100
private suppliers) spread across all 7 CPV categories. Load or refresh it with:

```bash
python scripts/seed_private_purchases.py --dry-run --json   # validate + count only
python scripts/seed_private_purchases.py                    # upsert into the database
```

The script and the **Import CSV** button on `/private-purchases` share one code
path (`src/services/private_purchase_import.py` and
`PrivateProcurementService.import_csv`):

- UTF-8 with or without BOM (Windows-1252 fallback), comma/semicolon/tab
  delimited, maximum 5 MB and 1,000 data rows
- required columns `record_type`, `company_name`, `source_url`; every other
  column is optional and German header aliases (`Firma`, `Straße`, `PLZ`, …) are
  accepted
- multi-values use `;`, `,` or `|` (`waste_bags;films_packaging`)
- CPV categories are validated against the shared registry; missing codes are
  derived from the categories and missing categories from the codes
- spreadsheet formula prefixes (`=`, `+`, `-`, `@`) are neutralized while
  phone-like numbers such as `+49 7940 15-0` stay intact
- rows are upserted on the normalized `source_url` plus company/domain
  canonicalization, so a re-import updates descriptive fields and never deletes
  rows or resets `status`, customer/supplier links or saved drafts
- an invalid row is reported with its spreadsheet row number and skipped; the
  rest of the file is still imported and the response returns `imported`,
  `updated`, `skipped`, `errors`, `record_types` and `cpv_categories`

## Custom private sources

`private_sources` (migration `0031_private_sector_sources`) stores operator-added
portal/RFQ/supplier URLs: normalized unique `url`, domain, `record_type`,
CPV tags, Bundesland, notes, `enabled`, the last run `status`/`last_error`/
`last_fetched_at` and fetched/inserted/updated counters. Fetched opportunities
keep a `private_source_id` link (migration 0031 adds the FK to
`private_opportunities`), so per-source lead counts are available and deleting a
source keeps its leads (`ON DELETE SET NULL`).

`POST /api/v1/private-purchases/sources` validates the URL before storing it:

- only `http`/`https`, no embedded credentials, max. 1,000 characters
- loopback/private/link-local/reserved hosts are rejected (SSRF protection)
- public-sector procurement portals (`bund.de`, `ted.europa.eu`, configured
  exclusions) are rejected — they belong to the Tenders module
- CPV category/code tags are validated against the shared 7-category registry

Fetching (`POST /api/v1/private-purchases/sources/fetch`, the
**Run Private Discovery & Fetch** button, or
`python -m src.worker private-sources`) goes directly to the source with the
robots-aware `BaseScraper` (robots.txt, crawl-delay, per-host spacing, UA
rotation) instead of relying on a public search engine. For each source:

- the source page itself becomes an opportunity of the configured `record_type`;
  same-host links whose text/href looks like an RFQ/tender detail
  (`ausschreibung`, `rfq`, `anfrage`, `bedarf`, `procurement`, `einkauf`,
  `lieferant`, …) are followed up to `PRIVATE_SOURCE_MAX_PAGES` pages
- the operator's CPV tags and Bundesland are merged with the CPV codes, deadline,
  address/city and keywords extracted from the page
- the source label is used as the company name for pages on the source host
- failures are isolated per source and stored as `status`/`last_error`:
  `robots_denied`, `blocked` (401/403/429), `unreachable`, `error`, `partial`
  (some child pages failed) or `ok`; one blocked portal never fails the batch

Rows are upserted on the normalized URL; a later web-search/CSV refresh keeps an
existing `private_source_id`. Fetched rows never delete other rows and are not
attached to customers/suppliers automatically — promotion stays a manual action.

## API

- `GET /api/v1/private-purchases` — filters: `record_type` (`all`, `buyer`,
  `private_rfp`, `private_supplier`, `corporate_buyer_portal`), `bundesland`,
  `status`, `search`, `cpv_categories`, `cpv_codes`, `select_all`, sorting and
  pagination
- `POST /api/v1/private-purchases/import` — multipart `.csv` upload (admin/sales)
  returning the import summary; never deletes existing rows
- `POST /api/v1/private-purchases/discover` — CPV selection, record type,
  Bundesland, keyword, `max_results` and `include_sources` (default `true`, also
  fetches the enabled custom sources)
- `GET|POST /api/v1/private-purchases/sources` — list / register custom sources
- `PATCH|DELETE /api/v1/private-purchases/sources/{id}` — enable or pause a
  source / remove it while keeping its leads
- `POST /api/v1/private-purchases/sources/fetch` — fetch all or selected
  (`source_ids`) enabled sources with per-source isolation
- `GET /api/v1/private-purchases/{id}`
- `PATCH /api/v1/private-purchases/{id}` — workflow status
- `POST /api/v1/private-purchases/{id}/promote-customer`
- `POST /api/v1/private-purchases/{id}/promote-supplier`
- `POST|PUT /api/v1/private-purchases/{id}/draft-outreach` — draft-only German
  or bilingual e-mail; optional Zoho Drafts save, never auto-send
- `GET /api/v1/private-purchases/export?format=xlsx|pdf` — full filtered
  dataset through the shared safe export pipeline (`SYSTEM_EXPORT_GENERATED`)

Worker: `python -m src.worker private-discover [--cpv-category …]
[--record-type …] [--bundesland …] [--keyword …] [--max-results N]
[--no-sources] [--json]` and `python -m src.worker private-sources
[--source-id …] [--json]`.

## Dashboard

The Sales navigation includes **Private Sector** (`/private-sector`, with
`/private-purchases` kept as a backwards-compatible alias). The page reuses the
hierarchical CPV filter (`Select All`, category/code selection, URL state),
offers type/Bundesland/status/keyword filters, KPI cards (including the enabled
custom sources), full-dataset Excel/PDF exports, a result table, a detail drawer
and an editable draft drawer with **Save Draft** and **Save to Zoho Drafts**
actions.

**Add Source URL** opens a dialog with the URL/record type/label form (CPV
category chips, optional codes, Bundesland, notes) and the list of registered
sources with pause/enable, *Fetch now*, *Fetch all enabled* and *Remove*
actions. It shows each source's run status, last error and lead count.

**Import CSV** in the page header opens a dialog with a file picker, the
expected column reference and, after upload, an import summary (imported,
updated, skipped, stored) plus the collapsible list of row issues. The table and
KPIs refresh automatically; the dialog also offers *Import another file*.

Both the search filter and the CPV filter compare the eight-digit CPV base, so
stored codes with a check digit (`19640000-4`) match a category or exact-code
selection, and JSONB columns are cast to text for keyword search.
