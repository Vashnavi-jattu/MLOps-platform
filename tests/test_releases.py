"""Release requests, four-eyes approval, and pinned deployments (MF-047)."""

import pytest
from fastapi.testclient import TestClient

from mlops_platform.api.app import ApiSettings, create_api
from mlops_platform.auth import create_token
from mlops_platform.store import PlatformStore
from tests.fakes import ImmediateExecutor, InProcessBackend


@pytest.fixture
def setup(tmp_path, registered_models, monkeypatch):
    uri, result = registered_models
    backend = InProcessBackend(uri)
    monkeypatch.setattr("mlops_platform.deployments._get_json", backend.call)
    monkeypatch.setattr(
        "mlops_platform.deployments._post_json",
        lambda url, payload: backend.call(url, payload),
    )
    settings = ApiSettings(
        tracking_uri=uri,
        store_path=tmp_path / "platform.db",
        projects_dir=tmp_path / "projects",
    )
    client = TestClient(
        create_api(settings, backend=backend, executor=ImmediateExecutor())
    )
    store = PlatformStore(settings.store_path)
    headers = {
        name: {"Authorization": f"Bearer {create_token(store, name, role)}"}
        for name, role in [
            ("olivia", "operator"),
            ("amir", "admin"),
            ("ana", "admin"),
            ("vic", "viewer"),
        ]
    }
    return client, headers, backend, result


def request_release(client, headers, user="olivia", version="1"):
    return client.post(
        "/api/v1/releases",
        headers=headers[user],
        json={
            "model_name": "test-churn",
            "model_version": version,
            "notes": "Q4 churn",
        },
    )


def test_request_pins_model_version_and_image_digest(setup):
    client, headers, _, result = setup
    created = request_release(client, headers)

    assert created.status_code == 201
    release = created.json()
    assert release["state"] == "pending_approval"
    assert release["model_version"] == "1"
    assert release["model_run_id"] == result.runs[0].run_id
    assert release["image_digest"] == "sha256:" + "ab" * 32
    assert release["image_ref"].endswith("@" + release["image_digest"])
    assert release["requested_by"] == "olivia"
    assert (
        client.get("/api/v1/releases", headers=headers["vic"]).json()[0]["id"]
        == release["id"]
    )


def test_approval_rules(setup):
    client, headers, _, _ = setup
    release_id = request_release(client, headers, "amir").json()["id"]
    path = f"/api/v1/releases/{release_id}"

    # Viewers cannot request; operators cannot approve.
    assert request_release(client, headers, "vic").status_code == 403
    assert (
        client.post(
            f"{path}/approve", headers=headers["olivia"], json={"reason": "ok"}
        ).status_code
        == 403
    )
    # An admin cannot approve their own request.
    own = client.post(f"{path}/approve", headers=headers["amir"], json={"reason": "ok"})
    assert own.status_code == 403
    assert "other than its requester" in own.json()["error"]["message"]
    # Deploying before approval is refused.
    assert client.post(f"{path}/deploy", headers=headers["olivia"]).status_code == 409

    approved = client.post(
        f"{path}/approve", headers=headers["ana"], json={"reason": "Gates passed"}
    )
    assert approved.status_code == 200
    body = approved.json()
    assert (body["state"], body["decided_by"], body["decision_reason"]) == (
        "approved",
        "ana",
        "Gates passed",
    )
    again = client.post(
        f"{path}/reject", headers=headers["ana"], json={"reason": "late"}
    )
    assert again.status_code == 409


def test_rejected_release_cannot_deploy(setup):
    client, headers, _, _ = setup
    release_id = request_release(client, headers).json()["id"]
    path = f"/api/v1/releases/{release_id}"

    rejected = client.post(
        f"{path}/reject", headers=headers["amir"], json={"reason": "Too risky"}
    )
    assert rejected.json()["state"] == "rejected"
    assert client.post(f"{path}/deploy", headers=headers["olivia"]).status_code == 409
    empty = client.post(f"{path}/approve", headers=headers["ana"], json={"reason": ""})
    assert empty.status_code == 422


def test_approved_release_deploys_the_pinned_image_and_records_history(setup):
    client, headers, backend, _ = setup
    release_id = request_release(client, headers).json()["id"]
    path = f"/api/v1/releases/{release_id}"
    client.post(f"{path}/approve", headers=headers["amir"], json={"reason": "LGTM"})

    accepted = client.post(f"{path}/deploy", headers=headers["olivia"])
    assert accepted.status_code == 202
    operation = client.get(accepted.json()["status_url"], headers=headers["vic"]).json()
    assert operation["status"] == "succeeded"

    release = client.get(path, headers=headers["vic"]).json()
    assert release["state"] == "deployed"
    assert backend.started_images == [release["image_ref"]]
    deployment = client.get(
        f"/api/v1/deployments/{release['deployment_id']}", headers=headers["vic"]
    )
    assert deployment.json()["status"] == "healthy"
    assert [e["state"] for e in release["history"]] == [
        "pending_approval",
        "approved",
        "deployed",
    ]
    assert [e["actor"] for e in release["history"]] == ["olivia", "amir", "olivia"]
    # A release deploys once.
    assert client.post(f"{path}/deploy", headers=headers["olivia"]).status_code == 409


def test_unknown_model_version_cannot_be_released(setup):
    client, headers, _, _ = setup
    assert request_release(client, headers, version="99").status_code == 404
