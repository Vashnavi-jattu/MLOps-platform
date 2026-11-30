"""Verify that MLflow runs and artifacts survive a stack restart (MF-016).

Usage:
    python scripts/verify_tracking_persistence.py log    # writes .persistence-run
    docker compose down && docker compose up -d --wait
    python scripts/verify_tracking_persistence.py check  # reads it back

`make services-verify` runs all three steps.
"""

import os
import sys
import tempfile
from pathlib import Path

import mlflow

STATE_FILE = Path(".persistence-run")
EXPERIMENT = "mlops-persistence-check"
MESSAGE = "MLOPs persistence check"


def main(argv: list[str]) -> int:
    mlflow.set_tracking_uri(
        os.environ.get("MLFLOW_TRACKING_URI", "http://localhost:5001")
    )
    step = argv[1] if len(argv) > 1 else ""
    if step == "log":
        mlflow.set_experiment(EXPERIMENT)
        with mlflow.start_run() as run, tempfile.TemporaryDirectory() as tmp:
            mlflow.log_metric("persistence_check", 1.0)
            note = Path(tmp) / "note.txt"
            note.write_text(MESSAGE, encoding="utf-8")
            mlflow.log_artifact(str(note))
        STATE_FILE.write_text(run.info.run_id, encoding="utf-8")
        print(f"Logged run {run.info.run_id}")
        return 0
    if step == "check":
        run_id = STATE_FILE.read_text(encoding="utf-8").strip()
        run = mlflow.get_run(run_id)
        path = mlflow.artifacts.download_artifacts(
            run_id=run_id, artifact_path="note.txt"
        )
        content = Path(path).read_text(encoding="utf-8")
        if run.data.metrics.get("persistence_check") != 1.0 or content != MESSAGE:
            print("Run metadata or artifact did not survive.", file=sys.stderr)
            return 1
        STATE_FILE.unlink()
        print(f"Run {run_id} and its artifact survived the restart.")
        return 0
    print(__doc__, file=sys.stderr)
    return 2


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
