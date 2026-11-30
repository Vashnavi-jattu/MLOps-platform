"""Registering finished runs as model versions (MF-020)."""

import mlflow
import pytest

from mlops_platform.config import load_config
from mlops_platform.experiments import RunNotFoundError
from mlops_platform.registry import (
    RegistrationError,
    get_model_version,
    register_run,
)
from mlops_platform.training import TrainingError, run_training


@pytest.fixture
def trained(project_config_path):
    config = load_config(project_config_path)
    return config, run_training(config)


def test_registers_a_finished_run_and_keeps_its_source_run_id(trained):
    config, result = trained
    uri = config.tracking.tracking_uri
    run_id = result.runs[0].run_id

    first = register_run(uri, run_id, config.registry.model_name)
    second = register_run(uri, result.runs[1].run_id, config.registry.model_name)

    assert (first.name, first.version, second.version) == ("test-churn", "1", "2")
    assert first.source_run_id == run_id
    assert first.created_at.endswith("Z")
    stored = get_model_version(uri, "test-churn", "1")
    assert stored.source_run_id == run_id
    assert mlflow.MlflowClient().get_model_version("test-churn", "1").run_id == run_id
    model = mlflow.sklearn.load_model("models:/test-churn/1")
    assert hasattr(model, "predict_proba")


def test_rejects_failed_runs(project_config_path, monkeypatch):
    config = load_config(project_config_path)
    monkeypatch.setattr(
        "mlops_platform.training.train_model",
        lambda *a, **k: (_ for _ in ()).throw(RuntimeError("boom")),
    )
    with pytest.raises(TrainingError):
        run_training(config)
    failed = mlflow.search_runs(
        experiment_names=[config.tracking.experiment_name], output_format="list"
    )[0]

    with pytest.raises(RegistrationError, match="FAILED"):
        register_run(config.tracking.tracking_uri, failed.info.run_id, "test-churn")


def test_rejects_unknown_runs_and_versions(trained):
    config, _ = trained
    uri = config.tracking.tracking_uri

    with pytest.raises(RunNotFoundError):
        register_run(uri, "f" * 32, "test-churn")
    with pytest.raises(RunNotFoundError):
        get_model_version(uri, "test-churn", "99")
