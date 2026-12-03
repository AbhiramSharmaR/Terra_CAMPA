# Plot inputs

Each folder under `plots/` is one audit plot and is tracked in Git. Keep these
files small: a `plot.json` and a boundary file (GeoJSON, KML/KMZ or shapefile).
Do not put imagery here; imagery belongs under the git-ignored `data/` tree.

The `_example` folder is a synthetic 200 m x 200 m square near Bengaluru. It is
only a pipeline smoke test and has no real planting.

## Add a real plot

1. Draw the plot boundary in a GIS tool, Google Earth or a field mapping app.
   Use a single polygon with no self-intersections. Multi-part polygons are
   accepted and unioned, but a single clean polygon is easier to audit.
2. Save it as GeoJSON (preferred), KML/KMZ, or a shapefile with a `.prj`.
   GeoJSON is assumed to be EPSG:4326 unless it has a legacy `crs` member.
3. Create `plots/<plot_id>/plot.json` with a `plot_id` matching
   `^[a-z0-9][a-z0-9_-]{2,63}$`:

```json
{
  "schema_version": "1.0",
  "plot_id": "kolar_demo_01",
  "name": "Kolar demonstration plot",
  "boundary": {"path": "boundary.geojson"},
  "plantation_start_date": "2021-07-15",
  "audit_end_date": "2025-04-30",
  "reported_area_ha": 4.2,
  "synthetic": false,
  "source_note": "Revenue record RTC-2021-014 and GPS survey 2021-07-10",
  "expected_verdict": null,
  "metadata": {"district": "Kolar", "surveyor": "..."}
}
```

`boundary.path` is relative to the `plot.json` folder. Alternatively, put an
inline GeoJSON `Polygon` or `MultiPolygon` under `boundary.geometry`.

4. Record where the planting date and boundary came from in `source_note`.
   This is required evidence for an audit; an empty note on a non-synthetic
   plot produces a warning.
5. Validate before acquiring anything:

```powershell
python -m src.audit.prepare --plot plots/kolar_demo_01/plot.json --validate-only
python -m src.audit.prepare --plot plots/kolar_demo_01/plot.json --dry-run
```

6. Run the real acquisition when the plan looks correct:

```powershell
python -m src.audit.prepare --plot plots/kolar_demo_01/plot.json
```

The first run downloads and caches the requested sources under
`data/audit/kolar_demo_01/`. Re-running reuses successful sources; use
`--overwrite` to force a rerun.

## Rules of thumb

* Use a boundary that follows the legal plot, not the imagery footprint.
* If the computed area differs from the recorded area by more than 10 percent,
  the boundary report warns; check the CRS and the survey before proceeding.
* A plot smaller than about 20 Sentinel-2 pixels is flagged. Pixel statistics
  are marked unsupported and the mask uses `all_touched=True`; treat those
  results as weaker evidence.
* `reported_area_ha` is optional, but recording it makes area discrepancies
  visible in the audit trail.
* Do not edit generated files under `data/`; they are reproducible from
  `plots/` and the configuration.
