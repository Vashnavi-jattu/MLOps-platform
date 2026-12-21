"""Platform database: migrations, placeholders, upserts (MF-073).

Runs on SQLite, and also on PostgreSQL when MLOPS_TEST_DATABASE_URL is set
(the CI integration job uses the Compose PostgreSQL).
"""

import os
import sqlite3
from uuid import uuid4

import pytest
from sqlalchemy import create_engine, text

from mlops_platform.auth import authenticate, create_token
from mlops_platform.database import Database
from mlops_platform.store import ConflictError, PlatformStore

POSTGRES = os.environ.get("MLOPS_TEST_DATABASE_URL")


@pytest.fixture(params=["sqlite", "postgresql"])
def store(request, tmp_path):
    if request.param == "sqlite":
        yield PlatformStore(tmp_path / "platform.db")
        return
    if not POSTGRES:
        pytest.skip("set MLOPS_TEST_DATABASE_URL to test PostgreSQL")
    # A fresh database per test keeps runs independent.
    name = f"mlops_test_{uuid4().hex[:8]}"
    admin = create_engine(POSTGRES, isolation_level="AUTOCOMMIT")
    with admin.connect() as connection:
        connection.execute(text(f'CREATE DATABASE "{name}"'))
    url = POSTGRES.rsplit("/", 1)[0] + f"/{name}"
    yield PlatformStore(url=url)
    from mlops_platform import store as store_module

    store_module._databases.pop(url).dispose()
    with admin.connect() as connection:
        connection.execute(text(f'DROP DATABASE "{name}" WITH (FORCE)'))
    admin.dispose()


def test_migrations_reach_head_and_records_round_trip(store):
    assert store.db.current_revision() == "0002"
    project = store.add_project("p1", "/x/mlops.yaml", "it's quoted?")
    assert store.get_project("p1") == project  # '?' inside a value is data
    with pytest.raises(ConflictError):
        store.add_project("p1", "/y", "")

    record = store.create_deployment("churn", "1", backend="kubernetes")
    store.update_deployment(record.id, status="healthy", port=8100)
    assert store.get_deployment(record.id).backend == "kubernetes"
    statuses = [e["status"] for e in store.deployment_events(record.id)]
    assert statuses == ["pending", "healthy"]

    token = create_token(store, "ci", "operator")
    assert authenticate(store, token).role == "operator"
    store.revoke_token("ci")
    store.record_audit(
        actor="ci",
        role="operator",
        method="POST",
        path="/x",
        status_code=201,
        request_id="r",
    )
    assert store.audit_log()[0]["outcome"] == "succeeded"


def test_upsert_inserts_then_updates(store):
    for status in ("running", "promoted"):
        with store._tx() as db:
            db.upsert(
                "canary_runs",
                {
                    "id": "run1",
                    "champion_deployment": "a",
                    "challenger_deployment": "b",
                    "status": status,
                    "policy": "{}",
                    "stages": "[]",
                    "started_at": "2026-12-21T00:00:00Z",
                },
                keys=["id"],
            )
    with store._tx() as db:
        rows = db.execute("SELECT status FROM canary_runs").fetchall()
    assert [r["status"] for r in rows] == ["promoted"]


def test_legacy_sqlite_database_is_upgraded_in_place(tmp_path):
    """Databases created before MF-073 had tables but no migrations."""
    path = tmp_path / "old.db"
    legacy = sqlite3.connect(path)
    legacy.executescript(
        """
        CREATE TABLE projects (id TEXT PRIMARY KEY, description TEXT NOT NULL DEFAULT '',
            config_path TEXT NOT NULL, created_at TEXT NOT NULL);
        INSERT INTO projects VALUES ('kept', '', '/a', '2026-01-01T00:00:00Z');
        CREATE TABLE deployments (id TEXT PRIMARY KEY, model_name TEXT NOT NULL,
            model_version TEXT NOT NULL, status TEXT NOT NULL, endpoint TEXT,
            container_name TEXT, port INTEGER, error TEXT, created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL);
        INSERT INTO deployments VALUES ('d1', 'm', '1', 'stopped', NULL, NULL, NULL,
            NULL, 'x', 'x');
        """
    )
    legacy.commit()
    legacy.close()

    database = Database(f"sqlite:///{path}")

    assert database.current_revision() == "0002"
    with database.transaction() as db:
        assert db.execute("SELECT id FROM projects").fetchone() == {"id": "kept"}
        row = db.execute(
            "SELECT backend FROM deployments WHERE id = ?", ("d1",)
        ).fetchone()
        assert row == {"backend": "docker"}  # added column, default applied
        assert db.execute("SELECT COUNT(*) AS n FROM drift_checks").fetchone() == {
            "n": 0
        }
    database.dispose()


