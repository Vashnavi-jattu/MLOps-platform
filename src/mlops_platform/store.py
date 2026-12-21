"""Persistent platform records: projects, operations, and deployments.

MLflow owns runs and model versions. This store keeps the records MLOPs
itself owns, shared by the CLI and the control API. It uses PostgreSQL when
``MLOPS_DATABASE_URL`` is set (MF-073) and otherwise a SQLite file at
``$MLOPS_HOME/platform.db`` (default ``~/.mlops``). The schema is managed by
Alembic migrations (``mlops_platform/migrations``).
"""

import json
import os
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import uuid4

from mlops_platform.database import Database, IntegrityError, Session
from mlops_platform.errors import MLOPsError, NotFoundError

OPERATION_STATES = ("pending", "running", "succeeded", "failed")
DEPLOYMENT_STATES = ("pending", "starting", "healthy", "failed", "stopped")


class ConflictError(MLOPsError):
    """The record already exists or the state change is not allowed."""

    code = "conflict"
    exit_code = 4


def utc_now(precise: bool = False) -> str:
    spec = "milliseconds" if precise else "seconds"
    return datetime.now(UTC).isoformat(timespec=spec).replace("+00:00", "Z")


def database_url_from_env() -> str | None:
    """MLOPS_DATABASE_URL, with the password read from a file if given.

    On AKS the Key Vault CSI driver mounts the PostgreSQL password as a file
    (MLOPS_DATABASE_PASSWORD_FILE), so it never appears in a manifest or an
    environment variable.
    """
    url = os.environ.get("MLOPS_DATABASE_URL")
    password_file = os.environ.get("MLOPS_DATABASE_PASSWORD_FILE")
    if not url or not password_file:
        return url
    from sqlalchemy.engine import make_url

    password = Path(password_file).read_text(encoding="utf-8").strip()
    return make_url(url).set(password=password).render_as_string(hide_password=False)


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
    """Platform records in PostgreSQL or SQLite (see module docstring)."""

    def __init__(self, path: str | Path | None = None, url: str | None = None) -> None:
        database_url = url or (None if path else database_url_from_env())
        if database_url:
            self.path: Path | None = None
            self.db = _shared_database(database_url)
        else:
            self.path = Path(path) if path else default_store_path()
            self.db = _shared_database(f"sqlite:///{self.path}", self.path)

    @contextmanager
    def _tx(self) -> Iterator[Session]:
        with self.db.transaction() as session:
            yield session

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
        except IntegrityError as exc:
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

    def add_token(
        self, name: str, role: str, token_hash: str, expires_at: str | None = None
    ) -> None:
        try:
            with self._tx() as db:
                db.execute(
                    "INSERT INTO api_tokens "
                    "(name, role, token_hash, created_at, expires_at) "
                    "VALUES (?, ?, ?, ?, ?)",
                    (name, role, token_hash, utc_now(), expires_at),
                )
        except IntegrityError as exc:
            raise ConflictError(f"A token named '{name}' already exists.") from exc

    def active_tokens(self) -> list[dict[str, Any]]:
        with self._tx() as db:
            rows = db.execute(
                "SELECT name, role, token_hash FROM api_tokens "
                "WHERE revoked_at IS NULL AND (expires_at IS NULL OR expires_at > ?)",
                (utc_now(),),
            ).fetchall()
        return [dict(row) for row in rows]

    def list_tokens(self) -> list[dict[str, Any]]:
        """Token names and roles; hashes are never returned."""
        with self._tx() as db:
            rows = db.execute(
                "SELECT name, role, created_at, expires_at, revoked_at FROM api_tokens "
                "ORDER BY name"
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
        """Nothing to do: the engine is shared for the process's lifetime."""


def _operation(row: Any) -> OperationRecord:
    values = dict(row)
    values["result"] = json.loads(values["result"]) if values["result"] else None
    return OperationRecord(**values)


_databases: dict[str, Database] = {}
_databases_lock = __import__("threading").Lock()


def _shared_database(url: str, sqlite_path: Path | None = None) -> Database:
    """One engine (and one migration run) per database URL per process."""
    with _databases_lock:
        if url not in _databases:
            if sqlite_path is not None:
                sqlite_path.parent.mkdir(parents=True, exist_ok=True)
            _databases[url] = Database(url)
        return _databases[url]
