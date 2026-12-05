"""Resolve and load a registered model version for serving (MF-033).

The serving layer is generic: it reads the input schema from the model's
MLflow signature instead of hard-coding churn features, so any compatible
registered classifier can be served by changing configuration only.
An alias such as ``champion`` is resolved once at start-up to an immutable
version number; the service keeps serving that pinned version even if the
alias moves later, and reports it in ``/metadata``.
"""

import json
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

import mlflow
import mlflow.pyfunc
import mlflow.sklearn
import numpy as np
import pandas as pd
from mlflow.exceptions import MlflowException
from mlflow.models import get_model_info

from mlops_platform.drift import REFERENCE_ARTIFACT
from mlops_platform.errors import ConfigurationError, MLOPsError
from mlops_platform.registry import get_model_version, resolve_alias

# MLflow signature types mapped to the Python types used for validation.
_PYTHON_TYPES: dict[str, type] = {
    "long": int,
    "integer": int,
    "double": float,
    "float": float,
    "boolean": bool,
    "string": str,
}
_PANDAS_DTYPES: dict[str, Any] = {
    "long": np.int64,
    "integer": np.int32,
    "double": np.float64,
}


class ModelLoadError(MLOPsError):
    """The requested model version could not be resolved or loaded."""

    code = "model_load_failed"
    exit_code = 3


@dataclass(frozen=True)
class ModelReference:
    """Which model to serve: an explicit version, or an alias to pin."""

    name: str
    version: str | None = None
    alias: str | None = None

    def __post_init__(self) -> None:
        if bool(self.version) == bool(self.alias):
            raise ConfigurationError(
                "Set exactly one of a model version or a model alias to serve."
            )


@dataclass(frozen=True)
class InputColumn:
    name: str
    mlflow_type: str

    @property
    def python_type(self) -> type:
        return _PYTHON_TYPES.get(self.mlflow_type, float)


@dataclass
class LoadedModel:
    """A pinned model version ready to predict."""

    name: str
    version: str
    run_id: str
    model_uri: str
    resolved_from_alias: str | None
    inputs: list[InputColumn]
    model: Any
    supports_probability: bool
    # Training reference distributions (MF-066); None for older runs.
    reference: dict[str, Any] | None = None
    loaded_at: str = field(
        default_factory=lambda: (
            datetime.now(UTC).isoformat(timespec="seconds").replace("+00:00", "Z")
        )
    )

    def to_frame(self, records: list[dict[str, Any]]) -> pd.DataFrame:
        """Build a DataFrame with the signature's column order and dtypes."""
        frame = pd.DataFrame.from_records(
            records, columns=[c.name for c in self.inputs]
        )
        for column in self.inputs:
            dtype = _PANDAS_DTYPES.get(column.mlflow_type)
            if dtype:
                frame[column.name] = frame[column.name].astype(dtype)
        return frame

    def predict(self, records: list[dict[str, Any]]) -> list[dict[str, Any]]:
        frame = self.to_frame(records)
        labels = np.asarray(self.model.predict(frame))
        probabilities = (
            np.asarray(self.model.predict_proba(frame))[:, 1]
            if self.supports_probability
            else [None] * len(labels)
        )
        return [
            {
                "label": _plain(label),
                "probability": None if p is None else round(float(p), 6),
            }
            for label, p in zip(labels, probabilities, strict=True)
        ]


def load_registered_model(tracking_uri: str, reference: ModelReference) -> LoadedModel:
    """Resolve ``reference`` to a pinned version and load its model."""
    try:
        if reference.alias:
            details = resolve_alias(tracking_uri, reference.name, reference.alias)
        else:
            details = get_model_version(
                tracking_uri, reference.name, str(reference.version)
            )
    except MLOPsError as exc:
        raise ModelLoadError(str(exc)) from exc

    # Always load by immutable version number, never by alias.
    model_uri = f"models:/{details.name}/{details.version}"
    mlflow.set_tracking_uri(tracking_uri)
    try:
        info = get_model_info(model_uri)
        if info.signature is None or info.signature.inputs is None:
            raise ModelLoadError(
                f"{details.name} v{details.version} has no input signature to "
                "validate requests against."
            )
        inputs = [
            InputColumn(spec.name, str(spec.type.name))
            for spec in info.signature.inputs.inputs
            if spec.name is not None
        ]
        if "sklearn" in info.flavors:
            model: Any = mlflow.sklearn.load_model(model_uri)
        else:
            model = mlflow.pyfunc.load_model(model_uri)
    except ModelLoadError:
        raise
    except (MlflowException, OSError) as exc:
        raise ModelLoadError(
            f"Cannot load {details.name} v{details.version} from {tracking_uri}."
        ) from exc

    return LoadedModel(
        name=details.name,
        version=details.version,
        run_id=details.source_run_id,
        model_uri=model_uri,
        resolved_from_alias=reference.alias,
        inputs=inputs,
        model=model,
        supports_probability=hasattr(model, "predict_proba"),
        reference=_load_reference(details.source_run_id),
    )


def _load_reference(run_id: str) -> dict[str, Any] | None:
    """The run's monitoring reference, or None if it predates MF-066."""
    if not run_id:
        return None
    try:
        path = mlflow.artifacts.download_artifacts(
            run_id=run_id, artifact_path=REFERENCE_ARTIFACT
        )
        with open(path, encoding="utf-8") as handle:
            data: dict[str, Any] = json.load(handle)
            return data
    except (MlflowException, OSError, ValueError):
        return None


def _plain(value: Any) -> Any:
    return value.item() if hasattr(value, "item") else value
