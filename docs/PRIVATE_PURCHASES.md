# Private Purchases

`/private-purchases` discovers private-sector B2B opportunities without mixing
them into public tenders or award notices.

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

## API

- `GET /api/v1/private-purchases` — filters: `record_type` (`all`, `buyer`,
  `private_rfp`, `private_supplier`, `corporate_buyer_portal`), `bundesland`,
  `status`, `search`, `cpv_categories`, `cpv_codes`, `select_all`, sorting and
  pagination
- `POST /api/v1/private-purchases/import` — multipart `.csv` upload (admin/sales)
  returning the import summary; never deletes existing rows
- `POST /api/v1/private-purchases/discover` — CPV selection, record type,
  Bundesland, keyword and `max_results`
- `GET /api/v1/private-purchases/{id}`
- `PATCH /api/v1/private-purchases/{id}` — workflow status
- `POST /api/v1/private-purchases/{id}/promote-customer`
- `POST /api/v1/private-purchases/{id}/promote-supplier`
- `POST|PUT /api/v1/private-purchases/{id}/draft-outreach` — draft-only German
  or bilingual e-mail; optional Zoho Drafts save, never auto-send
- `GET /api/v1/private-purchases/export?format=xlsx|pdf` — full filtered
  dataset through the shared safe export pipeline (`SYSTEM_EXPORT_GENERATED`)

Worker: `python -m src.worker private-discover [--cpv-category …]
[--record-type …] [--bundesland …] [--keyword …] [--max-results N] [--json]`.

## Dashboard

The Sales navigation includes **Private Purchases**. The page reuses the
hierarchical CPV filter (`Select All`, category/code selection, URL state),
offers type/Bundesland/status/keyword filters, KPI cards, full-dataset Excel/PDF
exports, a result table, a detail drawer and an editable draft drawer with
**Save Draft** and **Save to Zoho Drafts** actions.

**Import CSV** in the page header opens a dialog with a file picker, the
expected column reference and, after upload, an import summary (imported,
updated, skipped, stored) plus the collapsible list of row issues. The table and
KPIs refresh automatically; the dialog also offers *Import another file*.

Both the search filter and the CPV filter compare the eight-digit CPV base, so
stored codes with a check digit (`19640000-4`) match a category or exact-code
selection, and JSONB columns are cast to text for keyword search.
