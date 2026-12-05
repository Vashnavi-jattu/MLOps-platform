"""Reference distributions (MF-066) and the PSI drift metric (MF-068)."""

import json

import mlflow
import numpy as np
import pandas as pd
import pytest

from mlops_platform.drift import (
    DRIFT_PSI,
    MIN_SAMPLES,
    REFERENCE_ARTIFACT,
    WARNING_PSI,
    bin_numeric,
    build_reference,
    classify,
    feature_drift,
    overall_status,
    proportions,
    psi,
)
from mlops_platform.preprocessing import feature_spec_from_schema
from tests.conftest import make_churn_frame

FEATURES = feature_spec_from_schema()


def reference_for(frame):
    X = frame.drop(columns=["Churn"])
    return build_reference(
        X,
        frame["Churn"],
        FEATURES,
        "Churn",
        holdout_probabilities=np.linspace(0, 1, 50),
        dataset_sha256="abc",
    )


def live_counts(reference, frame):
    """Bin counts of live rows, as the inference service aggregates them."""
    counts = {}
    for name, spec in reference["features"].items():
        if spec["kind"] == "numeric":
            bins = bin_numeric(frame[name].astype(float), spec["edges"])
            counts[name] = np.bincount(
                bins, minlength=len(spec["proportions"])
            ).tolist()
        else:
            values = frame[name].astype(str)
            counts[name] = [int((values == c).sum()) for c in spec["categories"]]
    return counts


def test_reference_has_distributions_target_predictions_and_version():
    frame = make_churn_frame(rows=1000, seed=1)
    reference = reference_for(frame)

    assert reference["dataset"] == {"sha256": "abc", "rows": 1000, "split": "train"}
    seconds = reference["features"]["Seconds of Use"]
    assert seconds["kind"] == "numeric"
    assert len(seconds["proportions"]) == len(seconds["edges"]) + 1
    assert sum(seconds["proportions"]) == pytest.approx(1.0)
    assert {"mean", "std", "p50"} <= set(seconds["stats"])
    tariff = reference["features"]["Tariff Plan"]
    assert tariff["categories"] == ["1", "2"]
    assert reference["target"]["classes"] == [0, 1]
    assert sum(reference["target"]["proportions"].values()) == pytest.approx(1.0)
    assert sum(reference["predictions"]["proportions"]) == pytest.approx(1.0)
    json.dumps(reference)  # serializable


def test_psi_math_and_thresholds():
    assert psi([0.5, 0.5], [0.5, 0.5]) == 0
    assert psi([0.5, 0.5], [0.9, 0.1]) == pytest.approx(
        0.4 * np.log(1.8) + (-0.4) * np.log(0.2)
    )
    assert psi([1.0, 0.0], [0.0, 1.0]) > 1  # empty bins stay finite
    assert classify(None) == "insufficient_data"
    assert classify(WARNING_PSI - 0.01) == "stable"
    assert classify(WARNING_PSI) == "warning"
    assert classify(DRIFT_PSI) == "drift"


def test_same_distribution_is_stable_and_shifted_data_drifts():
    """Reproducible synthetic drift test (MF-068)."""
    reference = reference_for(make_churn_frame(rows=3000, seed=1))

    same = feature_drift(
        reference, live_counts(reference, make_churn_frame(rows=2000, seed=2))
    )
    assert overall_status(same) == "stable"
    assert max(r.psi for r in same) < WARNING_PSI

    shifted = make_churn_frame(rows=2000, seed=3)
    shifted["Seconds of Use"] = shifted["Seconds of Use"] * 3
    shifted["Complains"] = 1
    drifted = {
        r.feature: r for r in feature_drift(reference, live_counts(reference, shifted))
    }
    assert drifted["Seconds of Use"].status == "drift"
    assert drifted["Complains"].status == "drift"
    assert drifted["Age"].status == "stable"


def test_too_few_samples_is_not_judged():
    reference = reference_for(make_churn_frame(rows=1000, seed=1))
    small = make_churn_frame(rows=MIN_SAMPLES - 1, seed=4)
    results = feature_drift(reference, live_counts(reference, small))
    assert {r.status for r in results} == {"insufficient_data"}
    assert overall_status(results) == "insufficient_data"


def test_training_logs_the_reference_artifact(project_config_path):
    from mlops_platform.config import load_config
    from mlops_platform.training import run_training

    result = run_training(load_config(project_config_path))
    path = mlflow.artifacts.download_artifacts(
        run_id=result.runs[0].run_id, artifact_path=REFERENCE_ARTIFACT
    )
    reference = json.loads(open(path).read())
    assert reference["dataset"]["sha256"] == result.dataset_sha256
    assert reference["dataset"]["rows"] == 120  # the 60% training split
    assert len(reference["features"]) == 13


def test_proportions_handle_empty_input():
    assert proportions(np.array([], dtype=int), 3) == [0.0, 0.0, 0.0]
    assert proportions(bin_numeric(pd.Series([1.0, 5.0]), [2.0]), 2) == [0.5, 0.5]
