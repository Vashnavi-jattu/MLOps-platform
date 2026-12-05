"""Inference service: predictions, health/ready/metadata, generic loading."""

import pytest
from fastapi.testclient import TestClient

from mlops_platform.errors import ConfigurationError
from mlops_platform.registry import set_alias
from mlops_platform.serving.app import create_app
from mlops_platform.serving.model_loader import (
    ModelLoadError,
    ModelReference,
    load_registered_model,
)
from tests.conftest import sample_instance


def client_for(uri, **reference):
    ref = ModelReference("test-churn", **reference)
    app = create_app(lambda: load_registered_model(uri, ref))
    return TestClient(app)


@pytest.fixture
def client(registered_models):
    uri, _ = registered_models
    with client_for(uri, version="1") as test_client:
        yield test_client


# ------------------------------------------------------- predict (MF-031)


def test_predict_returns_labels_probabilities_and_version(client, registered_models):
    _, result = registered_models
    response = client.post("/predict", json={"instances": [sample_instance()] * 3})

    assert response.status_code == 200
    body = response.json()
    assert len(body["predictions"]) == 3
    assert body["predictions"][0]["label"] in (0, 1)
    assert 0 <= body["predictions"][0]["probability"] <= 1
    assert body["model_version"] == "1"
    assert body["run_id"] == result.runs[0].run_id
    assert len(body["request_id"]) == 32


def test_predictions_match_the_registered_pipeline(client, registered_models):
    import mlflow

    uri, _ = registered_models
    instance = sample_instance()
    served = client.post("/predict", json={"instances": [instance]}).json()
    mlflow.set_tracking_uri(uri)
    model = mlflow.sklearn.load_model("models:/test-churn/1")
    import pandas as pd

    expected = model.predict_proba(pd.DataFrame([instance]))[0, 1]
    assert served["predictions"][0]["probability"] == pytest.approx(expected, abs=1e-6)


@pytest.mark.parametrize(
    ("change", "field_fragment"),
    [
        (lambda r: r.pop("Age"), "Age"),
        (lambda r: r.update({"Unexpected": 1}), "Unexpected"),
        (lambda r: r.update({"Call Failure": "many"}), "Call Failure"),
        (lambda r: r.update({"Seconds of Use": 12.5}), "Seconds of Use"),
    ],
)
def test_invalid_instances_return_422_with_field_details(
    client, change, field_fragment
):
    instance = sample_instance()
    change(instance)

    response = client.post("/predict", json={"instances": [instance]})

    assert response.status_code == 422
    error = response.json()["error"]
    assert error["code"] == "validation_error"
    assert any(field_fragment in d["field"] for d in error["details"])
    # Submitted values are not echoed back.
    assert "many" not in response.text


def test_empty_oversized_and_malformed_requests_are_rejected(client):
    assert client.post("/predict", json={"instances": []}).status_code == 422
    too_many = {"instances": [sample_instance()] * 1001}
    assert client.post("/predict", json=too_many).status_code == 422
    assert client.post("/predict", json={"rows": []}).status_code == 422
    malformed = client.post(
        "/predict", content="{not json", headers={"content-type": "application/json"}
    )
    assert malformed.status_code == 400


# ------------------------------------------- health/ready/metadata (MF-032)


def test_health_ready_and_metadata_report_the_pinned_version(client, registered_models):
    _, result = registered_models

    assert client.get("/health").json()["status"] == "ok"
    assert client.get("/ready").json() == {"status": "ready", "model_version": "1"}
    metadata = client.get("/metadata").json()
    assert metadata["model_name"] == "test-churn"
    assert metadata["model_version"] == "1"
    assert metadata["run_id"] == result.runs[0].run_id
    assert metadata["model_uri"] == "models:/test-churn/1"
    assert len(metadata["inputs"]) == 13


def test_failed_load_keeps_health_up_but_not_ready(registered_models):
    uri, _ = registered_models
    with client_for(uri, version="99") as client:
        assert client.get("/health").status_code == 200
        ready = client.get("/ready")
        assert ready.status_code == 503
        assert "not found" in ready.json()["error"]["message"]
        assert client.get("/metadata").status_code == 503
        predict = client.post("/predict", json={"instances": [sample_instance()]})
        assert predict.status_code == 503


