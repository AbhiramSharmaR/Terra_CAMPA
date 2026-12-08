"""Extract the verbatim React Bits source and CSS from docs/reactbits/*.md.

The frontend keeps the upstream JavaScript untouched inside
``src/components/fx``; this helper makes that copy reproducible from the
checkout instead of relying on manual transcription.
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DOCS = ROOT / "docs" / "reactbits"
TARGET = ROOT / "frontend" / "src" / "components" / "fx"

COMPONENTS = ("Particles", "GridDistortion", "FaultyTerminal")
FENCE = re.compile(r"```([a-zA-Z]+)\n(.*?)```", re.DOTALL)


def blocks(text: str) -> list[tuple[str, str]]:
    return [(match.group(1).lower(), match.group(2)) for match in FENCE.finditer(text)]


def extract(name: str) -> tuple[str, str]:
    text = (DOCS / f"{name}.md").read_text(encoding="utf-8")
    jsx = [body for language, body in blocks(text) if language in {"jsx", "javascript"}]
    css = [body for language, body in blocks(text) if language == "css"]
    if not jsx or not css:
        raise SystemExit(f"{name}: expected a jsx and a css block")
    source = max(jsx, key=len)
    return source, css[0]


def main() -> int:
    TARGET.mkdir(parents=True, exist_ok=True)
    for name in COMPONENTS:
        source, css = extract(name)
        (TARGET / f"{name}.jsx").write_text(source, encoding="utf-8", newline="\n")
        (TARGET / f"{name}.css").write_text(css, encoding="utf-8", newline="\n")
        print(f"wrote {name}.jsx ({len(source)} bytes) and {name}.css ({len(css)} bytes)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
