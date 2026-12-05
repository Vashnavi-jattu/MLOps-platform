"""Drift checks through the control API (MF-068, MF-069)."""

import json

import pytest
from fastapi.testclient import TestClient

from mlops_platform.api.app import ApiSettings, create_api
from mlops_platform.auth import create_token
from mlops_platform.store import PlatformStore
from tests.conftest import make_churn_frame
from tests.fakes import ImmediateExecutor, InProcessBackend


@pytest.fixture
def client(tmp_path, registered_models, monkeypatch):
    uri, _ = registered_models
    backend = InProcessBackend(uri)
    monkeypatch.setattr("mlops_platform.deployments._get_json", backend.call)
    monkeypatch.setattr("mlops_platform.drift_checks._get_json", backend.call)
    monkeypatch.setattr(
        "mlops_platform.deployments._post_json",
        lambda url, payload: backend.call(url, payload),
    )
    settings = ApiSettings(
        tracking_uri=uri,
        store_path=tmp_path / "p.db",
        projects_dir=tmp_path / "projects",
    )
    app = create_api(settings, backend=backend, executor=ImmediateExecutor())
    token = create_token(PlatformStore(settings.store_path), "ops", "operator")
    with TestClient(app, headers={"Authorization": f"Bearer {token}"}) as test_client:
        yield test_client


def deploy(client):
    accepted = client.post(
        "/api/v1/deployments", json={"model_name": "test-churn", "model_version": "1"}
    )
    return accepted.json()["deployment"]["id"]


def send(client, deployment_id, frame):
    rows = json.loads(frame.drop(columns=["Churn"]).to_json(orient="records"))
    for start in range(0, len(rows), 100):
        response = client.post(
            f"/api/v1/deployments/{deployment_id}/predictions",
            json={"instances": rows[start : start + 100]},
        )
        assert response.status_code == 200


def test_reference_like_traffic_is_stable_and_shifted_traffic_drifts(client):
    stable = deploy(client)
    send(client, stable, make_churn_frame(rows=400, seed=11))
    check = client.post(f"/api/v1/deployments/{stable}/drift/check").json()
    # The fixture's reference has only 120 training rows, so sampling noise
    # can reach a warning, but nothing drifts.
    assert check["status"] in ("stable", "warning") and check["rows"] == 400
    assert all(f["status"] != "drift" for f in check["features"])
    assert check["reference"]["dataset"]["rows"] == 120
    assert check["reference"]["thresholds"]["drift_psi"] == 0.25

    drifting = deploy(client)
    shifted = make_churn_frame(rows=400, seed=12)
    shifted["Seconds of Use"] = shifted["Seconds of Use"] * 3
    shifted["Complains"] = 1
    send(client, drifting, shifted)
    check = client.post(f"/api/v1/deployments/{drifting}/drift/check").json()
    by_feature = {f["feature"]: f for f in check["features"]}
    assert check["status"] == "drift"
    assert by_feature["Seconds of Use"]["status"] == "drift"
    assert by_feature["Complains"]["status"] == "drift"

    view = client.get(f"/api/v1/deployments/{drifting}/drift").json()
    assert view["latest"]["status"] == "drift"
    assert set(view["history"][0]["flagged"]) >= {"Seconds of Use", "Complains"}
    overview = client.get("/api/v1/drift").json()
    assert [c["status"] for c in overview][0] == "drift"
    assert len(overview) == 2


def test_too_little_traffic_is_reported_not_guessed(client):
    deployment_id = deploy(client)
    send(client, deployment_id, make_churn_frame(rows=20, seed=13))
    check = client.post(f"/api/v1/deployments/{deployment_id}/drift/check").json()
    assert check["status"] == "insufficient_data"
