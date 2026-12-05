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
import time
from dataclasses import dataclass
from typing import Any, Literal
from uuid import uuid4

from mlops_platform.auth import PermissionDeniedError, Principal
from mlops_platform.deployments import DeploymentService
from mlops_platform.errors import LifecycleError, NotFoundError
from mlops_platform.registry import get_model_version, resolve_alias, set_alias
from mlops_platform.store import PlatformStore, utc_now

Environment = Literal["staging", "production"]
ReleaseState = Literal[
    "pending_approval",
    "approved",
    "rejected",
    "deployed",
    "failed",
    "superseded",
    "rolled_back",
]
Role = Literal["champion", "challenger"]
ROLES: tuple[Role, ...] = ("champion", "challenger")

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
-- Which release currently serves each role, per environment and model
-- (MF-060). Rows are replaced as releases deploy; the releases keep history.
CREATE TABLE IF NOT EXISTS release_slots (
    environment TEXT NOT NULL,
    model_name TEXT NOT NULL,
    role TEXT NOT NULL,
    release_id TEXT NOT NULL,
    model_version TEXT NOT NULL,
    image_digest TEXT NOT NULL,
    deployment_id TEXT NOT NULL,
    registry_alias TEXT NOT NULL,
    previous_release_id TEXT,
    updated_at TEXT NOT NULL,
    PRIMARY KEY (environment, model_name, role)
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
    role: str = "champion"
    # Runtime settings the release was deployed with, reused by rollbacks.
    deploy_config: str = "{}"


@dataclass(frozen=True)
class RollbackResult:
    """What a rollback restored and how it was verified (MF-064)."""

    environment: str
    model_name: str
    role: str
    rolled_back_release: str
    restored_release: str
    restored_version: str
    image_digest: str
    deployment_id: str
    deployment_status: str
    prediction_status: int
    duration_seconds: float


@dataclass(frozen=True)
class ReleaseSlot:
    """The release serving one role (champion or challenger)."""

    environment: str
    model_name: str
    role: str
    release_id: str
    model_version: str
    image_digest: str
    deployment_id: str
    registry_alias: str
    previous_release_id: str | None
    updated_at: str


def registry_alias(environment: str, role: str) -> str:
    """Production uses champion/challenger; other environments are prefixed."""
    return role if environment == "production" else f"{environment}-{role}"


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
            columns = {row[1] for row in db.execute("PRAGMA table_info(releases)")}
            if "role" not in columns:  # added in MF-060
                db.execute(
                    "ALTER TABLE releases ADD COLUMN role TEXT NOT NULL "
                    "DEFAULT 'champion'"
                )
            if "deploy_config" not in columns:  # added in MF-064
                db.execute(
                    "ALTER TABLE releases ADD COLUMN deploy_config TEXT NOT NULL "
                    "DEFAULT '{}'"
                )

    # -------------------------------------------------------------- reads

    def get(self, release_id: str) -> Release:
        with self.store._tx() as db:
            row = db.execute(
                "SELECT * FROM releases WHERE id = ?", (release_id,)
            ).fetchone()
        if row is None:
            raise NotFoundError(f"Release '{release_id}' was not found.")
        return _release(row)

    def list_releases(self) -> list[Release]:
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
        role: Role = "champion",
    ) -> Release:
        """Pin a registered version and the exact image digest for approval."""
        self._require(principal, "operator")
        if role not in ROLES:
            raise LifecycleError("A release role must be 'champion' or 'challenger'.")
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
                "requested_at, notes, history, role) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'pending_approval', ?, ?, ?, ?, ?)",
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
                    role,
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
        alias = self.ensure_deployable(release)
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
            deploy_config=json.dumps({"backend": record.backend}),
        )
        if state == "deployed":
            self._fill_slot(self.get(release_id), alias, principal.name)
        return self.get(release_id)

    def rollback(
        self,
        principal: Principal,
        environment: str,
        model_name: str,
        role: Role = "champion",
        reason: str = "",
    ) -> RollbackResult:
        """Restore the previous healthy release in a slot (MF-064).

        Redeploys that release's exact model version and image digest on the
        runtime it used, waits for the rollout and readiness, checks a live
        prediction, moves the slot and registry alias back, stops the
        rolled-back deployment, and records everything in both releases'
        history. API calls are also written to the audit log.
        """
        self._require(principal, "operator")
        if not reason.strip():
            raise LifecycleError("Give a reason for the rollback.")
        started = time.monotonic()
        current_slots = [
            s for s in self.slots(environment, model_name) if s.role == role
        ]
        if not current_slots:
            raise NotFoundError(
                f"No {role} release is deployed for {model_name} in {environment}."
            )
        slot = current_slots[0]
        previous = self._previous_healthy(slot)
        current = self.get(slot.release_id)
        config = json.loads(previous.deploy_config or "{}")
        record = self.deployments.deploy(
            previous.model_name,
            previous.model_version,
            image=previous.image_ref,
            backend=config.get("backend"),
        )
        record = self.deployments.wait_until_healthy(record.id)
        if record.status != "healthy":
            raise LifecycleError(
                f"Rollback deployment {record.id} is {record.status}: {record.error}"
            )
        metadata = self.deployments.metadata(record.id)
        instance = {
            column["name"]: ("" if column["type"] == "string" else 0)
            for column in metadata["inputs"]
        }
        status, _ = self.deployments.predict(record.id, {"instances": [instance]})
        if status != 200 or metadata["model_version"] != previous.model_version:
            raise LifecycleError(
                f"Rollback deployment {record.id} failed verification "
                f"(prediction HTTP {status}, serving v{metadata['model_version']})."
            )

        alias = registry_alias(environment, role)
        set_alias(
            self.tracking_uri,
            model_name,
            alias,
            previous.model_version,
            reason=f"rollback from release {current.id}: {reason}",
        )
        with self.store._tx() as db:
            db.execute(
                "UPDATE release_slots SET release_id = ?, model_version = ?, "
                "image_digest = ?, deployment_id = ?, previous_release_id = ?, "
                "updated_at = ? WHERE environment = ? AND model_name = ? AND role = ?",
                (
                    previous.id,
                    previous.model_version,
                    previous.image_digest,
                    record.id,
                    current.id,
                    utc_now(),
                    environment,
                    model_name,
                    role,
                ),
            )
        if current.deployment_id:
            self.deployments.stop(current.deployment_id)
        self._update(current, "rolled_back", principal.name, f"Rolled back: {reason}")
        self._update(
            previous,
            "deployed",
            principal.name,
            f"Restored by rollback from release {current.id} as deployment "
            f"{record.id}.",
            deployment_id=record.id,
        )
        return RollbackResult(
            environment=environment,
            model_name=model_name,
            role=role,
            rolled_back_release=current.id,
            restored_release=previous.id,
            restored_version=previous.model_version,
            image_digest=previous.image_digest,
            deployment_id=record.id,
            deployment_status=record.status,
            prediction_status=status,
            duration_seconds=round(time.monotonic() - started, 2),
        )

    def _previous_healthy(self, slot: "ReleaseSlot") -> Release:
        """The most recent other release in this slot that deployed healthily."""
        candidates = [
            release
            for release in self.list_releases()
            if release.environment == slot.environment
            and release.model_name == slot.model_name
            and release.role == slot.role
            and release.id != slot.release_id
            and any(event["state"] == "deployed" for event in release.history)
        ]
        if not candidates:
            raise LifecycleError(
                f"There is no earlier healthy {slot.role} release of "
                f"{slot.model_name} in {slot.environment} to roll back to."
            )
        # list_releases is newest first.
        return candidates[0]

    def ensure_deployable(self, release: Release) -> str:
        """Check lifecycle rules before deploying; return the registry alias."""
        if release.state != "approved":
            raise LifecycleError(
                f"Release '{release.id}' is {release.state}; only approved "
                "releases can be deployed."
            )
        if release.role == "champion" and release.environment == "production":
            # Production champions must have passed the quality gates, which
            # is what moves the registry's champion alias (MF-024).
            try:
                current = resolve_alias(
                    self.tracking_uri, release.model_name, "champion"
                )
            except NotFoundError:
                current = None
            if current is None or current.version != release.model_version:
                raise LifecycleError(
                    f"{release.model_name} v{release.model_version} is not the "
                    "registry champion; promote it through the quality gates first."
                )
        return registry_alias(release.environment, release.role)

    def slots(
        self, environment: str | None = None, model_name: str | None = None
    ) -> list[ReleaseSlot]:
        """Current champion and challenger releases (MF-060)."""
        query = "SELECT * FROM release_slots WHERE 1 = 1"
        params: list[str] = []
        if environment:
            query += " AND environment = ?"
            params.append(environment)
        if model_name:
            query += " AND model_name = ?"
            params.append(model_name)
        with self.store._tx() as db:
            rows = db.execute(query + " ORDER BY environment, model_name, role", params)
            return [ReleaseSlot(**dict(row)) for row in rows.fetchall()]

    def _fill_slot(self, release: Release, alias: str, actor: str) -> None:
        """Record the release in its role, move the alias, retire the old one."""
        set_alias(
            self.tracking_uri,
            release.model_name,
            alias,
            release.model_version,
            reason=f"release {release.id} deployed",
        )
        previous = [
            slot
            for slot in self.slots(release.environment, release.model_name)
            if slot.role == release.role
        ]
        previous_id = previous[0].release_id if previous else None
        with self.store._tx() as db:
            db.execute(
                "INSERT OR REPLACE INTO release_slots (environment, model_name, role, "
                "release_id, model_version, image_digest, deployment_id, "
                "registry_alias, previous_release_id, updated_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    release.environment,
                    release.model_name,
                    release.role,
                    release.id,
                    release.model_version,
                    release.image_digest,
                    release.deployment_id,
                    alias,
                    previous_id,
                    utc_now(),
                ),
            )
        if previous_id and previous_id != release.id:
            old = self.get(previous_id)
            self._update(
                old,
                "superseded",
                actor,
                f"Replaced as {release.role} by release {release.id}.",
            )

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
