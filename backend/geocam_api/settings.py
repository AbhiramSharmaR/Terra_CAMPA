"""Resolved runtime settings for the GeoCAM API.

Every path is derived from this package's location, never from the current
working directory, so the API behaves identically whether it is launched from
the repository root, from ``backend/`` or from anywhere else.

``backend/.env`` is read (never overriding variables that are already set) so a
developer can set ``GEOCAM_PIPELINE_PYTHON`` once instead of in every terminal.
"""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

# settings.py -> geocam_api -> backend -> repository root
REPO_ROOT = Path(__file__).resolve().parents[2]
BACKEND_DIR = REPO_ROOT / "backend"
FRONTEND_DIR = REPO_ROOT / "frontend"
ENV_FILE = BACKEND_DIR / ".env"

_LOADED = False


def load_dotenv(path: Path | None = None) -> None:
    """Read ``backend/.env`` into ``os.environ`` without overriding existing keys.

    Deliberately tiny (no dependency): ``KEY=VALUE`` lines, ``#`` comments and
    optional surrounding quotes.  A malformed line is ignored rather than
    aborting startup.
    """

    target = Path(path) if path is not None else ENV_FILE
    if not target.is_file():
        return
    try:
        raw = target.read_text(encoding="utf-8")
    except OSError:
        return
    for line in raw.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#") or "=" not in stripped:
            continue
        key, _, value = stripped.partition("=")
        key = key.strip()
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in {'"', "'"}:
            value = value[1:-1]
        if key and key not in os.environ:
            os.environ[key] = value


def ensure_env_loaded() -> None:
    global _LOADED
    if not _LOADED:
        load_dotenv()
        _LOADED = True


def sites_dir() -> Path:
    """Registry root: ``GEOCAM_SITES_DIR`` or ``<repo>/data/campa_sites``."""

    configured = os.environ.get("GEOCAM_SITES_DIR")
    if configured:
        return Path(configured).expanduser().resolve()
    return (REPO_ROOT / "data" / "campa_sites").resolve()


def runs_dir() -> Path:
    """Run store root: ``GEOCAM_RUNS_DIR`` or ``<repo>/runs``."""

    configured = os.environ.get("GEOCAM_RUNS_DIR")
    if configured:
        return Path(configured).expanduser().resolve()
    return (REPO_ROOT / "runs").resolve()


def cache_dir() -> Path:
    """Shared preview cache: ``GEOCAM_CACHE_DIR`` or ``<repo>/geocam_cache``."""

    configured = os.environ.get("GEOCAM_CACHE_DIR")
    if configured:
        return Path(configured).expanduser().resolve()
    return (REPO_ROOT / "geocam_cache").resolve()


def fixture_mode() -> bool:
    """True when the registry is the backend test-fixture registry."""

    configured = os.environ.get("GEOCAM_SITES_DIR")
    if not configured:
        return False
    try:
        return Path(configured).resolve() == (
            BACKEND_DIR / "tests" / "fixtures" / "campa_sites"
        ).resolve()
    except OSError:
        return False


@dataclass
class PipelinePythonInfo:
    configured: bool
    path: str | None
    exists: bool
    version: str | None
    runs_enabled: bool
    disabled_reason: str | None


def _probe_version(path: str) -> tuple[bool, str | None]:
    try:
        completed = subprocess.run(
            [path, "--version"],
            capture_output=True,
            text=True,
            timeout=15,
            encoding="utf-8",
            errors="replace",
        )
    except (OSError, subprocess.SubprocessError) as exc:
        return False, str(exc)
    output = (completed.stdout or completed.stderr or "").strip()
    if completed.returncode != 0:
        return False, output or ("exit code %d" % completed.returncode)
    return True, output.splitlines()[0] if output else None


def pipeline_python_info(*, probe: bool = True) -> PipelinePythonInfo:
    """Describe ``GEOCAM_PIPELINE_PYTHON`` (the protected pipeline interpreter)."""

    ensure_env_loaded()
    raw = os.environ.get("GEOCAM_PIPELINE_PYTHON")
    if not raw:
        return PipelinePythonInfo(
            configured=False,
            path=None,
            exists=False,
            version=None,
            runs_enabled=False,
            disabled_reason=(
                "GEOCAM_PIPELINE_PYTHON is not set; add it to backend/.env or the "
                "environment to enable pipeline runs"
            ),
        )
    path = str(Path(raw).expanduser())
    exists = Path(path).is_file()
    if not exists:
        return PipelinePythonInfo(
            configured=True,
            path=path,
            exists=False,
            version=None,
            runs_enabled=False,
            disabled_reason=(
                "GEOCAM_PIPELINE_PYTHON points at %s, which does not exist" % path
            ),
        )
    version: str | None = None
    if probe:
        ok, version = _probe_version(path)
        if not ok:
            return PipelinePythonInfo(
                configured=True,
                path=path,
                exists=True,
                version=version,
                runs_enabled=False,
                disabled_reason=(
                    "GEOCAM_PIPELINE_PYTHON (%s) does not run --version: %s"
                    % (path, version)
                ),
            )
    return PipelinePythonInfo(
        configured=True,
        path=path,
        exists=True,
        version=version,
        runs_enabled=True,
        disabled_reason=None,
    )


