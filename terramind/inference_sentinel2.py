"""Reusable TerraMind Sentinel-2 inference pipeline.

This module wraps the original experimental script into reusable functions so
that the TerraMind backbone can be loaded once and reused across many images.

Public API
----------
load_model(device=None)
preprocess_sentinel2(image_path, output_size=224)
extract_features(image_path, model=None, device=None, image_size=224)
save_embeddings(embeddings, pooled_features, output_dir, image_name)

Command line
------------
python inference_sentinel2.py --input sample_data/River_2.tif
"""

from __future__ import annotations

import argparse
import os
from pathlib import Path

import numpy as np
import torch
import torch.nn.functional as F

# ---------------------------------------------------------------------------
# Configuration (preserved from the original experiment)
# ---------------------------------------------------------------------------

MODEL_NAME = "terramind_v1_base"
MODALITY = "S2L2A"
DEFAULT_IMAGE_SIZE = 224

# Standard Sentinel-2 L2A band layout has 13 bands; TerraMind S2L2A expects 12.
# The original experiment removed Python index 10 (B10, the cirrus band).
DEFAULT_DROP_BAND_INDEX = 10
EXPECTED_BANDS = 12

# Reflectance scaling copied from the original experiment.
REFLECTANCE_SCALE = 10000.0
SCALE_THRESHOLD = 2.0

# Cache so a model is only built/loaded once per device inside a process.
_MODEL_CACHE: dict[str, torch.nn.Module] = {}


# ---------------------------------------------------------------------------
# Device / model handling
# ---------------------------------------------------------------------------

def resolve_device(device=None) -> str:
    """Resolve a device request to a concrete ``"cuda"`` or ``"cpu"`` string."""
    if device is None:
        return "cuda" if torch.cuda.is_available() else "cpu"

    name = str(device).lower()
    if name == "auto":
        return "cuda" if torch.cuda.is_available() else "cpu"
    if name == "cpu":
        return "cpu"
    if name.startswith("cuda"):
        if not torch.cuda.is_available():
            raise RuntimeError(
                "CUDA was requested but is not available. Use --device cpu or "
                "--device auto."
            )
        return "cuda"
    raise ValueError(
        f"Unsupported device {device!r}. Use 'auto', 'cuda', or 'cpu'."
    )


def load_model(device=None):
    """Build the pretrained TerraMind backbone and cache it per device.

    The pretrained checkpoint (~1.5 GB) is downloaded by TerraTorch on first
    use and cached by the Hugging Face hub. Repeated calls in the same process
    reuse the cached model instead of reloading it.
    """
    from terratorch.registry import BACKBONE_REGISTRY

    resolved = resolve_device(device)

    if resolved in _MODEL_CACHE:
        return _MODEL_CACHE[resolved]

    model = BACKBONE_REGISTRY.build(
        MODEL_NAME,
        pretrained=True,
        modalities=[MODALITY],
    )
    model = model.to(resolved)
    model.eval()
    _MODEL_CACHE[resolved] = model
    return model


# ---------------------------------------------------------------------------
# Preprocessing
# ---------------------------------------------------------------------------