# ----------------------------------------------- generic serving (MF-033)


def test_second_compatible_model_is_served_by_configuration_only(registered_models):
    uri, result = registered_models
    with client_for(uri, version="2") as client:
        metadata = client.get("/metadata").json()
        response = client.post("/predict", json={"instances": [sample_instance()]})

    assert metadata["run_id"] == result.runs[1].run_id
    assert response.status_code == 200
    assert response.json()["model_version"] == "2"


def test_alias_is_pinned_to_a_version_at_startup(registered_models):
    uri, _ = registered_models
    with client_for(uri, alias="champion") as client:
        assert client.get("/metadata").json()["model_version"] == "1"
        assert client.get("/metadata").json()["resolved_from_alias"] == "champion"
        # Moving the alias does not change what this process serves.
        set_alias(uri, "test-churn", "champion", "2")
        assert client.get("/metadata").json()["model_version"] == "1"


def test_reference_needs_exactly_one_of_version_or_alias():
    with pytest.raises(ConfigurationError):
        ModelReference("m")
    with pytest.raises(ConfigurationError):
        ModelReference("m", version="1", alias="champion")


def test_loading_unknown_alias_raises_model_load_error(registered_models):
    uri, _ = registered_models
    with pytest.raises(ModelLoadError):
        load_registered_model(uri, ModelReference("test-churn", alias="missing"))


# ------------------------------------------------------------- metrics (MF-054)


def test_metrics_count_requests_latency_errors_and_version(client):
    client.post("/predict", json={"instances": [sample_instance()] * 3})
    client.post("/predict", json={"instances": []})
    client.get("/ready")
    client.get("/no-such-page")

    text = client.get("/metrics").text

    assert (
        'mlops_inference_requests_total{endpoint="/predict",method="POST",model_version="1",status="200"} 1.0'
        in text
    )
    assert (
        'mlops_inference_errors_total{endpoint="/predict",model_version="1",status="422"} 1.0'
        in text
    )
    assert (
        'mlops_inference_requests_total{endpoint="other",method="GET",model_version="1",status="404"} 1.0'
        in text
    )
    assert 'mlops_inference_predictions_total{model_version="1"} 3.0' in text
    assert (
        'mlops_inference_model_info{model_name="test-churn",model_version="1"} 1.0'
        in text
    )
    assert "mlops_inference_model_ready 1.0" in text
    assert (
        'mlops_inference_request_duration_seconds_bucket{endpoint="/predict",le="10.0",model_version="1"} 2.0'
        in text
    )


def test_metrics_labels_stay_bounded(client):
    for i in range(20):
        client.get(f"/random/{i}")
    text = client.get("/metrics").text
    assert "/random" not in text


def test_model_not_ready_metric(registered_models):
    uri, _ = registered_models
    with client_for(uri, version="99") as client:
        assert "mlops_inference_model_ready 0.0" in client.get("/metrics").text


def test_fault_injection_is_off_by_default_and_bounded(monkeypatch):
    from mlops_platform.serving.app import FaultInjection

    assert not FaultInjection.from_env().active
    monkeypatch.setenv("MLOPS_FAULT_ERROR_RATE", "5")
    monkeypatch.setenv("MLOPS_FAULT_DELAY_SECONDS", "-1")
    faults = FaultInjection.from_env()
    assert (faults.error_rate, faults.delay_seconds) == (1.0, 0.0)


def test_injected_errors_are_counted_as_5xx(registered_models, monkeypatch):
    monkeypatch.setenv("MLOPS_FAULT_ERROR_RATE", "1")
    uri, _ = registered_models
    with client_for(uri, version="1") as client:
        response = client.post("/predict", json={"instances": [sample_instance()]})
        text = client.get("/metrics").text
    assert response.status_code == 500
    assert response.json()["error"]["code"] == "injected_fault"
    assert (
        'mlops_inference_errors_total{endpoint="/predict",model_version="1",status="500"} 1.0'
        in text
    )
