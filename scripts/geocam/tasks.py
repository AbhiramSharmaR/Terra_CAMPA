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

The protected audit pipeline is never invoked by these tasks except through the
API, which runs it as a subprocess via ``GEOCAM_PIPELINE_PYTHON`` (environment or
``backend/.env``).
"""

from __future__ import annotations

import argparse
import os
import subprocess
import sys
import time
import urllib.error
import urllib.request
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


def _api_command(*extra: str) -> list[str]:
    return [
        _backend_python(),
        str(BACKEND / "scripts" / "run_api.py"),
        "--host",
        API_HOST,
        "--port",
        str(API_PORT),
        *extra,
    ]


def _wait_for_health(timeout: float = 45.0) -> bool:
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            with urllib.request.urlopen(API_HEALTH, timeout=2) as response:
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
    args = parser.parse_args(argv)
    TASKS[args.task](args)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())