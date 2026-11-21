# Supplier directory reset and curated seed

This runbook replaces **only** supplier master data. The reset does not delete
tenders, users, customers, worker runs or existing audit entries.

## Protected baseline

Record these counts before the reset and compare them afterwards:

```text
tenders        52
users           5
customers       2
worker_runs    37
audit_logs     increasing only
```

The supplier reset deletes supplier contacts (FK cascade), supplier quotes,
purchase orders and supplier invoices that reference the old supplier rows.
Customer-offer lines that reference a deleted supplier quote have their
`supplier_quote_line_id` set to null by the FK. They are not deleted.

## 1. Preview

```bash
python scripts/reset_suppliers.py --dry-run --json
```

Review `before.suppliers`, `before.supplier_quotes`,
`before.purchase_orders`, `before.supplier_invoices`, and the protected counts.

## 2. Reset suppliers transactionally

```bash
python scripts/reset_suppliers.py --yes --json
```

The script performs the dependent deletes and appends a hash-chained
`SYSTEM_MIGRATION` audit entry with action `reset_supplier_directory` in the
same transaction. It never issues `DELETE` against tenders, users, customers,
worker runs or audit logs.

## 3. Load the curated 40 suppliers

```bash
python scripts/seed_tissue_suppliers.py --json
```

Expected result:

```text
total       40
active      39
inactive     1  WEPA Poland Office (Rzeszów)
contacts    40
```

The script refuses to run if any supplier already exists.

## 4. Verify

```bash
python scripts/seed_tissue_suppliers.py --dry-run --json
docker exec yasmina-postgres psql -U yasmina -d yasmina \
  -c "SELECT count(*) AS suppliers, count(*) FILTER (WHERE is_active) AS active FROM suppliers;" \
  -c "SELECT count(*) AS tenders FROM tenders;"
```

Expected:

```text
suppliers = 40
active    = 39
tenders   = 52
```

The API must also return exactly 40 rows:

```bash
curl -H "Authorization: Bearer $TOKEN" \
  "http://127.0.0.1:8000/api/v1/suppliers?limit=200"
```

## Test isolation

Run backend integration tests against a scratch database:

```bash
export DATABASE_URL="postgresql+asyncpg://yasmina:yasmina@127.0.0.1:5432/yasmina_integration_test"
export YASMINA_TEST_DATABASE_URL="$DATABASE_URL"
python -m alembic upgrade head
python -m pytest -q tests/integration
```

Run Playwright E2E against a separate scratch database and API instance. Point
the API at `yasmina_e2e_test`, seed `scripts/seed_e2e.py`, and run the suite
before restoring the primary API. Never run the E2E fixture seed against the
primary database.

## Restart

The API runs the new supplier-profile schema and seed after migration:

```bash
python -m alembic upgrade head
# restart the local API process
```
