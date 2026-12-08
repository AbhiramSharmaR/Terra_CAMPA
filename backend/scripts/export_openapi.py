"""Export the GeoCAM OpenAPI document for the frontend type generator."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
BACKEND = ROOT / "backend"
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from geocam_api.main import create_app  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description="Write frontend/openapi.json.")
    parser.add_argument(
        "--output",
        default=str(ROOT / "frontend" / "openapi.json"),
        help="Output path.",
    )
    args = parser.parse_args()
    output = Path(args.output)
    output.parent.mkdir(parents=True, exist_ok=True)
    document = create_app().openapi()
    output.write_text(
        json.dumps(document, indent=2, ensure_ascii=True) + "\n",
        encoding="utf-8",
        newline="\n",
    )
    print("Wrote %s (%d paths)" % (output, len(document.get("paths", {}))))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
