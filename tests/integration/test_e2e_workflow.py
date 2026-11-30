"""Full local workflow through the real CLI and Docker (MF-036).

train -> register -> promote -> deploy -> status -> predict -> stop

Needs Docker, `make services-up`, `make data`, and `make serving-build`.
Run with `make e2e-test`.
"""

import json
import os
import subprocess
import sys
from pathlib import Path
from uuid import uuid4

import pytest

pytestmark = [
    pytest.mark.docker,
    pytest.mark.skipif(
        os.environ.get("MLOPS_DOCKER_TESTS") != "1",
        reason="set MLOPS_DOCKER_TESTS=1 to run Docker integration tests",
    ),
]

REPO = Path(__file__).resolve().parents[2]
CONFIG = str(REPO / "examples" / "mlops.yaml")


def mlops(*args: str, home: Path, expect: int = 0) -> dict | list | str:
    """Run the installed CLI in a subprocess, as a user would."""
    completed = subprocess.run(
        [sys.executable, "-m", "mlops_platform.cli", *args],
        capture_output=True,
        text=True,
        timeout=600,
        env={**os.environ, "MLOPS_HOME": str(home)},
        cwd=REPO,
        check=False,
    )
    assert completed.returncode == expect, completed.stderr[-2000:]
    if "json" in args:
        return json.loads(completed.stdout)
    return completed.stdout


def test_train_register_promote_deploy_predict(tmp_path):
    home = tmp_path / "home"
    model_name = f"e2e-churn-{uuid4().hex[:6]}"

    trained = mlops("train", "-c", CONFIG, "-o", "json", home=home)
    best = max(trained["runs"], key=lambda r: r["test_metrics"]["roc_auc"])

    version = mlops(
        "models",
        "register",
        best["run_id"],
        "--name",
        model_name,
        "-c",
        CONFIG,
        "-o",
        "json",
        home=home,
    )
    assert version["source_run_id"] == best["run_id"]

    promoted = mlops(
        "models",
        "promote",
        model_name,
        version["version"],
        "-c",
        CONFIG,
        "-o",
        "json",
        home=home,
    )
    assert promoted["report"]["checks"]

    deployment = mlops(
        "deploy",
        model_name,
        version["version"],
        "-c",
        CONFIG,
        "-o",
        "json",
        home=home,
    )
    try:
        assert deployment["status"] == "healthy"
        status = mlops(
            "deployments", "status", deployment["id"], "-o", "json", home=home
        )
        assert status[0]["status"] == "healthy"

        rows = [
            {
                "Call Failure": 8,
                "Complains": 0,
                "Subscription Length": 38,
                "Charge Amount": 0,
                "Seconds of Use": 4370,
                "Frequency of use": 71,
                "Frequency of SMS": 5,
                "Distinct Called Numbers": 17,
                "Age Group": 3,
                "Tariff Plan": 1,
                "Status": 1,
                "Age": 30,
                "Customer Value": 197.64,
            }
        ]
        prediction = mlops(
            "predict",
            deployment["id"],
            "--input",
            json.dumps(rows),
            "-o",
            "json",
            home=home,
        )
        assert prediction["model_name"] == model_name
        assert prediction["model_version"] == version["version"]
        assert prediction["predictions"][0]["label"] in (0, 1)

        invalid = json.dumps([dict(rows[0], Age="thirty")])
        mlops("predict", deployment["id"], "--input", invalid, home=home, expect=2)
    finally:
        stopped = mlops(
            "deployments", "stop", deployment["id"], "-o", "json", home=home
        )
    assert stopped["status"] == "stopped"
