"""Privacy-conscious inference aggregates (MF-067)."""

import json

import numpy as np

from mlops_platform.drift import build_reference
from mlops_platform.preprocessing import feature_spec_from_schema
from mlops_platform.serving.aggregates import HOUR, InputAggregates
from tests.conftest import make_churn_frame, sample_instance


class Clock:
    def __init__(self, now=10 * HOUR):
        self.now = now

    def __call__(self):
        return self.now


def reference():
    frame = make_churn_frame(rows=500, seed=1)
    return build_reference(
        frame.drop(columns=["Churn"]),
        frame["Churn"],
        feature_spec_from_schema(),
        "Churn",
        holdout_probabilities=np.linspace(0, 1, 20),
        dataset_sha256="abc",
    )


def test_counts_bins_without_keeping_values():
    clock = Clock()
    aggregates = InputAggregates(reference(), retention_hours=24, clock=clock)
    row = dict(sample_instance(), **{"Customer Value": 1234.5678})
    aggregates.observe([row, row], [0.91, 0.05])

    snapshot = aggregates.snapshot(1)
    assert snapshot["rows"] == 2
    assert sum(snapshot["features"]["Customer Value"]) == 2
    assert snapshot["predictions"][9] == 1 and snapshot["predictions"][0] == 1
    assert "1234.5678" not in json.dumps(snapshot)
    assert snapshot["reference"]["dataset"]["sha256"] == "abc"


def test_unseen_categories_are_counted_separately():
    aggregates = InputAggregates(reference(), clock=Clock())
    aggregates.observe([dict(sample_instance(), Status=9)], [None])
    snapshot = aggregates.snapshot()
    assert snapshot["unseen_categories"] == {"Status": 1}
    assert sum(snapshot["features"]["Status"]) == 0


def test_hourly_buckets_expire_after_retention():
    clock = Clock()
    aggregates = InputAggregates(reference(), retention_hours=3, clock=clock)
    aggregates.observe([sample_instance()], [0.5])
    clock.now += HOUR
    aggregates.observe([sample_instance()] * 2, [0.5, 0.5])

    assert aggregates.snapshot(1)["rows"] == 2
    assert aggregates.snapshot(2)["rows"] == 3
    clock.now += 3 * HOUR  # both buckets are now older than the retention
    assert aggregates.snapshot(3)["rows"] == 0


def test_service_exposes_aggregates_and_bin_metrics(registered_models):
    from fastapi.testclient import TestClient

    from mlops_platform.serving.app import create_app
    from mlops_platform.serving.model_loader import (
        ModelReference,
        load_registered_model,
    )

    uri, _ = registered_models
    ref = ModelReference("test-churn", version="1")
    with TestClient(create_app(lambda: load_registered_model(uri, ref))) as client:
        client.post("/predict", json={"instances": [sample_instance()] * 4})
        body = client.get("/monitoring/aggregates").json()
        metrics = client.get("/metrics").text

    assert body["model_version"] == "1" and body["rows"] == 4
    assert sum(body["predictions"]) == 4
    assert "mlops_inference_feature_bin_total{bin=" in metrics
    assert "mlops_inference_prediction_bin_total" in metrics
