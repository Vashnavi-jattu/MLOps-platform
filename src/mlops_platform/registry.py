"""Registry adapter over the MLflow Model Registry (MF-020 to MF-022).

The rest of the platform uses these functions instead of calling MLflow
directly, so lifecycle rules (only finished runs, alias history) live in one
place.
"""

import json
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from typing import Any

import mlflow
from mlflow.entities.model_registry import ModelVersion
from mlflow.exceptions import MlflowException
from mlflow.tracking import MlflowClient

from mlops_platform.errors import (
    LifecycleError,
    NotFoundError,
    raise_if_tracking_unavailable,
)
from mlops_platform.experiments import RunNotFoundError
from mlops_platform.tracking import tag

CHAMPION = "champion"
CHALLENGER = "challenger"
# Alias history is stored as a JSON tag on the registered model. MLflow caps
# tag values at a few thousand characters, so only recent events are kept.
ALIAS_HISTORY_TAG = tag("alias_history")
MAX_ALIAS_HISTORY = 25


class RegistrationError(LifecycleError):
    """A run cannot be registered, for example because it did not finish."""


@dataclass(frozen=True)
class RegisteredModelVersion:
    """Immutable reference to a registered version and the run it came from."""

    name: str
    version: str
    source_run_id: str
    artifact_uri: str
    created_at: str


@dataclass(frozen=True)
class ModelVersionDetails:
    """A version with its lineage and held-out metrics (MF-021)."""

    name: str
    version: str
    source_run_id: str
    artifact_uri: str
    created_at: str
    status: str
    aliases: list[str]
    dataset_sha256: str | None
    git_sha: str | None
    model_type: str | None
    metrics: dict[str, float] = field(default_factory=dict)
    params: dict[str, str] = field(default_factory=dict)


@dataclass(frozen=True)
class AliasEvent:
    alias: str
    version: str
    previous_version: str | None
    changed_at: str
    reason: str


def register_run(
    tracking_uri: str, run_id: str, model_name: str
) -> RegisteredModelVersion:
    """Register the model logged by a finished run under ``model_name``.

    Only runs that finished successfully and logged a model can be
    registered. The source run ID is kept both by MLflow (``run_id``) and as
    a ``mlops.source_run_id`` version tag.
    """
    client = _client(tracking_uri)
    try:
        run = client.get_run(run_id)
    except MlflowException as exc:
        raise_if_tracking_unavailable(exc)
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
            model_uri, model_name, tags={tag("source_run_id"): run_id}
        )
    except MlflowException as exc:
        raise_if_tracking_unavailable(exc)
        raise RegistrationError(
            f"MLflow could not register run '{run_id}' as '{model_name}'."
        ) from exc
    if version.run_id and version.run_id != run_id:
        raise RegistrationError(
            f"Registered version {version.version} points to run "
            f"'{version.run_id}', not '{run_id}'."
        )
    return RegisteredModelVersion(
        name=version.name,
        version=str(version.version),
        source_run_id=run_id,
        artifact_uri=version.source or "",
        created_at=_iso(version.creation_timestamp),
    )


def get_model_version(
    tracking_uri: str, model_name: str, version: str
) -> ModelVersionDetails:
    """Read one version with its source run, data fingerprint and metrics."""
    client = _client(tracking_uri)
    try:
        model_version = client.get_model_version(model_name, version)
    except MlflowException as exc:
        raise_if_tracking_unavailable(exc)
        raise NotFoundError(
            f"Model '{model_name}' version '{version}' was not found."
        ) from exc
    return _details(client, model_version)


def list_model_versions(
    tracking_uri: str, model_name: str
) -> list[ModelVersionDetails]:
    """Every version of a registered model, newest first (MF-021)."""
    client = _client(tracking_uri)
    model = _require_model(client, model_name)
    # Search results from a tracking server omit aliases, so take them from
    # the registered model instead.
    aliases_by_version: dict[str, list[str]] = {}
    for alias, version in (model.aliases or {}).items():
        aliases_by_version.setdefault(str(version), []).append(alias)
    versions = client.search_model_versions(f"name='{_quote(model_name)}'")
    details = [
        replace(
            _details(client, version),
            aliases=sorted(aliases_by_version.get(str(version.version), [])),
        )
        for version in versions
    ]
    return sorted(details, key=lambda item: int(item.version), reverse=True)


def list_registered_models(tracking_uri: str) -> list[dict[str, Any]]:
    """Registered model names with their latest version and aliases."""
    client = _client(tracking_uri)
    models = []
    for model in client.search_registered_models():
        versions = [int(v.version) for v in model.latest_versions or []]
        models.append(
            {
                "name": model.name,
                "latest_version": str(max(versions)) if versions else None,
                "aliases": {
                    k: str(v) for k, v in sorted((model.aliases or {}).items())
                },
                "description": model.description or "",
            }
        )
    return sorted(models, key=lambda item: item["name"])


