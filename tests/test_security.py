"""Security fixes from the MF-076 audit (see docs/security.md)."""

from pathlib import Path

import pytest
from fastapi import FastAPI, Request
from fastapi.testclient import TestClient

from mlops_platform.api.app import ApiSettings, create_api
from mlops_platform.auth import AuthenticationError, authenticate, create_token
from mlops_platform.errors import MLOPsError
from mlops_platform.http_security import HardeningMiddleware
from mlops_platform.store import PlatformStore
from tests.fakes import ImmediateExecutor, InProcessBackend
from tests.test_api import project_config


@pytest.fixture
def secured(tmp_path, churn_csv):
    uri = f"sqlite:///{tmp_path / 'mlflow.db'}"
    settings = ApiSettings(
        tracking_uri=uri,
        store_path=tmp_path / "platform.db",
        projects_dir=tmp_path / "projects",
        allowed_roots=[tmp_path / "projects", churn_csv.parent],
        max_body_bytes=64 * 1024,
    )
    app = create_api(
        settings, backend=InProcessBackend(uri), executor=ImmediateExecutor()
    )
    store = PlatformStore(settings.store_path)
    token = create_token(store, "operator", "operator")
    with TestClient(app, headers={"Authorization": f"Bearer {token}"}) as client:
        yield client, store, tmp_path


# ------------------------------------------------------------ token expiry


def test_new_tokens_expire_after_90_days_by_default(tmp_path):
    store = PlatformStore(tmp_path / "platform.db")
    create_token(store, "default", "viewer")
    create_token(store, "forever", "viewer", expires_in_days=0)
    tokens = {t["name"]: t for t in store.list_tokens()}
    assert tokens["default"]["expires_at"].startswith(("2027-", "2028-", "2029-"))
    assert tokens["forever"]["expires_at"] is None
    assert "token_hash" not in tokens["default"]


def test_expired_token_is_rejected(tmp_path):
    store = PlatformStore(tmp_path / "platform.db")
    token = create_token(store, "old", "admin")
    assert authenticate(store, token).name == "old"
    with store._tx() as db:
        db.execute(
            "UPDATE api_tokens SET expires_at = ? WHERE name = ?",
            ("2020-01-01T00:00:00Z", "old"),
        )
    with pytest.raises(AuthenticationError, match="expired"):
        authenticate(store, token)


def test_negative_expiry_is_refused(tmp_path):
    with pytest.raises(MLOPsError):
        create_token(PlatformStore(tmp_path / "p.db"), "x", "viewer", -1)


# ------------------------------------------------- file access through API


def test_config_path_outside_allowed_roots_is_refused(secured, tmp_path):
    client, _, _ = secured
    outside = tmp_path.parent / "elsewhere" / "mlops.yaml"
    response = client.post("/api/v1/projects", json={"config_path": str(outside)})
    assert response.status_code == 422
    assert "allowed folders" in response.json()["error"]["message"]


@pytest.mark.parametrize(
    "dataset",
    [
        "/mnt/secrets/postgres-password",
        "/etc/passwd",
        "../../../../../../etc/passwd",
    ],
)
def test_dataset_outside_allowed_roots_is_refused(secured, churn_csv, dataset):
    client, store, _ = secured
    config = project_config(churn_csv, name="sneaky")
    config["dataset"]["path"] = dataset
    response = client.post("/api/v1/projects", json={"config": config})
    assert response.status_code == 422
    assert "dataset path" in response.json()["error"]["message"]
    assert store.list_projects() == []


def test_symlink_cannot_escape_allowed_roots(secured, churn_csv, tmp_path):
    client, _, _ = secured
    link = churn_csv.parent / "innocent.csv"
    link.symlink_to("/etc/hosts")
    config = project_config(churn_csv, name="linked")
    config["dataset"]["path"] = str(link)
    response = client.post("/api/v1/projects", json={"config": config})
    assert response.status_code == 422


def test_dataset_inside_allowed_roots_is_accepted(secured, churn_csv):
    client, _, _ = secured
    response = client.post(
        "/api/v1/projects", json={"config": project_config(churn_csv)}
    )
    assert response.status_code == 201


def test_from_env_restricts_paths_by_default(monkeypatch, tmp_path):
    monkeypatch.delenv("MLOPS_ALLOWED_ROOTS", raising=False)
    monkeypatch.setenv("MLOPS_PROJECTS_DIR", str(tmp_path / "p"))
    assert ApiSettings.from_env().allowed_roots == [tmp_path / "p", Path.cwd()]
    monkeypatch.setenv("MLOPS_ALLOWED_ROOTS", "/data/a:/data/b")
    assert ApiSettings.from_env().allowed_roots == [Path("/data/a"), Path("/data/b")]


# --------------------------------------------- body limits and HTTP headers


def test_oversized_body_gets_413_before_auth_or_parsing(secured):
    client, store, _ = secured
    response = client.post(
        "/api/v1/projects",
        content=b"{" + b" " * (65 * 1024) + b"}",
        headers={"Content-Type": "application/json"},
    )
    assert response.status_code == 413
    assert response.json()["error"]["code"] == "payload_too_large"
    assert response.headers["x-content-type-options"] == "nosniff"


def test_api_responses_carry_security_headers(secured):
    client, _, _ = secured
    response = client.get("/api/v1/projects")
    assert response.headers["x-content-type-options"] == "nosniff"
    assert response.headers["x-frame-options"] == "DENY"
    assert response.headers["referrer-policy"] == "no-referrer"
    assert response.headers["cache-control"] == "no-store"


def _echo_app(limit: int) -> TestClient:
    app = FastAPI()

    @app.post("/echo")
    async def echo(request: Request) -> dict[str, int]:
        return {"size": len(await request.body())}

    app.add_middleware(HardeningMiddleware, max_body_bytes=limit)
    return TestClient(app)


def test_streamed_body_without_length_is_limited_too():
    client = _echo_app(1000)

    def chunks():
        for _ in range(10):
            yield b"x" * 200

    response = client.post("/echo", content=chunks())
    assert response.status_code == 413


def test_body_at_the_limit_is_accepted():
    client = _echo_app(1000)
    assert client.post("/echo", content=b"x" * 1000).json() == {"size": 1000}
    assert "cache-control" not in client.post("/echo", content=b"").headers


def test_inference_service_limits_bodies():
    from mlops_platform.serving.app import create_app

    app = create_app(loader=lambda: None)  # type: ignore[arg-type]
    assert any(m.cls is HardeningMiddleware for m in app.user_middleware)
