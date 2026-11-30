"""Tracked training runs with a temporary SQLite MLflow store (MF-017/018)."""

import json

import mlflow
import pytest

from mlops_platform.config import load_config
from mlops_platform.reproducibility import file_sha256
from mlops_platform.training import TrainingError, run_training


@pytest.fixture
def training(project_config_path):
    config = load_config(project_config_path)
    return config, run_training(config, config_path=project_config_path)


def test_each_model_gets_a_finished_run_with_params_and_metrics(training):
    config, result = training
    client = mlflow.MlflowClient()

    assert [run.model_name for run in result.runs] == [
        "logistic_regression",
        "random_forest",
    ]
    for run_result in result.runs:
        run = client.get_run(run_result.run_id)
        assert run.info.status == "FINISHED"
        assert run.data.tags["mlops.status"] == "finished"
        assert run.data.tags["mlops.session_id"] == result.session_id
        assert run.data.params["random_seed"] == "7"
        assert run.data.params["model"] == run_result.model_name
        for metric in ("test_precision", "test_recall", "test_f1", "test_roc_auc"):
            assert metric in run.data.metrics
        assert "validation_f1" in run.data.metrics
        assert run.data.metrics["duration_seconds"] > 0
    forest = client.get_run(result.runs[1].run_id)
    assert forest.data.params["model.n_estimators"] == "25"


def test_logged_model_reloads_and_matches_reported_metrics(training, churn_csv):
    _, result = training
    from mlops_platform.evaluation import evaluate_pipeline
    from mlops_platform.preprocessing import (
        feature_spec_from_schema,
        load_dataset,
        split_dataset,
    )

    features = feature_spec_from_schema()
    X, y = load_dataset(churn_csv, "Churn", features)
    splits = split_dataset(X, y, test_size=0.2, validation_size=0.2, random_seed=7)
    for run_result in result.runs:
        model = mlflow.sklearn.load_model(run_result.artifact_uri)
        metrics = evaluate_pipeline(model, splits.X_test, splits.y_test)
        assert metrics == run_result.test_metrics


def test_lineage_tags_and_evaluation_artifacts_are_logged(training, churn_csv):
    _, result = training
    client = mlflow.MlflowClient()
    run_id = result.runs[0].run_id
    tags = client.get_run(run_id).data.tags

    assert tags["mlops.dataset_sha256"] == file_sha256(churn_csv)
    assert tags["mlops.random_seed"] == "7"
    # The test suite runs from a Git checkout, so the commit is recorded.
    assert len(tags.get("mlops.git_sha", "")) == 40
    assert tags["mlops.git_dirty"] in {"true", "false"}

    paths = {a.path for a in client.list_artifacts(run_id, "evaluation")}
    for name in ("test_confusion_matrix", "test_roc_curve"):
        assert f"evaluation/{name}.json" in paths
        assert f"evaluation/{name}.png" in paths
    local = mlflow.artifacts.download_artifacts(
        run_id=run_id, artifact_path="lineage/environment.json"
    )
    environment = json.loads(open(local).read())
    assert "scikit-learn" in environment["packages"]
    bundle = {a.path for a in client.list_artifacts(run_id, "bundle")}
    assert {"bundle/model.joblib", "bundle/metadata.json"} <= bundle


def test_failed_training_marks_the_run_failed(project_config_path, monkeypatch):
    config = load_config(project_config_path)

    def explode(*_args, **_kwargs):
        raise RuntimeError("secret-detail")

    monkeypatch.setattr("mlops_platform.training.train_model", explode)

    with pytest.raises(TrainingError, match="failed") as error:
        run_training(config)

    assert "secret-detail" not in str(error.value)
    runs = mlflow.search_runs(
        experiment_names=[config.tracking.experiment_name], output_format="list"
    )
    assert runs[0].info.status == "FAILED"
    assert runs[0].data.tags["mlops.error_type"] == "RuntimeError"