def preprocess_sentinel2(
    image_path,
    output_size: int = DEFAULT_IMAGE_SIZE,
    drop_band_index: int | None = DEFAULT_DROP_BAND_INDEX,
    expected_bands: int = EXPECTED_BANDS,
):
    """Read and preprocess a Sentinel-2 GeoTIFF into a model-ready tensor.

    Parameters
    ----------
    image_path:
        Path to a Sentinel-2 GeoTIFF.
    output_size:
        Spatial size used for bilinear resizing. Default 224.
    drop_band_index:
        Python index of the band to remove from a 13-band input (default 10,
        i.e. B10). If the input already has 12 bands, nothing is removed.
        Set to ``None`` to disable band removal.
    expected_bands:
        Number of bands the model expects after removal. Default 12.

    Returns
    -------
    torch.Tensor
        Float32 tensor of shape ``(1, expected_bands, output_size, output_size)``
        on the CPU, ready to be moved to a device.

    Preprocessing assumptions (preserved from the original experiment)
    ------------------------------------------------------------------
    * The GeoTIFF is read with Rasterio as ``(bands, height, width)``.
    * A 13-band input follows the standard Sentinel-2 layout, so index 10 (B10)
      is removed. This assumption is documented and configurable; verify band
      ordering against raster metadata when using non-standard products.
    * Data is converted to ``float32``.
    * If the maximum value is greater than 2.0, values are divided by 10000
      (integer reflectance scaled by 10000).
    * Resizing uses bilinear interpolation with ``align_corners=False``.
    * No additional normalization is applied.
    """
    import rasterio

    path = Path(image_path)
    if not path.exists():
        raise FileNotFoundError(f"Input image not found: {path}")

    if not isinstance(output_size, int) or output_size <= 0:
        raise ValueError(f"output_size must be a positive integer, got {output_size!r}.")

    try:
        with rasterio.open(path) as src:
            image = src.read()
    except Exception as exc:  # rasterio raises several subclasses
        raise ValueError(f"Could not read GeoTIFF {path}: {exc}") from exc

    if image.ndim != 3:
        raise ValueError(
            f"Expected a 3D raster (bands, height, width), got shape {image.shape}."
        )

    height, width = image.shape[1], image.shape[2]
    if height <= 0 or width <= 0:
        raise ValueError(f"Invalid raster dimensions: {height} x {width}.")

    n_bands = image.shape[0]
    if n_bands == 13:
        if drop_band_index is not None:
            if not 0 <= drop_band_index < n_bands:
                raise ValueError(
                    f"drop_band_index {drop_band_index} is out of range for "
                    f"{n_bands} bands."
                )
            image = np.delete(image, drop_band_index, axis=0)
    elif n_bands == 12:
        # Already reduced to the 12-band S2L2A layout; leave unchanged.
        pass
    else:
        raise ValueError(
            f"Expected 13 Sentinel-2 bands (or 12 already-reduced bands), "
            f"got {n_bands}."
        )

    if image.shape[0] != expected_bands:
        raise ValueError(
            f"Expected {expected_bands} bands after preprocessing, got "
            f"{image.shape[0]}."
        )

    image = image.astype(np.float32)

    if not np.isfinite(image).all():
        raise ValueError("Raster contains non-finite pixel values (NaN or Inf).")

    if float(image.max()) > SCALE_THRESHOLD:
        image = image / REFLECTANCE_SCALE

    tensor = torch.from_numpy(np.ascontiguousarray(image))
    tensor = tensor.unsqueeze(0)  # (1, C, H, W)

    tensor = F.interpolate(
        tensor,
        size=(output_size, output_size),
        mode="bilinear",
        align_corners=False,
    )

    if tensor.shape[1] != expected_bands:
        raise ValueError(
            f"Expected {expected_bands} channels after preprocessing, got "
            f"{tensor.shape[1]}."
        )

    return tensor


# ---------------------------------------------------------------------------
# Feature extraction
# ---------------------------------------------------------------------------

