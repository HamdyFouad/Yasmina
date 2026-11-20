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

## Enabled sources with current matches

| Source | Adapter | Current matches |
|---|---|---:|
| Bund | Bekanntmachungsservice JSON API | 8 |
| TED | TED v3 JSON API, German supply notices | 40 |
| Bremen | Vergabe@Net `NetServer` | 1 |
| Hamburg | public supplier-portal JSON API | 2 |
| Thuringia | Liferay eVergabe publication table | 1 |
| NRW | Cosinex CPV table | 2 |
| Niedersachsen | Cosinex CPV table | 1 |

## Enabled, reachable, currently zero matches

These sources parse correctly but had no notice matching the product filter at
the audit time:

- Bayern — RIB publication iframe plus keyword search
- Berlin — official announcements RSS feed
- Baden-Württemberg — Vergabe@Net `NetServer` keyword search
- Mecklenburg-Vorpommern — Vergabe@Net `NetServer` keyword search
- Rheinland-Pfalz — Cosinex CPV table
- Saarland — Vergabe@Net `NetServer` keyword search
- Sachsen — Vergabe@Net `NetServer` keyword search
- Schleswig-Holstein — TYPO3 `NcEvergabe` search form

## Not enabled

| Source | Reason |
|---|---|
| Hessen | `robots.txt` disallows the `/NetServer/PublicationSearchControllerServlet` search endpoint |
| Brandenburg | `robots.txt` disallows the whole procurement portal |
| Sachsen-Anhalt | results are rendered by a session-bound browser UI; a plain HTTP adapter is not sufficient |

Hessen, Brandenburg and Sachsen-Anhalt notices are still covered indirectly when
they are published through the federal Bekanntmachungsservice or TED.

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
- `--fail-on-zero` makes coverage regressions fail a scheduled check.
