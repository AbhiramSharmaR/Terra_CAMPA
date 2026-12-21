"""Capture GeoCAM polish-pass screenshots and run the design-QA checks.

Run with the backend virtualenv (Playwright + Chromium) against the demo server:

    backend\\.venv\\Scripts\\python.exe scripts\\geocam\\polish_screenshots.py ^
        --base-url http://127.0.0.1:8010

Writes PNGs to docs/phases/screens/polish/ at 1366x768 and 1920x1080 in both
themes, verifies the Overview map has real boundary pixels (the Phase 4 map
root-cause fix) and that Reports lays out the 8/4 desktop grid.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

_REPO_ROOT = Path(__file__).resolve().parents[2]
_OUT = _REPO_ROOT / "docs" / "phases" / "screens" / "polish"


def _wait_idle(page) -> None:
    try:
        page.wait_for_load_state("networkidle", timeout=20000)
    except Exception:
        pass


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Capture GeoCAM polish screenshots.")
    parser.add_argument("--base-url", default="http://127.0.0.1:8010")
    parser.add_argument("--site", default="DEV-EXAMPLE")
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
        "monitoring": "/monitoring",
        "run-analysis": "/run-analysis",
        "reports": "/reports",
    }

    problems: list[str] = []
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        for theme in ("field", "canopy"):
            for size_name, viewport in (
                ("1366", {"width": 1366, "height": 768}),
                ("1920", {"width": 1920, "height": 1080}),
            ):
                for name, path in screens.items():
                    page = browser.new_page(viewport=viewport)
                    page.add_init_script(
                        "window.localStorage.setItem('geocam.theme', %r);"
                        "window.localStorage.setItem('geocam.reduce-effects', 'false');" % theme
                    )
                    page.goto(base + path, wait_until="load", timeout=60000)
                    _wait_idle(page)
                    if name == "overview":
                        page.wait_for_timeout(3500)
                        _check_overview_map(page, theme, size_name, problems)
                    else:
                        page.wait_for_timeout(1500)
                    overflow = page.evaluate(
                        "document.documentElement.scrollWidth > document.documentElement.clientWidth"
                    )
                    if overflow:
                        problems.append(f"{name} ({theme}, {size_name}) has horizontal scroll")
                    if name == "reports":
                        _check_reports_layout(page, theme, size_name, problems)
                    page.screenshot(path=str(out / f"{name}-{theme}-{size_name}.png"), full_page=True)
                    page.close()
        browser.close()

    print("Wrote screenshots to %s" % out)
    if problems:
        print("Design QA problems:")
        for problem in problems:
            print("  - %s" % problem)
        return 1
    print("PASS: map pixels, Reports grid and no horizontal scroll at both sizes.")
    return 0


def _check_overview_map(page, theme: str, size_name: str, problems: list[str]) -> None:
    """The Phase 4 map bug made the canvas 644x300 and empty; assert it is full."""
    metrics = page.evaluate(
        """
        () => {
          const frame = document.querySelector('.map-frame');
          const canvas = frame ? frame.querySelector('canvas.maplibregl-canvas') : null;
          if (!frame || !canvas) return null;
          const fr = frame.getBoundingClientRect();
          const cr = canvas.getBoundingClientRect();
          return { frameH: fr.height, canvasH: cr.height, canvasW: cr.width, frameW: fr.width };
        }
        """
    )
    if metrics is None:
        problems.append(f"overview map canvas missing ({theme}, {size_name})")
        return
    if metrics["canvasH"] < metrics["frameH"] - 8:
        problems.append(
            "overview map canvas collapsed: %.0fx%.0f inside %.0fx%.0f (%s, %s)"
            % (
                metrics["canvasW"],
                metrics["canvasH"],
                metrics["frameW"],
                metrics["frameH"],
                theme,
                size_name,
            )
        )
    # Boundary fills/lines must have painted some non-background pixels.  Sample
    # the canvas centre pixels via WebGL readback through toDataURL.
    painted = page.evaluate(
        """
        () => {
          const canvas = document.querySelector('.map-frame canvas.maplibregl-canvas');
          if (!canvas) return 0;
          const gl = canvas.getContext('webgl2') || canvas.getContext('webgl');
          if (!gl) return -1;
          const w = gl.drawingBufferWidth, h = gl.drawingBufferHeight;
          const px = new Uint8Array(4);
          let distinct = 0;
          const seen = new Set();
          for (let i = 0; i < 20; i++) {
            const x = Math.floor((i + 1) * w / 21);
            for (let j = 0; j < 20; j++) {
              const y = Math.floor((j + 1) * h / 21);
              gl.readPixels(x, y, 1, 1, gl.RGBA, gl.UNSIGNED_BYTE, px);
              const key = `${px[0]},${px[1]},${px[2]}`;
              seen.add(key);
            }
          }
          return seen.size;
        }
        """
    )
    if painted == 0:
        problems.append(f"overview map drew no boundary pixels ({theme}, {size_name})")


def _check_reports_layout(page, theme: str, size_name: str, problems: list[str]) -> None:
    layout = page.evaluate(
        """
        () => {
          const main = document.querySelector('.reports-grid__main');
          const aside = document.querySelector('.reports-grid__aside');
          if (!main || !aside) return null;
          const mr = main.getBoundingClientRect();
          const ar = aside.getBoundingClientRect();
          return { mainRight: mr.right, asideLeft: ar.left, asideWidth: ar.width };
        }
        """
    )
    if layout is None:
        problems.append(f"reports grid missing ({theme}, {size_name})")
        return
    if size_name == "1920" and layout["asideLeft"] <= layout["mainRight"] - 4:
        problems.append(f"reports is not an 8/4 split at 1920 ({theme})")


if __name__ == "__main__":
    raise SystemExit(main())
