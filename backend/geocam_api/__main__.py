"""Entry point for ``python -m geocam_api``.

Starts uvicorn with ``geocam_api.main:app``.  Run it from ``backend/``::

    .venv\\Scripts\\python.exe -m geocam_api
"""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

import uvicorn  # noqa: E402

from geocam_api import settings  # noqa: E402


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python -m geocam_api")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8000)
    parser.add_argument("--reload", action="store_true")
    parser.add_argument(
        "--fixtures",
        action="store_true",
        help="Serve backend/tests/fixtures/campa_sites instead of data/campa_sites.",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    settings.ensure_env_loaded()
    os.environ["GEOCAM_API_HOST"] = args.host
    os.environ["GEOCAM_API_PORT"] = str(args.port)
    if args.fixtures:
        fixtures = (BACKEND / "tests" / "fixtures" / "campa_sites").resolve()
        os.environ["GEOCAM_SITES_DIR"] = str(fixtures)
    uvicorn.run(
        "geocam_api.main:app",
        host=args.host,
        port=args.port,
        reload=args.reload,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())