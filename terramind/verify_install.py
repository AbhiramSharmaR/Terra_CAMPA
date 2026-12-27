"""Verify that the TerraMind Sentinel-2 environment is correctly installed.

This script only checks the environment; it never installs or upgrades
packages. Run it before inference:

    python verify_install.py
"""

from __future__ import annotations

import sys

MODEL_NAME = "terramind_v1_base"
PASS = "PASS"
FAIL = "FAIL"


def _report(label: str, ok: bool, detail: str = "") -> None:
    status = PASS if ok else FAIL
    line = f"[{status}] {label}"
    if detail:
        line += f": {detail}"
    print(line)


def main() -> int:
    print("=" * 60)
    print("TerraMind Sentinel-2 environment verification")
    print("=" * 60)

    failures = 0

    # Python version
    version = sys.version_info
    py_ok = version >= (3, 9)
    _report(
        "Python version",
        py_ok,
        f"{version.major}.{version.minor}.{version.micro}"
        + ("" if py_ok else " (>= 3.9 required)"),
    )
    failures += 0 if py_ok else 1

    # PyTorch
    try:
        import torch

        _report("PyTorch import", True, torch.__version__)
    except Exception as exc:
        _report("PyTorch import", False, repr(exc))
        print("\nCannot continue without PyTorch.")
        return 1

    # CUDA / GPU
    try:
        cuda_available = torch.cuda.is_available()
        if cuda_available:
            _report("CUDA availability", True, f"GPU: {torch.cuda.get_device_name(0)}")
        else:
            _report(
                "CUDA availability",
                False,
                "not available (CPU inference is still possible)",
            )
            print("       CPU inference works but is slower than GPU.")
    except Exception as exc:
        _report("CUDA availability", False, repr(exc))
        failures += 1

    # Rasterio
    try:
        import rasterio

        _report("Rasterio import", True, rasterio.__version__)
    except Exception as exc:
        _report("Rasterio import", False, repr(exc))
        failures += 1

    # NumPy
    try:
        import numpy as np

        _report("NumPy import", True, np.__version__)
    except Exception as exc:
        _report("NumPy import", False, repr(exc))
        failures += 1

    # TerraTorch
    try:
        import terratorch

        _report("TerraTorch import", True, getattr(terratorch, "__version__", "unknown"))
    except Exception as exc:
        _report("TerraTorch import", False, repr(exc))
        failures += 1
        print("\nTerraTorch is required for model loading.")
        return 1

    # TerraMind registry
    try:
        from terratorch.registry import BACKBONE_REGISTRY

        available = MODEL_NAME in BACKBONE_REGISTRY
        _report(
            "TerraMind registry entry",
            available,
            MODEL_NAME if available else f"{MODEL_NAME} not found in BACKBONE_REGISTRY",
        )
        failures += 0 if available else 1
    except Exception as exc:
        _report("TerraMind registry entry", False, repr(exc))
        failures += 1

    print("=" * 60)
    if failures == 0:
        print("All checks passed. The environment is ready for inference.")
    else:
        print(f"{failures} check(s) failed. Review the messages above.")
    print("=" * 60)
    return 0 if failures == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
