"""Record a read-only baseline of every tracked pipeline file.

This script is part of the GeoCAM protection harness.  It must be run before
Phase 1 work begins and must never import the audit pipeline.  The resulting
JSON file is the reference used by ``check_pipeline_untouched.py``.

Usage:
    python scripts/geocam/snapshot_baseline.py
    python scripts/geocam/snapshot_baseline.py --output docs/phases/PROTECTED_BASELINE.json

The baseline contains:

* the current git HEAD and branch,
* the exact ``git status --porcelain`` output at snapshot time,
* the SHA-256 of every file reported by ``git ls-files``.

Only the Python standard library is used.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable


DEFAULT_OUTPUT = Path("docs") / "phases" / "PROTECTED_BASELINE.json"


def _run_git(repo_root: Path, *args: str) -> str:
    completed = subprocess.run(
        ["git", *args],
        cwd=str(repo_root),
        check=False,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    if completed.returncode != 0:
        detail = (completed.stderr or completed.stdout or "").strip()
        raise RuntimeError("git %s failed: %s" % (" ".join(args), detail))
    return completed.stdout


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _tracked_paths(repo_root: Path) -> list[str]:
    raw = _run_git(repo_root, "ls-files", "-z")
    return sorted(part for part in raw.split("\0") if part)


def _status_lines(repo_root: Path) -> list[str]:
    raw = _run_git(repo_root, "status", "--porcelain")
    return [line for line in raw.splitlines() if line.strip()]


def build_baseline(repo_root: Path) -> dict[str, Any]:
    tracked = _tracked_paths(repo_root)
    files: dict[str, str] = {}
    missing: list[str] = []
    for relative in tracked:
        path = repo_root / relative
        if not path.is_file():
            missing.append(relative)
            continue
        files[relative] = _sha256_file(path)
    if missing:
        raise RuntimeError(
            "tracked files are missing from the working tree: %s" % ", ".join(missing)
        )

    head = _run_git(repo_root, "rev-parse", "HEAD").strip()
    branch = _run_git(repo_root, "rev-parse", "--abbrev-ref", "HEAD").strip()
    status = _status_lines(repo_root)

    return {
        "schema_version": "1.0",
        "generated_utc": datetime.now(timezone.utc)
        .replace(microsecond=0)
        .isoformat()
        .replace("+00:00", "Z"),
        "git_head": head,
        "git_branch": branch,
        "git_status_porcelain": status,
        "tracked_file_count": len(files),
        "tracked_files": files,
    }


def _write_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp")
    data = json.dumps(payload, indent=2, sort_keys=True, ensure_ascii=True) + "\n"
    temporary.write_text(data, encoding="utf-8", newline="\n")
    temporary.replace(path)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Record the protected pipeline baseline (read-only)."
    )
    parser.add_argument(
        "--repo-root",
        default=None,
        help="Repository root. Defaults to the parent of scripts/geocam.",
    )
    parser.add_argument(
        "--output",
        default=str(DEFAULT_OUTPUT),
        help="Baseline JSON path, relative to the repository root.",
    )
    return parser


def main(argv: Iterable[str] | None = None) -> int:
    args = build_parser().parse_args(list(argv) if argv is not None else None)
    repo_root = (
        Path(args.repo_root).resolve()
        if args.repo_root
        else Path(__file__).resolve().parents[2]
    )
    output = Path(args.output)
    if not output.is_absolute():
        output = repo_root / output

    try:
        payload = build_baseline(repo_root)
        _write_json(output, payload)
    except Exception as exc:
        print("Error: could not record baseline: %s" % exc, file=sys.stderr)
        return 1

    print("Baseline recorded: %s" % output)
    print("  HEAD: %s" % payload["git_head"])
    print("  tracked files: %d" % payload["tracked_file_count"])
    print("  status entries: %d" % len(payload["git_status_porcelain"]))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
