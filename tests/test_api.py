"""Control API tests (MF-035) with a SQLite MLflow store and a fake runtime.

The fake deployment backend runs the real inference app in-process through
FastAPI's TestClient, so deploy -> predict is exercised without Docker.
"""

import pytest
from fastapi.testclient import TestClient

from mlops_platform.api.app import ApiSettings, create_api
from mlops_platform.deployments import DeploymentSpec, StartedDeployment
from mlops_platform.serving.app import create_app
from mlops_platform.serving.model_loader import ModelReference, load_registered_model
from tests.conftest import sample_instance


class ImmediateExecutor:
    """Runs submitted work synchronously so tests see final states."""

    def submit(self, fn):
        fn()


class InProcessBackend:
    def __init__(self, tracking_uri):
        self.tracking_uri = tracking_uri
        self.clients: dict[str, TestClient] = {}

    def start(self, spec: DeploymentSpec) -> StartedDeployment:
        ref = ModelReference(spec.model_name, version=spec.model_version)
        app = create_app(lambda: load_registered_model(self.tracking_uri, ref))
        client = TestClient(app)
        client.__enter__()  # run the lifespan so the model loads
        endpoint = f"http://fake-{spec.deployment_id}"
        self.clients[endpoint] = client
        return StartedDeployment(f"fake-{spec.deployment_id}", endpoint)

    def is_running(self, container_name):
        return any(container_name in url for url in self.clients)

    def stop(self, container_name):
        for url in [u for u in self.clients if container_name in u]:
            self.clients.pop(url).__exit__(None, None, None)

    def call(self, url, payload=None):
        endpoint, _, path = url.partition("//")[2].partition("/")
        client = self.clients.get(f"http://{endpoint}")
        if client is None:
            return None
        response = (
            client.get(f"/{path}")
            if payload is None
            else client.post(f"/{path}", json=payload)
        )
        return response.status_code, response.json()


@pytest.fixture
def api(tmp_path, project_config_path, monkeypatch):
    from mlops_platform.config import load_config

    uri = load_config(project_config_path).tracking.tracking_uri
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
    app = create_api(settings, backend=backend, executor=ImmediateExecutor())
    with TestClient(app) as client:
        yield client, project_config_path


def project_config(churn_csv, name="api-churn"):
    return {
        "schema_version": 1,
        "project": {"name": name, "description": "From the API"},
        "dataset": {"path": str(churn_csv), "target": "Churn"},
        "training": {
            "task": "classification",
            "random_seed": 7,
            "hyperparameters": {"random_forest": {"n_estimators": 20}},
        },
        "tracking": {"tracking_uri": "http://ignored:1"},
        "registry": {"model_name": f"{name}-classifier"},
    }


@pytest.fixture
def trained(api, churn_csv):
    client, _ = api
    assert (
        client.post(
            "/api/v1/projects", json={"config": project_config(churn_csv)}
        ).status_code
        == 201
    )
    accepted = client.post("/api/v1/projects/api-churn/runs", json={"seed": 7})
    operation = client.get(accepted.json()["status_url"]).json()
    return client, accepted, operation


# ------------------------------------------------------------- projects


def test_health_reports_service_and_tracking(api):
    client, _ = api
    body = client.get("/api/v1/health").json()
    assert body["status"] == "ok"
    assert body["tracking"]["status"] == "ok"  # SQLite needs no server


def test_create_list_and_read_projects(api, churn_csv, tmp_path):
    client, config_path = api
    created = client.post(
        "/api/v1/projects", json={"config": project_config(churn_csv)}
    )
    assert created.status_code == 201
    assert created.json()["model_name"] == "api-churn-classifier"
    assert (tmp_path / "projects" / "api-churn" / "mlops.yaml").exists()

    registered = client.post("/api/v1/projects", json={"config_path": str(config_path)})
    assert registered.status_code == 201 and registered.json()["id"] == "test-churn"

    ids = [p["id"] for p in client.get("/api/v1/projects").json()]
    assert set(ids) == {"api-churn", "test-churn"}
    detail = client.get("/api/v1/projects/api-churn").json()
    assert detail["dataset"]["target"] == "Churn"
    assert detail["description"] == "From the API"


def test_project_errors_use_the_error_envelope(api, churn_csv):
    client, _ = api
    client.post("/api/v1/projects", json={"config": project_config(churn_csv)})

    duplicate = client.post(
        "/api/v1/projects", json={"config": project_config(churn_csv)}
    )
    assert duplicate.status_code == 409
    assert duplicate.json()["error"]["code"] == "conflict"

    bad = project_config(churn_csv, "bad-one")
    bad["training"]["test_size"] = 2
    invalid = client.post("/api/v1/projects", json={"config": bad})
    assert invalid.status_code == 422
    assert "training.test_size" in invalid.json()["error"]["message"]

    assert client.post("/api/v1/projects", json={}).status_code == 422
    missing = client.get("/api/v1/projects/nope")
    assert missing.status_code == 404
    assert set(missing.json()["error"]) == {"code", "message", "request_id"}


# ---------------------------------------------------- runs and operations


