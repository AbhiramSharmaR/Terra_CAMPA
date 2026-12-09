"""Playwright walkthrough for the offline rehearsal (Phase 4, F1).

Runs under the backend virtualenv (which has Playwright + Chromium):

    backend\\.venv\\Scripts\\python.exe scripts\\geocam\\walkthrough.py ^
        --base-url http://127.0.0.1:8000 --site DEV-EXAMPLE --run <run_id>

It blocks every non-localhost request and records it; the script exits non-zero
if any request leaves localhost or a page shows the GeoCAM error screen.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

_REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(_REPO_ROOT / "backend"))


def _is_local(url: str) -> bool:
    try:
        from geocam_api.netguard import is_local

        return is_local(url)
    except Exception:
        from urllib.parse import urlparse

        host = (urlparse(url).hostname or "").lower()
        return host in {"127.0.0.1", "localhost", "::1"}


def walk(base_url: str, site: str | None, run: str | None, timeout_ms: int = 30000) -> dict:
    from playwright.sync_api import sync_playwright

    blocked: list[str] = []
    visited: list[str] = []
    errors: list[str] = []

    paths = ["/", "/preflight", "/reports", "/provenance"]
    if site:
        paths += ["/sites/%s" % site, "/sites/%s/run" % site, "/sites/%s?run=1" % site]
    if site and run:
        paths += [
            "/sites/%s/runs/%s" % (site, run),
            "/runs/%s/detail" % run,
            "/runs/%s/provenance" % run,
        ]

    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        page = browser.new_page()

        def handler(route):
            url = route.request.url
            if _is_local(url) or url.startswith("data:") or url.startswith("about:"):
                route.continue_()
            else:
                blocked.append(url)
                route.abort()

        page.route("**/*", handler)
        for path in paths:
            url = base_url.rstrip("/") + path
            try:
                page.goto(url, wait_until="load", timeout=timeout_ms)
                page.wait_for_timeout(800)
                if page.query_selector('[data-testid="error-screen"]') is not None:
                    errors.append("%s showed the error screen" % path)
                visited.append(path)
            except Exception as exc:  # noqa: BLE001 - report, do not crash
                errors.append("%s: %s" % (path, exc))
        browser.close()

    return {
        "visited": visited,
        "blocked": blocked,
        "errors": errors,
        "ok": not blocked and not errors,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="GeoCAM offline walkthrough.")
    parser.add_argument("--base-url", default="http://127.0.0.1:8000")
    parser.add_argument("--site", default=None)
    parser.add_argument("--run", default=None)
    args = parser.parse_args(argv)
    result = walk(args.base_url, args.site, args.run)
    print(json.dumps(result, indent=2))
    if result["blocked"]:
        print("FAIL: requests left localhost: %s" % result["blocked"], file=sys.stderr)
        return 1
    if result["errors"]:
        print("FAIL: walkthrough errors: %s" % result["errors"], file=sys.stderr)
        return 1
    print("PASS: offline walkthrough left localhost untouched.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