def set_alias(
    tracking_uri: str,
    model_name: str,
    alias: str,
    version: str,
    *,
    reason: str = "manual",
) -> AliasEvent:
    """Point ``alias`` at ``version`` and record the change (MF-022)."""
    client = _client(tracking_uri)
    get_model_version(tracking_uri, model_name, version)
    previous = _current_alias_version(client, model_name, alias)
    client.set_registered_model_alias(model_name, alias, version)
    event = AliasEvent(
        alias=alias,
        version=str(version),
        previous_version=previous,
        changed_at=_iso(None),
        reason=reason,
    )
    _append_history(client, model_name, event)
    return event


def resolve_alias(
    tracking_uri: str, model_name: str, alias: str
) -> ModelVersionDetails:
    """Return the version an alias currently points to."""
    client = _client(tracking_uri)
    try:
        version = client.get_model_version_by_alias(model_name, alias)
    except MlflowException as exc:
        raise_if_tracking_unavailable(exc)
        raise NotFoundError(f"Model '{model_name}' has no alias '{alias}'.") from exc
    return _details(client, version)


def delete_alias(
    tracking_uri: str, model_name: str, alias: str, *, reason: str = "manual"
) -> None:
    """Remove an alias; the removal is recorded in the alias history."""
    client = _client(tracking_uri)
    previous = _current_alias_version(client, model_name, alias)
    if previous is None:
        raise NotFoundError(f"Model '{model_name}' has no alias '{alias}'.")
    client.delete_registered_model_alias(model_name, alias)
    _append_history(
        client,
        model_name,
        AliasEvent(alias, "", previous, _iso(None), reason),
    )


def alias_history(tracking_uri: str, model_name: str) -> list[AliasEvent]:
    """Alias changes for a model, oldest first (most recent 25 kept)."""
    client = _client(tracking_uri)
    model = _require_model(client, model_name)
    raw = (model.tags or {}).get(ALIAS_HISTORY_TAG, "[]")
    return [AliasEvent(**item) for item in json.loads(raw)]


def _client(tracking_uri: str) -> MlflowClient:
    mlflow.set_tracking_uri(tracking_uri)
    return MlflowClient()


def _require_model(client: MlflowClient, model_name: str) -> Any:
    try:
        return client.get_registered_model(model_name)
    except MlflowException as exc:
        raise_if_tracking_unavailable(exc)
        raise NotFoundError(f"Registered model '{model_name}' was not found.") from exc


def _current_alias_version(
    client: MlflowClient, model_name: str, alias: str
) -> str | None:
    aliases = _require_model(client, model_name).aliases or {}
    value = aliases.get(alias)
    return str(value) if value is not None else None


def _append_history(client: MlflowClient, model_name: str, event: AliasEvent) -> None:
    model = _require_model(client, model_name)
    history = json.loads((model.tags or {}).get(ALIAS_HISTORY_TAG, "[]"))
    history.append(event.__dict__)
    client.set_registered_model_tag(
        model_name,
        ALIAS_HISTORY_TAG,
        json.dumps(history[-MAX_ALIAS_HISTORY:], separators=(",", ":")),
    )


def _details(client: MlflowClient, version: ModelVersion) -> ModelVersionDetails:
    tags = version.tags or {}
    source_run_id = tags.get(tag("source_run_id")) or version.run_id or ""
    metrics: dict[str, float] = {}
    params: dict[str, str] = {}
    run_tags: dict[str, str] = {}
    if source_run_id:
        try:
            run = client.get_run(source_run_id)
            metrics = dict(run.data.metrics)
            params = dict(run.data.params)
            run_tags = dict(run.data.tags)
        except MlflowException:
            # The run may have been deleted; still show the version itself.
            pass
    return ModelVersionDetails(
        name=version.name,
        version=str(version.version),
        source_run_id=source_run_id,
        artifact_uri=version.source or "",
        created_at=_iso(version.creation_timestamp),
        status=str(version.status),
        aliases=sorted(version.aliases or []),
        dataset_sha256=run_tags.get(tag("dataset_sha256")),
        git_sha=run_tags.get(tag("git_sha")),
        model_type=run_tags.get(tag("model")) or params.get("model"),
        metrics=metrics,
        params=params,
    )


def _iso(timestamp_ms: int | None) -> str:
    moment = (
        datetime.now(UTC)
        if timestamp_ms is None
        else datetime.fromtimestamp(timestamp_ms / 1000, UTC)
    )
    return moment.isoformat(timespec="milliseconds").replace("+00:00", "Z")


def _quote(value: str) -> str:
    return value.replace("'", "\\'")
