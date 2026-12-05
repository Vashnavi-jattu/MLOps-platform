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


# ------------------------------------------- champion and challenger (MF-060)


def release_and_deploy(client, headers, version, role, environment="production"):
    created = client.post(
        "/api/v1/releases",
        headers=headers["olivia"],
        json={
            "model_name": "test-churn",
            "model_version": version,
            "role": role,
            "environment": environment,
        },
    ).json()
    path = f"/api/v1/releases/{created['id']}"
    client.post(f"{path}/approve", headers=headers["amir"], json={"reason": "ok"})
    accepted = client.post(f"{path}/deploy", headers=headers["olivia"])
    return created["id"], accepted


def test_champion_and_challenger_slots_identify_both_versions(setup):
    client, headers, _, result = setup
    champion_id, _ = release_and_deploy(client, headers, "1", "champion")
    challenger_id, _ = release_and_deploy(client, headers, "2", "challenger")

    slots = client.get(
        "/api/v1/release-slots",
        headers=headers["vic"],
        params={"environment": "production", "model_name": "test-churn"},
    ).json()
    by_role = {slot["role"]: slot for slot in slots}
    assert by_role["champion"]["release_id"] == champion_id
    assert by_role["challenger"]["release_id"] == challenger_id
    assert (
        by_role["champion"]["model_version"],
        by_role["challenger"]["model_version"],
    ) == ("1", "2")
    assert by_role["champion"]["alias_version"] == "1"
    assert by_role["challenger"]["alias_version"] == "2"
    assert {s["deployment_status"] for s in slots} == {"healthy"}
    assert by_role["champion"]["image_digest"].startswith("sha256:")
    release = client.get(
        f"/api/v1/releases/{challenger_id}", headers=headers["vic"]
    ).json()
    assert release["role"] == "challenger"
    assert release["deployment_id"] == by_role["challenger"]["deployment_id"]


def test_production_champion_must_be_the_registry_champion(setup):
    client, headers, _, _ = setup
    release_id, accepted = release_and_deploy(client, headers, "2", "champion")

    assert accepted.status_code == 409
    assert "registry champion" in accepted.json()["error"]["message"]
    # Staging has no such rule and uses prefixed aliases.
    staging_id, accepted = release_and_deploy(
        client, headers, "2", "champion", "staging"
    )
    assert accepted.status_code == 202
    slots = client.get(
        "/api/v1/release-slots",
        headers=headers["vic"],
        params={"environment": "staging"},
    ).json()
    assert slots[0]["registry_alias"] == "staging-champion"
    assert slots[0]["alias_version"] == "2"


def test_new_challenger_supersedes_the_previous_one(setup):
    client, headers, _, _ = setup
    first, _ = release_and_deploy(client, headers, "2", "challenger")
    second, _ = release_and_deploy(client, headers, "1", "challenger")

    old = client.get(f"/api/v1/releases/{first}", headers=headers["vic"]).json()
    assert old["state"] == "superseded"
    assert old["history"][-1]["message"].endswith(f"release {second}.")
    slot = client.get("/api/v1/release-slots", headers=headers["vic"]).json()[0]
    assert (slot["release_id"], slot["previous_release_id"]) == (second, first)


# ------------------------------------------------------------- rollback (MF-064)


def test_rollback_restores_the_previous_release_and_is_audited(setup):
    from mlops_platform.registry import set_alias

    client, headers, backend, result = setup
    first, _ = release_and_deploy(client, headers, "1", "champion")
    # Version 2 becomes the registry champion and is released.
    uri = backend.tracking_uri
    set_alias(uri, "test-churn", "champion", "2")
    second, _ = release_and_deploy(client, headers, "2", "champion")
    second_deployment = client.get(
        f"/api/v1/releases/{second}", headers=headers["vic"]
    ).json()["deployment_id"]

    rolled = client.post(
        "/api/v1/releases/rollback",
        headers=headers["olivia"],
        json={"model_name": "test-churn", "reason": "error spike after v2"},
    )

    assert rolled.status_code == 200
    body = rolled.json()
    assert (body["rolled_back_release"], body["restored_release"]) == (second, first)
    assert body["restored_version"] == "1"
    assert body["deployment_status"] == "healthy" and body["prediction_status"] == 200
    slot = client.get("/api/v1/release-slots", headers=headers["vic"]).json()[0]
    assert (slot["release_id"], slot["alias_version"]) == (first, "1")
    assert slot["deployment_id"] == body["deployment_id"]
    old = client.get(f"/api/v1/releases/{second}", headers=headers["vic"]).json()
    assert old["state"] == "rolled_back"
    assert old["history"][-1]["message"] == "Rolled back: error spike after v2"
    stopped = client.get(
        f"/api/v1/deployments/{second_deployment}", headers=headers["vic"]
    )
    assert stopped.json()["status"] == "stopped"
    restored = client.get(f"/api/v1/releases/{first}", headers=headers["vic"]).json()
    assert restored["deployment_id"] == body["deployment_id"]
    # The image was redeployed by digest.
    assert backend.started_images[-1] == restored["image_ref"]
    audit = client.get("/api/v1/audit", headers=headers["amir"]).json()
    assert any(
        e["path"] == "/api/v1/releases/rollback"
        and e["actor"] == "olivia"
        and e["status_code"] == 200
        for e in audit
    )


def test_rollback_needs_an_earlier_healthy_release_and_a_reason(setup):
    client, headers, _, _ = setup
    release_and_deploy(client, headers, "1", "champion")
    none = client.post(
        "/api/v1/releases/rollback",
        headers=headers["olivia"],
        json={"model_name": "test-churn", "reason": "test"},
    )
    assert (
        none.status_code == 409
        and "no earlier healthy" in none.json()["error"]["message"]
    )
    viewer = client.post(
        "/api/v1/releases/rollback",
        headers=headers["vic"],
        json={"model_name": "test-churn", "reason": "test"},
    )
    assert viewer.status_code == 403
    empty = client.post(
        "/api/v1/releases/rollback",
        headers=headers["olivia"],
        json={"model_name": "missing", "reason": "x"},
    )
    assert empty.status_code == 404
