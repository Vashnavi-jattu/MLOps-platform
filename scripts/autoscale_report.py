"""Record autoscaling under load and write a report (MF-058).

Usage: python scripts/autoscale_report.py [--output docs/reports/autoscaling.md]

Requires `make k8s-deploy` and `make monitoring-up`. The script:

1. waits until the inference Deployment is at its minimum replica count;
2. runs the k6 `ramp` profile (5 -> 80 rps over 3 min, hold 2 min, back to
   5 rps, then 3 min at 5 rps);
3. every 10 s records, from Prometheus and the HPA: request rate, P95
   latency, error rate, average CPU utilization, and desired and ready
   replicas;
4. keeps sampling after the load ends until the HPA is back at its minimum
   (or 6 minutes pass), so scale-down is captured;
5. writes the samples as CSV next to the report and a Markdown report with
   a timeline and a summary.
"""

import argparse
import csv
import json
import subprocess
import sys
import time
import urllib.parse
import urllib.request
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

CONTEXT = "kind-mlops"
PROMETHEUS = "http://127.0.0.1:9090"
QUERIES = {
    "rps": 'sum(rate(mlops_inference_requests_total{app="mlops-inference",endpoint="/predict"}[30s]))',
    "p95_ms": '1000 * histogram_quantile(0.95, sum by (le) (rate(mlops_inference_request_duration_seconds_bucket{app="mlops-inference",endpoint="/predict"}[30s])))',
    "error_pct": '100 * (sum(rate(mlops_inference_requests_total{app="mlops-inference",endpoint="/predict",status!="200"}[30s])) or vector(0)) / sum(rate(mlops_inference_requests_total{app="mlops-inference",endpoint="/predict"}[30s]))',
    "cpu_cores": 'sum(rate(container_cpu_usage_seconds_total{namespace="mlops",container="inference",pod=~"mlops-inference-.*"}[30s]))',
}


def prometheus(query: str) -> float | None:
    url = f"{PROMETHEUS}/api/v1/query?{urllib.parse.urlencode({'query': query})}"
    try:
        with urllib.request.urlopen(url, timeout=5) as response:
            result = json.loads(response.read())["data"]["result"]
    except (OSError, ValueError, KeyError):
        return None
    if not result:
        return None
    value = float(result[0]["value"][1])
    return None if value != value else value  # NaN -> None


def hpa() -> dict[str, Any]:
    output = subprocess.run(
        ["kubectl", "--context", CONTEXT, "-n", "mlops", "get", "hpa", "mlops-inference", "-o", "json"],
        capture_output=True, text=True, check=True,
    ).stdout  # fmt: skip
    data = json.loads(output)
    status = data.get("status", {})
    cpu = None
    for metric in status.get("currentMetrics") or []:
        resource = metric.get("resource", {})
        if resource.get("name") == "cpu":
            cpu = resource.get("current", {}).get("averageUtilization")
    ready = subprocess.run(
        ["kubectl", "--context", CONTEXT, "-n", "mlops", "get", "deployment", "mlops-inference",
         "-o", "jsonpath={.status.readyReplicas}"],
        capture_output=True, text=True, check=True,
    ).stdout  # fmt: skip
    return {
        "min": data["spec"]["minReplicas"],
        "max": data["spec"]["maxReplicas"],
        "target_cpu": data["spec"]["metrics"][0]["resource"]["target"][
            "averageUtilization"
        ],
        "desired": status.get("desiredReplicas"),
        "current": status.get("currentReplicas"),
        "ready": int(ready or 0),
        "cpu_pct": cpu,
    }


def sample(started: float) -> dict[str, Any]:
    state = hpa()
    row: dict[str, Any] = {"t_s": round(time.monotonic() - started)}
    for name, query in QUERIES.items():
        value = prometheus(query)
        row[name] = None if value is None else round(value, 2)
    row.update(
        cpu_util_pct=state["cpu_pct"],
        desired_replicas=state["desired"],
        ready_replicas=state["ready"],
    )
    return row