def test_service_queries_run_on_the_backend(store):
    """The SQL in releases, canary, and drift services runs on each backend."""
    from mlops_platform.drift_checks import DriftService
    from mlops_platform.progressive import ProgressiveRollout
    from mlops_platform.releases import ReleaseService

    releases = ReleaseService(store, None, "", "img")  # type: ignore[arg-type]
    assert releases.list_releases() == []
    assert releases.slots("production", "churn") == []
    with store._tx() as db:
        db.upsert(
            "release_slots",
            {
                "environment": "production",
                "model_name": "churn",
                "role": "champion",
                "release_id": "r1",
                "model_version": "1",
                "image_digest": "sha256:x",
                "deployment_id": "d1",
                "registry_alias": "champion",
                "previous_release_id": None,
                "updated_at": "2026-12-21T00:00:00Z",
            },
            keys=["environment", "model_name", "role"],
        )
    assert releases.slots("production", "churn")[0].release_id == "r1"
    assert ProgressiveRollout(store, gateway=1, backend=1, prometheus=1).history() == []  # type: ignore[arg-type]
    assert DriftService(store, None, "").history("d1") == []  # type: ignore[arg-type]


@pytest.mark.skipif(
    not os.environ.get("MLOPS_TEST_PG_CONTAINER"),
    reason="set MLOPS_TEST_PG_CONTAINER (make db-test) to test backup and restore",
)
def test_backup_and_restore_keep_records_and_schema(store):
    """pg_dump a platform database, restore it elsewhere, and read it back."""
    import subprocess

    if store.path is not None:
        pytest.skip("PostgreSQL only")
    store.add_project("backed-up", "/b/mlops.yaml", "survives restore")
    container = os.environ["MLOPS_TEST_PG_CONTAINER"]
    source = store.db.engine.url.database
    target = f"{source}_restored"

    def run(*args: str) -> bytes:
        return subprocess.run(
            ["docker", "exec", "-i", container, *args], check=True, capture_output=True
        ).stdout

    dump = run("pg_dump", "-U", "postgres", "--format=custom", source)
    run("createdb", "-U", "postgres", target)
    subprocess.run(
        [
            "docker",
            "exec",
            "-i",
            container,
            "pg_restore",
            "-U",
            "postgres",
            "-d",
            target,
        ],
        input=dump,
        check=True,
        capture_output=True,
    )
    url = POSTGRES.rsplit("/", 1)[0] + f"/{target}"
    restored = PlatformStore(url=url)
    try:
        assert restored.db.current_revision() == "0002"
        assert restored.get_project("backed-up").description == "survives restore"
    finally:
        from mlops_platform import store as store_module

        store_module._databases.pop(url).dispose()
        run("dropdb", "-U", "postgres", "--force", target)


def test_password_file_is_merged_into_the_url(tmp_path, monkeypatch):
    from mlops_platform.store import database_url_from_env

    secret = tmp_path / "postgres-password"
    secret.write_text("s3cr/t@pw\n")
    monkeypatch.setenv(
        "MLOPS_DATABASE_URL",
        "postgresql+psycopg://mlopsadmin@db.internal:5432/platform",
    )
    monkeypatch.setenv("MLOPS_DATABASE_PASSWORD_FILE", str(secret))
    url = database_url_from_env()
    assert (
        url == "postgresql+psycopg://mlopsadmin:s3cr%2Ft%40pw@db.internal:5432/platform"
    )
    monkeypatch.delenv("MLOPS_DATABASE_PASSWORD_FILE")
    assert database_url_from_env().endswith("@db.internal:5432/platform")
