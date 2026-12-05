"""Reproducible synthetic drift test on the real dataset (MF-068).

Usage: python scripts/drift_simulation.py MODEL VERSION [-c examples/mlops.yaml]
           [--report docs/reports/drift-simulation.md]

The model version must come from a run trained after MF-066 (so it has a
training reference). The script starts two Docker deployments of it and:

1. sends 600 rows sampled (seed 7) from the dataset's held-out test split to
   the first: this traffic matches the training distribution;
2. sends the same rows with a known shift to the second: "Seconds of Use"
   tripled and every customer marked as having complained;
3. runs a drift check on each, writes both results to the report, and stops
   the deployments.

Expected: the first is stable (or at most a warning from sampling noise),
the second flags drift on the two shifted features only.
"""

import argparse
import json
import sys
from datetime import UTC, datetime
from pathlib import Path

from mlops_platform.config import load_config
from mlops_platform.deployments import DeploymentService, DockerBackend
from mlops_platform.drift import DRIFT_PSI, MIN_SAMPLES, WARNING_PSI
from mlops_platform.drift_checks import DriftCheck, DriftService
from mlops_platform.preprocessing import (
    feature_spec_from_schema,
    load_dataset,
    split_dataset,
)
from mlops_platform.store import PlatformStore

ROWS = 600
SEED = 7


def send(service: DeploymentService, deployment_id: str, rows: list[dict]) -> None:
    for start in range(0, len(rows), 100):
        status, body = service.predict(
            deployment_id, {"instances": rows[start : start + 100]}
        )
        if status != 200:
            raise SystemExit(f"Prediction failed with HTTP {status}: {body}")


def table(check: DriftCheck) -> list[str]:
    lines = ["| Feature | PSI | Status |", "| --- | ---: | --- |"]
    for feature in sorted(check.features, key=lambda f: -(f["psi"] or 0)):
        value = "—" if feature["psi"] is None else f"{feature['psi']:.3f}"
        lines.append(f"| {feature['feature']} | {value} | {feature['status']} |")
    return lines


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("model")
    parser.add_argument("version")
    parser.add_argument("-c", "--config", default="examples/mlops.yaml")
    parser.add_argument("--report", default="docs/reports/drift-simulation.md")
    args = parser.parse_args(argv[1:])
    config = load_config(args.config)
    uri = config.tracking.tracking_uri

    X, y = load_dataset(
        config.dataset.path, config.dataset.target, feature_spec_from_schema()
    )
    splits = split_dataset(
        X,
        y,
        test_size=config.training.test_size,
        validation_size=config.training.validation_size,
        random_seed=config.training.random_seed,
    )
    sample = splits.X_test.sample(n=ROWS, replace=True, random_state=SEED)
    shifted = sample.copy()
    shifted["Seconds of Use"] = shifted["Seconds of Use"] * 3
    shifted["Complains"] = 1
    as_rows = lambda frame: json.loads(frame.to_json(orient="records"))  # noqa: E731

    store = PlatformStore()
    service = DeploymentService(store, DockerBackend(), uri)
    drift = DriftService(store, service, uri)
    deployments = []
    try:
        results = {}
        for name, frame in (("reference-like", sample), ("shifted", shifted)):
            record = service.wait_until_healthy(
                service.deploy(args.model, args.version).id
            )
            deployments.append(record.id)
            if record.status != "healthy":
                raise SystemExit(
                    f"Deployment {record.id} is {record.status}: {record.error}"
                )
            send(service, record.id, as_rows(frame))
            results[name] = drift.check(record.id, window_hours=1)
            print(f"{name}: {results[name].status}")
    finally:
        for deployment_id in deployments:
            service.stop(deployment_id)

    stable, drifted = results["reference-like"], results["shifted"]
    flagged = {f["feature"] for f in drifted.features if f["status"] == "drift"}
    passed = (
        stable.status in ("stable", "warning")
        and all(f["status"] != "drift" for f in stable.features)
        and flagged == {"Seconds of Use", "Complains"}
    )
    reference = stable.reference
    lines = [
        "# Synthetic drift test (MF-068)",
        "",
        f"Recorded {datetime.now(UTC):%Y-%m-%d %H:%M} UTC with "
        f"`python scripts/drift_simulation.py {args.model} {args.version}`.",
        "",
        "## Method",
        "",
        f"- Model: {args.model} v{args.version}, training reference from run "
        f"`{reference['run_id']}` (dataset SHA256 `{reference['dataset']['sha256'][:12]}…`, "
        f"{reference['dataset']['rows']} training rows).",
        f"- Traffic: {ROWS} rows sampled with seed {SEED} from the held-out test split, "
        "sent once unchanged and once shifted (`Seconds of Use` × 3, `Complains` = 1).",
        f"- Metric: PSI per feature over reference bins; warning at {WARNING_PSI}, drift at "
        f"{DRIFT_PSI}; at least {MIN_SAMPLES} inputs needed.",
        "",
        f"Result: **{'PASS' if passed else 'FAIL'}**: reference-like traffic is "
        f"`{stable.status}`; shifted traffic is `{drifted.status}` with drift flagged on "
        f"{', '.join(sorted(flagged)) or 'nothing'}.",
        "",
        "## Reference-like traffic",
        "",
        *table(stable),
        "",
        "## Shifted traffic",
        "",
        *table(drifted),
    ]
    Path(args.report).parent.mkdir(parents=True, exist_ok=True)
    Path(args.report).write_text("\n".join(lines) + "\n", encoding="utf-8")
    print("\n".join(lines[12:15]))
    return 0 if passed else 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
