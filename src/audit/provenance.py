"""Phase 5A tamper-evident provenance bundle and hash-chained audit log.

WHAT THE HASHES PROVE
---------------------
Tamper-evidence of the bundle and its log chain *relative to a copy of the log
someone else holds*.  The hashes do NOT prove the imagery is authentic.  There
is no signing key (signing is documented as future work).  This is NOT a
blockchain.

CIRCULARITY AVOIDANCE
---------------------
``result_core_sha256`` is the SHA-256 of ``audit_result.json`` with
``run_id``, ``generated_utc`` and any timestamp fields removed.  It is computed
BEFORE ``provenance.json`` is written.  ``provenance.json`` holds the hash of
the result, so the result does not need to reference ``provenance.json``.
This avoids a circular dependency.

HASH CHAIN
----------
Each log entry records ``prev_entry_sha256`` (the previous entry's
``entry_sha256``, or 64 zeros for the first entry).
``entry_sha256 = sha256(canonical_json({bundle_sha256, prev_entry_sha256,
run_id, generated_utc}))``.
"""

from __future__ import annotations

import json
import os
import platform
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Mapping, Sequence

from .hashing import canonical_json_bytes, sha256_file, sha256_hex
from .versioning import get_code_version

PROVENANCE_SCHEMA_VERSION = "1.0"
ZERO_SHA = "0" * 64

# Files always included in the bundle if they exist in the analysis dir
_ANALYSIS_BUNDLE_FILES = (
    "audit_result.json",         # from plot dir
    "verdict.json",              # from analysis/key/verdict/
    "boundary.geojson",          # from plot dir
    "changes.geojson",           # from analysis/key/changes/
    "did_seasons.csv",           # from analysis/key/series/
    "placebo_summary.json",      # from analysis/key/inference/
    "persistence.json",          # from analysis/key/persistence/
    "s2_series.csv",             # from analysis/key/series/
    "s1_series.csv",             # from analysis/key/series/ (optional)
    "annual_summary.csv",        # from analysis/key/series/
    "cover_fractions.csv",       # from analysis/key/series/
    "control_report.json",       # from analysis/key/control/
    "acquisition_manifest.json", # from cache/key16/
    "analysis_manifest.json",    # from analysis/key/
    "plot.json",                 # from plot dir
)


def _utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _environment_info() -> dict[str, Any]:
    """Collect non-network environment metadata."""
    versions: dict[str, str | None] = {}
    for lib in ("numpy", "rasterio", "shapely", "pyproj"):
        try:
            mod = __import__(lib)
            versions[lib] = str(getattr(mod, "__version__", "unknown"))
        except ImportError:
            versions[lib] = None
    return {
        "python_version": sys.version,
        "platform": platform.platform(),
        "platform_node": platform.node(),
        "library_versions": versions,
    }


def _remove_volatile_keys(obj: Any) -> Any:
    """Remove keys that change between identical runs (run_id, timestamps)."""
    _VOLATILE = {"run_id", "generated_utc", "created_utc"}
    if isinstance(obj, dict):
        return {
            k: _remove_volatile_keys(v)
            for k, v in obj.items()
            if k not in _VOLATILE
        }
    if isinstance(obj, list):
        return [_remove_volatile_keys(item) for item in obj]
    return obj


def result_core_sha256(audit_result_path: str | Path) -> str:
    """SHA-256 of audit_result.json with volatile keys stripped.

    Identical inputs and code produce the same hash on re-runs.
    """
    path = Path(audit_result_path)
    raw = json.loads(path.read_text(encoding="utf-8"))
    stable = _remove_volatile_keys(raw)
    return sha256_hex(canonical_json_bytes(stable))


def _bundle_sha256(
    file_records: list[dict[str, Any]],
    core_hash: str,
) -> str:
    """SHA-256 over sorted (path, sha256) list plus result_core_sha256."""
    payload = {
        "files": sorted(
            [{"path": r["path"], "sha256": r["sha256"]} for r in file_records],
            key=lambda x: x["path"],
        ),
        "result_core_sha256": core_hash,
    }
    return sha256_hex(canonical_json_bytes(payload))


