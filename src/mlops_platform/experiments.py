"""Compare tracked runs and restore their artifacts (MF-019)."""

import tempfile
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import mlflow
import mlflow.sklearn
from mlflow.exceptions import MlflowException
from sklearn.pipeline import Pipeline

from mlops_platform.errors import NotFoundError, raise_if_tracking_unavailable
from mlops_platform.serialization import ModelBundle, load_model_bundle
from mlops_platform.tracking import BUNDLE_ARTIFACT_PATH, TAG_PREFIX, tag

COMPARISON_METRICS = ("test_roc_auc", "test_f1", "test_precision", "test_recall")


class RunNotFoundError(NotFoundError):
    """A run ID does not exist or its artifacts cannot be read."""

    code = "run_not_found"


@dataclass(frozen=True)
class RunSummary:
    run_id: str
    run_name: str
    model: str
    status: str
    start_time_ms: int
    random_seed: str
    metrics: dict[str, float]
    params: dict[str, str]


def list_runs(
    tracking_uri: str,
    experiment_name: str,
    *,
    sort_metric: str = "test_roc_auc",
    limit: int = 50,
) -> list[RunSummary]:
    """Return finished and failed runs, best ``sort_metric`` first."""
    mlflow.set_tracking_uri(tracking_uri)
    experiment = mlflow.get_experiment_by_name(experiment_name)
    if experiment is None:
        return []
    runs = mlflow.search_runs(
        experiment_ids=[experiment.experiment_id],
        max_results=limit,
        output_format="list",
    )
    summaries = [
        RunSummary(
            run_id=run.info.run_id,
            run_name=run.info.run_name or "",
            model=run.data.tags.get(tag("model"), run.data.params.get("model", "")),
            status=run.info.status,
            start_time_ms=run.info.start_time,
            random_seed=run.data.params.get("random_seed", ""),
            metrics=dict(run.data.metrics),
            params=dict(run.data.params),
        )
        for run in runs
    ]
    # Runs without the metric (for example FAILED runs) sort last.
    return sorted(
        summaries,
        key=lambda s: (sort_metric in s.metrics, s.metrics.get(sort_metric, 0.0)),
        reverse=True,
    )


def get_run_details(tracking_uri: str, run_id: str) -> dict[str, Any]:
    """Parameters, metrics, lineage tags, and top-level artifacts of a run."""
    mlflow.set_tracking_uri(tracking_uri)
    client = mlflow.MlflowClient()
    try:
        run = client.get_run(run_id)
    except MlflowException as exc:
        raise_if_tracking_unavailable(exc)
        raise RunNotFoundError(f"Run '{run_id}' was not found.") from exc
    artifacts = [item.path for item in client.list_artifacts(run_id)]
    return {
        "run_id": run.info.run_id,
        "run_name": run.info.run_name,
        "status": run.info.status,
        "start_time": _iso_ms(run.info.start_time),
        "end_time": _iso_ms(run.info.end_time),
        "params": dict(sorted(run.data.params.items())),
        "metrics": dict(sorted(run.data.metrics.items())),
        "lineage": {
            key.removeprefix(TAG_PREFIX): value
            for key, value in sorted(run.data.tags.items())
            if key.startswith(TAG_PREFIX)
        },
        "artifacts": artifacts,
    }


def _iso_ms(timestamp_ms: int | None) -> str | None:
    if not timestamp_ms:
        return None
    moment = datetime.fromtimestamp(timestamp_ms / 1000, UTC)
    return moment.isoformat(timespec="seconds").replace("+00:00", "Z")


def format_comparison(
    runs: list[RunSummary], metrics: tuple[str, ...] = COMPARISON_METRICS
) -> str:
    """Render runs as a plain-text table for terminals and logs."""
    header = ["run_id", "model", "seed", "status", *metrics]
    rows = [
        [
            run.run_id[:12],
            run.model,
            run.random_seed,
            run.status,
            *(
                f"{run.metrics[name]:.4f}" if name in run.metrics else "-"
                for name in metrics
            ),
        ]
        for run in runs
    ]
    widths = [
        max(len(str(cell)) for cell in column)
        for column in zip(header, *rows, strict=True)
    ]
    lines = [
        "  ".join(
            str(cell).ljust(width) for cell, width in zip(row, widths, strict=True)
        )
        for row in [header, *rows]
    ]
    return "\n".join(lines)


def model_uri_for_run(run_id: str) -> str:
    """Return the ``models:/`` URI of the model a training run logged."""
    try:
        run = mlflow.get_run(run_id)
    except MlflowException as exc:
        raise_if_tracking_unavailable(exc)
        raise RunNotFoundError(f"Run '{run_id}' was not found.") from exc
    uri = run.data.tags.get(tag("model_uri"))
    if not uri:
        raise RunNotFoundError(f"Run '{run_id}' did not log a model.")
    return uri


def restore_model(tracking_uri: str, run_id: str) -> Pipeline:
    """Download a run's logged MLflow model and load the fitted pipeline."""
    mlflow.set_tracking_uri(tracking_uri)
    uri = model_uri_for_run(run_id)
    try:
        model: Pipeline = mlflow.sklearn.load_model(uri)
    except (MlflowException, OSError) as exc:
        raise_if_tracking_unavailable(exc)
        raise RunNotFoundError(f"Cannot restore the model for run '{run_id}'.") from exc
    return model


def restore_bundle(
    tracking_uri: str, run_id: str, destination: Path | None = None
) -> ModelBundle:
    """Download a run's MF-014 bundle and load it with its metadata."""
    mlflow.set_tracking_uri(tracking_uri)
    target = destination or Path(tempfile.mkdtemp(prefix="mlops-bundle-"))
    try:
        local = mlflow.artifacts.download_artifacts(
            run_id=run_id, artifact_path=BUNDLE_ARTIFACT_PATH, dst_path=str(target)
        )
    except (MlflowException, OSError) as exc:
        raise_if_tracking_unavailable(exc)
        raise RunNotFoundError(
            f"Cannot download artifacts for run '{run_id}'."
        ) from exc
    return load_model_bundle(local)
