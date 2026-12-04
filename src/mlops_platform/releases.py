"""Release requests, approvals, and deployment history (MF-047).

A release pins an exact model version and an exact inference image digest
for one environment. Its lifecycle is::

    pending_approval -> approved -> deployed
                     \\-> rejected      \\-> failed

Rules:

- Only operators (or admins) request and deploy releases.
- Only admins approve or reject, and never their own request (four-eyes).
- Only approved releases can be deployed, and each deploys once.
- Every decision is kept: who decided, when, and why.
"""

import json
import sqlite3
from dataclasses import dataclass
from typing import Any, Literal
from uuid import uuid4

from mlops_platform.auth import PermissionDeniedError, Principal
from mlops_platform.deployments import DeploymentService
from mlops_platform.errors import LifecycleError, NotFoundError
from mlops_platform.registry import get_model_version
from mlops_platform.store import PlatformStore, utc_now

Environment = Literal["staging", "production"]
ReleaseState = Literal["pending_approval", "approved", "rejected", "deployed", "failed"]

SCHEMA = """
CREATE TABLE IF NOT EXISTS releases (
    id TEXT PRIMARY KEY,
    model_name TEXT NOT NULL,
    model_version TEXT NOT NULL,
    model_run_id TEXT NOT NULL,
    environment TEXT NOT NULL,
    image TEXT NOT NULL,
    image_digest TEXT NOT NULL,
    image_ref TEXT NOT NULL,
    state TEXT NOT NULL,
    requested_by TEXT NOT NULL,
    requested_at TEXT NOT NULL,
    notes TEXT NOT NULL DEFAULT '',
    decided_by TEXT,
    decided_at TEXT,
    decision TEXT,
    decision_reason TEXT,
    deployment_id TEXT,
    history TEXT NOT NULL DEFAULT '[]'
);
"""


@dataclass(frozen=True)
class Release:
    id: str
    model_name: str
    model_version: str
    model_run_id: str
    environment: str
    image: str
    image_digest: str
    image_ref: str
    state: str
    requested_by: str
    requested_at: str
    notes: str
    decided_by: str | None
    decided_at: str | None
    decision: str | None
    decision_reason: str | None
    deployment_id: str | None
    history: list[dict[str, Any]]


class ReleaseService:
    def __init__(
        self,
        store: PlatformStore,
        deployments: DeploymentService,
        tracking_uri: str,
        image: str,
    ) -> None:
        self.store = store
        self.deployments = deployments
        self.tracking_uri = tracking_uri
        self.image = image
        with store._tx() as db:
            db.executescript(SCHEMA)

    # -------------------------------------------------------------- reads

    def get(self, release_id: str) -> Release:
        with self.store._tx() as db:
            row = db.execute(
                "SELECT * FROM releases WHERE id = ?", (release_id,)
            ).fetchone()
        if row is None:
            raise NotFoundError(f"Release '{release_id}' was not found.")
        return _release(row)

    def list(self) -> list[Release]:
        with self.store._tx() as db:
            rows = db.execute(
                "SELECT * FROM releases ORDER BY requested_at DESC"
            ).fetchall()
        return [_release(row) for row in rows]

    # ------------------------------------------------------------- writes

    def request(
        self,
        principal: Principal,
        model_name: str,
        model_version: str,
        environment: Environment,
        notes: str = "",
        image: str | None = None,
    ) -> Release:
        """Pin a registered version and the exact image digest for approval."""
        self._require(principal, "operator")
        version = get_model_version(self.tracking_uri, model_name, model_version)
        if version.status != "READY":
            raise LifecycleError(f"{model_name} v{model_version} is not READY.")
        image_ref = image or self.image
        resolved = self.deployments.backend.resolve_image(image_ref)
        release_id = uuid4().hex[:12]
        now = utc_now()
        history = [_event("pending_approval", principal.name, notes or "Requested.")]
        with self.store._tx() as db:
            db.execute(
                "INSERT INTO releases (id, model_name, model_version, model_run_id, "
                "environment, image, image_digest, image_ref, state, requested_by, "
                "requested_at, notes, history) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'pending_approval', ?, ?, ?, ?)",
                (
                    release_id,
                    model_name,
                    str(model_version),
                    version.source_run_id,
                    environment,
                    image_ref,
                    resolved.digest,
                    resolved.reference,
                    principal.name,
                    now,
                    notes,
                    json.dumps(history),
                ),
            )
        return self.get(release_id)

    def decide(
        self, principal: Principal, release_id: str, approve: bool, reason: str
    ) -> Release:
        """Approve or reject a pending release (admins only, not their own)."""
        self._require(principal, "admin")
        release = self.get(release_id)
        if release.state != "pending_approval":
            raise LifecycleError(
                f"Release '{release_id}' is {release.state}; only pending releases "
                "can be approved or rejected."
            )
        if release.requested_by == principal.name:
            raise PermissionDeniedError(
                "A release must be approved by someone other than its requester."
            )
        if not reason.strip():
            raise LifecycleError("Give a reason for the decision.")
        state: ReleaseState = "approved" if approve else "rejected"
        self._update(
            release,
            state,
            principal.name,
            reason,
            decided_by=principal.name,
            decided_at=utc_now(),
            decision=state,
            decision_reason=reason,
        )
        return self.get(release_id)

    def deploy(self, principal: Principal, release_id: str) -> Release:
        """Deploy an approved release with its pinned image digest."""
        self._require(principal, "operator")
        release = self.get(release_id)
        if release.state != "approved":
            raise LifecycleError(
                f"Release '{release_id}' is {release.state}; only approved "
                "releases can be deployed."
            )
        try:
            record = self.deployments.deploy(
                release.model_name, release.model_version, image=release.image_ref
            )
            record = self.deployments.wait_until_healthy(record.id)
        except Exception as exc:
            self._update(release, "failed", principal.name, f"Deploy failed: {exc}")
            raise
        state: ReleaseState = "deployed" if record.status == "healthy" else "failed"
        self._update(
            release,
            state,
            principal.name,
            f"Deployment {record.id} is {record.status}.",
            deployment_id=record.id,
        )
        return self.get(release_id)

    # ------------------------------------------------------------ helpers

    @staticmethod
    def _require(principal: Principal, role: Literal["operator", "admin"]) -> None:
        if not principal.allows(role):
            raise PermissionDeniedError(f"This action requires the '{role}' role.")

    def _update(
        self,
        release: Release,
        state: ReleaseState,
        actor: str,
        message: str,
        **fields: Any,
    ) -> None:
        history = [*release.history, _event(state, actor, message)]
        values = {"state": state, "history": json.dumps(history), **fields}
        assignments = ", ".join(f"{key} = ?" for key in values)
        with self.store._tx() as db:
            db.execute(
                f"UPDATE releases SET {assignments} WHERE id = ?",
                (*values.values(), release.id),
            )


def _event(state: str, actor: str, message: str) -> dict[str, str]:
    return {"state": state, "actor": actor, "message": message, "at": utc_now()}


def _release(row: sqlite3.Row) -> Release:
    values = dict(row)
    values["history"] = json.loads(values["history"])
    return Release(**values)
