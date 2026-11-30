"""Dataset loading, leakage-safe splitting, and preprocessing (MF-011).

The preprocessing steps live inside the same scikit-learn ``Pipeline`` as the
estimator, so they are fitted only when the pipeline is fitted on training
rows and are reused unchanged for validation, test, and inference data.
"""

from dataclasses import dataclass
from pathlib import Path

import pandas as pd
from sklearn.compose import ColumnTransformer
from sklearn.impute import SimpleImputer
from sklearn.model_selection import train_test_split
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import OneHotEncoder, StandardScaler

from mlops_platform.dataset import (
    IRANIAN_CHURN_SCHEMA,
    ColumnRule,
    normalize_column_name,
    validate_iranian_churn_csv,
)
from mlops_platform.errors import DatasetValidationError


@dataclass(frozen=True)
class FeatureSpec:
    """Which input columns are treated as numeric or categorical codes."""

    numeric: tuple[str, ...]
    categorical: tuple[str, ...]

    @property
    def all_features(self) -> tuple[str, ...]:
        return self.numeric + self.categorical


@dataclass(frozen=True)
class DatasetSplits:
    """Feature/target partitions. ``X_validation`` may be empty."""

    X_train: pd.DataFrame
    y_train: pd.Series
    X_validation: pd.DataFrame
    y_validation: pd.Series
    X_test: pd.DataFrame
    y_test: pd.Series


def feature_spec_from_schema(
    schema: tuple[ColumnRule, ...] = IRANIAN_CHURN_SCHEMA,
    target_rule_name: str = "Churn",
) -> FeatureSpec:
    """Treat columns with a fixed set of codes as categorical, others numeric."""
    numeric: list[str] = []
    categorical: list[str] = []
    for rule in schema:
        if rule.name == target_rule_name:
            continue
        (categorical if rule.allowed_values else numeric).append(rule.name)
    return FeatureSpec(numeric=tuple(numeric), categorical=tuple(categorical))


def load_dataset(
    path: str | Path, target_column: str, features: FeatureSpec
) -> tuple[pd.DataFrame, pd.Series]:
    """Validate the CSV, then return the selected features and target."""
    validate_iranian_churn_csv(path, target_column=target_column)
    frame = pd.read_csv(Path(path).expanduser(), encoding="utf-8-sig")
    frame.columns = [normalize_column_name(str(name)) for name in frame.columns]
    target = normalize_column_name(target_column)
    return frame.loc[:, list(features.all_features)], frame[target].astype(int)


def split_dataset(
    X: pd.DataFrame,
    y: pd.Series,
    *,
    test_size: float,
    validation_size: float,
    random_seed: int,
) -> DatasetSplits:
    """Create stratified train/validation/test partitions.

    Sizes are fractions of the full dataset. The test partition is carved out
    first so changing the validation size never changes the test rows.
    """
    try:
        X_rest, X_test, y_rest, y_test = train_test_split(
            X, y, test_size=test_size, random_state=random_seed, stratify=y
        )
        if validation_size > 0:
            # Re-express the validation fraction relative to the remaining rows.
            relative = validation_size / (1 - test_size)
            X_train, X_val, y_train, y_val = train_test_split(
                X_rest,
                y_rest,
                test_size=relative,
                random_state=random_seed,
                stratify=y_rest,
            )
        else:
            X_train, y_train = X_rest, y_rest
            X_val, y_val = X.iloc[0:0], y.iloc[0:0]
    except ValueError as exc:
        # scikit-learn raises when a class has too few rows to stratify.
        raise DatasetValidationError(
            "Dataset is too small to create stratified train/validation/test "
            "splits; each class needs enough rows for every partition."
        ) from exc
    return DatasetSplits(X_train, y_train, X_val, y_val, X_test, y_test)


def build_preprocessor(features: FeatureSpec) -> ColumnTransformer:
    """Build unfitted preprocessing for numeric and coded categorical inputs."""
    numeric = Pipeline(
        [
            ("impute", SimpleImputer(strategy="median")),
            ("scale", StandardScaler()),
        ]
    )
    categorical = Pipeline(
        [
            ("impute", SimpleImputer(strategy="most_frequent")),
            # Unseen codes at inference become all-zero rather than failing.
            ("encode", OneHotEncoder(handle_unknown="ignore")),
        ]
    )
    return ColumnTransformer(
        [
            ("numeric", numeric, list(features.numeric)),
            ("categorical", categorical, list(features.categorical)),
        ],
        remainder="drop",
    )