def test_training_runs_as_a_tracked_operation(trained):
    client, accepted, operation = trained

    assert accepted.status_code == 202
    assert operation["kind"] == "train"
    assert operation["status"] == "succeeded"
    assert operation["started_at"] and operation["finished_at"]
    run_ids = [run["run_id"] for run in operation["result"]["runs"]]
    assert len(run_ids) == 2

    listed = client.get("/api/v1/runs", params={"project_id": "api-churn"}).json()
    assert {r["run_id"] for r in listed} == set(run_ids)
    detail = client.get(f"/api/v1/runs/{run_ids[0]}").json()
    assert detail["status"] == "FINISHED"
    assert detail["params"]["random_seed"] == "7"
    ops = client.get("/api/v1/operations", params={"project_id": "api-churn"}).json()
    assert [op["id"] for op in ops] == [operation["id"]]


def test_failed_training_operation_records_the_error(api, churn_csv, tmp_path):
    client, _ = api
    config = project_config(churn_csv, "broken")
    client.post("/api/v1/projects", json={"config": config})
    churn_csv.write_text("Churn\n1\n")

    accepted = client.post("/api/v1/projects/broken/runs")
    operation = client.get(accepted.json()["status_url"]).json()

    assert operation["status"] == "failed"
    assert "missing required columns" in operation["error"]


def test_unknown_run_and_operation_are_404(api):
    client, _ = api
    assert client.get(f"/api/v1/runs/{'0' * 32}").status_code == 404
    assert client.get("/api/v1/operations/nope").status_code == 404


# ---------------------------------------------------------------- models


def test_register_list_and_promote_models(trained):
    client, _, operation = trained
    run_id = operation["result"]["runs"][0]["run_id"]

    created = client.post(
        "/api/v1/models", json={"run_id": run_id, "project_id": "api-churn"}
    )
    assert created.status_code == 201
    assert created.json()["source_run_id"] == run_id

    assert client.get("/api/v1/models").json()[0]["name"] == "api-churn-classifier"
    versions = client.get("/api/v1/models/api-churn-classifier/versions").json()
    assert versions[0]["dataset_sha256"]
    promoted = client.post(
        "/api/v1/models/api-churn-classifier/versions/1/promote",
        json={"project_id": "api-churn"},
    )
    assert promoted.status_code == 200
    detail = client.get("/api/v1/models/api-churn-classifier/versions/1").json()
    assert "champion" in detail["aliases"]


def test_rejected_promotion_returns_409_with_checks(trained, tmp_path):
    client, _, operation = trained
    run_id = operation["result"]["runs"][0]["run_id"]
    client.post("/api/v1/models", json={"run_id": run_id, "name": "strict-model"})
    path = tmp_path / "projects" / "api-churn" / "mlops.yaml"
    path.write_text(
        path.read_text() + "quality_gates:\n  min_metrics:\n    test_roc_auc: 0.9999\n"
    )

    rejected = client.post(
        "/api/v1/models/strict-model/versions/1/promote",
        json={"project_id": "api-churn"},
    )
    assert rejected.status_code == 409
    error = rejected.json()["error"]
    assert error["code"] == "quality_gate_failed"
    assert any(not check["passed"] for check in error["details"])


# ----------------------------------------------------------- deployments


def test_deploy_predict_and_stop(trained):
    client, _, operation = trained
    run_id = operation["result"]["runs"][0]["run_id"]
    client.post("/api/v1/models", json={"run_id": run_id, "name": "deploy-me"})

    accepted = client.post(
        "/api/v1/deployments", json={"model_name": "deploy-me", "model_version": "1"}
    )
    assert accepted.status_code == 202
    deployment_id = accepted.json()["deployment"]["id"]
    op = client.get(accepted.json()["status_url"]).json()
    assert op["status"] == "succeeded"
    assert op["result"]["status"] == "healthy"

    deployment = client.get(f"/api/v1/deployments/{deployment_id}").json()
    assert deployment["status"] == "healthy"
    assert [d["id"] for d in client.get("/api/v1/deployments").json()] == [
        deployment_id
    ]

    predicted = client.post(
        f"/api/v1/deployments/{deployment_id}/predictions",
        json={"instances": [sample_instance()]},
    )
    assert predicted.status_code == 200
    assert predicted.json()["model_version"] == "1"

    bad = dict(sample_instance(), Age="old")
    forwarded = client.post(
        f"/api/v1/deployments/{deployment_id}/predictions", json={"instances": [bad]}
    )
    assert forwarded.status_code == 422
    empty = client.post(
        f"/api/v1/deployments/{deployment_id}/predictions", json={"instances": []}
    )
    assert empty.status_code == 422

    stopped = client.delete(f"/api/v1/deployments/{deployment_id}").json()
    assert stopped["status"] == "stopped"
    after = client.post(
        f"/api/v1/deployments/{deployment_id}/predictions",
        json={"instances": [sample_instance()]},
    )
    assert after.status_code == 409


def test_deploying_unknown_version_is_404(api):
    client, _ = api
    response = client.post(
        "/api/v1/deployments", json={"model_name": "nope", "model_version": "1"}
    )
    assert response.status_code == 404