def extract_features(image_path, model=None, device=None, image_size=DEFAULT_IMAGE_SIZE):
    """Run TerraMind inference and return patch and pooled embeddings.

    Returns
    -------
    tuple[np.ndarray, np.ndarray]
        ``embeddings`` of shape ``(1, patches, features)`` (observed
        ``(1, 196, 768)``) and ``pooled_features`` of shape ``(1, features)``
        (observed ``(1, 768)``).
    """
    resolved = resolve_device(device)
    if model is None:
        model = load_model(device=resolved)

    tensor = preprocess_sentinel2(image_path, output_size=image_size)
    tensor = tensor.to(resolved)

    with torch.inference_mode():
        output = model(tensor)

    if isinstance(output, dict):
        raise RuntimeError(
            "The model returned a dictionary. Select the relevant modality "
            "features before pooling."
        )

    if isinstance(output, (list, tuple)):
        final_output = output[-1]
    elif isinstance(output, torch.Tensor):
        final_output = output
    else:
        raise TypeError(f"Unexpected model output type: {type(output)!r}.")

    if not isinstance(final_output, torch.Tensor):
        raise TypeError(
            f"Selected output is not a tensor: {type(final_output)!r}."
        )
    if final_output.ndim != 3:
        raise ValueError(
            "Expected a 3D feature tensor (batch, patches, features), got "
            f"shape {tuple(final_output.shape)}."
        )
    if final_output.shape[0] != 1:
        raise ValueError(
            f"Expected batch size 1, got {final_output.shape[0]}."
        )

    embeddings = final_output.detach().to("cpu").numpy()
    pooled_features = embeddings.mean(axis=1)

    if embeddings.shape[1:] != (196, 768):
        print(
            "Warning: embeddings shape "
            f"{embeddings.shape} differs from the documented (1, 196, 768)."
        )

    return embeddings, pooled_features


# ---------------------------------------------------------------------------
# Saving
# ---------------------------------------------------------------------------

def _unique_path(path: Path) -> Path:
    if not path.exists():
        return path
    index = 1
    while True:
        candidate = path.with_name(f"{path.stem}_{index}{path.suffix}")
        if not candidate.exists():
            return candidate
        index += 1


def save_embeddings(embeddings, pooled_features, output_dir, image_name):
    """Save patch embeddings and pooled features as ``.npy`` files.

    Files are named ``<image_name>_embeddings.npy`` and
    ``<image_name>_pooled_features.npy``. Existing files are not overwritten;
    a numeric suffix is added instead.

    Returns
    -------
    tuple[str, str]
        Paths to the saved embeddings and pooled features files.
    """
    out_dir = Path(output_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    embeddings_path = _unique_path(out_dir / f"{image_name}_embeddings.npy")
    pooled_path = _unique_path(out_dir / f"{image_name}_pooled_features.npy")

    np.save(embeddings_path, np.asarray(embeddings))
    np.save(pooled_path, np.asarray(pooled_features))

    return str(embeddings_path), str(pooled_path)


# ---------------------------------------------------------------------------
# Command line interface
# ---------------------------------------------------------------------------

def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Run TerraMind S2L2A inference on a Sentinel-2 GeoTIFF."
    )
    parser.add_argument(
        "--input",
        required=True,
        help="Path to a Sentinel-2 GeoTIFF.",
    )
    parser.add_argument(
        "--output-dir",
        default="outputs",
        help="Directory for saved .npy outputs (default: outputs).",
    )
    parser.add_argument(
        "--device",
        default="auto",
        choices=["auto", "cuda", "cpu"],
        help="Compute device (default: auto).",
    )
    parser.add_argument(
        "--image-size",
        type=int,
        default=DEFAULT_IMAGE_SIZE,
        help=f"Square resize size (default: {DEFAULT_IMAGE_SIZE}).",
    )
    return parser


def main(argv=None) -> int:
    args = build_parser().parse_args(argv)

    device = resolve_device(args.device)
    print(f"Device: {device}")

    model = load_model(device=device)

    embeddings, pooled_features = extract_features(
        args.input,
        model=model,
        device=device,
        image_size=args.image_size,
    )

    image_name = Path(args.input).stem
    embeddings_path, pooled_path = save_embeddings(
        embeddings,
        pooled_features,
        output_dir=args.output_dir,
        image_name=image_name,
    )

    print(f"Patch embeddings: {embeddings.shape} ({embeddings.dtype})")
    print(f"Pooled features:  {pooled_features.shape} ({pooled_features.dtype})")
    print(f"Saved: {embeddings_path}")
    print(f"Saved: {pooled_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