def fmt(value: Any) -> str:
    return "—" if value is None else str(value)


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--output", default="docs/reports/autoscaling.md")
    args = parser.parse_args(argv[1:])
    output = Path(args.output)
    output.parent.mkdir(parents=True, exist_ok=True)

    limits = hpa()
    print(f"Waiting for {limits['min']} ready replicas before starting…", flush=True)
    deadline = time.monotonic() + 600
    while time.monotonic() < deadline:
        state = hpa()
        if state["current"] == limits["min"] and state["ready"] == limits["min"]:
            break
        time.sleep(10)

    started = time.monotonic()
    started_at = datetime.now(UTC)
    # k6 runs inside the cluster: Docker Desktop's host port forwarding
    # adds seconds of latency at this rate and would hide the pods' own.
    k6 = subprocess.Popen(
        ["make", "load-test-cluster", "PROFILE=ramp"],
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
    )  # fmt: skip
    rows: list[dict[str, Any]] = []
    load_ended_at: int | None = None
    while True:
        rows.append(sample(started))
        print(rows[-1], flush=True)
        if load_ended_at is None and k6.poll() is not None:
            load_ended_at = rows[-1]["t_s"]
        if load_ended_at is not None:
            back_to_min = (
                rows[-1]["desired_replicas"] == limits["min"]
                and rows[-1]["ready_replicas"] == limits["min"]
            )
            if back_to_min or rows[-1]["t_s"] - load_ended_at > 360:
                break
        time.sleep(10)
    k6_output = k6.stdout.read() if k6.stdout else ""
    k6_summary = next(
        (line for line in k6_output.splitlines() if line.startswith("profile=")),
        "k6 summary not found",
    )

    csv_path = output.with_suffix(".csv")
    with csv_path.open("w", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)

    peak = max(rows, key=lambda r: r["desired_replicas"] or 0)
    first_up = next(
        (r for r in rows if (r["desired_replicas"] or 0) > limits["min"]), None
    )
    max_ready = max(r["ready_replicas"] for r in rows)
    p95_values = [r["p95_ms"] for r in rows if r["p95_ms"] is not None]
    error_values = [r["error_pct"] for r in rows if r["error_pct"] is not None]
    lines = [
        "# Autoscaling under load (MF-058)",
        "",
        f"Recorded {started_at:%Y-%m-%d %H:%M} UTC on the local kind cluster with "
        f"`python scripts/autoscale_report.py`. Raw samples: "
        f"[`{csv_path.name}`]({csv_path.name}).",
        "",
        "## Setup",
        "",
        f"- HPA: {limits['min']} to {limits['max']} replicas, target "
        f"{limits['target_cpu']}% average CPU of the 250m request.",
        "- Load: k6 `ramp` profile (5 -> 80 rps over 3 min, hold 2 min, "
        "back to 5 rps over 1 min, 3 min at 5 rps), one instance per request, "
        "run inside the cluster against the Service (`make load-test-cluster`).",
        "- Samples every 10 s from Prometheus (30 s rate windows) and the HPA.",
        "",
        "## Summary",
        "",
        f"- k6: `{k6_summary}`",
        f"- First scale-up decision: "
        f"{fmt(first_up and first_up['t_s'])} s after the load started "
        f"(CPU {fmt(first_up and first_up['cpu_util_pct'])}%).",
        f"- Peak: {peak['desired_replicas']} desired replicas at {peak['t_s']} s; "
        f"at most {max_ready} ready at once.",
        f"- Load ended at {fmt(load_ended_at)} s; the last sample at "
        f"{rows[-1]['t_s']} s had {rows[-1]['desired_replicas']} desired and "
        f"{rows[-1]['ready_replicas']} ready replicas.",
        f"- P95 latency across samples: {min(p95_values, default=0):.1f} to "
        f"{max(p95_values, default=0):.1f} ms.",
        f"- Error rate across samples: at most {max(error_values, default=0):.2f}%.",
        "",
        "## Timeline",
        "",
        "| t (s) | rps | P95 (ms) | errors (%) | CPU cores | CPU util (%) | desired | ready |",
        "| ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for row in rows:
        lines.append(
            f"| {row['t_s']} | {fmt(row['rps'])} | {fmt(row['p95_ms'])} | "
            f"{fmt(row['error_pct'])} | {fmt(row['cpu_cores'])} | "
            f"{fmt(row['cpu_util_pct'])} | {fmt(row['desired_replicas'])} | "
            f"{fmt(row['ready_replicas'])} |"
        )
    output.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"Wrote {output} and {csv_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
