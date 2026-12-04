# Procurement source registry

`config/sources.yaml` is the operator-facing inventory of the 101 audited public
and commercial procurement sources. `config/portals.yaml` remains the executable
portal catalogue; `src/scrapers/source_registry.py` merges both and selects what a
scrape run should query.

## Audit snapshot (generated from the registry)

| Status | Count | Meaning |
| --- | ---: | --- |
| `active` | 10 | Verified adapter target, runs in the default scrape. |
| `family_compatible` | 44 | Same platform family as a verified adapter; pilot explicitly before enabling. |
| `needs_audit` | 9 | Reachable but the notice/detail shape still needs review. |
| `known_disabled` | 1 | Deliberately parked; keep for tracking. |
| `requires_auth` | 14 | Login/CAPTCHA/tenant account needed; no automated run. |
| `blocked` | 2 | Anti-bot or aggregator response blocks scraping. |
| `unreachable` | 17 | DNS/TLS/HTTP failure at audit time. |
| `unsupported` | 4 | No executable scraper adapter. |

Adapters: 43 `standard`, 31 `netserver`, 14 `cosinex`, 7 `rib`,
2 `xvergabe`, 4 `unsupported` (97 runnable). Countries: 94 DE, 3 AT, 2 CH, 2 EU.

Default active sources: NRW, Hamburg, Bund (Öffentliche Vergabe), Sachsen, TED,
Bremen, Baden-Württemberg, Mecklenburg-Vorpommern, Niedersachsen and Saarland.

Special cases:

* `procurement cooperation.berlin` keeps the original label but points to
  `https://vergabekooperation.berlin` (status `family_compatible`, netserver).
* `auftragsboerse.de` redirects to `https://vergabe.vmstart.de` (netserver).
* `vergabe.saarland.de` returned 403 on the bare root during the audit but is
  active through the existing verified `saarland` target.

Run the audit offline (fast, no network) or with live probes:

```sh
python scripts/audit_sources.py
python scripts/audit_sources.py --json --output var/source-audit.json
python scripts/audit_sources.py --probe --status active --timeout 15 --concurrency 10
python scripts/audit_sources.py --strict
```

`--strict` exits 1 when consistency issues or probe failures are present. Live
probes are read-only and never write scraper state.

## Selection semantics

```sh
# Default: active source registry + enabled portal catalogue
python -m src.worker scrape --portal all

# One registered source by index, id or domain
python -m src.worker scrape --source 33
python -m src.worker scrape --source evergabe-nrw-de --source-domain evergabe.nrw.de

# Pilot discovered/family-compatible sources
python -m src.worker scrape --source-group state --include-unverified

# Scheduled runs accept the same filters
python -m src.worker schedule --portal all --source-group federal
```

* Only `active` sources run by default; `--include-unverified` additionally
  pilots `family_compatible`, `needs_audit` and `known_disabled` sources.
* `requires_auth`, `blocked`, `unreachable` and statuses without a verified run
  path stay in the registry but are skipped with a reason in the run report.
* Explicit `--source`/`--source-domain` filters also require the source status to
  be active (or `--include-unverified`) — naming a source is not a bypass.
* A portal (`--portal <id>`) can still narrow a merged run to one target.
* Every portal keeps its own advisory/domain lock, error isolation and rate
  limiting, so one failing source does not stop the run.
* `source_run_report` / the CLI summary report selected, not-selected, queried,
  succeeded, with-tenders, errors, locked and skipped counts.

## API and UI

* `GET /api/v1/ops/sources` (admin) returns the registry summary plus sources,
  filterable by `status`, `group`, `q` and `enabled`.
* `POST /api/v1/ops/worker-runs/scrape` accepts `source_ids`, `source_domains`,
  `source_groups`, `include_unverified` and CPV filters alongside `portal` and
  `max_pages`; the durable worker command stores them in `details`.
* `/ops/workers` renders the registry card (counts, searchable table, status and
  group filters) and the manual scrape dialog exposes source-group and
  include-unverified controls.

## Adding or reclassifying a source

1. Edit the matching entry in `config/sources.yaml` (keep `index` and `id`
   stable; URLs/domains define identity).
2. Add or update the executable target in `config/portals.yaml` only when a
   scraper actually works.
3. Run `python scripts/audit_sources.py --strict` (add `--probe` when network
   access is available) and the unit tests in `tests/unit/test_source_registry.py`.
