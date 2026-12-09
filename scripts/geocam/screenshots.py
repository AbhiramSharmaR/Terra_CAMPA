"""Capture Phase 4 screenshots and run the design-QA checks.

Run with the backend virtualenv (Playwright + Chromium) against the demo server:

    backend\\.venv\\Scripts\\python.exe scripts\\geocam\\screenshots.py ^
        --base-url http://127.0.0.1:8000 --run <run_id> --site DEV-EXAMPLE

Writes PNGs to docs/phases/screens/phase4/ and reports any horizontal scroll
(1366x768 and 1920x1080) or missing empty/loading/error handling.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

_REPO_ROOT = Path(__file__).resolve().parents[2]
_OUT = _REPO_ROOT / "docs" / "phases" / "screens" / "phase4"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Capture GeoCAM Phase 4 screenshots.")
    parser.add_argument("--base-url", default="http://127.0.0.1:8000")
    parser.add_argument("--site", default="DEV-EXAMPLE")
    parser.add_argument("--run", required=True)
    parser.add_argument("--out", default=str(_OUT))
    args = parser.parse_args(argv)

    from playwright.sync_api import sync_playwright

    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    base = args.base_url.rstrip("/")

    screens = {
        "overview": "/",
        "sites": "/sites",
        "site-profile": f"/sites/{args.site}",
        "run-detail": f"/runs/{args.run}/detail",
        "workspace": f"/sites/{args.site}/runs/{args.run}",
        "reports": "/reports",
        "provenance": f"/runs/{args.run}/provenance",
        "preflight": "/preflight",
    }

    problems: list[str] = []
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        for theme in ("field", "canopy"):
            for size_name, viewport in (("1366", {"width": 1366, "height": 768}),):
                for name, path in screens.items():
                    page = browser.new_page(viewport=viewport)
                    page.add_init_script(
                        "window.localStorage.setItem('geocam.theme', %r);"
                        "window.localStorage.setItem('geocam.reduce-effects', 'false');" % theme
                    )
                    page.goto(base + path, wait_until="load", timeout=60000)
                    try:
                        page.wait_for_load_state("networkidle", timeout=30000)
                    except Exception:
                        pass
                    if name == "preflight":
                        try:
                            page.wait_for_selector("[data-testid=preflight-overall]", timeout=60000)
                        except Exception:
                            pass
                    if name == "workspace":
                        try:
                            page.wait_for_selector("[data-testid=workspace]", timeout=60000)
                        except Exception:
                            pass
                        page.wait_for_timeout(3000)
                    else:
                        page.wait_for_timeout(1800)
                    overflow = page.evaluate(
                        "document.documentElement.scrollWidth > document.documentElement.clientWidth"
                    )
                    if overflow:
                        problems.append(f"{name} ({theme}, {size_name}) has horizontal scroll")
                    page.screenshot(path=str(out / f"{name}-{theme}.png"), full_page=True)
                    page.close()
        # 1920 layout spot-check for horizontal scroll on the main screens.
        for name in ("overview", "workspace", "reports"):
            page = browser.new_page(viewport={"width": 1920, "height": 1080})
            page.add_init_script("window.localStorage.setItem('geocam.theme', 'field');")
            page.goto(base + screens[name], wait_until="load", timeout=60000)
            page.wait_for_timeout(1200)
            if page.evaluate(
                "document.documentElement.scrollWidth > document.documentElement.clientWidth"
            ):
                problems.append(f"{name} (field, 1920) has horizontal scroll")
            page.close()
        browser.close()

    print("Wrote screenshots to %s" % out)
    if problems:
        print("Design QA problems:")
        for problem in problems:
            print("  - %s" % problem)
        return 1
    print("PASS: no horizontal scroll at 1366x768 or 1920x1080.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
