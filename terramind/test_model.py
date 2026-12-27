"""Smoke test for the TerraMind backbone.

Loads the pretrained model and runs inference on a dummy S2L2A tensor to
confirm the environment, device, and output structure. This does NOT run on a
real satellite image and does NOT save any embeddings.

    python test_model.py
"""

from __future__ import annotations

import torch

from inference_sentinel2 import load_model, resolve_device

BATCH_SIZE = 1
CHANNELS = 12
IMAGE_SIZE = 224


def main() -> int:
    device = resolve_device("auto")
    print("=" * 60)
    print("TerraMind model smoke test")
    print("=" * 60)
    print("Device:", device)

    print("\nLoading pretrained TerraMind...")
    model = load_model(device=device)
    print("Model loaded:", type(model).__name__)

    dummy = torch.rand(
        BATCH_SIZE, CHANNELS, IMAGE_SIZE, IMAGE_SIZE, dtype=torch.float32
    ).to(device)
    print("\nDummy input shape:", tuple(dummy.shape))

    print("Running inference...")
    with torch.inference_mode():
        output = model(dummy)

    print("\nOutput structure:")
    if isinstance(output, dict):
        for key, value in output.items():
            shape = tuple(value.shape) if isinstance(value, torch.Tensor) else type(value)
            print(f"  {key}: {shape}")
        print("\nOutput is a dictionary; feature extraction requires selecting a key.")
    elif isinstance(output, (list, tuple)):
        print(f"  collection of {len(output)} items")
        for index, value in enumerate(output):
            shape = tuple(value.shape) if isinstance(value, torch.Tensor) else type(value)
            print(f"  [{index}]: {shape}")
    elif isinstance(output, torch.Tensor):
        print("  tensor:", tuple(output.shape))
    else:
        print("  unexpected type:", type(output))

    try:
        selected = output[-1] if isinstance(output, (list, tuple)) else output
        if isinstance(selected, torch.Tensor):
            print("\nSelected feature tensor shape:", tuple(selected.shape))
        else:
            print("\nSelected output is not a tensor:", type(selected))
    except Exception as exc:
        print("\nCould not select final output:", repr(exc))

    if torch.cuda.is_available():
        allocated = torch.cuda.memory_allocated() / 1024**3
        reserved = torch.cuda.memory_reserved() / 1024**3
        print(f"\nGPU memory allocated: {allocated:.2f} GB")
        print(f"GPU memory reserved:  {reserved:.2f} GB")

    print("\nSmoke test completed (no embeddings were saved).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
