"""Drift checks for running deployments, with history (MF-068, MF-069).

A check reads a deployment's live bin counts (``/monitoring/aggregates``),
loads the training reference of the model run it serves, computes PSI per
feature (see ``mlops_platform.drift``), and stores the result. The latest
check and the history of warnings and drift are shown in the dashboard.
"""

import json
from dataclasses import asdict, dataclass
from typing import Any
from uuid import uuid4

import mlflow

from mlops_platform.deployments import DeploymentService, _get_json
from mlops_platform.drift import (
    DRIFT_PSI,
    MIN_SAMPLES,
    REFERENCE_ARTIFACT,
    WARNING_PSI,
    feature_drift,
    overall_status,
)
from mlops_platform.errors import LifecycleError, NotFoundError, ServiceUnavailableError
from mlops_platform.store import PlatformStore, utc_now

SCHEMA = """
CREATE TABLE IF NOT EXISTS drift_checks (
    id TEXT PRIMARY KEY,
    deployment_id TEXT NOT NULL,
    model_name TEXT NOT NULL,
    model_version TEXT NOT NULL,
    checked_at TEXT NOT NULL,
    window_hours INTEGER NOT NULL,
    rows INTEGER NOT NULL,
    status TEXT NOT NULL,
    features TEXT NOT NULL,
    reference TEXT NOT NULL
);
"""


@dataclass(frozen=True)
class DriftCheck:
    id: str
    deployment_id: str
    model_name: str
    model_version: str
    checked_at: str
    window_hours: int
    rows: int
    status: str
    features: list[dict[str, Any]]
    reference: dict[str, Any]


class DriftService:
    def __init__(
        self, store: PlatformStore, deployments: DeploymentService, tracking_uri: str
    ) -> None:
        self.store = store
        self.deployments = deployments
        self.tracking_uri = tracking_uri
        with store._tx() as db:
            db.executescript(SCHEMA)

    def check(self, deployment_id: str, window_hours: int = 1) -> DriftCheck:
        record = self.deployments.refresh(deployment_id)
        if record.status != "healthy" or not record.endpoint:
            raise LifecycleError(
                f"Deployment {deployment_id} is {record.status}; drift is checked "
                "on healthy deployments."
            )
        response = _get_json(
            f"{record.endpoint}/monitoring/aggregates?window_hours={window_hours}"
        )
        if response is None:
            raise ServiceUnavailableError(
                f"Deployment {deployment_id} did not respond."
            )
        status_code, aggregates = response
        if status_code == 404:
            raise NotFoundError(
                f"{record.model_name} v{record.model_version} has no training "
                "reference; retrain it to enable drift monitoring."
            )
        if status_code != 200:
            raise ServiceUnavailableError(
                f"Deployment {deployment_id} answered HTTP {status_code}."
            )
        metadata = self.deployments.metadata(deployment_id)
        reference = self._reference(metadata["run_id"])
        results = feature_drift(reference, aggregates["features"])
        features = []
        for result in results:
            spec = reference["features"][result.feature]
            features.append(
                {
                    **asdict(result),
                    "kind": spec["kind"],
                    "reference_proportions": spec["proportions"],
                    "live_counts": aggregates["features"].get(result.feature, []),
                    "unseen": aggregates.get("unseen_categories", {}).get(
                        result.feature, 0
                    ),
                }
            )
        check = DriftCheck(
            id=uuid4().hex[:12],
            deployment_id=deployment_id,
            model_name=record.model_name,
            model_version=record.model_version,
            checked_at=utc_now(),
            window_hours=int(aggregates["window_hours"]),
            rows=int(aggregates["rows"]),
            status=overall_status(results),
            features=features,
            reference={
                "run_id": metadata["run_id"],
                "dataset": reference.get("dataset"),
                "created_at": reference.get("created_at"),
                "thresholds": {
                    "warning_psi": WARNING_PSI,
                    "drift_psi": DRIFT_PSI,
                    "min_samples": MIN_SAMPLES,
                },
            },
        )
        with self.store._tx() as db:
            db.execute(
                "INSERT INTO drift_checks VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    check.id,
                    check.deployment_id,
                    check.model_name,
                    check.model_version,
                    check.checked_at,
                    check.window_hours,
                    check.rows,
                    check.status,
                    json.dumps(check.features),
                    json.dumps(check.reference),
                ),
            )
        return check

    def history(
        self, deployment_id: str | None = None, limit: int = 100
    ) -> list[DriftCheck]:
        query = "SELECT * FROM drift_checks"
        params: tuple[Any, ...] = ()
        if deployment_id:
            query += " WHERE deployment_id = ?"
            params = (deployment_id,)
        with self.store._tx() as db:
            rows = db.execute(
                query + " ORDER BY checked_at DESC, rowid DESC LIMIT ?",
                (*params, limit),
            )
            return [_check(row) for row in rows.fetchall()]

    def _reference(self, run_id: str) -> dict[str, Any]:
        mlflow.set_tracking_uri(self.tracking_uri)
        try:
            path = mlflow.artifacts.download_artifacts(
                run_id=run_id, artifact_path=REFERENCE_ARTIFACT
            )
            with open(path, encoding="utf-8") as handle:
                data: dict[str, Any] = json.load(handle)
                return data
        except Exception as exc:
            raise NotFoundError(
                f"Run {run_id} has no training reference ({REFERENCE_ARTIFACT})."
            ) from exc


def _check(row: Any) -> DriftCheck:
    values = dict(row)
    values["features"] = json.loads(values["features"])
    values["reference"] = json.loads(values["reference"])
    return DriftCheck(**values)
