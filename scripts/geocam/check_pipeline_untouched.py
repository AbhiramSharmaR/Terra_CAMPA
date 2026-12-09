"""Fail if the protected pipeline has been modified.

The guard is deliberately read-only and uses only the Python standard
library.  It compares the current working tree with
``docs/phases/PROTECTED_BASELINE.json`` and passes when ALL of these hold
(Phase 4 ancestry rule):

* the baseline git HEAD is an ancestor of (or equal to) the current HEAD;
* every path committed between the baseline and HEAD is under an allowed
  prefix (so Phase 1-3 additions are accepted);
* every protected file still matches its baseline SHA-256;
* no working-tree change touches a protected file.

It fails, listing each offending file, otherwise.

New files are allowed only under these prefixes, plus ``Makefile.geocam``:

    backend/
    frontend/
    scripts/geocam/
    docs/phases/
    data/campa_sites/
    geocam_cache/
    runs/

Usage:
    python scripts/geocam/check_pipeline_untouched.py
"""

from __future__ import annotations

import argparse
import hashlib
import json
import subprocess
import sys
from pathlib import Path
from typing import Any, Iterable


DEFAULT_BASELINE = Path("docs") / "phases" / "PROTECTED_BASELINE.json"
ALLOWED_PREFIXES = (
    "backend/",
    "frontend/",
    "scripts/geocam/",
    "docs/phases/",
    "data/campa_sites/",
    "geocam_cache/",
    "runs/",
)
ALLOWED_EXACT = ("Makefile.geocam",)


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


def _normalise(path: str) -> str:
    return path.replace("\\", "/").lstrip("./")


def _allowed(path: str) -> bool:
    normalised = _normalise(path)
    if normalised in ALLOWED_EXACT:
        return True
    return any(normalised.startswith(prefix) for prefix in ALLOWED_PREFIXES)


def _parse_porcelain_z(repo_root: Path) -> list[tuple[str, str, str | None]]:
    """Return ``(status, path, original_path)`` entries from porcelain -z."""
    raw = _run_git(
        repo_root,
        "status",
        "--porcelain=v1",
        "-z",
        "--untracked-files=all",
    )
    tokens = raw.split("\0")
    entries: list[tuple[str, str, str | None]] = []
    index = 0
    while index < len(tokens):
        token = tokens[index]
        index += 1
        if not token:
            continue
        if len(token) < 4:
            entries.append((token[:2], token[3:], None))
            continue
        status = token[:2]
        path = token[3:]
        original = None
        if "R" in status or "C" in status:
            if index < len(tokens):
                original = tokens[index]
                index += 1
        entries.append((status, path, original))
    return entries


def _git_ok(repo_root: Path, *args: str) -> tuple[int, str]:
    """Run git and return ``(returncode, output)`` without raising."""

    completed = subprocess.run(
        ["git", *args],
        cwd=str(repo_root),
        check=False,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    output = (completed.stdout or completed.stderr or "").strip()
    return completed.returncode, output


def _is_ancestor(repo_root: Path, ancestor: str, descendant: str) -> bool:
    """True when ``ancestor`` is an ancestor of (or equal to) ``descendant``."""

    code, _ = _git_ok(repo_root, "merge-base", "--is-ancestor", ancestor, descendant)
    return code == 0


def check(repo_root: Path, baseline_path: Path) -> list[str]:
    problems: list[str] = []
    if not baseline_path.is_file():
        return ["baseline file is missing: %s" % baseline_path]
    try:
        baseline: dict[str, Any] = json.loads(baseline_path.read_text(encoding="utf-8"))
    except Exception as exc:
        return ["baseline file does not parse: %s" % exc]

    expected_files = baseline.get("tracked_files")
    if not isinstance(expected_files, dict) or not expected_files:
        return ["baseline has no tracked_files mapping"]
    protected = {_normalise(relative) for relative in expected_files}

    try:
        head = _run_git(repo_root, "rev-parse", "HEAD").strip()
    except Exception as exc:
        return ["could not read git HEAD: %s" % exc]

    baseline_head = baseline.get("git_head")
    if baseline_head:
        # Phase 4: the baseline commit must be an ancestor of HEAD.  Commits
        # between them may only add/change files under allowed prefixes.
        if not _is_ancestor(repo_root, baseline_head, head):
            problems.append(
                "git HEAD %s is not a descendant of the baseline commit %s"
                % (head, baseline_head)
            )
        else:
            code, output = _git_ok(
                repo_root, "diff", "--name-only", "%s..%s" % (baseline_head, head)
            )
            if code != 0:
                problems.append("could not diff baseline..HEAD: %s" % output)
            else:
                for changed in output.splitlines():
                    normalised = _normalise(changed)
                    if normalised and not _allowed(normalised):
                        problems.append(
                            "committed change outside allowed locations: %s"
                            % normalised
                        )

    for relative, expected in sorted(expected_files.items()):
        path = repo_root / relative
        if not path.is_file():
            problems.append("missing tracked file: %s" % relative)
            continue
        actual = _sha256_file(path)
        if actual != expected:
            problems.append(
                "changed tracked file: %s (expected %s, found %s)"
                % (relative, expected, actual)
            )

    try:
        entries = _parse_porcelain_z(repo_root)
    except Exception as exc:
        return problems + ["could not read git status: %s" % exc]

    for status, path, original in entries:
        normalised = _normalise(path)
        if status == "??":
            if not _allowed(normalised):
                problems.append("untracked file outside allowed locations: %s" % normalised)
            continue
        # A working-tree change is allowed only under the GeoCAM prefixes; a
        # change to a protected pipeline file is always a failure.
        if normalised in protected or original and _normalise(original) in protected:
            detail = normalised
            if original:
                detail += " (from %s)" % _normalise(original)
            problems.append("protected working-tree change: %s [%s]" % (detail, status))
            continue
        if not _allowed(normalised):
            problems.append(
                "tracked working-tree change outside allowed locations: %s [%s]"
                % (normalised, status)
            )

    return problems


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Verify that the protected audit pipeline is untouched."
    )
    parser.add_argument(
        "--repo-root",
        default=None,
        help="Repository root. Defaults to the parent of scripts/geocam.",
    )
    parser.add_argument(
        "--baseline",
        default=str(DEFAULT_BASELINE),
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
    baseline_path = Path(args.baseline)
    if not baseline_path.is_absolute():
        baseline_path = repo_root / baseline_path

    try:
        problems = check(repo_root, baseline_path)
    except Exception as exc:
        print("Error: guard failed to run: %s" % exc, file=sys.stderr)
        return 2

    if problems:
        print("FAIL: protected pipeline guard found %d problem(s):" % len(problems))
        for problem in problems:
            print("  - %s" % problem)
        return 1

    print("PASS: protected pipeline is untouched.")
    print("  HEAD: %s" % _run_git(repo_root, "rev-parse", "HEAD").strip())
    print("  tracked files verified: %d" % len(
        json.loads(baseline_path.read_text(encoding="utf-8"))["tracked_files"]
    ))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
