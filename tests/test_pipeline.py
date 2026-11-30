"""Tests for splitting, preprocessing, model training, and metrics."""

import numpy as np
import pandas as pd
import pytest

from mlops_platform.config import HyperparameterSettings, load_config
from mlops_platform.errors import ConfigurationError, DatasetValidationError
from mlops_platform.evaluation import calculate_metrics, evaluate_pipeline
from mlops_platform.models import train_model
from mlops_platform.preprocessing import (
    feature_spec_from_schema,
    load_dataset,
    split_dataset,
)

FEATURES = feature_spec_from_schema()


def load_splits(churn_csv, test_size=0.2, validation_size=0.2, seed=7):
    X, y = load_dataset(churn_csv, "Churn", FEATURES)
    return split_dataset(
        X, y, test_size=test_size, validation_size=validation_size, random_seed=seed
    )


def test_feature_spec_excludes_target_and_marks_coded_columns():
    assert "Churn" not in FEATURES.all_features
    assert set(FEATURES.categorical) == {"Complains", "Tariff Plan", "Status"}
    assert len(FEATURES.all_features) == 13


def test_splits_are_disjoint_stratified_and_sized(churn_csv):
    splits = load_splits(churn_csv)
    indexes = [set(splits.X_train.index), set(splits.X_validation.index)]
    indexes.append(set(splits.X_test.index))

    assert not (indexes[0] & indexes[1] or indexes[0] & indexes[2])
    assert not indexes[1] & indexes[2]
    assert (len(splits.X_train), len(splits.X_validation), len(splits.X_test)) == (
        120,
        40,
        40,
    )
    overall = (splits.y_train.mean() + splits.y_test.mean()) / 2
    assert abs(splits.y_test.mean() - overall) < 0.05


def test_split_is_reproducible_and_test_rows_ignore_validation_size(churn_csv):
    first = load_splits(churn_csv)
    second = load_splits(churn_csv)
    no_validation = load_splits(churn_csv, validation_size=0)

    assert list(first.X_train.index) == list(second.X_train.index)
    assert list(first.X_test.index) == list(no_validation.X_test.index)
    assert no_validation.X_validation.empty


def test_split_rejects_datasets_too_small_to_stratify(churn_csv):
    X, y = load_dataset(churn_csv, "Churn", FEATURES)
    # One churned customer cannot appear in every stratified partition.
    X, y = X.iloc[:6], y.iloc[:6].replace(1, 0)
    y.iloc[0] = 1

    with pytest.raises(DatasetValidationError, match="too small"):
        split_dataset(X, y, test_size=0.2, validation_size=0.2, random_seed=1)


def test_preprocessing_is_fitted_only_on_training_rows(churn_csv):
    splits = load_splits(churn_csv)
    trained = train_model(
        "logistic_regression",
        FEATURES,
        HyperparameterSettings(),
        7,
        splits.X_train,
        splits.y_train,
    )
    scaler = trained.pipeline.named_steps["preprocess"].named_transformers_["numeric"]
    means = scaler.named_steps["scale"].mean_

    expected = splits.X_train[list(FEATURES.numeric)].mean().to_numpy()
    assert np.allclose(means, expected)
    full = pd.concat([splits.X_train, splits.X_test])
    full = full[list(FEATURES.numeric)].mean().to_numpy()
    assert not np.allclose(means, full)


@pytest.mark.parametrize("name", ["logistic_regression", "random_forest"])
def test_models_train_reproducibly_with_configured_params(churn_csv, name):
    splits = load_splits(churn_csv)
    params = HyperparameterSettings.model_validate(
        {"random_forest": {"n_estimators": 15, "max_depth": 4}}
    )
    first = train_model(name, FEATURES, params, 3, splits.X_train, splits.y_train)
    second = train_model(name, FEATURES, params, 3, splits.X_train, splits.y_train)

    assert np.array_equal(
        first.pipeline.predict_proba(splits.X_test),
        second.pipeline.predict_proba(splits.X_test),
    )
    estimator = first.pipeline.named_steps["model"]
    assert estimator.random_state == 3
    if name == "random_forest":
        assert (estimator.n_estimators, estimator.max_depth) == (15, 4)
    metrics = evaluate_pipeline(first.pipeline, splits.X_test, splits.y_test)
    assert metrics.roc_auc is not None and metrics.roc_auc > 0.7


def test_metric_calculations_match_hand_computed_values():
    y_true = np.array([1, 1, 1, 0, 0, 0, 0, 1])
    y_pred = np.array([1, 1, 0, 0, 0, 1, 0, 1])
    y_score = np.array([0.9, 0.8, 0.4, 0.1, 0.2, 0.6, 0.3, 0.7])

    metrics = calculate_metrics(y_true, y_pred, y_score)

    # TP=3, FN=1, FP=1, TN=3.
    assert metrics.confusion_matrix == [[3, 1], [1, 3]]
    assert metrics.precision == pytest.approx(0.75)
    assert metrics.recall == pytest.approx(0.75)
    assert metrics.f1 == pytest.approx(0.75)
    # 15 of 16 positive/negative pairs are ranked correctly.
    assert metrics.roc_auc == pytest.approx(15 / 16)


def test_roc_auc_is_none_when_only_one_class_is_present():
    metrics = calculate_metrics(
        np.array([0, 0]), np.array([0, 1]), np.array([0.2, 0.8])
    )

    assert metrics.roc_auc is None
    assert "roc_auc" not in metrics.scalar_metrics()
    assert metrics.precision == 0.0


def test_config_rejects_split_sizes_that_leave_no_training_data(
    project_config_path,
):
    text = project_config_path.read_text().replace(
        "random_seed: 7", "random_seed: 7\n  test_size: 0.5\n  validation_size: 0.5"
    )
    project_config_path.write_text(text)

    with pytest.raises(ConfigurationError, match="validation_size"):
        load_config(project_config_path)


def test_config_rejects_unknown_hyperparameters(project_config_path):
    text = project_config_path.read_text().replace(
        "n_estimators: 25", "n_estimators: 25\n      bogus: 1"
    )
    project_config_path.write_text(text)

    with pytest.raises(ConfigurationError, match="bogus"):
        load_config(project_config_path)
