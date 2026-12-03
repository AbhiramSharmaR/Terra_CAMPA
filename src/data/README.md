# GeoSpectra Data Acquisition

This directory contains the acquisition half of the GeoSpectra data pipeline:

| Script | Purpose |
|---|---|
| `download_data.py` | Search Microsoft Planetary Computer for Sentinel-2 L2A and ESA WorldCover, build one 12-band median composite, mask clouds with SCL, remap labels, write QA and a manifest. |
| `inspect_data.py` | Read an AOI output directory, print raster metadata/label/observation statistics, and verify that imagery, labels and observation counts share one grid. No network access. |

The scripts do not download anything during a `--dry-run` and the inspection
script never uses the network.

## Quick Start

Inspect the plan without any network request:

```powershell
python -m src.data.download_data --name blr_test `
  --bbox 77.55 12.80 77.65 12.90 `
  --start 2023-01-01 --end 2023-04-30 --label-year 2021 --dry-run
```

Run acquisition later (requires `requirements-data.txt`):

```powershell
python -m src.data.download_data --name blr_south `
  --bbox 77.45 12.70 77.75 13.00 `
  --start 2023-01-01 --end 2023-04-30 --label-year 2021
```

Inspect the result:

```powershell
python -m src.data.inspect_data data/raw/blr_south
```

## Outputs

```text
data/raw/<AOI_NAME>/
├── s2_composite.tif    # 12-band uint16 reflectance x 10000
├── worldcover_gs.tif   # uint8 GeoSpectra classes, 255 = Ignore
├── s2_nobs.tif         # uint8 valid-observation count, no nodata value
├── manifest.json       # provenance, scaling, classes, per-scene offsets
└── qa_overview.png     # RGB, class map, observation map, class bar chart
```

Every file is written to a temporary sibling and renamed only after a
successful write, so a failed run never leaves a half-written file that looks
valid. Existing AOI outputs are refused unless `--overwrite` is passed.

## Stored Reflectance Convention

`s2_composite.tif` stores surface reflectance multiplied by 10000:

```text
stored value 1000  ==  reflectance 0.10
stored value 0     ==  nodata / no valid observation
```

Reflectance is `(DN - per_scene_boa_offset) / 10000`; because the file stores
reflectance x 10000, the saved value is simply `DN - offset`, clipped to a
minimum of 1. Pixels with no valid observation are written as 0.

**Do not divide by 10000 twice.** The stored GeoTIFF is already in
reflectance-x-10000 units. A reader that converts to physical reflectance
should divide once, for example `array.astype("float32") / 10000`.

### Per-scene BOA offset

The offset is determined for each scene before compositing:

1. `raster:bands` `scale` and `offset` metadata on a reflective asset. The DN
   offset is `-offset / scale` (for example scale `0.0001`, offset `-0.1`
   gives 1000 DN).
2. If that metadata is absent or ambiguous, the processing-baseline fallback:
   `s2:processing_baseline >= 04.00` means 1000 DN, otherwise 0 DN.

Scenes are loaded one at a time, so solar-day grouping can never combine
scenes with different offsets. The manifest records the baseline, the applied
offset and how it was determined for every selected scene.

## Band Order

All 12 Sentinel-2 L2A bands are stored in TerraMind S2L2A order:

```text
B01, B02, B03, B04, B05, B06, B07, B08, B8A, B09, B11, B12
```

`B10` does not exist in L2A. Band names are written as GeoTIFF band
descriptions. Reflective bands (20 m and 60 m) are resampled to the 10 m grid
with bilinear resampling; SCL uses nearest-neighbour.

The 6-band U-Net subset is:

```text
UNET_BANDS = B02, B03, B04, B08, B11, B12
1-based indices in the 12-band file: 2, 3, 4, 8, 11, 12
```

The indices and names are recorded in `manifest.json`. Select the subset by
band name or by these documented indices; do not re-download imagery to make a
6-band dataset.

## Cloud Masking

