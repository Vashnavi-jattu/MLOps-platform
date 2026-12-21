"""Run the whole model lifecycle on the local stack and record it (MF-079).

    make demo

Needs the tracking stack (``make services-up``), the kind cluster with the
inference image and monitoring (``make k8s-deploy monitoring-up``), and
Google Chrome for screenshots. Each step runs the real CLI, and the report
in docs/demo/README.md quotes the values it returned: run metrics, model
versions, gate results, deployment IDs, predictions, latency, canary stages,
the automatic rollback, Prometheus metrics, and a drift check.

Screenshots are taken only of pages that respond. Start the API with
``MLOPS_PUBLIC_READ=true mlops api`` and the dashboard with
``cd web && npm run dev`` first to include the dashboard pages.
"""

import argparse
import json
import os
import statistics
import subprocess
import sys
import time
import urllib.parse
import urllib.request
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "docs" / "demo"
CONFIG = "examples/mlops.yaml"
MODEL = "iranian-churn-classifier"
PROMETHEUS = "http://localhost:9090"
CHROME = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"


class Demo:
    def __init__(self) -> None:
        self.sections: list[str] = []
        self.started = time.monotonic()
        self.log = (OUT / "demo.log").open("w", encoding="utf-8")

    def run(self, *args: str, parse: bool = True) -> Any:
        """Run an mlops command (or a script), logging stderr."""
        command = list(args)
        self.log.write(f"\n$ {' '.join(command)}\n")
        self.log.flush()
        result = subprocess.run(
            command,
            cwd=ROOT,
            capture_output=True,
            text=True,
            check=False,
            env={**os.environ, "MLFLOW_DISABLE_AGENT_HINT": "1"},
        )
        # Keep local paths out of the committed log.
        text = (result.stdout + result.stderr).replace(str(ROOT), ".")
        self.log.write(text.replace(str(Path.home()), "~"))
        if result.returncode != 0:
            raise SystemExit(
                f"'{' '.join(command)}' failed ({result.returncode}); see "
                f"{(OUT / 'demo.log').relative_to(ROOT)}"
            )
        return json.loads(result.stdout) if parse else result.stdout

    def section(self, title: str, body: str) -> None:
        elapsed = time.monotonic() - self.started
        print(f"[{elapsed:6.0f}s] {title}", flush=True)
        self.sections.append(f"## {title}\n\n{body.strip()}\n")


def table(headers: list[str], rows: list[list[Any]]) -> str:
    lines = ["| " + " | ".join(headers) + " |", "|" + " --- |" * len(headers)]
    lines += ["| " + " | ".join(str(c) for c in row) + " |" for row in rows]
    return "\n".join(lines)


def train(demo: Demo, seed: int) -> tuple[dict[str, Any], dict[str, Any]]:
    result = demo.run("mlops", "train", "-c", CONFIG, "--seed", str(seed), "-o", "json")
    best = max(result["runs"], key=lambda r: r["test_metrics"]["roc_auc"])
    return result, best


def metrics_rows(result: dict[str, Any]) -> list[list[Any]]:
    rows = []
    for run in result["runs"]:
        m = run["test_metrics"]
        rows.append(
            [
                run["model_name"],
                f"`{run['run_id'][:12]}`",
                f"{m['roc_auc']:.3f}",
                f"{m['f1']:.3f}",
                f"{m['precision']:.3f}",
                f"{m['recall']:.3f}",
                f"{run['duration_seconds']:.1f} s",
            ]
        )
    return rows


def prometheus(query: str) -> list[dict[str, Any]]:
    url = f"{PROMETHEUS}/api/v1/query?" + urllib.parse.urlencode({"query": query})
    with urllib.request.urlopen(url, timeout=10) as response:
        return json.load(response)["data"]["result"]  # type: ignore[no-any-return]


def time_predictions(endpoint: str, count: int = 200) -> dict[str, float]:
    body = json.loads((ROOT / "examples" / "predict.json").read_text())
    data = json.dumps({"instances": body["instances"][:1]}).encode()
    timings = []
    for _ in range(count):
        request = urllib.request.Request(
            f"{endpoint}/predict",
            data=data,
            headers={"Content-Type": "application/json"},
        )
        start = time.perf_counter()
        with urllib.request.urlopen(request, timeout=10) as response:
            response.read()
        timings.append((time.perf_counter() - start) * 1000)
    timings.sort()
    return {
        "count": count,
        "p50": statistics.median(timings),
        "p95": timings[int(0.95 * count) - 1],
        "max": timings[-1],
    }


