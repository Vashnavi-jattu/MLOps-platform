"""Follow the README quick start in a fresh clone and virtualenv (MF-080).

    make quickstart-check

Clones the committed HEAD into a temporary folder, so uncommitted changes
cannot hide a broken quick start, then runs the README steps with a new
virtual environment: install, download the dataset, validate, train, list
runs, register, and promote. MLflow must be running (``make services-up``).
Writes the timings to docs/reports/quickstart-check.md.
"""

import json
import os
import subprocess
import sys
import tempfile
import time
from datetime import UTC, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
REPORT = ROOT / "docs" / "reports" / "quickstart-check.md"


def main() -> int:
    results: list[tuple[str, float, str]] = []
    with tempfile.TemporaryDirectory(prefix="mlops-quickstart-") as tmp:
        repo = Path(tmp) / "MLOps-platform"
        venv = Path(tmp) / ".venv"
        python = venv / "bin" / "python"
        env = {
            **os.environ,
            "PATH": f"{venv / 'bin'}{os.pathsep}{os.environ['PATH']}",
            "MLFLOW_DISABLE_AGENT_HINT": "1",
            # Keep this check's platform records out of the real ones.
            "MLOPS_HOME": str(Path(tmp) / "home"),
        }
        for key in ("VIRTUAL_ENV", "MLOPS_DATABASE_URL", "PYTHONPATH"):
            env.pop(key, None)

        def step(name: str, *command: str, cwd: Path = repo) -> str:
            start = time.monotonic()
            done = subprocess.run(
                command, cwd=cwd, env=env, capture_output=True, text=True, check=False
            )
            seconds = time.monotonic() - start
            results.append((name, seconds, "ok" if done.returncode == 0 else "FAILED"))
            print(
                f"{'ok' if done.returncode == 0 else 'FAILED':6} {seconds:6.1f}s  {name}"
            )
            if done.returncode != 0:
                print(done.stdout[-2000:], done.stderr[-2000:], sep="\n")
                raise SystemExit(1)
            return done.stdout

        step(
            "git clone (committed HEAD)",
            "git",
            "clone",
            "-q",
            str(ROOT),
            str(repo),
            cwd=Path(tmp),
        )
        step(
            "python3 -m venv .venv",
            sys.executable,
            "-m",
            "venv",
            str(venv),
            cwd=Path(tmp),
        )
        step("make install", "make", "install", f"PYTHON={python}")
        step("make data", "make", "data", f"PYTHON={python}")
        version = step("mlops --version", "mlops", "--version").strip()
        step(
            "mlops config validate",
            "mlops",
            "config",
            "validate",
            "examples/mlops.yaml",
        )
        step("mlops data validate", "mlops", "data", "validate", "examples/mlops.yaml")
        trained = json.loads(
            step(
                "mlops train",
                "mlops",
                "train",
                "-c",
                "examples/mlops.yaml",
                "-o",
                "json",
            )
        )
        step("mlops runs list", "mlops", "runs", "list", "-c", "examples/mlops.yaml")
        best = max(trained["runs"], key=lambda r: r["test_metrics"]["roc_auc"])
        registered = json.loads(
            step(
                "mlops models register",
                "mlops",
                "models",
                "register",
                best["run_id"],
                "-c",
                "examples/mlops.yaml",
                "-o",
                "json",
            )
        )
        step(
            "mlops models promote",
            "mlops",
            "models",
            "promote",
            registered["name"],
            registered["version"],
            "-c",
            "examples/mlops.yaml",
        )
        commit = subprocess.run(
            ["git", "rev-parse", "--short", "HEAD"],
            cwd=repo,
            capture_output=True,
            text=True,
        ).stdout.strip()

    total = sum(seconds for _, seconds, _ in results)
    rows = "\n".join(
        f"| {name} | {seconds:.1f} s | {status} |" for name, seconds, status in results
    )
    REPORT.write_text(
        "# Quick start check\n\n"
        f"Recorded by `make quickstart-check` on "
        f"{datetime.now(UTC).isoformat(timespec='seconds')} from commit `{commit}` "
        f"({version}), on {sys.platform} with Python "
        f"{sys.version.split()[0]}. A fresh clone and virtual environment "
        "followed the README quick start against the local MLflow stack.\n\n"
        "| Step | Time | Result |\n| --- | --- | --- |\n"
        f"{rows}\n\nTotal: {total:.0f} s. Model trained: "
        f"`{best['model_name']}` with test ROC AUC "
        f"{best['test_metrics']['roc_auc']:.3f}, registered as "
        f"`{registered['name']}` version {registered['version']} and promoted.\n",
        "utf-8",
    )
    print(f"Wrote {REPORT.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
