"""Reindex existing runs with run-scoped artifact ids.

Run after upgrading from Phase 2: old indexes used ``run_id:digest`` ids keyed on
the relative path only, which could collide across runs of the same site.
Phase 3 ids hash ``run_id + relative_path`` and separate input rasters.

Usage::

    backend\\\\.venv\\\\Scripts\\\\python.exe -m geocam_api.reindex
    backend\\\\.venv\\\\Scripts\\\\python.exe -m geocam_api.reindex --run <run_id>
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from . import settings
from .jobs.artifact_index import build_artifact_index
from .jobs.store import RunStore


def reindex(runs_root: str | Path, run_id: str | None = None) -> list[tuple[str, int, int]]:
    store = RunStore(runs_root)
    results: list[tuple[str, int, int]] = []
    entries = [run_id] if run_id else [p.name for p in sorted(store.root.iterdir()) if p.is_dir()]
    for candidate in entries:
        run = store.get(candidate)
        if run is None:
            continue
        index = build_artifact_index(run.workspace, candidate)
        store.set_artifact_index(candidate, index)
        results.append((candidate, len(index.artifacts), len(index.inputs)))
    return results


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m geocam_api.reindex")
    parser.add_argument("--runs-dir", default=None)
    parser.add_argument("--run", default=None, help="Reindex a single run id.")
    args = parser.parse_args(argv)
    settings.ensure_env_loaded()
    root = Path(args.runs_dir) if args.runs_dir else settings.runs_dir()
    if not Path(root).is_dir():
        print("No runs directory at %s" % root, file=sys.stderr)
        return 1
    results = reindex(root, args.run)
    for run_id, outputs, inputs in results:
        print("%s: %d output(s), %d input raster(s)" % (run_id, outputs, inputs))
    print("Reindexed %d run(s)." % len(results))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())