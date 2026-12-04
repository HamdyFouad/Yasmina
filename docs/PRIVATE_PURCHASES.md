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

## API

- `GET /api/v1/private-purchases` — filters: `record_type` (`all`, `buyer`,
  `private_rfp`, `private_supplier`, `corporate_buyer_portal`), `bundesland`,
  `status`, `search`, `cpv_categories`, `cpv_codes`, `select_all`, sorting and
  pagination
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
