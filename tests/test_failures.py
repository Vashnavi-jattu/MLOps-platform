"""Failure tests (MF-077): bad input, denied writes, and missing dependencies.

These sweep every write route instead of picking a few, so a new route that
forgets a role check or crashes on bad input fails here.
"""

import re

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine

from mlops_platform.api.app import ApiSettings, create_api
from mlops_platform.auth import create_token
from mlops_platform.errors import ServiceUnavailableError
from mlops_platform.store import PlatformStore
from tests.fakes import ImmediateExecutor, InProcessBackend
from tests.test_api import project_config

UNREACHABLE_MLFLOW = "http://127.0.0.1:9"


def build(tmp_path, tracking_uri=None):
    uri = tracking_uri or f"sqlite:///{tmp_path / 'mlflow.db'}"
    settings = ApiSettings(
        tracking_uri=uri,
        store_path=tmp_path / "platform.db",
        projects_dir=tmp_path / "projects",
    )
    app = create_api(
        settings, backend=InProcessBackend(uri), executor=ImmediateExecutor()
    )
    store = PlatformStore(settings.store_path)
    tokens = {
        role: create_token(store, role, role)
        for role in ("viewer", "operator", "admin")
    }
    return app, store, tokens


def write_routes(app):
    """(method, concrete path) for every write route, path params filled in.

    Read from the OpenAPI document, which lists every route however routers
    are included.
    """
    found = []
    for path, operations in app.openapi()["paths"].items():
        if not path.startswith("/api/v1/"):
            continue
        for method in operations:
            if method in ("post", "put", "patch", "delete"):
                found.append((method.upper(), re.sub(r"\{[^}]+\}", "x", path)))
    return sorted(found)


@pytest.fixture
def setup(tmp_path):
    app, store, tokens = build(tmp_path)
    with TestClient(app, raise_server_exceptions=False) as client:
        yield app, client, store, tokens


def auth(token):
    return {"Authorization": f"Bearer {token}"}


def test_the_sweep_covers_every_write_route(setup):
    app, *_ = setup
    paths = {path for _, path in write_routes(app)}
    assert len(paths) >= 12
    for expected in (
        "/api/v1/projects",
        "/api/v1/deployments",
        "/api/v1/releases/x/approve",
        "/api/v1/deployments/x/predictions",
    ):
        assert any(p.startswith(expected) for p in paths), expected


# ------------------------------------------------------------ denied writes


def test_every_write_without_a_token_is_401_and_audited(setup):
    app, client, store, _ = setup
    routes = write_routes(app)
    for method, path in routes:
        response = client.request(method, path, json={})
        assert response.status_code == 401, (method, path, response.text)
        assert response.json()["error"]["code"] == "unauthenticated"
    denied = [e for e in store.audit_log(1000) if e["outcome"] == "denied"]
    assert {(e["method"], e["path"]) for e in denied} == set(routes)


def test_every_write_by_a_viewer_is_403_and_audited(setup):
    app, client, store, tokens = setup
    for method, path in write_routes(app):
        response = client.request(method, path, json={}, headers=auth(tokens["viewer"]))
        assert response.status_code == 403, (method, path, response.text)
    entries = store.audit_log(1000)
    assert entries and all(
        e["actor"] == "viewer" and e["outcome"] == "denied" for e in entries
    )


def test_revoked_and_malformed_tokens_cannot_write(setup):
    _, client, store, tokens = setup
    store.revoke_token("admin")
    for header in (
        auth(tokens["admin"]),
        {"Authorization": "Basic YWRtaW46YWRtaW4="},
        {"Authorization": "Bearer not-a-platform-token"},
        {"Authorization": "Bearer"},
    ):
        response = client.post("/api/v1/projects", json={}, headers=header)
        assert response.status_code == 401, header


def test_operators_cannot_approve_releases_or_read_the_audit_log(setup):
    _, client, _, tokens = setup
    headers = auth(tokens["operator"])
    approve = client.post(
        "/api/v1/releases/x/approve", json={"reason": "ok"}, headers=headers
    )
    assert approve.status_code in (403, 404)
    assert client.get("/api/v1/audit", headers=headers).status_code == 403


# ----------------------------------------------------------- invalid input


