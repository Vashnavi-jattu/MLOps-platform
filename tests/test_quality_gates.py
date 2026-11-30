"""Quality gates (MF-023) and promotion/rejection logic (MF-024)."""

import pytest

from mlops_platform.config import QualityGateSettings, load_config
from mlops_platform.errors import ConfigurationError
from mlops_platform.preprocessing import feature_spec_from_schema
from mlops_platform.quality_gates import (
    PromotionRejectedError,
    evaluate_quality_gates,
    promote_version,
)
from mlops_platform.registry import (
    ModelVersionDetails,
    alias_history,
    get_model_version,
    register_run,
    resolve_alias,
)
from mlops_platform.training import run_training

FEATURES = list(feature_spec_from_schema().all_features)


def version(number, **metrics):
    return ModelVersionDetails(
        name="m",
        version=str(number),
        source_run_id="r",
        artifact_uri="models:/x",
        created_at="",
        status="READY",
        aliases=[],
        dataset_sha256=None,
        git_sha=None,
        model_type=None,
        metrics=metrics,
    )


GATES = QualityGateSettings(
    min_metrics={"test_roc_auc": 0.8},
    max_regression={"test_roc_auc": 0.02},
)


# ---- Unit tests for evaluate_quality_gates (MF-023) ----


def test_good_candidate_passes_every_gate():
    report = evaluate_quality_gates(
        version(2, test_roc_auc=0.91),
        version(1, test_roc_auc=0.92),
        GATES,
        expected_features=FEATURES,
        candidate_inputs=FEATURES,
    )
    assert report.passed
    assert {check.name for check in report.checks} == {
        "schema",
        "min:test_roc_auc",
        "regression:test_roc_auc",
    }


def test_weak_model_fails_minimum_metric_with_reason():
    report = evaluate_quality_gates(
        version(1, test_roc_auc=0.7),
        None,
        GATES,
        expected_features=FEATURES,
        candidate_inputs=FEATURES,
    )
    assert not report.passed
    assert report.failures == ["test_roc_auc 0.7000 < minimum 0.8000."]


def test_regression_beyond_threshold_fails():
    report = evaluate_quality_gates(
        version(2, test_roc_auc=0.85),
        version(1, test_roc_auc=0.90),
        GATES,
        expected_features=FEATURES,
        candidate_inputs=FEATURES,
    )
    assert not report.passed
    assert "drop 0.0500, allowed 0.0200" in report.failures[0]


def test_schema_mismatch_and_missing_signature_fail():
    wrong = evaluate_quality_gates(
        version(1, test_roc_auc=0.9),
        None,
        GATES,
        expected_features=FEATURES,
        candidate_inputs=[*FEATURES[1:], "Extra"],
    )
    missing = evaluate_quality_gates(
        version(1, test_roc_auc=0.9),
        None,
        GATES,
        expected_features=FEATURES,
        candidate_inputs=None,
    )
    assert "missing inputs: Call Failure" in wrong.failures[0]
    assert "unexpected inputs: Extra" in wrong.failures[0]
    assert missing.failures == ["The model has no input signature."]


def test_missing_metric_fails_instead_of_passing_silently():
    report = evaluate_quality_gates(
        version(1),
        None,
        GATES,
        expected_features=FEATURES,
        candidate_inputs=FEATURES,
    )
    assert report.failures == ["test_roc_auc was not logged."]


def test_gate_config_rejects_unknown_metrics_and_out_of_range_values(
    project_config_path,
):
    text = project_config_path.read_text()
    project_config_path.write_text(
        text + "quality_gates:\n  min_metrics:\n    accuracy: 0.9\n"
    )
    with pytest.raises(ConfigurationError, match="accuracy"):
        load_config(project_config_path)
    project_config_path.write_text(
        text + "quality_gates:\n  min_metrics:\n    test_f1: 1.5\n"
    )
    with pytest.raises(ConfigurationError, match="test_f1"):
        load_config(project_config_path)


# ---- Integration tests for promotion against a SQLite registry (MF-024) ----


@pytest.fixture
def registry(project_config_path):
    config = load_config(project_config_path)
    uri = config.tracking.tracking_uri
    result = run_training(config)
    lr, rf = result.runs
    for run in (lr, rf):
        register_run(uri, run.run_id, "test-churn")
    return uri, lr, rf


def test_first_good_model_becomes_champion(registry):
    uri, _, _ = registry
    result = promote_version(uri, "test-churn", "1", GATES, FEATURES)

    assert result.previous_champion is None
    assert result.report.passed
    assert resolve_alias(uri, "test-churn", "champion").version == "1"
    tags = get_model_version(uri, "test-churn", "1")
    assert tags.aliases == ["challenger", "champion"]


def test_poor_model_is_rejected_and_champion_is_kept(registry):
    uri, lr, rf = registry
    promote_version(uri, "test-churn", "1", GATES, FEATURES)
    # On the synthetic data the forest scores below logistic regression.
    assert rf.test_metrics.roc_auc < lr.test_metrics.roc_auc - 0.02

    with pytest.raises(PromotionRejectedError) as rejected:
        promote_version(uri, "test-churn", "2", GATES, FEATURES)

    assert not rejected.value.report.passed
    assert "regression:test_roc_auc" in {
        c.name for c in rejected.value.report.checks if not c.passed
    }
    assert resolve_alias(uri, "test-churn", "champion").version == "1"
    assert resolve_alias(uri, "test-churn", "challenger").version == "2"


def test_approved_model_replaces_champion_and_history_is_preserved(registry):
    uri, lr, _ = registry
    promote_version(uri, "test-churn", "1", GATES, FEATURES)
    with pytest.raises(PromotionRejectedError):
        promote_version(uri, "test-churn", "2", GATES, FEATURES)
    # Re-registering the strong run gives an approved version 3.
    register_run(uri, lr.run_id, "test-churn")

    result = promote_version(uri, "test-churn", "3", GATES, FEATURES)

    assert result.previous_champion == "1"
    assert resolve_alias(uri, "test-churn", "champion").version == "3"
    champion_moves = [
        (event.previous_version, event.version)
        for event in alias_history(uri, "test-churn")
        if event.alias == "champion"
    ]
    assert champion_moves == [(None, "1"), ("1", "3")]


def test_strict_minimum_rejects_every_model(registry):
    uri, _, _ = registry
    strict = QualityGateSettings(min_metrics={"test_roc_auc": 0.9999})

    with pytest.raises(PromotionRejectedError, match="minimum"):
        promote_version(uri, "test-churn", "1", strict, FEATURES)

    from mlops_platform.errors import NotFoundError

    with pytest.raises(NotFoundError):
        resolve_alias(uri, "test-churn", "champion")