def _entry_sha256(
    bundle_hash: str,
    prev_entry_hash: str,
    run_id: str,
    generated_utc: str,
) -> str:
    payload = {
        "bundle_sha256": bundle_hash,
        "prev_entry_sha256": prev_entry_hash,
        "run_id": run_id,
        "generated_utc": generated_utc,
    }
    return sha256_hex(canonical_json_bytes(payload))


def _load_log(log_path: Path) -> list[dict[str, Any]]:
    if not log_path.is_file():
        return []
    entries = []
    with log_path.open("r", encoding="utf-8") as handle:
        for line in handle:
            line = line.strip()
            if line:
                entries.append(json.loads(line))
    return entries


def _verify_log_chain(entries: list[dict[str, Any]]) -> list[str]:
    """Return problems with the log chain (empty = valid)."""
    problems: list[str] = []
    prev_hash = ZERO_SHA
    for idx, entry in enumerate(entries):
        prev_recorded = str(entry.get("prev_entry_sha256", ""))
        if prev_recorded != prev_hash:
            problems.append(
                "log entry %d: prev_entry_sha256 mismatch (expected %s, got %s)"
                % (idx, prev_hash, prev_recorded)
            )
        expected = _entry_sha256(
            str(entry.get("bundle_sha256", "")),
            str(entry.get("prev_entry_sha256", "")),
            str(entry.get("run_id", "")),
            str(entry.get("generated_utc", "")),
        )
        actual = str(entry.get("entry_sha256", ""))
        if actual != expected:
            problems.append(
                "log entry %d: entry_sha256 mismatch (expected %s, got %s)"
                % (idx, expected, actual)
            )
            break  # chain is broken; further checks are unreliable
        prev_hash = actual
    return problems


