"""Inspect a GeoSpectra AOI output directory (no network access).

Usage
-----
python -m src.data.inspect_data data/raw/<AOI_NAME>
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any, Sequence

import numpy as np
import rasterio

from .download_data import (
    FULL_BANDS,
    DataPipelineError,
    assert_same_grid,
    compute_class_statistics,
    compute_nobs_statistics,
    grid_signature,
    output_paths,
    print_class_report,
    print_nobs_report,
)


def _format_descriptions(descriptions: Sequence[str | None]) -> str:
    if not descriptions:
        return "None"
    return ", ".join(
        "%d:%s" % (index + 1, value if value else "<unnamed>")
        for index, value in enumerate(descriptions)
    )


def inspect_raster(path: Path) -> tuple[str | None, tuple[float, ...] | None, int, int]:
    """Print raster metadata and return its grid signature."""
    with rasterio.open(path) as source:
        resolution = (abs(float(source.transform.a)), abs(float(source.transform.e)))
        bounds = source.bounds
        print("  Size: %d x %d pixels (width x height)" % (source.width, source.height))
        print("  CRS: %s" % (source.crs,))
        print("  Resolution: %s x %s" % (resolution[0], resolution[1]))
        print("  Band count: %d" % (source.count,))
        print("  Band descriptions: %s" % (_format_descriptions(source.descriptions),))
        print("  Dtype: %s" % (source.dtypes[0] if source.dtypes else "<none>",))
        print("  Nodata: %s" % (source.nodata,))
        print(
            "  Bounds: left=%s bottom=%s right=%s top=%s"
            % (bounds.left, bounds.bottom, bounds.right, bounds.top)
        )
        signature = grid_signature(
            source.crs, source.transform, source.width, source.height
        )
    return signature


def report_labels(path: Path) -> None:
    with rasterio.open(path) as source:
        labels = source.read(1)
        nodata = source.nodata
    print("  Label raster nodata: %s" % (nodata,))
    print(
        "  Label values present: %s"
        % (", ".join(str(v) for v in np.unique(labels).tolist()),)
    )
    statistics = compute_class_statistics(labels)
    print_class_report(statistics)
    ignored_from_raster = (
        int(np.count_nonzero(labels == int(nodata))) if nodata is not None else None
    )
    if ignored_from_raster is not None and ignored_from_raster != int(
        statistics["ignored_pixel_count"]
    ):
        print(
            "  WARNING: nodata (%s) count %d differs from Ignore-255 count %d."
            % (nodata, ignored_from_raster, statistics["ignored_pixel_count"])
        )


def report_nobs(path: Path) -> None:
    with rasterio.open(path) as source:
        nobs = source.read(1)
        nodata = source.nodata
    print("  Observation raster nodata: %s (expected None)" % (nodata,))
    statistics = compute_nobs_statistics(nobs)
    print_nobs_report(statistics)


def report_manifest(path: Path) -> None:
    try:
        manifest = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        print("  ERROR: could not read manifest: %s" % (exc,))
        return
    aoi = manifest.get("aoi", {})
    grid = manifest.get("output_grid", {})
    bands = manifest.get("bands", {})
    sources = manifest.get("sources", {})
    print("  AOI: %s" % (aoi.get("name"),))
    print("  Generated UTC: %s" % (manifest.get("generated_utc"),))
    print("  Date range: %s" % (manifest.get("date_range"),))
    print("  WorldCover year: %s" % (manifest.get("worldcover_year"),))
    print("  Scene count: %s" % (sources.get("scene_count"),))
    print(
        "  Grid: CRS=%s size=%sx%s resolution=%s m"
        % (
            grid.get("crs"),
            grid.get("width"),
            grid.get("height"),
            grid.get("resolution_m"),
        )
    )
    print("  Bands: %s" % (", ".join(bands.get("order", [])),))
    print(
        "  U-Net bands: %s (1-based %s)"
        % (
            ", ".join(bands.get("unet_bands", [])),
            bands.get("unet_band_indices_1based"),
        )
    )
    print("  Stored scaling: %s" % (bands.get("scaling"),))


def inspect_directory(directory: Path) -> int:
    """Inspect one AOI directory. Returns a process exit code."""
    if not directory.exists() or not directory.is_dir():
        print("Error: AOI directory not found: %s" % (directory,), file=sys.stderr)
        return 2

    expected = output_paths(directory.parent, directory.name)
    print("Inspecting: %s" % (directory.resolve(),))
    known_names = {path.name for path in expected.values()}
    extra_files = sorted(
        p.name
        for p in directory.iterdir()
        if p.is_file() and p.name not in known_names
    )
    if extra_files:
        print("Additional files:")
        for filename in extra_files:
            print("  x %s" % (filename,))
    print("Required outputs:")
    for key in ("composite", "labels", "nobs", "manifest", "qa"):
        path = expected[key]
        print(
            "  %s %s"
            % ("x" if path.exists() else "MISSING", path.name)
        )

    missing = [
        expected[key].name
        for key in ("composite", "labels", "nobs", "manifest", "qa")
        if not expected[key].exists()
    ]
    if missing:
        print(
            "Error: missing required file(s): %s"
            % (", ".join(missing),),
            file=sys.stderr,
        )

    signatures: dict[str, tuple[str | None, tuple[float, ...] | None, int, int]] = {}
    raster_keys = ("composite", "labels", "nobs")
    for key in raster_keys:
        path = expected[key]
        if not path.exists():
            continue
        print("")
        print("%s (%s)" % (path.name, key))
        try:
            signatures[key] = inspect_raster(path)
        except Exception as exc:
            print("  ERROR: could not read %s: %s" % (path.name, exc), file=sys.stderr)
            missing.append(path.name)
            continue

        if key == "composite":
            with rasterio.open(path) as source:
                count = source.count
            if count != len(FULL_BANDS):
                print(
                    "  ERROR: composite has %d bands, expected %d (%s)."
                    % (count, len(FULL_BANDS), ", ".join(FULL_BANDS)),
                    file=sys.stderr,
                )
                missing.append("composite band count")
        elif key == "labels":
            report_labels(path)
        elif key == "nobs":
            report_nobs(path)

    grids_ok = True
    if "composite" in signatures:
        reference = signatures["composite"]
        for key in ("labels", "nobs"):
            if key not in signatures:
                continue
            try:
                assert_same_grid(
                    reference,
                    signatures[key],
                    "s2_composite.tif",
                    expected[key].name,
                )
            except DataPipelineError as exc:
                grids_ok = False
                print("GRID CHECK: FAIL\n%s" % (exc,), file=sys.stderr)
    if grids_ok and len(signatures) == len(raster_keys):
        print("")
        print("GRID CHECK: PASS (image, label and nobs share one grid)")
    elif len(signatures) < len(raster_keys):
        grids_ok = False
        print("GRID CHECK: INCOMPLETE (missing rasters)", file=sys.stderr)

    manifest_path = expected["manifest"]
    if manifest_path.exists():
        print("")
        print("manifest.json")
        report_manifest(manifest_path)

    qa_path = expected["qa"]
    if qa_path.exists():
        print("")
        print("qa_overview.png: present (%d bytes)" % (qa_path.stat().st_size,))

    if missing or not grids_ok:
        return 2
    print("")
    print("INSPECTION PASS")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m src.data.inspect_data",
        description=(
            "Inspect GeoSpectra AOI outputs: raster metadata, class counts, "
            "observation statistics and grid alignment. No network access."
        ),
    )
    parser.add_argument(
        "aoi_dir",
        help="AOI output directory, for example data/raw/blr_south.",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    return inspect_directory(Path(args.aoi_dir))


if __name__ == "__main__":
    raise SystemExit(main())
