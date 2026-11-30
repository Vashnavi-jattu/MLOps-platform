"""Tests for saved model bundles and reproducibility metadata (MF-014)."""

import hashlib
import json

import numpy as np
import pytest

from mlops_platform.config import HyperparameterSettings
from mlops_platform.models import train_model
from mlops_platform.preprocessing import (
    feature_spec_from_schema,
    load_dataset,
    split_dataset,
)
from mlops_platform.reproducibility import file_sha256, git_metadata
from mlops_platform.serialization import (
    ModelBundleError,
    load_model_bundle,
    save_model_bundle,
)

FEATURES = feature_spec_from_schema()


@pytest.fixture
def trained(churn_csv):
    X, y = load_dataset(churn_csv, "Churn", FEATURES)
    splits = split_dataset(X, y, test_size=0.2, validation_size=0.2, random_seed=5)
    model = train_model(
        "random_forest",
        FEATURES,
        HyperparameterSettings.model_validate({"random_forest": {"n_estimators": 10}}),
        5,
        splits.X_train,
        splits.y_train,
    )
    return model, splits


def test_file_sha256_matches_hashlib(churn_csv):
    expected = hashlib.sha256(churn_csv.read_bytes()).hexdigest()
    assert file_sha256(churn_csv) == expected


def test_reloaded_bundle_reproduces_predictions(tmp_path, churn_csv, trained):
    model, splits = trained
    bundle_dir = save_model_bundle(
        tmp_path / "bundle",
        model.pipeline,
        model_name=model.name,
        params=model.params,
        random_seed=5,
        dataset_sha256=file_sha256(churn_csv),
        features=list(FEATURES.all_features),
    )

    bundle = load_model_bundle(bundle_dir)

    assert np.array_equal(
        bundle.pipeline.predict_proba(splits.X_test),
        model.pipeline.predict_proba(splits.X_test),
    )
    metadata = json.loads((bundle_dir / "metadata.json").read_text())
    assert metadata["random_seed"] == 5
    assert metadata["dataset_sha256"] == file_sha256(churn_csv)
    assert metadata["params"]["n_estimators"] == 10
    assert "scikit-learn" in metadata["environment"]["packages"]
    requirements = (bundle_dir / "requirements.txt").read_text()
    assert "scikit-learn==" in requirements


def test_loading_a_missing_bundle_raises_a_safe_error(tmp_path):
    with pytest.raises(ModelBundleError, match="Cannot load model bundle"):
        load_model_bundle(tmp_path / "missing")


def test_git_metadata_is_empty_outside_a_repository(tmp_path):
    assert git_metadata(tmp_path) == {}