Only SCL classes 4 (vegetation), 5 (not vegetated) and 6 (water) are kept.
Class 7 (unclassified) is treated conservatively as invalid, together with
classes 0 (no data), 1 (saturated/defective), 2 (dark area pixels), 3 (cloud
shadow), 8 (cloud medium probability), 9 (cloud high probability), 10 (thin
cirrus) and 11 (snow/ice). Masked pixels do not contribute to the per-pixel
median composite or the observation count.

## Duplicate Scene Handling

Scenes are treated as the same acquisition only when **all** of the following
match exactly:

* normalized sensing datetime (not just the calendar date),
* platform, and
* MGRS tile.

If any of these is missing, unparseable, or date-only, the scene is retained
rather than guessed to be a duplicate. Different sensing times, platforms or
MGRS tiles are always retained. When two processing versions of the same
acquisition exist and every candidate exposes a parseable baseline/version,
the highest one wins. If versions are equal or any value is unavailable, the
lexicographically smallest scene ID is used as a deterministic tie-breaker.
The final retained scene list is sorted deterministically.

## Observation Counts

`s2_nobs.tif` is `uint8`, capped at 255, and deliberately has **no nodata
value**, because 0 is meaningful: it means the pixel was never validly
observed. Pixels with `nobs == 0` are **UNOBSERVED** and must never be
interpreted as "no change" downstream. The manifest records the zero-pixel
percentage and the pipeline warns when it exceeds 5%.

## Labels

ESA WorldCover is loaded directly onto the Sentinel-2 grid (same CRS,
transform, width and height) with nearest-neighbour resampling. Alignment is
verified explicitly and a mismatch raises an error.

| ID | Class | WorldCover code |
|---|---|---|
| 0 | Water | 80 |
| 1 | Urban | 50 |
| 2 | Forest | 10 |
| 3 | Agriculture | 40 |
| 4 | Bare/Barren | 60 |
| 255 | Ignore | everything else |

WorldCover shrubland (20), grassland (30), snow/ice (70), wetland (90),
mangroves (95), moss/lichen (100) and nodata (0) are deliberately ignored and
are **not** merged into another class. Ignored pixels are excluded from the
reported class percentages.

The formal Baseline PS requires four classes: water, urban, forest and
agriculture. Bare/Barren (4) is an additional class for restoration
monitoring; it can be dropped or merged later without changing the acquisition
step.

## TerraMind Compatibility

`s2_composite.tif` is a 12-band file in TerraMind S2L2A order and is therefore
compatible with the existing `inference_sentinel2.py` **12-band path**: a
12-band input is passed through without dropping a band, so no band is removed
or invented.

However, the existing loader is not a substitute for a georeferenced data
loader:

* it divides by 10000 only when the maximum value is above 2.0;
* it rejects NaN/Inf but does **not** understand nodata zeros (a 0 would be
  treated as reflectance 0.0);
* it bilinearly resizes the whole raster to 224 x 224 and discards the
  georeferencing.

Therefore a separate tiled, georeference-preserving TerraMind wrapper will be
needed later. A full composite must **not** be fed directly to the existing
loader: the nodata zeros, tile boundaries and georeferencing would be lost or
misinterpreted. The 6-band U-Net subset should be selected by band name from
the 12-band file.

## Manifest Contents

`manifest.json` records the AOI and bbox, date range, WorldCover year, source
collections, selected scene IDs/datetimes/cloud cover, per-scene baseline and
offset handling, output CRS/resolution/width/height, full band order, U-Net
subset and 1-based indices, stored dtype and scaling convention, resampling
rules, SCL mask rule, class legend and pixel statistics, observation-count
statistics, nodata information, script version and a UTC generation timestamp.

Scene-selection provenance is recorded under `sources`: number of scenes
discovered, number remaining after cloud filtering, number of duplicate scenes
discarded, number of unique scenes retained, retained scene IDs, and discarded
scene IDs with reasons (`cloud_cover_exceeded` or `duplicate_acquisition`).

## Dependencies

See `requirements-data.txt` in the repository root. Do not add torch,
torchvision, terratorch, numpy or rasterio to that file: they are already
installed, and listing them risks replacing the CUDA PyTorch build. Run
`pip install --dry-run -r requirements-data.txt` before installing.
