"""Comparing runs and restoring their artifacts (MF-019)."""

import numpy as np
import pytest

from mlops_platform.config import HyperparameterSettings, load_config
from mlops_platform.experiments import (
    RunNotFoundError,
    format_comparison,
    list_runs,
    restore_bundle,
    restore_model,
)
from mlops_platform.preprocessing import (
    feature_spec_from_schema,
    load_dataset,
    split_dataset,
)
from mlops_platform.training import run_training


@pytest.fixture
def two_configurations(project_config_path):
    baseline = load_config(project_config_path)
    variant = baseline.model_copy(
        update={
            "training": baseline.training.model_copy(
                update={
                    "models": ["random_forest"],
                    "hyperparameters": HyperparameterSettings.model_validate(
                        {"random_forest": {"n_estimators": 5, "max_depth": 2}}
                    ),
                }
            )
        }
    )
    first = run_training(baseline)
    second = run_training(variant)
    return baseline, first, second


def test_runs_from_both_configurations_are_compared(two_configurations):
    config, first, second = two_configurations
    runs = list_runs(config.tracking.tracking_uri, config.tracking.experiment_name)

    assert len(runs) == 3
    ids = {run.run_id for run in runs}
    assert ids == {r.run_id for r in first.runs + second.runs}
    scores = [run.metrics["test_roc_auc"] for run in runs]
    assert scores == sorted(scores, reverse=True)
    depths = {run.params.get("model.max_depth") for run in runs}
    assert {"2", "None"} <= depths
    table = format_comparison(runs)
    assert "test_roc_auc" in table.splitlines()[0]
    assert len(table.splitlines()) == 4


def test_prior_artifacts_restore_and_reproduce_predictions(
    two_configurations, churn_csv
):
    config, first, _ = two_configurations
    features = feature_spec_from_schema()
    X, y = load_dataset(churn_csv, "Churn", features)
    splits = split_dataset(X, y, test_size=0.2, validation_size=0.2, random_seed=7)
    run_id = first.runs[1].run_id

    model = restore_model(config.tracking.tracking_uri, run_id)
    bundle = restore_bundle(config.tracking.tracking_uri, run_id)

    assert np.array_equal(
        model.predict_proba(splits.X_test),
        bundle.pipeline.predict_proba(splits.X_test),
    )
    assert bundle.metadata["model_name"] == "random_forest"
    assert bundle.metadata["random_seed"] == 7


def test_unknown_run_raises_a_safe_error(project_config_path):
    config = load_config(project_config_path)
    run_training(config.model_copy(deep=True))

    with pytest.raises(RunNotFoundError):
        restore_model(config.tracking.tracking_uri, "0" * 32)


def test_missing_experiment_lists_no_runs(project_config_path):
    config = load_config(project_config_path)
    assert list_runs(config.tracking.tracking_uri, "does-not-exist") == []