def _append_log(
    log_path: Path,
    entry: dict[str, Any],
) -> None:
    """Atomically append one entry to the JSONL audit log.

    Refuses to append if the existing chain fails verification.
    """
    existing = _load_log(log_path)
    if existing:
        problems = _verify_log_chain(existing)
        if problems:
            raise RuntimeError(
                "audit_log.jsonl chain is broken; refusing to append. "
                "Problems: %s" % "; ".join(problems)
            )

    # Atomic: write temp file containing old content + new line, then replace.
    fd, tmp = tempfile.mkstemp(dir=log_path.parent, prefix=".log_", suffix=".jsonl.tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            for old_entry in existing:
                handle.write(json.dumps(old_entry, sort_keys=True, ensure_ascii=True) + "\n")
            handle.write(json.dumps(entry, sort_keys=True, ensure_ascii=True) + "\n")
        os.replace(tmp, log_path)
    except Exception:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def _relative(path: Path, base: Path) -> str:
    try:
        return str(path.relative_to(base)).replace("\\", "/")
    except ValueError:
        return str(path).replace("\\", "/")


def create_bundle(
    plot_dir: str | Path,
    analysis_dir: str | Path,
    cfg: Any,
    audit_result: Mapping[str, Any] | None = None,
    verdict_dict: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Create a provenance bundle for one analysis.

    Copies key output files into ``<plot_dir>/bundles/<bundle_id>/``,
    writes ``provenance.json`` and appends to ``<plot_dir>/audit_log.jsonl``.

    Parameters
    ----------
    plot_dir : ``data/audit/<plot_id>/``
    analysis_dir : ``data/audit/<plot_id>/analysis/<key>/``
    cfg : AuditConfig
    audit_result : pre-loaded audit_result dict (loaded from file if None)
    verdict_dict : pre-loaded verdict dict (loaded from analysis_dir if None)

    Returns
    -------
    dict with keys: bundle_id, bundle_dir, provenance_path, entry_sha256
    """
    from .config import analysis_fingerprint, config_hash
    from .hashing import boundary_geometry_sha256

    plot_dir_path = Path(plot_dir)
    analysis_dir_path = Path(analysis_dir)
    version = get_code_version()
    generated_utc = _utc_now()

    # --- Generate bundle id ---
    import uuid
    import hashlib
    bundle_id = hashlib.sha256(
        ("%s|%s" % (generated_utc, uuid.uuid4().hex)).encode()
    ).hexdigest()[:16]

    bundle_dir = plot_dir_path / "bundles" / bundle_id
    bundle_dir.mkdir(parents=True, exist_ok=True)

    def _copy_to_bundle(src: Path, name: str | None = None) -> Path | None:
        if not src.is_file():
            return None
        dst_name = name or src.name
        dst = bundle_dir / dst_name
        import shutil
        shutil.copy2(src, dst)
        return dst

    # Collect files to bundle
    bundled_files: list[tuple[str, Path]] = []  # (bundle-relative name, source path)

    # Audit result
    audit_result_src = plot_dir_path / "audit_result.json"
    if audit_result_src.is_file():
        bundled_files.append(("audit_result.json", audit_result_src))

    # Verdict
    verdict_src = analysis_dir_path / "verdict" / "verdict.json"
    if verdict_src.is_file():
        bundled_files.append(("verdict.json", verdict_src))

    # Boundary
    boundary_src = plot_dir_path / "boundary.geojson"
    if boundary_src.is_file():
        bundled_files.append(("boundary.geojson", boundary_src))

    # Changes GeoJSON (encroachment polygons)
    changes_geojson_src = analysis_dir_path / "changes" / "changes.geojson"
    if changes_geojson_src.is_file():
        bundled_files.append(("changes.geojson", changes_geojson_src))
        bundled_files.append(("encroachment.geojson", changes_geojson_src))

    # CSV / JSON outputs
    for name, rel in (
        ("did_seasons.csv", "series/did_seasons.csv"),
        ("placebo_summary.json", "inference/placebo_summary.json"),
        ("persistence.json", "persistence/persistence.json"),
        ("s2_series.csv", "series/s2_series.csv"),
        ("s1_series.csv", "series/s1_series.csv"),
        ("annual_summary.csv", "series/annual_summary.csv"),
        ("cover_fractions.csv", "series/cover_fractions.csv"),
        ("control_report.json", "control/control_report.json"),
        ("analysis_manifest.json", "analysis_manifest.json"),
    ):
        src = analysis_dir_path / rel
        if src.is_file():
            bundled_files.append((name, src))

    # Acquisition manifest from cache dir
    # Find cache_key from audit_result or manifest
    _ar = audit_result
    if _ar is None and audit_result_src.is_file():
        _ar = json.loads(audit_result_src.read_text(encoding="utf-8"))
    cache_key_full = str((_ar or {}).get("data", {}).get("cache_key", "") or "")
    cache_key16 = cache_key_full[:16] if len(cache_key_full) >= 16 else cache_key_full
    if cache_key16:
        acq_manifest_src = plot_dir_path / "cache" / cache_key16 / "acquisition_manifest.json"
        if acq_manifest_src.is_file():
            bundled_files.append(("acquisition_manifest.json", acq_manifest_src))

    # plot.json
    plot_json_src = plot_dir_path / "plot.json"
    if plot_json_src.is_file():
        bundled_files.append(("plot.json", plot_json_src))

    # Charts
    for chart in ("trajectory.png", "inference.png", "changes.png"):
        src = analysis_dir_path / "charts" / chart
        if src.is_file():
            bundled_files.append(("charts/%s" % chart, src))

    # Deduplicate by bundle path (keep first)
    seen_bundle_paths: set[str] = set()
    deduped: list[tuple[str, Path]] = []
    for bname, src in bundled_files:
        if bname not in seen_bundle_paths:
            seen_bundle_paths.add(bname)
            deduped.append((bname, src))
    bundled_files = deduped

    # Copy files to bundle
    import shutil
    for bname, src in bundled_files:
        dst = bundle_dir / bname
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dst)

    # Write config.json
    cfg_dict = cfg.to_dict() if hasattr(cfg, "to_dict") else {}
    _write_json_atomic(bundle_dir / "config.json", cfg_dict)

    # Write environment.json
    _write_json_atomic(bundle_dir / "environment.json", _environment_info())

    # Write reproduce.md
    plot_id = str((_ar or {}).get("plot", {}).get("plot_id", ""))
    _write_text_atomic(
        bundle_dir / "reproduce.md",
        "# Reproduction Commands\n\n"
        "```powershell\n"
        "python -m src.audit.run_audit \\\n"
        "    --plot data/audit/{plot_id}/plot.json \\\n"
        "    --out-root data/audit\n"
        "\n"
        "python -m src.audit.verify_bundle \\\n"
        "    data/audit/{plot_id}/bundles/{bundle_id}\n"
        "```\n"
        "\nNote: regenerating will produce a new bundle_id and new run_id.\n"
        "The result_core_sha256 should be identical for identical inputs and code.\n"
        "If code_dirty is true the result may differ.\n".format(
            plot_id=plot_id, bundle_id=bundle_id
        ),
    )

    # --- Hash all bundle files (excluding provenance.json) ---
    file_records: list[dict[str, Any]] = []
    for bname, _src in bundled_files:
        dst = bundle_dir / bname
        if dst.is_file():
            file_records.append({
                "path": bname,
                "sha256": sha256_file(dst),
                "bytes": int(dst.stat().st_size),
            })
    # Also hash config.json, environment.json, reproduce.md
    for extra_name in ("config.json", "environment.json", "reproduce.md"):
        p = bundle_dir / extra_name
        if p.is_file():
            file_records.append({
                "path": extra_name,
                "sha256": sha256_file(p),
                "bytes": int(p.stat().st_size),
            })

    # --- Compute core hash ---
    core_hash = result_core_sha256(bundle_dir / "audit_result.json") if (bundle_dir / "audit_result.json").is_file() else sha256_hex(b"")

    # --- Bundle hash ---
    bsh = _bundle_sha256(file_records, core_hash)

    # --- Read previous log entry ---
    log_path = plot_dir_path / "audit_log.jsonl"
    existing_entries = _load_log(log_path)
    prev_hash = existing_entries[-1]["entry_sha256"] if existing_entries else ZERO_SHA

    # --- Run id from audit_result ---
    run_id = str((_ar or {}).get("run", {}).get("run_id", bundle_id))

    # --- Entry hash ---
    entry_hash = _entry_sha256(bsh, prev_hash, run_id, generated_utc)

    # --- Boundary hash from bundled boundary.geojson ---
    boundary_hash: str | None = None
    bundled_boundary = bundle_dir / "boundary.geojson"
    if bundled_boundary.is_file():
        try:
            from shapely.geometry import shape
            geojson_data = json.loads(bundled_boundary.read_text(encoding="utf-8"))
            geometry = geojson_data.get("geometry") or geojson_data
            boundary_hash = boundary_geometry_sha256(shape(geometry))
        except Exception:
            boundary_hash = sha256_file(bundled_boundary)

    # --- Scene ids ---
    scene_ids: list[str] = list((_ar or {}).get("data", {}).get("scene_ids", []))
    scene_ids_sha256 = sha256_hex(canonical_json_bytes(sorted(scene_ids)))

    # --- Analysis fingerprint ---
    afp = analysis_fingerprint(cfg) if hasattr(cfg, "to_dict") else ""

    # --- Inputs digest from analysis manifest ---
    analysis_manifest_path = bundle_dir / "analysis_manifest.json"
    inputs_digest: str | None = None
    if analysis_manifest_path.is_file():
        try:
            am = json.loads(analysis_manifest_path.read_text(encoding="utf-8"))
            inputs_digest = am.get("inputs_digest")
        except Exception:
            pass

    # --- Write provenance.json ---
    dirty_warning: str | None = None
    if version.get("dirty"):
        dirty_warning = (
            "WARNING: code tree had uncommitted changes; "
            "result not reproducible from the commit."
        )

    provenance = {
        "schema_version": PROVENANCE_SCHEMA_VERSION,
        "plot_id": plot_id,
        "run_id": run_id,
        "generated_utc": generated_utc,
        "code_commit": str(version.get("commit", "unknown")),
        "code_dirty": bool(version.get("dirty")),
        "dirty_warning": dirty_warning,
        "config_hash": config_hash(cfg) if hasattr(cfg, "to_dict") else "",
        "analysis_fingerprint": afp,
        "cache_key": cache_key_full,
        "inputs_digest": inputs_digest,
        "boundary_sha256": boundary_hash,
        "scene_ids": scene_ids,
        "scene_ids_sha256": scene_ids_sha256,
        "model_version": None,
        "files": sorted(file_records, key=lambda r: r["path"]),
        "result_core_sha256": core_hash,
        "bundle_sha256": bsh,
        "prev_entry_sha256": prev_hash,
        "entry_sha256": entry_hash,
    }
    _write_json_atomic(bundle_dir / "provenance.json", provenance)

    # --- Append to audit log ---
    log_entry = {
        "run_id": run_id,
        "generated_utc": generated_utc,
        "bundle_id": bundle_id,
        "bundle_sha256": bsh,
        "result_core_sha256": core_hash,
        "prev_entry_sha256": prev_hash,
        "entry_sha256": entry_hash,
        "verdict_state": str((_ar or {}).get("verdict", {}).get("state") or ""),
    }
    _append_log(log_path, log_entry)

    return {
        "bundle_id": bundle_id,
        "bundle_dir": str(bundle_dir),
        "provenance_path": str(bundle_dir / "provenance.json"),
        "entry_sha256": entry_hash,
        "bundle_sha256": bsh,
        "result_core_sha256": core_hash,
        "dirty_warning": dirty_warning,
    }


def verify_bundle(
    bundle_dir: str | Path,
    log_path: str | Path | None = None,
) -> list[str]:
    """Verify a bundle directory.  Returns list of problems (empty = PASS).

    Checks:
    - Every file hash in provenance.json
    - No unexpected extra files
    - No missing files recorded in provenance.json
    - result_core_sha256 recomputed from audit_result.json
    - bundle_sha256 recomputed from files + core hash
    - entry_sha256 recomputed from bundle + prev + run + utc
    - Boundary hash recomputed from boundary.geojson vs provenance AND plot.json
    - Log chain verified end-to-end (if log_path is provided)
    """
    bdir = Path(bundle_dir)
    problems: list[str] = []

    prov_path = bdir / "provenance.json"
    if not prov_path.is_file():
        return ["provenance.json is missing"]

    try:
        prov = json.loads(prov_path.read_text(encoding="utf-8"))
    except Exception as exc:
        return ["provenance.json does not parse: %s" % exc]

    # Check each recorded file
    recorded_files = {r["path"]: r for r in (prov.get("files") or [])}
    for rel_path, record in recorded_files.items():
        p = bdir / rel_path
        if not p.is_file():
            problems.append("missing file: %s" % rel_path)
            continue
        actual_hash = sha256_file(p)
        if actual_hash != record.get("sha256"):
            problems.append(
                "modified file: %s (expected %s, got %s)"
                % (rel_path, record.get("sha256"), actual_hash)
            )
        actual_size = p.stat().st_size
        if actual_size != record.get("bytes"):
            problems.append(
                "size mismatch: %s (expected %d, got %d)"
                % (rel_path, record.get("bytes", 0), actual_size)
            )

    # Check for extra files (excluding provenance.json itself)
    for p in bdir.rglob("*"):
        if not p.is_file():
            continue
        rel = _relative(p, bdir)
        if rel == "provenance.json":
            continue
        if rel not in recorded_files:
            problems.append("extra file not in provenance: %s" % rel)

    # Recompute core hash
    ar_path = bdir / "audit_result.json"
    if ar_path.is_file():
        try:
            computed_core = result_core_sha256(ar_path)
            if computed_core != prov.get("result_core_sha256"):
                problems.append(
                    "result_core_sha256 mismatch: expected %s, computed %s"
                    % (prov.get("result_core_sha256"), computed_core)
                )
        except Exception as exc:
            problems.append("cannot recompute result_core_sha256: %s" % exc)

    # Recompute bundle hash
    file_records = prov.get("files") or []
    core_hash = str(prov.get("result_core_sha256", ""))
    computed_bundle = _bundle_sha256(file_records, core_hash)
    if computed_bundle != prov.get("bundle_sha256"):
        problems.append(
            "bundle_sha256 mismatch: expected %s, computed %s"
            % (prov.get("bundle_sha256"), computed_bundle)
        )

    # Recompute entry hash
    computed_entry = _entry_sha256(
        str(prov.get("bundle_sha256", "")),
        str(prov.get("prev_entry_sha256", "")),
        str(prov.get("run_id", "")),
        str(prov.get("generated_utc", "")),
    )
    if computed_entry != prov.get("entry_sha256"):
        problems.append(
            "entry_sha256 mismatch: expected %s, computed %s"
            % (prov.get("entry_sha256"), computed_entry)
        )

    # Recompute boundary hash and compare with provenance AND plot.json
    bundled_boundary = bdir / "boundary.geojson"
    if bundled_boundary.is_file():
        try:
            from shapely.geometry import shape
            from .hashing import boundary_geometry_sha256

            geojson_data = json.loads(bundled_boundary.read_text(encoding="utf-8"))
            geometry = geojson_data.get("geometry") or geojson_data
            computed_boundary = boundary_geometry_sha256(shape(geometry))
            if prov.get("boundary_sha256") and computed_boundary != prov.get("boundary_sha256"):
                problems.append(
                    "boundary_sha256 mismatch (swapped boundary detected): "
                    "provenance has %s, computed %s"
                    % (prov.get("boundary_sha256"), computed_boundary)
                )
            # Also compare with plot.json boundary if inline
            plot_json_path = bdir / "plot.json"
            if plot_json_path.is_file():
                try:
                    plot_data = json.loads(plot_json_path.read_text(encoding="utf-8"))
                    inline_geom = (plot_data.get("boundary") or {}).get("geometry")
                    if inline_geom:
                        plot_boundary_hash = boundary_geometry_sha256(shape(inline_geom))
                        if plot_boundary_hash != computed_boundary:
                            problems.append(
                                "boundary mismatch between boundary.geojson and plot.json "
                                "(swapped boundary detected)"
                            )
                except Exception:
                    pass
        except ImportError:
            pass  # shapely not available; skip geometric check
        except Exception as exc:
            problems.append("boundary hash check failed: %s" % exc)

    # Verify log chain
    effective_log = log_path
    if effective_log is None:
        # Try the parent's parent (plot_dir)
        effective_log = bdir.parent.parent / "audit_log.jsonl"
    if effective_log and Path(effective_log).is_file():
        try:
            entries = _load_log(Path(effective_log))
            chain_problems = _verify_log_chain(entries)
            problems.extend(chain_problems)
            # Verify this bundle's entry appears in the log
            bundle_id = bdir.name
            matching = [e for e in entries if e.get("bundle_id") == bundle_id]
            if not matching:
                problems.append(
                    "bundle_id %s not found in audit_log.jsonl" % bundle_id
                )
            else:
                log_entry = matching[0]
                if log_entry.get("bundle_sha256") != prov.get("bundle_sha256"):
                    problems.append(
                        "audit_log bundle_sha256 differs from provenance.json"
                    )
        except Exception as exc:
            problems.append("audit_log verification failed: %s" % exc)

    return problems


def _write_json_atomic(path: Path, obj: Any) -> None:
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".prov_", suffix=".json.tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(obj, handle, sort_keys=True, indent=2, ensure_ascii=True, allow_nan=False)
        os.replace(tmp, path)
    except Exception:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def _write_text_atomic(path: Path, text: str) -> None:
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".prov_", suffix=".md.tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(text)
        os.replace(tmp, path)
    except Exception:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


__all__ = [
    "PROVENANCE_SCHEMA_VERSION",
    "ZERO_SHA",
    "create_bundle",
    "verify_bundle",
    "result_core_sha256",
]
