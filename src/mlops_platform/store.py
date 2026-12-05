"""Persistent platform records: projects, operations, and deployments.

MLflow owns runs and model versions. This SQLite store keeps the records
MLOPs itself owns, shared by the CLI and the control API. The database lives
at ``$MLOPS_HOME/platform.db`` (default ``~/.mlops``). A PostgreSQL backend
with migrations is planned for the hosted releases.
"""

import json
import os
import sqlite3
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import uuid4

from mlops_platform.errors import MLOPsError, NotFoundError

SCHEMA = """
CREATE TABLE IF NOT EXISTS projects (
    id TEXT PRIMARY KEY,
    description TEXT NOT NULL DEFAULT '',
    config_path TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS operations (
    id TEXT PRIMARY KEY,
    kind TEXT NOT NULL,
    status TEXT NOT NULL,
    project_id TEXT,
    created_at TEXT NOT NULL,
    started_at TEXT,
    finished_at TEXT,
    result TEXT,
    error TEXT
);
CREATE TABLE IF NOT EXISTS api_tokens (
    name TEXT PRIMARY KEY,
    role TEXT NOT NULL,
    token_hash TEXT NOT NULL UNIQUE,
    created_at TEXT NOT NULL,
    revoked_at TEXT
);
CREATE TABLE IF NOT EXISTS audit_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    at TEXT NOT NULL,
    actor TEXT NOT NULL,
    role TEXT,
    method TEXT NOT NULL,
    path TEXT NOT NULL,
    status_code INTEGER NOT NULL,
    outcome TEXT NOT NULL,
    request_id TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS deployment_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    deployment_id TEXT NOT NULL,
    status TEXT NOT NULL,
    message TEXT,
    at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS deployments (
    id TEXT PRIMARY KEY,
    model_name TEXT NOT NULL,
    model_version TEXT NOT NULL,
    status TEXT NOT NULL,
    endpoint TEXT,
    container_name TEXT,
    port INTEGER,
    error TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
"""

OPERATION_STATES = ("pending", "running", "succeeded", "failed")
DEPLOYMENT_STATES = ("pending", "starting", "healthy", "failed", "stopped")


class ConflictError(MLOPsError):
    """The record already exists or the state change is not allowed."""

    code = "conflict"
    exit_code = 4


def utc_now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds").replace("+00:00", "Z")


def default_store_path() -> Path:
    home = Path(os.environ.get("MLOPS_HOME", Path.home() / ".mlops")).expanduser()
    return home / "platform.db"


@dataclass(frozen=True)
class ProjectRecord:
    id: str
    description: str
    config_path: str
    created_at: str


@dataclass(frozen=True)
class OperationRecord:
    id: str
    kind: str
    status: str
    project_id: str | None
    created_at: str
    started_at: str | None
    finished_at: str | None
    result: Any
    error: str | None


@dataclass(frozen=True)
class DeploymentRecord:
    id: str
    model_name: str
    model_version: str
    status: str
    endpoint: str | None
    container_name: str | None
    port: int | None
    error: str | None
    created_at: str
    updated_at: str
    backend: str = "docker"


