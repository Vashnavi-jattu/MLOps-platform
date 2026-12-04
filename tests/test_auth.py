"""Authentication, role checks, public read mode, and the audit log (MF-042)."""

import pytest
from fastapi.testclient import TestClient

from mlops_platform.api.app import ApiSettings, create_api
from mlops_platform.auth import authenticate, create_token, hash_token
from mlops_platform.errors import NotFoundError
from mlops_platform.store import ConflictError, PlatformStore
from tests.fakes import ImmediateExecutor, InProcessBackend


def make_client(tmp_path, **settings):
    config = ApiSettings(
        tracking_uri=f"sqlite:///{tmp_path / 'mlflow.db'}",
        store_path=tmp_path / "platform.db",
        projects_dir=tmp_path / "projects",
        **settings,
    )
    app = create_api(config, backend=InProcessBackend(""), executor=ImmediateExecutor())
    return TestClient(app), PlatformStore(config.store_path)


def bearer(token):
    return {"Authorization": f"Bearer {token}"}


def test_tokens_are_hashed_and_revocable(tmp_path):
    store = PlatformStore(tmp_path / "p.db")
    token = create_token(store, "ci", "operator")

    assert token.startswith("mlops_")
    assert all(token not in str(row) for row in store.list_tokens())
    assert store.active_tokens()[0]["token_hash"] == hash_token(token)
    assert authenticate(store, token).role == "operator"
    with pytest.raises(ConflictError):
        create_token(store, "ci", "viewer")
    store.revoke_token("ci")
    with pytest.raises(Exception, match="revoked"):
        authenticate(store, token)
    with pytest.raises(NotFoundError):
        store.revoke_token("ci")


def test_requests_without_or_with_bad_tokens_are_rejected(tmp_path):
    client, _ = make_client(tmp_path)

    assert client.get("/api/v1/health").status_code == 200  # always public
    missing = client.get("/api/v1/projects")
    assert missing.status_code == 401
    assert missing.json()["error"]["code"] == "unauthenticated"
    assert (
        client.get("/api/v1/projects", headers=bearer("mlops_wrong")).status_code == 401
    )
    malformed = client.get("/api/v1/projects", headers={"Authorization": "Basic abc"})
    assert malformed.status_code == 401


def test_viewers_read_but_cannot_write(tmp_path):
    client, store = make_client(tmp_path)
    viewer = bearer(create_token(store, "reader", "viewer"))

    assert client.get("/api/v1/projects", headers=viewer).status_code == 200
    assert client.get("/api/v1/auth/me", headers=viewer).json() == {
        "name": "reader",
        "role": "viewer",
    }
    denied = client.post("/api/v1/projects", headers=viewer, json={"config_path": "x"})
    assert denied.status_code == 403
    assert denied.json()["error"]["code"] == "forbidden"
    stop = client.delete("/api/v1/deployments/abc", headers=viewer)
    assert stop.status_code == 403


def test_operators_write_and_admins_read_the_audit_log(tmp_path):
    client, store = make_client(tmp_path)
    operator = bearer(create_token(store, "deployer", "operator"))
    admin = bearer(create_token(store, "boss", "admin"))
    viewer = bearer(create_token(store, "reader", "viewer"))

    # Passes auth; fails later because the file does not exist (422).
    attempt = client.post(
        "/api/v1/projects", headers=operator, json={"config_path": "/nope.yaml"}
    )
    assert attempt.status_code == 422
    client.post("/api/v1/projects", headers=viewer, json={"config_path": "/nope.yaml"})
    client.post("/api/v1/projects", json={"config_path": "/nope.yaml"})

    assert client.get("/api/v1/audit", headers=operator).status_code == 403
    log = client.get("/api/v1/audit", headers=admin).json()
    rows = [(e["actor"], e["method"], e["status_code"], e["outcome"]) for e in log]
    assert ("deployer", "POST", 422, "failed") in rows
    assert ("reader", "POST", 403, "denied") in rows
    assert ("anonymous", "POST", 401, "denied") in rows
    assert ("deployer", "GET", 403, "denied") in rows  # the audit read attempt


def test_public_read_mode_is_read_only(tmp_path):
    client, _ = make_client(tmp_path, public_read=True)

    assert client.get("/api/v1/projects").status_code == 200
    assert client.get("/api/v1/auth/me").json()["role"] == "viewer"
    assert client.post("/api/v1/projects", json={"config_path": "x"}).status_code == 401
    assert client.get("/api/v1/health").json()["auth"] == {
        "enabled": True,
        "public_read": True,
    }


def test_auth_can_be_disabled_for_local_development(tmp_path):
    client, _ = make_client(tmp_path, auth_enabled=False)
    assert client.get("/api/v1/auth/me").json() == {
        "name": "local-dev",
        "role": "admin",
    }
