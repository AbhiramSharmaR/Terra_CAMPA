"""Cross-platform GeoCAM developer task runner (standard library only).

Mirrors the ``Makefile.geocam`` targets without requiring GNU make on Windows::

    python scripts/geocam/tasks.py setup
    python scripts/geocam/tasks.py api          # real data/campa_sites
    python scripts/geocam/tasks.py api-fixtures  # backend test fixtures
    python scripts/geocam/tasks.py dev           # real API + Vite, both stopped on Ctrl+C
    python scripts/geocam/tasks.py dev --fixtures
    python scripts/geocam/tasks.py web
    python scripts/geocam/tasks.py types
    python scripts/geocam/tasks.py test
    python scripts/geocam/tasks.py reindex
    python scripts/geocam/tasks.py guard
    python scripts/geocam/tasks.py rehearse          # offline end-to-end rehearsal
    python scripts/geocam/tasks.py fallback --site DEV-EXAMPLE
    python scripts/geocam/tasks.py demo              # build + serve + open /preflight

The protected audit pipeline is never invoked by these tasks except through the
API, which runs it as a subprocess via ``GEOCAM_PIPELINE_PYTHON`` (environment or
``backend/.env``).
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.request
import webbrowser
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
BACKEND = ROOT / "backend"
FRONTEND = ROOT / "frontend"
WINDOWS = os.name == "nt"

API_HOST = "127.0.0.1"
API_PORT = 8000
API_HEALTH = "http://%s:%d/api/v1/health" % (API_HOST, API_PORT)
WEB_URL = "http://localhost:5173"


def _backend_python() -> str:
    if WINDOWS:
        return str(BACKEND / ".venv" / "Scripts" / "python.exe")
    return str(BACKEND / ".venv" / "bin" / "python")


def _bootstrap_python() -> str:
    return "python" if WINDOWS else "python3"


def _npm() -> str:
    return "npm.cmd" if WINDOWS else "npm"


def _run(command: list[str], cwd: Path | None = None) -> int:
    printable = " ".join(command)
    print("+ %s" % printable, flush=True)
    return subprocess.call(command, cwd=str(cwd) if cwd else None)


def _run_ok(command: list[str], cwd: Path | None = None) -> None:
    code = _run(command, cwd=cwd)
    if code != 0:
        raise SystemExit(code)


def _read_dotenv(path: Path) -> dict[str, str]:
    values: dict[str, str] = {}
    if not path.is_file():
        return values
    try:
        for line in path.read_text(encoding="utf-8").splitlines():
            stripped = line.strip()
            if not stripped or stripped.startswith("#") or "=" not in stripped:
                continue
            key, _, value = stripped.partition("=")
            value = value.strip()
            if len(value) >= 2 and value[0] == value[-1] and value[0] in {'"', "'"}:
                value = value[1:-1]
            values[key.strip()] = value
    except OSError:
        return values
    return values


def _pipeline_python() -> str | None:
    return os.environ.get("GEOCAM_PIPELINE_PYTHON") or _read_dotenv(
        BACKEND / ".env"
    ).get("GEOCAM_PIPELINE_PYTHON")


def _check_pipeline_python() -> bool:
    value = _pipeline_python()
    if not value:
        print(
            "GeoCAM: GEOCAM_PIPELINE_PYTHON is not set.\n"
            "Add this line to backend/.env (once):\n"
            "  GEOCAM_PIPELINE_PYTHON=C:\\path\\to\\geospectra-app\\python.exe\n"
            "Then re-run `python scripts/geocam/tasks.py dev`.",
            flush=True,
        )
        return False
    if not Path(value).is_file():
        print(
            "GeoCAM: GEOCAM_PIPELINE_PYTHON points at %s, which does not exist.\n"
            "Fix the path in backend/.env." % value,
            flush=True,
        )
        return False
    return True


def _api_command(*extra: str, port: int = API_PORT) -> list[str]:
    return [
        _backend_python(),
        str(BACKEND / "scripts" / "run_api.py"),
        "--host",
        API_HOST,
        "--port",
        str(port),
        *extra,
    ]


def _wait_for_health(port: int = API_PORT, timeout: float = 45.0) -> bool:
    url = "http://%s:%d/api/v1/health" % (API_HOST, port)
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            with urllib.request.urlopen(url, timeout=2) as response:
                if response.status == 200:
                    return True
        except (urllib.error.URLError, OSError, ValueError):
            time.sleep(0.5)
    return False


def task_setup(_: argparse.Namespace) -> None:
    _run_ok([_bootstrap_python(), "-m", "venv", str(BACKEND / ".venv")])
    _run_ok([_backend_python(), "-m", "pip", "install", "--upgrade", "pip"])
    _run_ok(
        [_backend_python(), "-m", "pip", "install", "-r", str(BACKEND / "requirements.txt")]
    )
    # One-time online step: the Chromium browser used to render report PDFs.
    _run([_backend_python(), "-m", "playwright", "install", "chromium"])
    _run_ok([_npm(), "install"], cwd=FRONTEND)


def task_api(args: argparse.Namespace) -> None:
    extra = ["--fixtures"] if getattr(args, "fixtures", False) else ["--reload"]
    _run_ok(_api_command(*extra))


def task_api_fixtures(_: argparse.Namespace) -> None:
    _run_ok(_api_command("--fixtures"))


def task_web(_: argparse.Namespace) -> None:
    _run_ok([_npm(), "run", "dev"], cwd=FRONTEND)


def task_dev(args: argparse.Namespace) -> None:
    """Start the API (real data by default) and Vite; stop both on Ctrl+C."""

    fixtures = bool(getattr(args, "fixtures", False))
    # The API can start without the pipeline interpreter, but a real dev session
    # cannot run a site, so check before starting anything.
    if not _check_pipeline_python():
        raise SystemExit(2)

    api = subprocess.Popen(_api_command(*(["--fixtures"] if fixtures else [])), cwd=str(ROOT))
    web = None
    try:
        print("GeoCAM dev: waiting for %s …" % API_HEALTH, flush=True)
        if not _wait_for_health():
            print("GeoCAM dev: the API did not become healthy; stopping.", flush=True)
            raise SystemExit(1)
        web = subprocess.Popen([_npm(), "run", "dev"], cwd=str(FRONTEND))
        print(
            "GeoCAM dev ready:\n"
            "  API:  http://%s:%d  (%s)\n"
            "  Open: %s"
            % (
                API_HOST,
                API_PORT,
                "fixtures" if fixtures else "real data/campa_sites",
                WEB_URL,
            ),
            flush=True,
        )
        while True:
            if api.poll() is not None:
                print("API process exited; stopping web.", flush=True)
                break
            if web.poll() is not None:
                print("Web process exited; stopping API.", flush=True)
                break
            time.sleep(0.5)
    except KeyboardInterrupt:
        print("\nStopping GeoCAM dev processes…", flush=True)
    finally:
        for process in (web, api):
            if process is not None and process.poll() is None:
                process.terminate()
        for process in (web, api):
            if process is None:
                continue
            try:
                process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                process.kill()


def task_types(_: argparse.Namespace) -> None:
    _run_ok([_backend_python(), str(BACKEND / "scripts" / "export_openapi.py")])
    _run_ok([_npm(), "run", "types"], cwd=FRONTEND)


def task_reindex(args: argparse.Namespace) -> None:
    command = [_backend_python(), "-m", "geocam_api.reindex"]
    run_id = getattr(args, "run", None)
    if run_id:
        command.extend(["--run", run_id])
    _run_ok(command, cwd=BACKEND)


def task_test(_: argparse.Namespace) -> None:
    _run_ok([_backend_python(), "-m", "pytest", "backend/tests", "-q", "-m", "not slow"])
    _run_ok([_npm(), "run", "test"], cwd=FRONTEND)


def task_guard(_: argparse.Namespace) -> None:
    _run_ok(
        [_backend_python(), str(ROOT / "scripts" / "geocam" / "check_pipeline_untouched.py")]
    )


# ---------------------------------------------------------------------------
# Demo hardening (Phase 4, F)
# ---------------------------------------------------------------------------

_UNREACHABLE_PROXY = "http://127.0.0.1:9"


def _offline_env() -> dict[str, str]:
    env = os.environ.copy()
    for key in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "http_proxy", "https_proxy", "all_proxy"):
        env[key] = _UNREACHABLE_PROXY
    env["NO_PROXY"] = "127.0.0.1,localhost,::1"
    env["no_proxy"] = "127.0.0.1,localhost,::1"
    return env


def _http_json(method: str, url: str, payload: dict | None = None, timeout: float = 60.0):
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    request = urllib.request.Request(
        url, data=data, method=method, headers={"Content-Type": "application/json"}
    )
    with urllib.request.urlopen(request, timeout=timeout) as response:
        body = response.read().decode("utf-8")
    return json.loads(body) if body else None


def _registered_sites() -> list[str]:
    root = ROOT / "data" / "campa_sites"
    sites: list[str] = []
    if not root.is_dir():
        return sites
    for entry in sorted(root.iterdir()):
        if entry.is_dir() and (entry / "site.json").is_file() and not (entry / ".geocam_fixture").is_file():
            sites.append(entry.name)
    return sites


def _latest_verified_run(site_id: str) -> dict | None:
    """Scan runs/ for the newest completed, verified run of a site."""

    runs_root = ROOT / "runs"
    best: dict | None = None
    if not runs_root.is_dir():
        return None
    for entry in sorted(runs_root.iterdir()):
        request_path = entry / "request.json"
        job_path = entry / "job.json"
        if not (entry.is_dir() and request_path.is_file() and job_path.is_file()):
            continue
        try:
            request = json.loads(request_path.read_text(encoding="utf-8"))
            job = json.loads(job_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if request.get("site_id") != site_id or request.get("mode") == "replay":
            continue
        steps = job.get("steps") or []
        verified = any(s.get("stage") == "verify_bundle" and s.get("status") == "completed" for s in steps)
        completed = job.get("status") == "completed" or (
            steps and all(s.get("status") == "completed" for s in steps)
        )
        if not (completed and verified):
            continue
        created = job.get("created_at") or ""
        if best is None or created > best["created_at"]:
            bundle_id = next((s.get("bundle_id") for s in steps if s.get("stage") == "run_audit" and s.get("bundle_id")), None)
            best = {"run_id": entry.name, "created_at": created, "bundle_id": bundle_id}
    return best


def task_fallback(args: argparse.Namespace) -> None:
    site_id = getattr(args, "site", None)
    if not site_id:
        raise SystemExit("fallback requires --site <site_id>")
    run = _latest_verified_run(site_id)
    if run is None:
        raise SystemExit("no completed, verified run found for %s" % site_id)
    fallback_path = ROOT / "runs" / "_fallback.json"
    data: dict = {}
    if fallback_path.is_file():
        try:
            data = json.loads(fallback_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            data = {}
    data[site_id] = {
        "site_id": site_id,
        "run_id": run["run_id"],
        "bundle_id": run["bundle_id"],
        "reports": [],
        "designated_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
    }
    fallback_path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    print("GeoCAM fallback: %s -> run %s (bundle %s)" % (site_id, run["run_id"], run["bundle_id"]))


def task_rehearse(args: argparse.Namespace) -> None:
    """Offline end-to-end rehearsal (F1)."""

    if not _check_pipeline_python():
        raise SystemExit(2)
    sites = [s.strip() for s in (getattr(args, "sites", None) or "").split(",") if s.strip()]
    if not sites:
        sites = _registered_sites()
    if not sites:
        raise SystemExit("no registered sites to rehearse")

    port = int(getattr(args, "port", None) or API_PORT)
    base = "http://%s:%d" % (API_HOST, port)
    env = _offline_env()
    results: dict = {"started_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "port": port, "sites": {}}
    api = subprocess.Popen(_api_command(port=port), cwd=str(ROOT), env=env)
    try:
        print("GeoCAM rehearse: waiting for %s/api/v1/health (offline proxy %s) …" % (base, _UNREACHABLE_PROXY))
        if not _wait_for_health(port=port):
            results["ok"] = False
            results["error"] = "API did not become healthy"
            return
        steps_ok = True
        first_run = None
        for site in sites:
            site_result: dict = {}
            try:
                started = time.time()
                created = _http_json("POST", "%s/api/v1/campa/sites/%s/runs" % (base, site), {})
                run_id = created["run_id"]
                if first_run is None:
                    first_run = (site, run_id)
                while True:
                    job = _http_json("GET", "%s/api/v1/jobs/%s" % (base, run_id))
                    if job["status"] in {"completed", "failed", "cancelled", "interrupted"}:
                        break
                    time.sleep(2.0)
                site_result["run_id"] = run_id
                site_result["status"] = job["status"]
                site_result["run_seconds"] = round(time.time() - started, 1)
                if job["status"] == "completed":
                    _http_json("POST", "%s/api/v1/runs/%s/reports/pipeline" % (base, run_id), {})
                    _http_json("POST", "%s/api/v1/runs/%s/reports/assessment" % (base, run_id))
                    verify = _http_json("POST", "%s/api/v1/runs/%s/provenance/verify" % (base, run_id))
                    site_result["verification"] = [r.get("status") for r in verify.get("results", [])]
                else:
                    steps_ok = False
            except Exception as exc:  # noqa: BLE001
                site_result["error"] = str(exc)
                steps_ok = False
            results["sites"][site] = site_result

        walkthrough_cmd = [_backend_python(), str(ROOT / "scripts" / "geocam" / "walkthrough.py"), "--base-url", base]
        if first_run:
            walkthrough_cmd += ["--site", first_run[0], "--run", first_run[1]]
        print("+ %s" % " ".join(walkthrough_cmd))
        walk = subprocess.run(walkthrough_cmd, env=env, capture_output=True, text=True)
        results["walkthrough"] = {"returncode": walk.returncode, "stdout": walk.stdout[-2000:], "stderr": walk.stderr[-1000:]}
        blocked = []
        try:
            blocked = json.loads(walk.stdout).get("blocked", [])
        except Exception:  # noqa: BLE001
            pass
        results["ok"] = bool(steps_ok and walk.returncode == 0 and not blocked)
        results["blocked_requests"] = blocked
    finally:
        results["finished_utc"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
        target = ROOT / "geocam_cache" / "rehearsal" / "latest.json"
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(json.dumps(results, indent=2) + "\n", encoding="utf-8")
        if api.poll() is None:
            api.terminate()
            try:
                api.wait(timeout=10)
            except subprocess.TimeoutExpired:
                api.kill()
    print(json.dumps(results, indent=2))
    if not results.get("ok"):
        raise SystemExit(1)


def task_demo(args: argparse.Namespace) -> None:
    """Build the frontend, serve it from FastAPI, open /preflight."""

    if not _check_pipeline_python():
        raise SystemExit(2)
    _run_ok([_npm(), "run", "build"], cwd=FRONTEND)
    api = subprocess.Popen(_api_command(), cwd=str(ROOT))
    try:
        if not _wait_for_health():
            print("GeoCAM demo: the API did not become healthy; stopping.", flush=True)
            raise SystemExit(1)
        url = "http://%s:%d/preflight" % (API_HOST, API_PORT)
        print(
            "GeoCAM demo ready.\n"
            "  Preflight: %s\n"
            "  Open this first and confirm 'Ready for demo'.\n\n"
            "Walkthrough:\n"
            "  1. Preflight — every item green.\n"
            "  2. Overview — three registered sites.\n"
            "  3. Site -> Run Monitoring Analysis -> watch truthful stages.\n"
            "  4. Workspace — layers, before/after, trajectory, assessment.\n"
            "  5. Generate report — pipeline report and GeoCAM assessment.\n"
            "  6. Data & provenance — verify the hash chain.\n"
            "  Fallback: on a failed live run, open the labelled replay.\n"
            % url,
            flush=True,
        )
        try:
            webbrowser.open(url)
        except Exception:  # noqa: BLE001
            pass
        while api.poll() is None:
            time.sleep(0.5)
    except KeyboardInterrupt:
        pass
    finally:
        if api.poll() is None:
            api.terminate()
            try:
                api.wait(timeout=10)
            except subprocess.TimeoutExpired:
                api.kill()


TASKS = {
    "setup": task_setup,
    "api": task_api,
    "api-fixtures": task_api_fixtures,
    "dev": task_dev,
    "web": task_web,
    "types": task_types,
    "test": task_test,
    "reindex": task_reindex,
    "guard": task_guard,
    "rehearse": task_rehearse,
    "fallback": task_fallback,
    "demo": task_demo,
}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="GeoCAM developer tasks.")
    parser.add_argument("task", choices=sorted(TASKS))
    parser.add_argument(
        "--fixtures",
        action="store_true",
        help="For dev/api: use the backend test fixtures instead of real data.",
    )
    parser.add_argument("--run", default=None, help="For reindex: a single run id.")
    parser.add_argument("--sites", default=None, help="For rehearse: comma-separated site ids.")
    parser.add_argument("--site", default=None, help="For fallback: the site id.")
    parser.add_argument("--port", type=int, default=None, help="For rehearse/demo: API port.")
    args = parser.parse_args(argv)
    TASKS[args.task](args)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())