"""End-to-end timings for the two example plots (card -> start -> live -> complete).

Drives the public API, exactly as the frontend does: create a run, poll the job
until it reaches a terminal state, then read the run's bundle verification and
verdict.  The protected pipeline is only ever executed by the API subprocess.

    backend\\.venv\\Scripts\\python.exe scripts\\geocam\\polish_e2e.py ^
        --base-url http://127.0.0.1:8010
"""

from __future__ import annotations

import argparse
import json
import time
import urllib.error
import urllib.request


def _get(url: str) -> dict:
    with urllib.request.urlopen(url, timeout=30) as response:  # noqa: S310
        return json.loads(response.read().decode("utf-8"))


def _post(url: str, payload: dict | None = None) -> dict:
    data = json.dumps(payload or {}).encode("utf-8")
    request = urllib.request.Request(  # noqa: S310
        url, data=data, headers={"Content-Type": "application/json"}, method="POST"
    )
    with urllib.request.urlopen(request, timeout=60) as response:  # noqa: S310
        return json.loads(response.read().decode("utf-8"))


def run_site(base: str, site_id: str) -> dict:
    created = _post("%s/api/v1/campa/sites/%s/runs" % (base, site_id))
    run_id = created["run_id"]
    started = time.perf_counter()
    deadline = started + 600
    status = "queued"
    while time.perf_counter() < deadline:
        job = _get("%s/api/v1/jobs/%s" % (base, run_id))
        status = job["status"]
        if status in {"completed", "failed", "cancelled", "interrupted"}:
            break
        time.sleep(2)
    elapsed = time.perf_counter() - started
    detail = _get("%s/api/v1/runs/%s" % (base, run_id))
    return {
        "site_id": site_id,
        "run_id": run_id,
        "status": status,
        "elapsed_s": round(elapsed, 1),
        "bundle_verified": detail.get("bundle_verified"),
        "verdict": (detail.get("verdict") or {}).get("state"),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run both example plots end to end.")
    parser.add_argument("--base-url", default="http://127.0.0.1:8010")
    parser.add_argument("--sites", nargs="*", default=["DEV-EXAMPLE", "DEV-EXAMPLE-LONG"])
    args = parser.parse_args(argv)
    base = args.base_url.rstrip("/")

    results = []
    for site_id in args.sites:
        try:
            results.append(run_site(base, site_id))
        except urllib.error.HTTPError as exc:
            results.append({"site_id": site_id, "error": "%s %s" % (exc.code, exc.reason)})

    print(json.dumps(results, indent=2))
    return 0 if all(r.get("status") == "completed" for r in results) else 1


if __name__ == "__main__":
    raise SystemExit(main())
