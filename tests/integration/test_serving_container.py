"""Container tests for the inference image (MF-034).

Needs Docker, the Compose stack (`make services-up`), the dataset
(`make data`), and the image (`make serving-build`). Run with
`make serving-test`.
"""

import json
import os
import subprocess
import time
import urllib.error
import urllib.request
from pathlib import Path
from uuid import uuid4

import pytest

from mlops_platform.config import load_config
from mlops_platform.preprocessing import feature_spec_from_schema, load_dataset
from mlops_platform.registry import register_run
from mlops_platform.training import run_training

pytestmark = [
    pytest.mark.docker,
    pytest.mark.skipif(
        os.environ.get("MLOPS_DOCKER_TESTS") != "1",
        reason="set MLOPS_DOCKER_TESTS=1 to run Docker integration tests",
    ),
]

REPO = Path(__file__).resolve().parents[2]
CONFIG = REPO / "examples" / "mlops.yaml"
IMAGE = "mlops-serving:0.1.0"
NETWORK = "mlops_default"
HOST_URI = "http://localhost:5001"


def call(url, payload=None):
    """Return (status, JSON body) for a GET or JSON POST."""
    data = None if payload is None else json.dumps(payload).encode()
    request = urllib.request.Request(
        url, data=data, headers={"Content-Type": "application/json"}
    )
    try:
        with urllib.request.urlopen(request, timeout=10) as response:
            return response.status, json.loads(response.read())
    except urllib.error.HTTPError as error:
        return error.code, json.loads(error.read())


def start(env: dict[str, str], port: int) -> str:
    name = f"mlops-serving-test-{uuid4().hex[:8]}"
    args = ["docker", "run", "-d", "--name", name, "--network", NETWORK]
    args += ["-p", f"127.0.0.1:{port}:8080"]
    for key, value in {"MLOPS_TRACKING_URI": "http://mlflow:5000", **env}.items():
        args += ["-e", f"{key}={value}"]
    completed = subprocess.run([*args, IMAGE], capture_output=True, text=True)
    assert completed.returncode == 0, completed.stderr
    return name


def wait_for_health(port: int, timeout: float = 90) -> None:
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            if call(f"http://127.0.0.1:{port}/health")[0] == 200:
                return
        except (urllib.error.URLError, ConnectionError, OSError):
            pass
        time.sleep(1)
    raise AssertionError("service did not start")


def wait_until_ready(port: int, timeout: float = 120) -> int:
    deadline = time.time() + timeout
    status = 0
    while time.time() < deadline:
        status = call(f"http://127.0.0.1:{port}/ready")[0]
        if status == 200:
            return status
        time.sleep(1)
    return status


@pytest.fixture(scope="module")
def registered_version():
    config = load_config(CONFIG)
    config = config.model_copy(
        update={
            "tracking": config.tracking.model_copy(update={"tracking_uri": HOST_URI})
        }
    )
    run = run_training(config).runs[-1]
    version = register_run(HOST_URI, run.run_id, config.registry.model_name)
    return version


@pytest.fixture(scope="module")
def sample_rows():
    X, _ = load_dataset(
        load_config(CONFIG).dataset.path, "Churn", feature_spec_from_schema()
    )
    return [
        {k: (v.item() if hasattr(v, "item") else v) for k, v in row.items()}
        for row in X.head(3).to_dict(orient="records")
    ]


@pytest.fixture(scope="module")
def serving(registered_version):
    port = 18081
    name = start(
        {
            "MLOPS_MODEL_NAME": registered_version.name,
            "MLOPS_MODEL_VERSION": registered_version.version,
        },
        port,
    )
    try:
        wait_for_health(port)
        assert wait_until_ready(port) == 200
        yield f"http://127.0.0.1:{port}"
    finally:
        subprocess.run(["docker", "rm", "-f", name], capture_output=True)


def test_container_loads_the_pinned_model(serving, registered_version):
    status, metadata = call(f"{serving}/metadata")
    assert status == 200
    assert metadata["model_version"] == registered_version.version
    assert metadata["run_id"] == registered_version.source_run_id


def test_container_predicts_and_rejects_invalid_payloads(serving, sample_rows):
    status, body = call(f"{serving}/predict", {"instances": sample_rows})
    assert status == 200 and len(body["predictions"]) == 3

    broken = dict(sample_rows[0], **{"Charge Amount": "lots"})
    status, body = call(f"{serving}/predict", {"instances": [broken]})
    assert status == 422
    assert body["error"]["code"] == "validation_error"


def test_container_reports_not_ready_for_a_missing_model():
    port = 18082
    name = start(
        {"MLOPS_MODEL_NAME": "does-not-exist", "MLOPS_MODEL_VERSION": "1"}, port
    )
    try:
        wait_for_health(port)
        status, body = call(f"http://127.0.0.1:{port}/ready")
        assert status == 503
        assert body["error"]["code"] == "not_ready"
    finally:
        subprocess.run(["docker", "rm", "-f", name], capture_output=True)
