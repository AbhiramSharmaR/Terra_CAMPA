# GeoCAM — Demo Runbook

For the presenter. Everything here uses real CAMPA sites, prepared caches and
the protected audit pipeline. Read **What NOT to claim** before you start.

---

## 1. The night before

1. **Onboard the three sites** (see `data/campa_sites/ONBOARDING.md`):
   ```bat
   backend\.venv\Scripts\python.exe scripts\geocam\onboard.py init --site-id <SITE> --boundary <site.kml> --record <record.json>
   ```
2. **Prepare each cache while you still have internet** — run the printed
   pipeline commands (they target `data/audit/campa_<SITE>/`):
   ```bat
   C:\Users\Abhiram\miniforge3\envs\geospectra-app\python.exe -m src.audit.prepare --plot data\campa_sites\<SITE>\plot.json --out-root data\audit
   ```
3. **Finalize** each site and check the readiness grade:
   ```bat
   backend\.venv\Scripts\python.exe scripts\geocam\onboard.py finalize <SITE>
   ```
   Aim for three **A** sites.
4. **Rehearse offline.** Switch off Wi-Fi, then:
   ```bat
   python scripts\geocam\tasks.py rehearse
   ```
   This runs a live run per site over the prepared caches with all network
   blocked, generates the reports, verifies provenance and drives the UI. It
   writes `geocam_cache/rehearsal/latest.json`.
5. **Designate a fallback** per site:
   ```bat
   python scripts\geocam\tasks.py fallback --site <SITE>
   ```
6. **Check preflight** (see §2). Leave Wi-Fi off for the demo if you can; the
   prepared caches need no network.

---

## 2. Demo morning

```bat
python scripts\geocam\tasks.py demo
```

This builds the frontend, serves it from FastAPI on
`http://127.0.0.1:8000`, opens the browser at `/preflight`, and prints the
walkthrough.

Confirm the preflight banner says **Ready for demo** (every item green). If any
item is amber/red, read its reason and run the fix command shown.

---

## 3. Judge walkthrough (step by step, with what to say)

| Step | Screen | Say |
|------|--------|-----|
| 1 | **Preflight** | “Everything the demo depends on is checked live: the interpreter, the prepared caches, disk, the PDF renderer, previews and the last offline rehearsal.” |
| 2 | **Overview** | “These are three real registered CAMPA sites. Their boundaries come from the official records; the satellite cache was prepared in advance.” |
| 3 | **Site profile** | “This is the official record — identity, work type, reported area, dates, progress. Missing fields are labelled, not invented.” |
| 4 | **Run Monitoring Analysis** | “We create a new, isolated run and run the audit pipeline over the prepared cache. No live downloads.” |
| 5 | **Live run** | “These stages are the pipeline's own stages. We never show invented percentages — only real output.” |
| 6 | **Workspace** | “True colour, false colour, NDVI and change layers from this run. The trajectory shows missing seasons as gaps. Administrative progress is kept separate from the satellite evidence.” |
| 7 | **Assessment** | “The assessment language is fixed by the blueprint. The raw pipeline code and headline live only in the technical drawer.” |
| 8 | **Reports** | “Generate the pipeline's own report and the GeoCAM Monitoring Assessment. Both are built from this run's artifacts; the assessment is presentation only.” |
| 9 | **Data & Provenance** | “Every node is a hash. ‘Verify now’ runs the pipeline's own verification live; nodes light up only as real results return. Tamper-evident, not a claim of certification.” |

### Likely judge questions

- **“Is this a live download?”** No. The imagery cache was prepared earlier; the
  run is a live analysis over prepared, traceable data. The preflight shows the
  last offline rehearsal passed.
- **“Does this prove planting happened?”** No. It shows satellite-observable
  vegetation condition and flags areas for field review. It does not count
  saplings or certify completion.
- **“What are the red areas?”** Candidate change areas for review. They are not
  confirmed outcomes and there is no legal finding.
- **“How do you know the numbers are reproducible?”** Every run records its
  inputs, config, cache key, environment and code commit; the bundle and reports
  carry hashes and are verified live.
- **“Where does the assessment wording come from?”** Blueprint section 4.3, with
  the approved verdict mapping. Administrative status and satellite evidence are
  separate tracks.
- **“What if a run fails on stage?”** Use the fallback: a clearly labelled replay
  of the last verified run. It is never presented as fresh.

---

## 4. Fallback procedure

If a live run fails:

1. The live screen offers **“Open replay of verified run {id}”**.
2. Clicking it opens a replay: a persistent **REPLAY — not a fresh run · source
   run {id}** banner appears on every screen and in the report pages.
3. Replay serves the source run's artifacts read-only; nothing is copied, and
   the source run is untouched.

To (re)designate the fallback:
```bat
python scripts\geocam\tasks.py fallback --site <SITE>
```
Replay is only allowed from a completed, verified run.

---

## 5. What NOT to claim

From blueprint section 1 — do not say or imply:

- that satellite imagery **proves** saplings were planted, their count, species,
  survival percentage or official completion;
- that an NDVI increase equals plantation **success** or causal impact;
- that a satellite result is a legal finding, fraud finding or official CAMPA
  audit;
- any **confidence** value, change polygon, class prediction, site record or
  missing observation that the pipeline did not produce;
- that ESA WorldCover is a GeoSpectra model prediction — it is an **external
  reference**.

Keep administrative status (from records) separate from satellite evidence (from
imagery). Always describe results as supporting **field verification**.
