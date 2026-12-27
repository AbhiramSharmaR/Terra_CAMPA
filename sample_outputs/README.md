# Sample outputs

This directory is optional.

The files here, if present, are **example outputs from a previous inference
run** on `sample_data/River_2.tif` using the original experimental pipeline.
They are included only to show the expected shapes and dtypes:

| File | Shape | Dtype |
|---|---|---|
| `River_2_embeddings.npy` | `(1, 196, 768)` | `float32` |
| `River_2_pooled_features.npy` | `(1, 768)` | `float32` |

They are not produced by the test suite and are not required to run the code.
To regenerate them, run:

```powershell
python terramind/inference_sentinel2.py --input sample_data/River_2.tif --output-dir outputs
```
