"""Guard: the test suite must never write to the real ``data/audit`` tree.

The snapshot is taken at module import time.  Both unittest discovery and
pytest import every test module before running tests, and this module sorts
last, so the snapshot reflects the tree exactly as it was before any test ran.
"""

from __future__ import annotations

import os
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

_DATA_AUDIT = ROOT / "data" / "audit"


def _snapshot(root: Path):
    if not root.is_dir():
        return None
    listing = {}
    for path in root.rglob("*"):
        if path.is_file():
            rel = path.relative_to(root).as_posix()
            stat = path.stat()
            listing[rel] = (stat.st_size, stat.st_mtime_ns)
    return listing


_MODULE_IMPORT_SNAPSHOT = _snapshot(_DATA_AUDIT)


class TestNoRealDataWrites(unittest.TestCase):
    def test_data_audit_tree_unchanged(self):
        if _MODULE_IMPORT_SNAPSHOT is None:
            self.skipTest("data/audit does not exist")
        current = _snapshot(_DATA_AUDIT)
        self.assertIsNotNone(current)
        added = sorted(set(current) - set(_MODULE_IMPORT_SNAPSHOT))
        removed = sorted(set(_MODULE_IMPORT_SNAPSHOT) - set(current))
        changed = sorted(
            rel
            for rel in set(current) & set(_MODULE_IMPORT_SNAPSHOT)
            if current[rel] != _MODULE_IMPORT_SNAPSHOT[rel]
        )
        self.assertEqual(
            (added, removed, changed),
            ([], [], []),
            "real data/audit tree was modified by the test suite: "
            "added=%s removed=%s changed=%s" % (added, removed, changed),
        )


if __name__ == "__main__":
    unittest.main()