def startup_summary(*, host: str = "127.0.0.1", port: int = 8000) -> dict[str, object]:
    """One clear summary block for the startup log."""

    ensure_env_loaded()
    from .sites.registry import SiteRegistry

    registry = SiteRegistry(sites_dir())
    pipeline = pipeline_python_info()
    return {
        "api_url": "http://%s:%d" % (host, port),
        "docs_url": "http://%s:%d/docs" % (host, port),
        "sites_dir": str(sites_dir()),
        "site_count": len(registry.site_ids()),
        "runs_dir": str(runs_dir()),
        "pipeline_python": pipeline.path,
        "pipeline_python_exists": pipeline.exists,
        "pipeline_python_version": pipeline.version,
        "runs_enabled": pipeline.runs_enabled,
        "runs_disabled_reason": pipeline.disabled_reason,
        "fixture_mode": fixture_mode(),
    }


def log_startup_summary(*, host: str = "127.0.0.1", port: int = 8000) -> dict[str, object]:
    summary = startup_summary(host=host, port=port)
    lines = [
        "GeoCAM API",
        "  API URL:        %s  (docs: %s)" % (summary["api_url"], summary["docs_url"]),
        "  Sites dir:      %s  (%d site(s))"
        % (summary["sites_dir"], summary["site_count"]),
        "  Runs dir:       %s" % summary["runs_dir"],
        "  Pipeline python: %s"
        % (summary["pipeline_python"] or "<not set>"),
        "  Pipeline exists: %s  version: %s"
        % (
            "yes" if summary["pipeline_python_exists"] else "no",
            summary["pipeline_python_version"] or "n/a",
        ),
        "  Fixture mode:   %s" % ("on" if summary["fixture_mode"] else "off"),
    ]
    if summary["runs_enabled"]:
        lines.append("  Runs:           enabled")
    else:
        lines.append("  Runs:           DISABLED - %s" % summary["runs_disabled_reason"])
    sys.stderr.write("\n".join(lines) + "\n")
    sys.stderr.flush()
    return summary


# ---------------------------------------------------------------------------
# Per-run environment capture (Phase 4, A3)
# ---------------------------------------------------------------------------

#: ``{interpreter_path: (sha256_hex | None, source_label | None)}``.  The
#: environment fingerprint is computed once per interpreter per API process.
_ENV_FINGERPRINT_CACHE: dict[str, tuple[str | None, str | None]] = {}


def _pipeline_env_fingerprint(python: str) -> tuple[str | None, str | None]:
    """Hash ``pip freeze`` (falling back to ``conda list --export``)."""

    candidates = [
        ([python, "-m", "pip", "freeze"], "pip freeze"),
        (["conda", "list", "--export"], "conda list --export"),
    ]
    for command, source in candidates:
        try:
            completed = subprocess.run(
                command,
                capture_output=True,
                text=True,
                timeout=120,
                encoding="utf-8",
                errors="replace",
            )
        except (OSError, subprocess.SubprocessError):
            continue
        stream = (completed.stdout or "").strip()
        if completed.returncode == 0 and stream:
            digest = hashlib.sha256(stream.encode("utf-8")).hexdigest()
            return digest, source
    return None, None


def env_fingerprint(python: str | None = None) -> tuple[str | None, str | None]:
    """Return ``(sha256, source)`` for the pipeline environment, cached."""

    ensure_env_loaded()
    info = pipeline_python_info(probe=False)
    target = python or info.path
    if not target:
        return None, None
    if target not in _ENV_FINGERPRINT_CACHE:
        _ENV_FINGERPRINT_CACHE[target] = _pipeline_env_fingerprint(target)
    return _ENV_FINGERPRINT_CACHE[target]


def _git(args: list[str]) -> subprocess.CompletedProcess[str] | None:
    try:
        return subprocess.run(
            ["git", *args],
            cwd=str(REPO_ROOT),
            capture_output=True,
            text=True,
            timeout=30,
            encoding="utf-8",
            errors="replace",
        )
    except (OSError, subprocess.SubprocessError):
        return None


def protected_paths() -> set[str]:
    """Baseline protected paths, relative and forward-slashed."""

    baseline = REPO_ROOT / "docs" / "phases" / "PROTECTED_BASELINE.json"
    if not baseline.is_file():
        return set()
    try:
        payload = json.loads(baseline.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return set()
    tracked = payload.get("tracked_files")
    if not isinstance(tracked, dict):
        return set()
    return {str(path).replace("\\", "/") for path in tracked}


def repo_state() -> tuple[str | None, bool | None]:
    """Return ``(head, protected_clean)`` for the repository."""

    head_result = _git(["rev-parse", "HEAD"])
    head = (head_result.stdout or "").strip() if head_result and head_result.returncode == 0 else None
    protected = protected_paths()
    if not protected:
        return head, None
    status = _git(["status", "--porcelain=v1", "--untracked-files=no"])
    if status is None or status.returncode != 0:
        return head, None
    for line in (status.stdout or "").splitlines():
        candidate = line[3:].strip().replace("\\", "/")
        if candidate in protected:
            return head, False
    return head, True


def capture_environment(
    *,
    config_sha256: str | None,
    cache_key: str | None,
) -> dict[str, object]:
    """Build the per-run environment capture stored in ``request.json``."""

    from . import __version__

    info = pipeline_python_info()
    fingerprint, fingerprint_source = env_fingerprint(info.path)
    head, protected_clean = repo_state()
    return {
        "api_version": __version__,
        "pipeline_python": info.path,
        "pipeline_python_version": info.version,
        "env_fingerprint": fingerprint,
        "env_fingerprint_source": fingerprint_source,
        "repo_head": head,
        "protected_clean": protected_clean,
        "config_sha256": config_sha256,
        "cache_key": cache_key,
    }