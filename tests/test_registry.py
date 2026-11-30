"""Registering finished runs as model versions (MF-020)."""

import mlflow
import pytest

from mlops_platform.config import load_config
from mlops_platform.errors import NotFoundError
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
    with pytest.raises(NotFoundError):
        get_model_version(uri, "test-churn", "99")


@pytest.fixture
def registered(trained):
    config, result = trained
    uri = config.tracking.tracking_uri
    for run in result.runs:
        register_run(uri, run.run_id, "test-churn")
    return uri, result


def test_version_history_includes_lineage_and_metrics(registered, churn_csv):
    from mlops_platform.registry import list_model_versions
    from mlops_platform.reproducibility import file_sha256

    uri, result = registered
    versions = list_model_versions(uri, "test-churn")

    assert [v.version for v in versions] == ["2", "1"]
    oldest = versions[-1]
    assert oldest.source_run_id == result.runs[0].run_id
    assert oldest.dataset_sha256 == file_sha256(churn_csv)
    assert oldest.model_type == "logistic_regression"
    assert oldest.metrics["test_roc_auc"] == pytest.approx(
        result.runs[0].test_metrics.roc_auc
    )
    assert oldest.status == "READY"


def test_aliases_are_assigned_resolved_updated_and_recorded(registered):
    from mlops_platform.registry import (
        alias_history,
        delete_alias,
        list_registered_models,
        resolve_alias,
        set_alias,
    )

    uri, _ = registered
    set_alias(uri, "test-churn", "champion", "1")
    set_alias(uri, "test-churn", "challenger", "2")
    assert resolve_alias(uri, "test-churn", "champion").version == "1"
    assert resolve_alias(uri, "test-churn", "challenger").aliases == ["challenger"]

    event = set_alias(uri, "test-churn", "champion", "2", reason="promoted")
    assert (event.previous_version, event.version) == ("1", "2")
    assert resolve_alias(uri, "test-churn", "champion").version == "2"

    delete_alias(uri, "test-churn", "challenger")
    with pytest.raises(NotFoundError):
        resolve_alias(uri, "test-churn", "challenger")

    history = alias_history(uri, "test-churn")
    assert [(e.alias, e.version, e.previous_version) for e in history] == [
        ("champion", "1", None),
        ("challenger", "2", None),
        ("champion", "2", "1"),
        ("challenger", "", "2"),
    ]
    summary = list_registered_models(uri)[0]
    assert summary["aliases"] == {"champion": "2"}
    assert summary["latest_version"] == "2"


def test_alias_to_missing_version_is_rejected(registered):
    from mlops_platform.registry import set_alias

    uri, _ = registered
    with pytest.raises(NotFoundError):
        set_alias(uri, "test-churn", "champion", "42")
