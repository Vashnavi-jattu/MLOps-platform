"""Save and reload trained pipelines with their reproducibility record (MF-014).

A bundle is a directory containing:

- ``model.joblib``: the fitted preprocessing+estimator pipeline.
- ``metadata.json``: model name, parameters, seed, dataset SHA256, features,
  metrics, and environment details.
- ``requirements.txt``: every installed package version at training time.

joblib files can execute code when loaded, so only load bundles you created
or otherwise trust.
"""

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import joblib
from sklearn.pipeline import Pipeline

from mlops_platform.errors import MLOPsError
from mlops_platform.reproducibility import dependency_snapshot, environment_metadata

MODEL_FILE = "model.joblib"
METADATA_FILE = "metadata.json"
REQUIREMENTS_FILE = "requirements.txt"
BUNDLE_FORMAT_VERSION = 1


class ModelBundleError(MLOPsError):
    """A saved model bundle is missing, incomplete, or unreadable."""

    code = "invalid_model_bundle"


@dataclass(frozen=True)
class ModelBundle:
    pipeline: Pipeline
    metadata: dict[str, Any]


def save_model_bundle(
    directory: str | Path,
    pipeline: Pipeline,
    *,
    model_name: str,
    params: dict[str, Any],
    random_seed: int,
    dataset_sha256: str,
    features: list[str],
    metrics: dict[str, Any] | None = None,
    extra: dict[str, Any] | None = None,
) -> Path:
    """Write the pipeline and its metadata; return the bundle directory."""
    bundle_dir = Path(directory)
    bundle_dir.mkdir(parents=True, exist_ok=True)
    joblib.dump(pipeline, bundle_dir / MODEL_FILE)
    metadata: dict[str, Any] = {
        "format_version": BUNDLE_FORMAT_VERSION,
        "model_name": model_name,
        "params": params,
        "random_seed": random_seed,
        "dataset_sha256": dataset_sha256,
        "features": features,
        "metrics": metrics or {},
        "environment": environment_metadata(),
        **(extra or {}),
    }
    (bundle_dir / METADATA_FILE).write_text(
        json.dumps(metadata, indent=2, sort_keys=True, default=str), encoding="utf-8"
    )
    (bundle_dir / REQUIREMENTS_FILE).write_text(
        "\n".join(dependency_snapshot()) + "\n", encoding="utf-8"
    )
    return bundle_dir


def load_model_bundle(directory: str | Path) -> ModelBundle:
    """Load a bundle written by :func:`save_model_bundle`."""
    bundle_dir = Path(directory)
    try:
        metadata = json.loads((bundle_dir / METADATA_FILE).read_text("utf-8"))
        pipeline = joblib.load(bundle_dir / MODEL_FILE)
    except (OSError, ValueError) as exc:
        raise ModelBundleError(
            f"Cannot load model bundle from '{bundle_dir}'."
        ) from exc
    if metadata.get("format_version") != BUNDLE_FORMAT_VERSION:
        raise ModelBundleError(f"Unsupported model bundle format in '{bundle_dir}'.")
    if not isinstance(pipeline, Pipeline):
        raise ModelBundleError(f"'{bundle_dir}' does not contain a pipeline.")
    return ModelBundle(pipeline=pipeline, metadata=metadata)