@pytest.mark.parametrize(
    "body",
    [
        {"unexpected_field": 1},
        {"config": "not-an-object"},
        {"config_path": 42},
        [],
        None,
    ],
)
def test_invalid_project_payloads_are_422_never_500(setup, body):
    _, client, store, tokens = setup
    response = client.post(
        "/api/v1/projects", json=body, headers=auth(tokens["operator"])
    )
    assert response.status_code == 422, response.text
    assert response.json()["error"]["code"] in ("validation_error", "invalid_config")
    assert store.list_projects() == []


def test_every_write_route_rejects_malformed_json_without_500(setup):
    app, client, _, tokens = setup
    headers = {**auth(tokens["admin"]), "Content-Type": "application/json"}
    for method, path in write_routes(app):
        response = client.request(method, path, content=b"{not json", headers=headers)
        assert response.status_code < 500, (method, path, response.text)
        assert "Traceback" not in response.text


def test_every_write_route_rejects_unknown_fields_without_500(setup):
    app, client, _, tokens = setup
    for method, path in write_routes(app):
        response = client.request(
            method, path, json={"bogus": True}, headers=auth(tokens["admin"])
        )
        assert response.status_code < 500, (method, path, response.text)


def test_project_config_with_bad_values_is_explained(setup, churn_csv):
    _, client, _, tokens = setup
    config = project_config(churn_csv, name="bad name!")
    response = client.post(
        "/api/v1/projects", json={"config": config}, headers=auth(tokens["operator"])
    )
    assert response.status_code == 422
    assert "project.name" in response.json()["error"]["message"]


# ---------------------------------------------------- missing dependencies


@pytest.fixture
def mlflow_down(tmp_path, monkeypatch):
    monkeypatch.setenv("MLFLOW_HTTP_REQUEST_MAX_RETRIES", "0")
    monkeypatch.setenv("MLFLOW_HTTP_REQUEST_TIMEOUT", "2")
    app, store, tokens = build(tmp_path, tracking_uri=UNREACHABLE_MLFLOW)
    with TestClient(
        app, raise_server_exceptions=False, headers=auth(tokens["admin"])
    ) as client:
        yield client, store


def test_health_reports_degraded_when_mlflow_is_down(mlflow_down):
    client, _ = mlflow_down
    body = client.get("/api/v1/health").json()
    assert body["status"] == "degraded"
    assert body["tracking"]["status"] == "unavailable"


@pytest.mark.parametrize(
    "path",
    [
        "/api/v1/models",
        "/api/v1/models/churn/versions",
        "/api/v1/models/churn/versions/1",
        "/api/v1/runs/0123456789abcdef",
    ],
)
def test_mlflow_outage_is_503_not_404_or_500(mlflow_down, path):
    client, _ = mlflow_down
    response = client.get(path)
    assert response.status_code == 503, response.text
    assert response.json()["error"]["code"] == "service_unavailable"


def test_training_while_mlflow_is_down_fails_the_operation_cleanly(
    mlflow_down, churn_csv
):
    client, store = mlflow_down
    created = client.post(
        "/api/v1/projects", json={"config": project_config(churn_csv)}
    )
    assert created.status_code == 201
    accepted = client.post("/api/v1/projects/api-churn/runs", json={})
    assert accepted.status_code == 202
    operation = client.get(accepted.json()["status_url"]).json()
    assert operation["status"] == "failed"
    assert "unavailable" in operation["error"].lower()


def test_lost_platform_database_is_503_without_leaking_the_password(setup):
    _, client, store, tokens = setup
    headers = auth(tokens["admin"])
    assert client.get("/api/v1/projects", headers=headers).status_code == 200
    # Swap the engine for one whose server is gone, as if PostgreSQL died.
    store.db.engine = create_engine(
        "postgresql+psycopg://mlops:s3cret@127.0.0.1:9/platform",
        connect_args={"connect_timeout": 2},
    )
    store.db.url = "postgresql+psycopg://mlops:s3cret@127.0.0.1:9/platform"
    for method, path in (("GET", "/api/v1/operations"), ("POST", "/api/v1/projects")):
        response = client.request(method, path, json={}, headers=headers)
        assert response.status_code in (401, 503), (method, path, response.text)
        assert "s3cret" not in response.text


def test_unreachable_database_at_start_up_is_a_clear_error():
    with pytest.raises(ServiceUnavailableError, match=r"\*\*\*@127\.0\.0\.1:9"):
        PlatformStore(url="postgresql+psycopg://mlops:s3cret@127.0.0.1:9/platform")
