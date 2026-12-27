# Verdict regression fixtures

These fixtures let `tests/test_verdict_regression.py` rerun the offline audit
analysis on temporary copies of the synthetic `example` plot and the seven
injected demo plots (`inj-*`) without depending on the git-ignored `data/`
tree.

They are **trimmed copies**, created from the full on-disk plots that existed
when the fixtures were captured:

- `base_cache/<cache_key>/` — the shared cache files (`grid.json`,
  `plot_mask.tif`, WorldCover, Hansen, rainfall) and five original
  Sentinel-2 scenes: two baseline scenes (2022-02-22, 2022-04-03) plus the
  three post-planting base scenes used by the plots (2023-01-03,
  2023-03-14, 2023-04-03).
- `plots/<plot_id>/` — per-plot `plot.json`, boundary files, a trimmed
  `acquisition_manifest.json`, a 3-scene `s2_index.json`, optional
  `injection_truth.json`, and for injected plots a small
  `deltas/<scene>.tif.delta.npz` holding the exact `int32` pixel difference
  between the injected scene and its base scene.
- `expected.json` — the verdict `state`, `confidence` and `reasons` captured
  from the full on-disk plots' `audit_result.json`, together with metadata
  describing which scenes each trimmed fixture keeps.

The test copies the base cache into `tmp_path`, overlays the per-plot files,
applies any pixel deltas, and runs `python -m src.audit.run_audit` in process.
Sentinel-1 is omitted (manifest status `skipped`); it does not affect the
saved verdict fields because the verdict is decided by the data-sufficiency
gate on complete post-planting seasons.  Total tracked size is about 7 MB.
