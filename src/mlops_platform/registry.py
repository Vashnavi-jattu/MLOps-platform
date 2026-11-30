"""Register successful training runs as MLflow model versions (MF-020)."""

from dataclasses import dataclass
from datetime import UTC, datetime

import mlflow
from mlflow.exceptions import MlflowException
from mlflow.tracking import MlflowClient

from mlops_platform.errors import MLOPsError
from mlops_platform.experiments import RunNotFoundError
from mlops_platform.tracking import tag


class RegistrationError(MLOPsError):
    """A run cannot be registered, for example because it did not finish."""

    code = "invalid_lifecycle_transition"


@dataclass(frozen=True)
class RegisteredModelVersion:
    """Immutable reference to a registered version and the run it came from."""

    name: str
    version: str
    source_run_id: str
    artifact_uri: str
    created_at: str


def register_run(
    tracking_uri: str, run_id: str, model_name: str
) -> RegisteredModelVersion:
    """Register the model logged by a finished run under ``model_name``.

    Only runs that finished successfully and logged a model can be
    registered. The source run ID is kept both by MLflow (``run_id``) and as
    a ``mlops.source_run_id`` version tag.
    """
    mlflow.set_tracking_uri(tracking_uri)
    client = MlflowClient()
    try:
        run = client.get_run(run_id)
    except MlflowException as exc:
        raise RunNotFoundError(f"Run '{run_id}' was not found.") from exc

    if run.info.status != "FINISHED" or run.data.tags.get(tag("status")) != "finished":
        raise RegistrationError(
            f"Run '{run_id}' has status {run.info.status}; only successfully "
            "finished training runs can be registered."
        )
    model_uri = run.data.tags.get(tag("model_uri"))
    if not model_uri:
        raise RegistrationError(f"Run '{run_id}' did not log a model to register.")

    try:
        version = mlflow.register_model(
            model_uri,
            model_name,
            tags={tag("source_run_id"): run_id},
        )
    except MlflowException as exc:
        raise RegistrationError(
            f"MLflow could not register run '{run_id}' as '{model_name}'."
        ) from exc
    # MLflow 3 links the version to the logged model's source run; record it
    # explicitly as well so lineage survives if that behaviour changes.
    if version.run_id and version.run_id != run_id:
        raise RegistrationError(
            f"Registered version {version.version} points to run "
            f"'{version.run_id}', not '{run_id}'."
        )
    return _to_result(version, run_id)


def get_model_version(
    tracking_uri: str, model_name: str, version: str
) -> RegisteredModelVersion:
    """Read one registered version, including its source run ID."""
    mlflow.set_tracking_uri(tracking_uri)
    try:
        model_version = MlflowClient().get_model_version(model_name, version)
    except MlflowException as exc:
        raise RunNotFoundError(
            f"Model '{model_name}' version '{version}' was not found."
        ) from exc
    source = model_version.tags.get(tag("source_run_id")) or model_version.run_id
    return _to_result(model_version, source or "")


def _to_result(version: object, source_run_id: str) -> RegisteredModelVersion:
    created_ms = getattr(version, "creation_timestamp", 0) or 0
    created = datetime.fromtimestamp(created_ms / 1000, UTC)
    return RegisteredModelVersion(
        name=str(getattr(version, "name")),  # noqa: B009
        version=str(getattr(version, "version")),  # noqa: B009
        source_run_id=source_run_id,
        artifact_uri=str(getattr(version, "source", "")),
        created_at=created.isoformat().replace("+00:00", "Z"),
    )
