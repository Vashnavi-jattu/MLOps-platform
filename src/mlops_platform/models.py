"""Baseline classifier construction and fitting (MF-012)."""

from dataclasses import dataclass
from typing import Any

import pandas as pd
from sklearn.base import BaseEstimator
from sklearn.ensemble import RandomForestClassifier
from sklearn.linear_model import LogisticRegression
from sklearn.pipeline import Pipeline

from mlops_platform.config import HyperparameterSettings, ModelName
from mlops_platform.preprocessing import FeatureSpec, build_preprocessor


@dataclass(frozen=True)
class TrainedModel:
    """A fitted preprocessing+estimator pipeline and the settings used."""

    name: ModelName
    pipeline: Pipeline
    params: dict[str, Any]


def model_params(
    name: ModelName, hyperparameters: HyperparameterSettings
) -> dict[str, Any]:
    """Return the configured hyperparameters for one model."""
    settings = getattr(hyperparameters, name)
    params: dict[str, Any] = settings.model_dump()
    return params


def build_estimator(
    name: ModelName, params: dict[str, Any], random_seed: int
) -> BaseEstimator:
    """Create an unfitted estimator with a fixed seed for reproducibility."""
    if name == "logistic_regression":
        return LogisticRegression(random_state=random_seed, **params)
    if name == "random_forest":
        # n_jobs=1 keeps results deterministic and avoids oversubscribing CPUs.
        return RandomForestClassifier(random_state=random_seed, n_jobs=1, **params)
    raise ValueError(f"Unsupported model: {name}")


def build_pipeline(
    name: ModelName,
    features: FeatureSpec,
    params: dict[str, Any],
    random_seed: int,
) -> Pipeline:
    """Combine preprocessing and estimator so both are fitted together."""
    return Pipeline(
        [
            ("preprocess", build_preprocessor(features)),
            ("model", build_estimator(name, params, random_seed)),
        ]
    )


def train_model(
    name: ModelName,
    features: FeatureSpec,
    hyperparameters: HyperparameterSettings,
    random_seed: int,
    X_train: pd.DataFrame,
    y_train: pd.Series,
) -> TrainedModel:
    """Fit one configured model on training rows only."""
    params = model_params(name, hyperparameters)
    pipeline = build_pipeline(name, features, params, random_seed)
    pipeline.fit(X_train, y_train)
    return TrainedModel(name=name, pipeline=pipeline, params=params)
