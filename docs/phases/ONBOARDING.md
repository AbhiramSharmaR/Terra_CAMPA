# Onboarding a real CAMPA site (GeoCAM)

This guide walks through adding a genuine CAMPA compensatory-afforestation site
to GeoCAM, following blueprint section 3.3. You do this **before** the demo,
while you are online. GeoCAM never downloads imagery for you and never invents a
site record.

> GeoCAM shows satellite evidence and prioritises field verification. It does
> **not** certify planting completion or decide legal status.

> **Where this guide lives.** The working copy is
> `data/campa_sites/ONBOARDING.md`. Because `data/` is git-ignored, this tracked
> copy under `docs/phases/` is the one that survives a commit. Keep the two in
> step.

---

## 0. What you need from e-Green Watch

1. Open <https://egreenwatch.nic.in/>.
2. Go to **Registered Sites** for Conditional (Compensatory Afforestation)
   plantations, and/or the plantation-work and GIS polygon views.
3. Filter to your state (Karnataka is preferred for a coherent demo) and open a
   candidate record.
4. Capture the official identifiers and activity details: official
   site/work ID, work type, FCA project link, activity year, reported area,
   plantation date and division/range/district.
5. **Download the site KML/KMZ** and keep the original file unchanged, with its
   source URL and the date you retrieved it.
6. Download or note any progress reports, plantation journal, photographs and
   inspection reports you can access. Keep their URLs and dates.
7. (Optional but recommended) Load the boundary in QGIS and check the CRS,
   geometry and area before onboarding.

If a field is not published, leave it **null**. Do not fill it from another
source.

---

## 1. Fill in `record.json`

Copy this template and replace the values. Every field is optional (null is
allowed); add a `sources` entry for each field you filled so the evidence
register records where it came from.

```json
{
  "site_name": "Exact portal wording",
  "state": "Karnataka",
  "district": "…",
  "division": "…",
  "range": "…",
  "work_type": "Compensatory Afforestation",
  "fca_project_id": null,
  "activity_type": "CA",
  "reported_work_year": "2021-22",
  "plantation_date": "2021-07-15",
  "reported_area_ha": 12.5,
  "reported_area_source_value": "12.50 ha (portal)",
  "source_url": "https://egreenwatch.nic.in/…",
  "retrieved_date": "2026-12-01",
  "progress_status": { "status": "work registered", "date": "2021-06-01", "source_url": "…" },
  "supporting_documents": [
    { "title": "Plantation journal", "url": "…", "retrieved_date": "2026-12-01", "document_type": "journal" }
  ],
  "satellite_period": { "start": "2019-01-01", "end": "2025-04-30" },
  "limitations": [],
  "sources": {
    "reported_area_ha": { "source_url": "…", "retrieved_date": "2026-12-01" }
  }
}
```

`plantation_date` must be the exact planting date. If you only have a year, use
a date at the start of that work year and note it in `limitations` — never
substitute the registration date.

---

## 2. Onboard the site (Windows)

From the repository root:

```bat
backend\.venv\Scripts\python.exe scripts\geocam\onboard.py init ^
  --site-id KARNATAKA-EXAMPLE ^
  --boundary C:\path\to\download\site.kml ^
  --record C:\path\to\record.json ^
  --sites-dir data\campa_sites --audit-root data\audit
```

What it does:

* Refuses the site if a site folder or plot folder already exists.
* Copies your KML/KMZ **unchanged** into
  `data/campa_sites/{site_id}/boundary/` and records its SHA-256.
* Writes a derived `boundary.geojson` and validates the geometry, computing the
  mapped area in a projected CRS and comparing it with the reported area.
* Writes `site.json`, a draft `config.yaml` and a draft `plot.json`.
* **Prints** (never runs) the pipeline commands that prepare the site cache.

If you omit `--record`, it asks for each field interactively. The wrapper above
is the same CLI as `python -m geocam_api.onboard` (run that form from the
`backend` folder, or with `PYTHONPATH=backend`).

---

## 3. Prepare the cache while online

Run the printed commands yourself, from the repository root. They target a new
plot folder `data/audit/campa_{site_id}/` and use the dates from your record.
For example:

```bat
python -m src.audit.prepare --plot data\campa_sites\KARNATAKA-EXAMPLE\plot.json --out-root data\audit
python -m src.audit.build_series --phase 4 --plot data\campa_sites\KARNATAKA-EXAMPLE\plot.json --out-root data\audit
```

Use the pipeline interpreter that has the audit dependencies (the same one you
set as `GEOCAM_PIPELINE_PYTHON`), for example:

```bat
C:\Users\Abhiram\miniforge3\envs\geospectra-app\python.exe -m src.audit.prepare --plot data\campa_sites\KARNATAKA-EXAMPLE\plot.json --out-root data\audit
```

This step needs the internet. It is expected to take a while.

---

## 4. Finalize

```bat
backend\.venv\Scripts\python.exe scripts\geocam\onboard.py finalize KARNATAKA-EXAMPLE --sites-dir data\campa_sites --audit-root data\audit
```

It will:

* Verify the prepared cache with the pipeline's own `inspect_cache`.
* Write `cache_manifest.json`.
* Fill the config's pipeline block (including the expected cache key).
* Compute the readiness grade **A / B / C** and print what is missing.

---

## 5. Reading the readiness grade

| Grade | Meaning | What to do |
|-------|---------|------------|
| **A** | Demonstration-ready: official record + polygon + activity date + at least two complete post-activity seasons + useful pre-activity observations + a supporting administrative record. | Use it on stage. |
| **B** | Limited evidence: record and polygon exist, but the date, progress documents or satellite coverage are incomplete. | Use it, but present it as limited evidence. |
| **C** | Not ready: no verifiable identity, no usable boundary, an ambiguous date or inadequate imagery. | Fix the record/cache or pick another site. |

Aim for **three** grade-A sites. Re-run `finalize` after any change to the
cache.

> The grade is a registry-level readiness check. The pipeline's own evidence
> gates still decide each run's assessment.
