"""Phase 4 guard ancestry tests.

The Phase 1-3 guard forbade any HEAD change.  Phase 4 accepts new commits as
long as the baseline commit is an ancestor of HEAD, every committed change is
under an allowed prefix, protected files still match their baseline hashes and
the working tree carries no protected change.

These tests build throwaway git repositories so the ancestry logic is exercised
without touching the real repository.
"""

from __future__ import annotations

import hashlib
import importlib.util
import json
import subprocess
from pathlib import Path

import pytest

_REPO_ROOT = Path(__file__).resolve().parents[2]
_GUARD_PATH = _REPO_ROOT / "scripts" / "geocam" / "check_pipeline_untouched.py"


def _load_guard():
    spec = importlib.util.spec_from_file_location("geocam_guard", _GUARD_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


guard = _load_guard()


def _git(repo: Path, *args: str) -> str:
    completed = subprocess.run(
        ["git", *args],
        cwd=str(repo),
        check=True,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    return completed.stdout


def _git_quiet(repo: Path, *args: str) -> int:
    return subprocess.run(
        ["git", *args],
        cwd=str(repo),
        check=False,
        capture_output=True,
        text=True,
    ).returncode


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    digest.update(path.read_bytes())
    return digest.hexdigest()


_PROTECTED = {
    "src/audit/pipeline.py": "VALUE = 1\n",
    "docs/notes.txt": "notes\n",
}


@pytest.fixture()
def repo(tmp_path: Path) -> Path:
    root = tmp_path / "repo"
    root.mkdir()
    _git(root, "init")
    _git(root, "config", "user.email", "test@example.com")
    _git(root, "config", "user.name", "Test")
    _git(root, "config", "commit.gpgsign", "false")
    for relative, content in _PROTECTED.items():
        path = root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
    _git(root, "add", "-A")
    _git(root, "commit", "-m", "baseline")
    return root


def _baseline(repo: Path, path: Path) -> Path:
    tracked = {relative: _sha256(repo / relative) for relative in _PROTECTED}
    head = _git(repo, "rev-parse", "HEAD").strip()
    payload = {
        "git_head": head,
        "tracked_files": tracked,
    }
    path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    return path


def test_guard_passes_when_baseline_is_ancestor_and_adds_allowed_files(repo: Path) -> None:
    baseline = _baseline(repo, repo.parent / "baseline.json")
    (repo / "backend").mkdir()
    (repo / "backend" / "feature.py").write_text("x = 1\n", encoding="utf-8")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-m", "add allowed backend file")

    assert guard.check(repo, baseline) == []


def test_guard_passes_with_untracked_allowed_files(repo: Path) -> None:
    baseline = _baseline(repo, repo.parent / "baseline.json")
    (repo / "frontend").mkdir()
    (repo / "frontend" / "new.ts").write_text("export {}\n", encoding="utf-8")

    assert guard.check(repo, baseline) == []


def test_guard_fails_when_commit_touches_a_protected_file(repo: Path) -> None:
    baseline = _baseline(repo, repo.parent / "baseline.json")
    (repo / "src" / "audit" / "pipeline.py").write_text("VALUE = 2\n", encoding="utf-8")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-m", "change protected file")

    problems = guard.check(repo, baseline)
    assert any("pipeline.py" in problem for problem in problems), problems


def test_guard_fails_when_head_is_not_a_descendant(repo: Path) -> None:
    baseline = _baseline(repo, repo.parent / "baseline.json")
    # Build an unrelated orphan history so the baseline commit is not an ancestor.
    _git(repo, "checkout", "--orphan", "other")
    _git(repo, "rm", "-rf", "--cached", ".")
    (repo / "backend").mkdir(exist_ok=True)
    (repo / "backend" / "orphan.py").write_text("x = 1\n", encoding="utf-8")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-m", "orphan commit")

    problems = guard.check(repo, baseline)
    assert any("not a descendant" in problem for problem in problems), problems


def test_guard_fails_on_working_tree_change_to_protected_file(repo: Path) -> None:
    baseline = _baseline(repo, repo.parent / "baseline.json")
    (repo / "docs" / "notes.txt").write_text("edited\n", encoding="utf-8")

    problems = guard.check(repo, baseline)
    assert any("protected working-tree change" in problem for problem in problems), problems


def test_guard_fails_on_untracked_file_outside_allowed_locations(repo: Path) -> None:
    baseline = _baseline(repo, repo.parent / "baseline.json")
    (repo / "rogue.txt").write_text("nope\n", encoding="utf-8")

    problems = guard.check(repo, baseline)
    assert any("untracked file outside allowed locations" in problem for problem in problems), problems