def screenshot(url: str, name: str, wait_ms: int = 8000) -> str | None:
    """Save a 1440x900 PNG of ``url`` with headless Chrome, if it responds."""
    try:
        urllib.request.urlopen(url, timeout=5).read(1)
    except OSError:
        return None
    if not Path(CHROME).exists():
        return None
    target = OUT / f"{name}.png"
    subprocess.run(
        [
            CHROME,
            "--headless=new",
            "--hide-scrollbars",
            "--window-size=1440,900",
            "--force-device-scale-factor=1",
            f"--virtual-time-budget={wait_ms}",
            f"--screenshot={target}",
            url,
        ],
        capture_output=True,
        check=False,
        timeout=90,
    )
    return target.name if target.exists() else None


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--window", type=int, default=30, help="Seconds per canary stage"
    )
    args = parser.parse_args()
    OUT.mkdir(parents=True, exist_ok=True)
    demo = Demo()
    started_at = datetime.now(UTC).isoformat(timespec="seconds")

    # 1. Train and compare.
    first, best = train(demo, seed=42)
    demo.section(
        "1. Train",
        f"`mlops train -c {CONFIG}` trained every configured model on the "
        f"Iranian Churn data (dataset SHA-256 `{first['dataset_sha256'][:16]}…`) "
        "and logged each run to MLflow. Test-set metrics:\n\n"
        + table(
            ["Model", "Run", "ROC AUC", "F1", "Precision", "Recall", "Time"],
            metrics_rows(first),
        ),
    )

    # 2. Register and promote with quality gates.
    champion = demo.run(
        "mlops", "models", "register", best["run_id"], "-c", CONFIG, "-o", "json"
    )
    promoted = demo.run(
        "mlops",
        "models",
        "promote",
        MODEL,
        champion["version"],
        "-c",
        CONFIG,
        "-o",
        "json",
    )
    gate_rows = [
        [g["name"], "yes" if g["passed"] else "no", g["reason"]]
        for g in promoted["report"]["checks"]
    ]
    demo.section(
        "2. Register and promote",
        f"The best run (`{best['model_name']}`, ROC AUC "
        f"{best['test_metrics']['roc_auc']:.3f}) became `{MODEL}` version "
        f"**{champion['version']}** and was promoted to `champion` after the "
        "quality gates passed.\n\n"
        + (table(["Gate", "Passed", "Detail"], gate_rows) if gate_rows else ""),
    )

    # 3. Deploy to Kubernetes and predict.
    deployed = demo.run(
        "mlops",
        "deploy",
        MODEL,
        champion["version"],
        "-c",
        CONFIG,
        "--backend",
        "kubernetes",
        "-o",
        "json",
    )
    predictions = demo.run(
        "mlops",
        "predict",
        deployed["id"],
        "--input-file",
        "examples/predict.json",
        "-o",
        "json",
    )
    latency = time_predictions(deployed["endpoint"])
    rows = [
        [i + 1, p.get("label"), f"{p.get('probability', 0):.3f}"]
        for i, p in enumerate(predictions.get("predictions", []))
    ]
    demo.section(
        "3. Deploy and predict",
        f"`mlops deploy --backend kubernetes` created deployment "
        f"`{deployed['id']}` on the kind cluster at `{deployed['endpoint']}`, "
        f"serving version {predictions.get('model_version')}. Predictions for "
        "[`examples/predict.json`](../../examples/predict.json):\n\n"
        + table(["Instance", "Churn label", "Probability"], rows)
        + f"\n\n{latency['count']} sequential single-row predictions from the "
        f"host took {latency['p50']:.1f} ms at the median, {latency['p95']:.1f} ms "
        f"at P95, and {latency['max']:.1f} ms at most.",
    )

    # 4. Train a challenger, deploy it, and run a progressive canary.
    second, challenger_run = train(demo, seed=7)
    challenger = demo.run(
        "mlops",
        "models",
        "register",
        challenger_run["run_id"],
        "-c",
        CONFIG,
        "-o",
        "json",
    )
    challenger_deploy = demo.run(
        "mlops",
        "deploy",
        MODEL,
        challenger["version"],
        "-c",
        CONFIG,
        "--backend",
        "kubernetes",
        "-o",
        "json",
    )
    demo.run(
        sys.executable,
        "scripts/canary_rollout_check.py",
        deployed["id"],
        challenger_deploy["id"],
        "--window",
        str(args.window),
        "--report",
        "docs/demo/canary-promotion.md",
        parse=False,
    )
    demo.section(
        "4. Canary release",
        f"A challenger trained with another seed became version "
        f"**{challenger['version']}** (ROC AUC "
        f"{challenger_run['test_metrics']['roc_auc']:.3f}) and was deployed as "
        f"`{challenger_deploy['id']}`. With live traffic through the gateway, "
        "`mlops canary rollout` moved it through 10, 25, 50, and 100 percent, "
        "checking error rate and P95 latency at each stage, and promoted it. "
        "Stage by stage: [canary-promotion.md](canary-promotion.md).",
    )

    # 5. A bad release rolls back on its own.
    demo.run(
        sys.executable,
        "scripts/canary_rollout_check.py",
        challenger_deploy["id"],
        deployed["id"],
        "--fault-error-rate",
        "0.3",
        "--window",
        str(args.window),
        "--report",
        "docs/demo/canary-rollback.md",
        parse=False,
    )
    demo.section(
        "5. Automatic rollback",
        f"Next, version {champion['version']} was sent through a canary again with "
        "30 percent of its predictions forced to fail (test-only fault "
        "injection). The first stage's error-rate gate failed, the gateway "
        "returned all traffic to the healthy release, and the run recorded the "
        "failure and the recovery time: [canary-rollback.md](canary-rollback.md).",
    )

    # 6. Monitoring numbers from Prometheus.
    window = "15m"
    by_version = {
        "Requests": (
            "sum by (model_version) (increase(mlops_inference_requests_total"
            f"{{endpoint='/predict'}}[{window}]))"
        ),
        "5xx share": (
            "sum by (model_version) (increase(mlops_inference_requests_total"
            f"{{endpoint='/predict', status=~'5..'}}[{window}])) / sum by "
            "(model_version) (increase(mlops_inference_requests_total"
            f"{{endpoint='/predict'}}[{window}]))"
        ),
        "P95 ms": (
            "1000 * histogram_quantile(0.95, sum by (model_version, le) (rate("
            "mlops_inference_request_duration_seconds_bucket"
            f"{{endpoint='/predict'}}[{window}])))"
        ),
    }
    values: dict[str, dict[str, float]] = {}
    for column, query in by_version.items():
        try:
            for sample in prometheus(query):
                version = sample["metric"].get("model_version", "?")
                values.setdefault(version, {})[column] = float(sample["value"][1])
        except OSError:
            pass
    rows = [
        [
            version,
            f"{v.get('Requests', 0):.0f}",
            f"{100 * v.get('5xx share', 0):.1f}%",
            f"{v.get('P95 ms', float('nan')):.0f}",
        ]
        for version, v in sorted(values.items())
        if version in (champion["version"], challenger["version"])
    ]
    demo.section(
        "6. Monitoring",
        f"Prometheus over the last {window}, per model version. The 5xx share "
        f"of version {champion['version']} includes the injected failures from "
        "step 5.\n\n"
        + table(["Version", "Requests", "5xx share", "P95 latency (ms)"], rows),
    )

    # 7. Drift check.
    drift = demo.run(
        "mlops", "drift", "check", challenger_deploy["id"], "-c", CONFIG, "-o", "json"
    )
    worst = sorted(
        drift.get("features", []), key=lambda f: f.get("psi", 0), reverse=True
    )[:5]
    demo.section(
        "7. Drift check",
        f"`mlops drift check` compared the inputs version {challenger['version']} "
        "received with its training reference using PSI. Overall status: "
        f"**{drift.get('status')}** across {drift.get('rows', '?')} "
        "predictions. Highest-PSI features:\n\n"
        + table(
            ["Feature", "PSI", "Status"],
            [
                [f.get("feature"), f"{f.get('psi', 0):.3f}", f.get("status")]
                for f in worst
            ],
        )
        + "\n\nThis is expected here: the canary traffic in steps 4 and 5 repeats one fixed instance, so the live inputs look nothing like the training data. It shows the check catching a shifted input distribution.",
    )

    # 8. Screenshots.
    shots = {
        "mlflow": f"http://localhost:5001/#/experiments/{first['experiment_id']}",
        "grafana": "http://localhost:3001/d/mlops-inference?orgId=1&from=now-30m&to=now&kiosk",
        "dashboard-experiments": "http://localhost:3000/projects",
        "dashboard-models": "http://localhost:3000/models",
        "dashboard-deployments": "http://localhost:3000/deployments",
        "dashboard-drift": "http://localhost:3000/drift",
    }
    taken = [(n, screenshot(url, n)) for n, url in shots.items()]
    images = "\n\n".join(f"### {n}\n\n![{n}]({f})" for n, f in taken if f)
    skipped = [n for n, f in taken if not f]
    demo.section(
        "8. Screenshots",
        images
        + (
            f"\n\nNot captured (service not running): {', '.join(skipped)}."
            if skipped
            else ""
        ),
    )

    header = (
        "# Lifecycle demonstration\n\n"
        f"Recorded by `make demo` on {started_at} against the local stack: "
        "Docker Compose MLflow, a kind cluster, and Prometheus and Grafana. "
        "Every number below came from the run; the full command output is in "
        "`demo.log`.\n\n"
    )
    (OUT / "README.md").write_text(header + "\n".join(demo.sections), "utf-8")
    print(f"Wrote {(OUT / 'README.md').relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
