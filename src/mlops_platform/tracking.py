"""MLflow logging helpers for runs, lineage, and evaluation artifacts.

MF-017 logs parameters, metrics, duration, status, and the model artifact.
MF-018 adds Git SHA, dataset hash, seed, environment metadata, and confusion
matrix / ROC curve artifacts.
"""

import os
import urllib.request
from pathlib import Path
from typing import Any

# Training runs in CLI and test processes without a display.
os.environ.setdefault("MPLBACKEND", "Agg")
os.environ.setdefault("MLFLOW_DISABLE_AGENT_HINT", "1")

import matplotlib.pyplot as plt  # noqa: E402
import mlflow  # noqa: E402

from mlops_platform.errors import ServiceUnavailableError  # noqa: E402
from mlops_platform.evaluation import EvaluationMetrics  # noqa: E402

# Tag names are namespaced so they do not collide with MLflow's own tags.
TAG_PREFIX = "mlops."
MODEL_ARTIFACT_PATH = "model"
BUNDLE_ARTIFACT_PATH = "bundle"


def ensure_tracking_available(tracking_uri: str, timeout: float = 5.0) -> None:
    """Fail fast with a clear error when an HTTP tracking server is down.

    Non-HTTP URIs (for example ``sqlite:///...``) are local and need no check.
    """
    if not tracking_uri.startswith(("http://", "https://")):
        return
    url = tracking_uri.rstrip("/") + "/health"
    try:
        with urllib.request.urlopen(url, timeout=timeout) as response:
            if response.status == 200:
                return
    except (OSError, ValueError):
        pass
    raise ServiceUnavailableError(
        f"Cannot reach the MLflow tracking server at {tracking_uri}. "
        "Start it with 'make services-up' or set tracking.tracking_uri."
    )


def configure_tracking(tracking_uri: str, experiment_name: str) -> str:
    """Point MLflow at the configured server and return the experiment ID."""
    mlflow.set_tracking_uri(tracking_uri)
    experiment = mlflow.set_experiment(experiment_name)
    experiment_id: str = experiment.experiment_id
    return experiment_id


def tag(name: str) -> str:
    return f"{TAG_PREFIX}{name}"


def log_metrics(prefix: str, metrics: EvaluationMetrics) -> None:
    """Log scalar metrics as ``<prefix>_<metric>`` plus the row count."""
    values = {f"{prefix}_{k}": v for k, v in metrics.scalar_metrics().items()}
    values[f"{prefix}_rows"] = float(metrics.support)
    mlflow.log_metrics(values)


def log_json(data: Any, artifact_file: str) -> None:
    """Log a JSON document as a run artifact."""
    mlflow.log_dict(data, artifact_file)


def log_confusion_matrix(metrics: EvaluationMetrics, prefix: str) -> None:
    """Log the confusion matrix as JSON and as a labelled image."""
    log_json(
        {"labels": [0, 1], "matrix": metrics.confusion_matrix},
        f"evaluation/{prefix}_confusion_matrix.json",
    )
    figure, axes = plt.subplots(figsize=(4, 4))
    axes.imshow(metrics.confusion_matrix, cmap="Blues")
    for row, values in enumerate(metrics.confusion_matrix):
        for column, value in enumerate(values):
            axes.text(column, row, str(value), ha="center", va="center")
    axes.set_xticks([0, 1], labels=["no churn", "churn"])
    axes.set_yticks([0, 1], labels=["no churn", "churn"])
    axes.set_xlabel("Predicted")
    axes.set_ylabel("Actual")
    axes.set_title(f"Confusion matrix ({prefix})")
    figure.tight_layout()
    mlflow.log_figure(figure, f"evaluation/{prefix}_confusion_matrix.png")
    plt.close(figure)


def log_roc_curve(points: dict[str, list[float]] | None, prefix: str) -> None:
    """Log ROC curve points and plot; skipped when ROC is undefined."""
    if points is None:
        return
    log_json(points, f"evaluation/{prefix}_roc_curve.json")
    figure, axes = plt.subplots(figsize=(4, 4))
    axes.plot(points["fpr"], points["tpr"], label="model")
    axes.plot([0, 1], [0, 1], linestyle="--", label="chance")
    axes.set_xlabel("False positive rate")
    axes.set_ylabel("True positive rate")
    axes.set_title(f"ROC curve ({prefix})")
    axes.legend(loc="lower right")
    figure.tight_layout()
    mlflow.log_figure(figure, f"evaluation/{prefix}_roc_curve.png")
    plt.close(figure)


def log_lineage(
    *,
    git: dict[str, str | bool],
    dataset_path: Path,
    dataset_sha256: str,
    random_seed: int,
    environment: dict[str, Any],
    config_text: str | None,
) -> None:
    """Record what is needed to reproduce a run (MF-018)."""
    tags = {
        tag("dataset_sha256"): dataset_sha256,
        tag("dataset_path"): str(dataset_path),
        tag("random_seed"): str(random_seed),
        tag("python_version"): str(environment.get("python_version", "")),
    }
    if git:
        tags[tag("git_sha")] = str(git["git_sha"])
        tags[tag("git_dirty")] = str(git["git_dirty"]).lower()
        # MLflow's UI shows this built-in tag as the run's source version.
        tags["mlflow.source.git.commit"] = str(git["git_sha"])
    mlflow.set_tags(tags)
    log_json(environment, "lineage/environment.json")
    if config_text is not None:
        mlflow.log_text(config_text, "lineage/mlops.yaml")