class PlatformStore:
    """Thread-safe SQLite access; one connection guarded by a lock."""

    def __init__(self, path: str | Path | None = None) -> None:
        self.path = Path(path) if path else default_store_path()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._db = sqlite3.connect(self.path, check_same_thread=False)
        self._db.row_factory = sqlite3.Row
        with self._tx() as db:
            db.executescript(SCHEMA)
            # Added in MF-052; older databases gain the column here.
            columns = {row[1] for row in db.execute("PRAGMA table_info(deployments)")}
            if "backend" not in columns:
                db.execute(
                    "ALTER TABLE deployments ADD COLUMN backend TEXT NOT NULL "
                    "DEFAULT 'docker'"
                )

    @contextmanager
    def _tx(self) -> Iterator[sqlite3.Connection]:
        with self._lock, self._db:
            yield self._db

    # ------------------------------------------------------------ projects

    def add_project(
        self, project_id: str, config_path: str, description: str
    ) -> ProjectRecord:
        record = ProjectRecord(project_id, description, config_path, utc_now())
        try:
            with self._tx() as db:
                db.execute(
                    "INSERT INTO projects VALUES (?, ?, ?, ?)",
                    (
                        record.id,
                        record.description,
                        record.config_path,
                        record.created_at,
                    ),
                )
        except sqlite3.IntegrityError as exc:
            raise ConflictError(f"Project '{project_id}' already exists.") from exc
        return record

    def get_project(self, project_id: str) -> ProjectRecord:
        with self._tx() as db:
            row = db.execute(
                "SELECT * FROM projects WHERE id = ?", (project_id,)
            ).fetchone()
        if row is None:
            raise NotFoundError(f"Project '{project_id}' was not found.")
        return ProjectRecord(**dict(row))

    def list_projects(self) -> list[ProjectRecord]:
        with self._tx() as db:
            rows = db.execute(
                "SELECT * FROM projects ORDER BY created_at DESC, id"
            ).fetchall()
        return [ProjectRecord(**dict(row)) for row in rows]

    # ---------------------------------------------------------- operations

    def create_operation(self, kind: str, project_id: str | None) -> OperationRecord:
        operation_id = uuid4().hex
        with self._tx() as db:
            db.execute(
                "INSERT INTO operations (id, kind, status, project_id, created_at) "
                "VALUES (?, ?, 'pending', ?, ?)",
                (operation_id, kind, project_id, utc_now()),
            )
        return self.get_operation(operation_id)

    def update_operation(
        self,
        operation_id: str,
        status: str,
        *,
        result: Any = None,
        error: str | None = None,
    ) -> OperationRecord:
        if status not in OPERATION_STATES:
            raise ValueError(f"Unknown operation status: {status}")
        now = utc_now()
        with self._tx() as db:
            if status == "running":
                db.execute(
                    "UPDATE operations SET status = ?, started_at = ? WHERE id = ?",
                    (status, now, operation_id),
                )
            else:
                db.execute(
                    "UPDATE operations SET status = ?, finished_at = ?, result = ?, "
                    "error = ? WHERE id = ?",
                    (status, now, json.dumps(result, default=str), error, operation_id),
                )
        return self.get_operation(operation_id)

    def get_operation(self, operation_id: str) -> OperationRecord:
        with self._tx() as db:
            row = db.execute(
                "SELECT * FROM operations WHERE id = ?", (operation_id,)
            ).fetchone()
        if row is None:
            raise NotFoundError(f"Operation '{operation_id}' was not found.")
        return _operation(row)

    def list_operations(self, project_id: str | None = None) -> list[OperationRecord]:
        query = "SELECT * FROM operations"
        params: tuple[Any, ...] = ()
        if project_id:
            query += " WHERE project_id = ?"
            params = (project_id,)
        with self._tx() as db:
            rows = db.execute(query + " ORDER BY created_at DESC", params).fetchall()
        return [_operation(row) for row in rows]

    # --------------------------------------------------------- deployments

    def create_deployment(
        self, model_name: str, model_version: str, backend: str = "docker"
    ) -> DeploymentRecord:
        deployment_id = uuid4().hex[:12]
        now = utc_now()
        with self._tx() as db:
            db.execute(
                "INSERT INTO deployments (id, model_name, model_version, status, "
                "created_at, updated_at, backend) VALUES (?, ?, ?, 'pending', ?, ?, ?)",
                (deployment_id, model_name, model_version, now, now, backend),
            )
            db.execute(
                "INSERT INTO deployment_events (deployment_id, status, message, at) "
                "VALUES (?, 'pending', ?, ?)",
                (deployment_id, f"Requested {model_name} v{model_version}.", now),
            )
        return self.get_deployment(deployment_id)

    def update_deployment(self, deployment_id: str, **fields: Any) -> DeploymentRecord:
        allowed = {"status", "endpoint", "container_name", "port", "error"}
        unknown = set(fields) - allowed
        if unknown:
            raise ValueError(f"Unknown deployment fields: {sorted(unknown)}")
        if "status" in fields and fields["status"] not in DEPLOYMENT_STATES:
            raise ValueError(f"Unknown deployment status: {fields['status']}")
        assignments = ", ".join(f"{name} = ?" for name in fields)
        now = utc_now()
        with self._tx() as db:
            previous = db.execute(
                "SELECT status FROM deployments WHERE id = ?", (deployment_id,)
            ).fetchone()
            db.execute(
                f"UPDATE deployments SET {assignments}, updated_at = ? WHERE id = ?",
                (*fields.values(), now, deployment_id),
            )
            # Record every status change so the release history is complete.
            new_status = fields.get("status")
            if previous and new_status and new_status != previous["status"]:
                db.execute(
                    "INSERT INTO deployment_events (deployment_id, status, message, at) "
                    "VALUES (?, ?, ?, ?)",
                    (deployment_id, new_status, fields.get("error"), now),
                )
        return self.get_deployment(deployment_id)

    def deployment_events(self, deployment_id: str) -> list[dict[str, Any]]:
        """Status changes for one deployment, oldest first."""
        self.get_deployment(deployment_id)
        with self._tx() as db:
            rows = db.execute(
                "SELECT status, message, at FROM deployment_events "
                "WHERE deployment_id = ? ORDER BY id",
                (deployment_id,),
            ).fetchall()
        return [dict(row) for row in rows]

    def get_deployment(self, deployment_id: str) -> DeploymentRecord:
        with self._tx() as db:
            row = db.execute(
                "SELECT * FROM deployments WHERE id = ?", (deployment_id,)
            ).fetchone()
        if row is None:
            raise NotFoundError(f"Deployment '{deployment_id}' was not found.")
        return DeploymentRecord(**dict(row))

    def list_deployments(self) -> list[DeploymentRecord]:
        with self._tx() as db:
            rows = db.execute(
                "SELECT * FROM deployments ORDER BY created_at DESC"
            ).fetchall()
        return [DeploymentRecord(**dict(row)) for row in rows]

    # --------------------------------------------------------- API tokens

    def add_token(self, name: str, role: str, token_hash: str) -> None:
        try:
            with self._tx() as db:
                db.execute(
                    "INSERT INTO api_tokens (name, role, token_hash, created_at) "
                    "VALUES (?, ?, ?, ?)",
                    (name, role, token_hash, utc_now()),
                )
        except sqlite3.IntegrityError as exc:
            raise ConflictError(f"A token named '{name}' already exists.") from exc

    def active_tokens(self) -> list[dict[str, Any]]:
        with self._tx() as db:
            rows = db.execute(
                "SELECT name, role, token_hash FROM api_tokens WHERE revoked_at IS NULL"
            ).fetchall()
        return [dict(row) for row in rows]

    def list_tokens(self) -> list[dict[str, Any]]:
        """Token names and roles; hashes are never returned."""
        with self._tx() as db:
            rows = db.execute(
                "SELECT name, role, created_at, revoked_at FROM api_tokens ORDER BY name"
            ).fetchall()
        return [dict(row) for row in rows]

    def revoke_token(self, name: str) -> None:
        with self._tx() as db:
            cursor = db.execute(
                "UPDATE api_tokens SET revoked_at = ? "
                "WHERE name = ? AND revoked_at IS NULL",
                (utc_now(), name),
            )
        if cursor.rowcount == 0:
            raise NotFoundError(f"No active token named '{name}'.")

    # ---------------------------------------------------------- audit log

    def record_audit(
        self,
        *,
        actor: str,
        role: str | None,
        method: str,
        path: str,
        status_code: int,
        request_id: str,
    ) -> None:
        outcome = (
            "denied"
            if status_code in (401, 403)
            else "succeeded"
            if status_code < 400
            else "failed"
        )
        with self._tx() as db:
            db.execute(
                "INSERT INTO audit_log (at, actor, role, method, path, status_code, "
                "outcome, request_id) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    utc_now(),
                    actor,
                    role,
                    method,
                    path,
                    status_code,
                    outcome,
                    request_id,
                ),
            )

    def audit_log(self, limit: int = 200) -> list[dict[str, Any]]:
        with self._tx() as db:
            rows = db.execute(
                "SELECT * FROM audit_log ORDER BY id DESC LIMIT ?", (limit,)
            ).fetchall()
        return [dict(row) for row in rows]

    def close(self) -> None:
        self._db.close()


def _operation(row: sqlite3.Row) -> OperationRecord:
    values = dict(row)
    values["result"] = json.loads(values["result"]) if values["result"] else None
    return OperationRecord(**values)
