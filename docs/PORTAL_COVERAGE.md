# Tender-source coverage

Last live audit: **2026-11-20** (Europe/Berlin).

Run the audit yourself:

```bash
python scripts/audit_portals.py
python scripts/audit_portals.py --fail-on-zero
python scripts/audit_portals.py --all --output var/all-portals.json
```

`config/portals.yaml` contains the verified nationwide sources. Old city,
university, ministry and commercial research targets are in
`config/portals.legacy.yaml`; they are **not loaded** and are not counted as
coverage.

## Final coverage decisions (2026-11-20)

These decisions close the 16-state coverage review. They are recorded so that a
later zero-match audit does not reopen settled questions:

1. **Sachsen-Anhalt — deferred, not browser-automated.** The portal needs a
   session-bound browser UI. We deliberately keep the backend HTTP-only and do
   **not** add Python Playwright/Chromium. The target stays disabled with status
   `browser_required_deferred`.
2. **Hessen and Brandenburg — disabled, robots respected.** Their `robots.txt`
   rules exclude the relevant search paths. We keep them disabled and do not
   bypass the restriction. Both carry status `robots_restricted`.
3. **Bund/TED indirect coverage is accepted.** Hessen, Brandenburg and
   Sachsen-Anhalt count as covered where their notices are syndicated through
   the federal Bekanntmachungsservice or TED. This is indirect, not direct,
   coverage and is labelled `indirect_bund_ted` in the catalogue.
4. **The eight enabled zero-match states stay enabled.** Bayern, Berlin,
   Baden-Württemberg, Mecklenburg-Vorpommern, Rheinland-Pfalz, Saarland,
   Sachsen and Schleswig-Holstein parse correctly. Their current zero result is
   temporal and expected, so all eight remain enabled and are re-checked by the
   audit.

Net result: **13 of 16 states have a direct adapter enabled**; the other three
are disabled by decision and covered indirectly through Bund/TED where
syndicated.

## Enabled sources with current matches

| Source | Adapter | Current matches |
|---|---|---:|
| Bund | Bekanntmachungsservice JSON API | 8 |
| TED | TED v3 JSON API, German supply notices | 40 |
| Bremen | Vergabe@Net `NetServer` | 1 |
| Hamburg | public supplier-portal JSON API | 1 |
| Thuringia | Liferay eVergabe publication table | 1 |
| NRW | Cosinex CPV table | 2 |
| Niedersachsen | Cosinex CPV table | 1 |

## Enabled, reachable, currently zero matches

These sources parse correctly but had no notice matching the product filter at
the audit time. Per final decision 4 they stay enabled; a zero here is a
temporal signal, not a coverage gap:

- Bayern — RIB publication iframe plus keyword search
- Berlin — official announcements RSS feed
- Baden-Württemberg — Vergabe@Net `NetServer` keyword search
- Mecklenburg-Vorpommern — Vergabe@Net `NetServer` keyword search
- Rheinland-Pfalz — Cosinex CPV table
- Saarland — Vergabe@Net `NetServer` keyword search
- Sachsen — Vergabe@Net `NetServer` keyword search
- Schleswig-Holstein — TYPO3 `NcEvergabe` search form

## Not enabled

| Source | Status | Coverage | Reason |
|---|---|---|---|
| Hessen | `robots_restricted` | `indirect_bund_ted` | `robots.txt` disallows the `/NetServer/PublicationSearchControllerServlet` search endpoint |
| Brandenburg | `robots_restricted` | `indirect_bund_ted` | `robots.txt` disallows the whole procurement portal |
| Sachsen-Anhalt | `browser_required_deferred` | `indirect_bund_ted` | results are rendered by a session-bound browser UI; a plain HTTP adapter is not sufficient |

These are settled decisions, not open work items. Hessen and Brandenburg remain
disabled because bypassing `robots.txt` is not acceptable. Sachsen-Anhalt
remains disabled because adding Python Playwright/Chromium would contradict the
HTTP-only backend decision. Notices from all three are still covered indirectly
when they are published through the federal Bekanntmachungsservice or TED.

## Product filter

CPV families:

```text
3376, 3377             hygiene paper
3981, 3982, 3983       cleaning and polishing products
1952                   plastic products
1964                   refuse sacks and bags
184243, 331414         disposable and surgical gloves
392243                 household cleaning brushes, buckets and bins
395258                 cleaning cloths
```

German national portals often omit CPV codes. The keyword fallback covers terms
such as `Reinigungsmittel`, `Hygienepapier`, `Handschuhe`, `Müllsäcke`,
`Desinfektionsmittel`, `Seife`, `Waschmittel` and `Verbrauchsmaterial`. The
matched terms are persisted in `tender.metadata.matched_keywords`.

## Known limits

- A zero-current-match source is retained because it can produce matches on a
  later day; the audit records that status instead of silently hiding it.
- Robots-restricted portals are not bypassed.
- Direct state coverage is 13/16. The three remaining states are covered
  indirectly only where Bund/TED syndicates their notices.
- A plain `python scripts/audit_portals.py` run exits `0` with the current eight
  temporal zero-match sources. `--fail-on-zero` is an optional stricter gate and
  will exit `1` until those sources produce a match; it is not the default pass
  criterion.
