"""Shared fixtures: a small synthetic churn dataset and matching config."""

from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from mlops_platform.dataset import IRANIAN_CHURN_SCHEMA


def make_churn_frame(rows: int = 200, seed: int = 0) -> pd.DataFrame:
    """Create schema-valid rows where complaints and failures drive churn."""
    rng = np.random.default_rng(seed)
    frame = pd.DataFrame(
        {
            "Call Failure": rng.integers(0, 30, rows),
            "Complains": rng.integers(0, 2, rows),
            "Subscription Length": rng.integers(3, 48, rows),
            "Charge Amount": rng.integers(0, 11, rows),
            "Seconds of Use": rng.integers(0, 15000, rows),
            "Frequency of use": rng.integers(0, 250, rows),
            "Frequency of SMS": rng.integers(0, 500, rows),
            "Distinct Called Numbers": rng.integers(0, 90, rows),
            "Age Group": rng.integers(1, 6, rows),
            "Tariff Plan": rng.integers(1, 3, rows),
            "Status": rng.integers(1, 3, rows),
            "Age": rng.integers(15, 56, rows),
            "Customer Value": rng.uniform(0, 2000, rows).round(2),
        }
    )
    signal = 2.5 * frame["Complains"] + frame["Call Failure"] / 10
    noise = rng.normal(0, 0.7, rows)
    frame["Churn"] = (signal + noise > 2.2).astype(int)
    assert list(frame.columns) == [rule.name for rule in IRANIAN_CHURN_SCHEMA]
    return frame


CONFIG_TEMPLATE = """schema_version: 1
project:
  name: test-churn
dataset:
  path: churn.csv
  target: Churn
training:
  task: classification
  random_seed: 7
  hyperparameters:
    random_forest:
      n_estimators: 25
tracking:
  tracking_uri: {tracking_uri}
"""


@pytest.fixture
def churn_csv(tmp_path: Path) -> Path:
    path = tmp_path / "churn.csv"
    make_churn_frame().to_csv(path, index=False)
    return path


@pytest.fixture
def project_config_path(tmp_path: Path, churn_csv: Path) -> Path:
    tracking_uri = f"sqlite:///{tmp_path / 'mlflow.db'}"
    path = tmp_path / "mlops.yaml"
    path.write_text(CONFIG_TEMPLATE.format(tracking_uri=tracking_uri), "utf-8")
    return path


@pytest.fixture
def registered_models(project_config_path):
    """Train both models, register them as v1 (LR) and v2 (RF), v1 champion."""
    from mlops_platform.config import load_config
    from mlops_platform.registry import register_run, set_alias
    from mlops_platform.training import run_training

    config = load_config(project_config_path)
    uri = config.tracking.tracking_uri
    result = run_training(config)
    for run in result.runs:
        register_run(uri, run.run_id, "test-churn")
    set_alias(uri, "test-churn", "champion", "1")
    return uri, result


def sample_instance() -> dict:
    """One valid prediction payload row matching the churn schema."""
    row = make_churn_frame(rows=1, seed=3).drop(columns=["Churn"]).iloc[0]
    return {key: (v.item() if hasattr(v, "item") else v) for key, v in row.items()}
