"""Bootstrap the GeoCAM onboarding CLI on the repository's import path.

The onboarding CLI lives in ``backend/geocam_api/onboard.py`` and is normally
run as ``python -m geocam_api.onboard`` from the ``backend`` folder (or with
``PYTHONPATH=backend``). This wrapper lets you run it from the repository root
with the backend virtual environment, without changing the working directory
(so the default ``data/audit`` and ``data/campa_sites`` paths resolve against
the repository root)::

    backend\\.venv\\Scripts\\python.exe scripts\\geocam\\onboard.py --help
    backend\\.venv\\Scripts\\python.exe scripts\\geocam\\onboard.py init --site-id ... --boundary ... --record ...
    backend\\.venv\\Scripts\\python.exe scripts\\geocam\\onboard.py finalize <SITE>

It is a thin shim: every argument is passed unchanged to the CLI, and the exit
code is preserved.
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
BACKEND = ROOT / "backend"
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from geocam_api.onboard import main  # noqa: E402


if __name__ == "__main__":
    raise SystemExit(main())
