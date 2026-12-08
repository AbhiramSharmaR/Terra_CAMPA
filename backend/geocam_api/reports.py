"""Report/report-bundle lookup helpers (Phase 4 groundwork).

Phase 3 adds no report UI.  This module exists to fix the keying contract now:
a bundle is always identified by ``(run_id, bundle_id)`` together, never by
``bundle_id`` alone, because bundle ids are content-addressed and two identical
runs can legitimately produce the same bundle id in different run workspaces.
"""

from __future__ import annotations

from pathlib import Path


def bundle_dir(run_workspace: str | Path, run_id: str | None, bundle_id: str | None) -> Path:
    """Resolve a bundle directory, refusing to key on ``bundle_id`` alone.

    Raises ``ValueError`` when either id is missing.  Never accepts the literal
    string ``"latest"``.
    """

    if not run_id:
        raise ValueError("a bundle is always looked up with its run_id (key on (run_id, bundle_id))")
    if not bundle_id:
        raise ValueError("bundle_id is required")
    if bundle_id == "latest":
        raise ValueError("'latest' is not a valid bundle id; pass an explicit bundle id")
    workspace = Path(run_workspace).resolve()
    candidate = (workspace / "bundles" / bundle_id).resolve()
    try:
        candidate.relative_to(workspace)
    except ValueError as exc:
        raise ValueError("bundle path escapes the run workspace") from exc
    return candidate