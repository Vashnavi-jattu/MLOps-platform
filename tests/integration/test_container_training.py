"""End-to-end test of containerized training (MF-029).

Runs only with MLOPS_DOCKER_TESTS=1 and the Compose stack up, because it
builds and runs Docker containers. Use `make docker-train-test`.

The trainer container trains examples/mlops.yaml against the Compose MLflow
server and is removed when it exits (`run --rm`). The test then reads the
run, its lineage, and its artifacts back from the host.
"""

import json
import os
import subprocess
from pathlib import Path

import mlflow
import pytest

from mlops_platform.config import load_config
from mlops_platform.evaluation import evaluate_pipeline
from mlops_platform.experiments import restore_bundle, restore_model
from mlops_platform.preprocessing import (
    feature_spec_from_schema,
    load_dataset,
    split_dataset,
)
from mlops_platform.reproducibility import file_sha256

pytestmark = [
    pytest.mark.docker,
    pytest.mark.skipif(
        os.environ.get("MLOPS_DOCKER_TESTS") != "1",
        reason="set MLOPS_DOCKER_TESTS=1 to run Docker integration tests",
    ),
]

REPO = Path(__file__).resolve().parents[2]
CONFIG = REPO / "examples" / "mlops.yaml"
HOST_TRACKING_URI = os.environ.get("MLFLOW_TRACKING_URI", "http://localhost:5001")


def run_trainer() -> dict:
    """Train in a throwaway container; return the CLI's JSON result."""
    completed = subprocess.run(
        [
            "docker",
            "compose",
            "--profile",
            "training",
            "run",
            "--rm",
            "--no-TTY",
            "trainer",
            "train",
            "--config",
            "/project/mlops.yaml",
            "--output",
            "json",
        ],
        cwd=REPO,
        capture_output=True,
        text=True,
        timeout=900,
        check=False,
    )
    assert completed.returncode == 0, completed.stderr[-2000:]
    # Logs go to stderr; stdout holds only the JSON result.
    return json.loads(completed.stdout)


@pytest.fixture(scope="module")
def container_result() -> dict:
    if not CONFIG.parent.joinpath("data", "iranian_churn.csv").exists():
        pytest.skip("run `make data` first")
    return run_trainer()


def test_container_run_finishes_with_metadata(container_result):
    mlflow.set_tracking_uri(HOST_TRACKING_URI)
    client = mlflow.MlflowClient()
    config = load_config(CONFIG)
    expected_sha = file_sha256(config.dataset.path)
    image_sha = subprocess.run(
        ["git", "rev-parse", "HEAD"], cwd=REPO, capture_output=True, text=True
    ).stdout.strip()

    assert len(container_result["runs"]) == len(config.training.models)
    for run_result in container_result["runs"]:
        run = client.get_run(run_result["run_id"])
        assert run.info.status == "FINISHED"
        tags = run.data.tags
        assert tags["mlops.dataset_sha256"] == expected_sha
        # The commit baked into the image by `make docker-train-build`.
        assert tags["mlops.git_sha"] == image_sha
        assert tags["mlops.python_version"].startswith("3.13")
        for metric in ("test_roc_auc", "test_f1", "duration_seconds"):
            assert metric in run.data.metrics
        top_level = {item.path for item in client.list_artifacts(run.info.run_id)}
        assert {"bundle", "evaluation", "lineage"} <= top_level


def test_artifacts_remain_retrievable_after_container_exit(container_result):
    config = load_config(CONFIG)
    features = feature_spec_from_schema()
    X, y = load_dataset(config.dataset.path, config.dataset.target, features)
    splits = split_dataset(
        X,
        y,
        test_size=config.training.test_size,
        validation_size=config.training.validation_size,
        random_seed=config.training.random_seed,
    )
    for run_result in container_result["runs"]:
        run_id = run_result["run_id"]
        logged_auc = run_result["test_metrics"]["roc_auc"]
        model = restore_model(HOST_TRACKING_URI, run_id)
        bundle = restore_bundle(HOST_TRACKING_URI, run_id)
        for pipeline in (model, bundle.pipeline):
            metrics = evaluate_pipeline(pipeline, splits.X_test, splits.y_test)
            # Predictions on the host match what the container measured.
            assert metrics.roc_auc == pytest.approx(logged_auc, abs=1e-9)
        assert bundle.metadata["dataset_sha256"] == file_sha256(config.dataset.path)


def test_container_training_is_reproducible(container_result):
    second = run_trainer()
    first_scores = [r["test_metrics"] for r in container_result["runs"]]
    second_scores = [r["test_metrics"] for r in second["runs"]]
    assert first_scores == second_scores
