"""Render composed HTML to PDF with Playwright's headless Chromium.

``playwright install chromium`` is a one-time online step (see
``docs/phases/DEMO_RUNBOOK.md``).  When Chromium is unavailable the caller
keeps the HTML report and records a clear reason instead of failing.
"""

from __future__ import annotations

from pathlib import Path

_FOOTER = "<div></div>"


def chromium_available() -> tuple[bool, str | None]:
    """Return ``(available, reason)`` for the Playwright Chromium browser."""

    try:
        from playwright.sync_api import sync_playwright
    except Exception as exc:  # pragma: no cover - depends on install
        return False, "playwright is not installed in the backend venv: %s" % exc
    try:
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch()
            browser.close()
        return True, None
    except Exception as exc:  # pragma: no cover - depends on browser download
        return False, "Chromium is not available (run 'playwright install chromium'): %s" % exc


def _footer_template(run_id: str | None) -> str:
    label = run_id or "run"
    return (
        '<div style="width:100%;font-size:8px;color:#6B6B66;'
        'font-family:Helvetica,Arial,sans-serif;padding:0 12mm;">'
        'GeoCAM monitoring assessment · run ' + label + " · page "
        '<span class="pageNumber"></span>/<span class="totalPages"></span>'
        "<br/>Monitoring assessment — not an official CAMPA audit or certificate"
        "</div>"
    )


def html_to_pdf(html: str, out_path: Path, *, run_id: str | None = None) -> tuple[bool, str | None]:
    """Print ``html`` to ``out_path``; return ``(ok, reason)``."""

    try:
        from playwright.sync_api import sync_playwright
    except Exception as exc:  # pragma: no cover
        return False, "playwright is not installed: %s" % exc
    out_path.parent.mkdir(parents=True, exist_ok=True)
    try:
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch()
            page = browser.new_page()
            page.set_content(html, wait_until="load")
            page.emulate_media(media="print")
            page.pdf(
                path=str(out_path),
                format="A4",
                print_background=True,
                margin={"top": "14mm", "bottom": "16mm", "left": "14mm", "right": "14mm"},
                display_header_footer=True,
                header_template="<div></div>",
                footer_template=_footer_template(run_id),
            )
            browser.close()
        return True, None
    except Exception as exc:  # pragma: no cover - depends on browser download
        return False, "PDF rendering failed: %s" % exc
