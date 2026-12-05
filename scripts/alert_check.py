"""Trigger each inference alert under controlled conditions (MF-059).

Usage: python scripts/alert_check.py [--context kind-mlops]

Requires `make k8s-deploy` and `make monitoring-up`, and the serving image
built from this commit (it has the test-only fault injection). Runs three
one-pod scenario Deployments in parallel, copied from mlops-inference with
their own labels so the real Service never routes to them:

  errors       MLOPS_FAULT_ERROR_RATE=0.5   -> InferenceHighErrorRate
  latency      MLOPS_FAULT_DELAY_SECONDS=0.8 -> InferenceHighLatencyP95
  unavailable  model version 999999 (never ready) -> InferencePodsUnavailable

It sends prediction traffic to the first two through `kubectl
port-forward`, waits until each alert is firing in Prometheus and has
reached Alertmanager, checks that the healthy mlops-inference Deployment
fires nothing, and deletes the scenarios.
"""

import argparse
import copy
import json
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from typing import Any

NAMESPACE = "mlops"
PROMETHEUS = "http://127.0.0.1:9090"
SAMPLE = {
    "Call Failure": 8, "Complains": 0, "Subscription Length": 38, "Charge Amount": 0,
    "Seconds of Use": 4370, "Frequency of use": 71, "Frequency of SMS": 5,
    "Distinct Called Numbers": 17, "Age Group": 3, "Tariff Plan": 1, "Status": 1,
    "Age": 30, "Customer Value": 197.64,
}  # fmt: skip
SCENARIOS = {
    "alert-errors": ([{"name": "MLOPS_FAULT_ERROR_RATE", "value": "0.5"}], "InferenceHighErrorRate", 18201),
    "alert-latency": ([{"name": "MLOPS_FAULT_DELAY_SECONDS", "value": "0.8"}], "InferenceHighLatencyP95", 18202),
    "alert-unavailable": ([{"name": "MLOPS_MODEL_VERSION", "value": "999999"}], "InferencePodsUnavailable", None),
}  # fmt: skip


def kubectl(context: str, *args: str, stdin: str | None = None) -> str:
    completed = subprocess.run(
        ["kubectl", "--context", context, "-n", NAMESPACE, *args],
        input=stdin, capture_output=True, text=True, timeout=120, check=True,
    )  # fmt: skip
    return completed.stdout


def create_scenario(context: str, name: str, env: list[dict[str, str]]) -> None:
    base = json.loads(
        kubectl(context, "get", "deployment", "mlops-inference", "-o", "json")
    )
    spec = copy.deepcopy(base["spec"])
    spec["replicas"] = 1
    labels = {
        "app.kubernetes.io/name": name,
        "app.kubernetes.io/component": "inference",
    }
    spec["selector"] = {"matchLabels": {"app.kubernetes.io/name": name}}
    spec["template"]["metadata"]["labels"] = labels
    spec["template"]["spec"]["containers"][0]["env"] = [
        *spec["template"]["spec"]["containers"][0].get("env", []),
        *env,
    ]
    manifest = {
        "apiVersion": "apps/v1",
        "kind": "Deployment",
        "metadata": {"name": name, "namespace": NAMESPACE, "labels": labels},
        "spec": spec,
    }
    kubectl(context, "apply", "-f", "-", stdin=json.dumps(manifest))


def send_traffic(port: int, stop: threading.Event) -> None:
    body = json.dumps({"instances": [SAMPLE]}).encode()
    while not stop.is_set():
        request = urllib.request.Request(
            f"http://127.0.0.1:{port}/predict",
            data=body,
            headers={"Content-Type": "application/json"},
        )
        try:
            urllib.request.urlopen(request, timeout=5).read()
        except (urllib.error.URLError, OSError):
            pass
        time.sleep(0.1)


def get_json(url: str) -> Any:
    with urllib.request.urlopen(url, timeout=5) as response:
        return json.loads(response.read())


def firing(alert: str, app: str | None = None, deployment: str | None = None) -> bool:
    for item in get_json(f"{PROMETHEUS}/api/v1/alerts")["data"]["alerts"]:
        labels = item["labels"]
        if labels.get("alertname") != alert or item["state"] != "firing":
            continue
        if app and labels.get("app") != app:
            continue
        if deployment and labels.get("deployment") != deployment:
            continue
        return True
    return False


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--context", default="kind-mlops")
    parser.add_argument("--timeout", type=float, default=300)
    args = parser.parse_args(argv[1:])
    ctx = args.context
    forwards: list[subprocess.Popen[str]] = []
    stop = threading.Event()
    results: list[tuple[str, bool, str]] = []
    try:
        for name, (env, _, _) in SCENARIOS.items():
            create_scenario(ctx, name, env)
        for name, (_, _, port) in SCENARIOS.items():
            if port is None:
                continue
            kubectl(ctx, "rollout", "status", f"deployment/{name}", "--timeout=180s")
            forwards.append(
                subprocess.Popen(
                    [
                        "kubectl",
                        "--context",
                        ctx,
                        "-n",
                        NAMESPACE,
                        "port-forward",
                        f"deployment/{name}",
                        f"{port}:8080",
                    ],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    text=True,
                )  # fmt: skip
            )
        time.sleep(3)
        for _, _, port in SCENARIOS.values():
            if port is not None:
                threading.Thread(
                    target=send_traffic, args=(port, stop), daemon=True
                ).start()

        started = time.monotonic()
        pending = dict(SCENARIOS)
        while pending and time.monotonic() - started < args.timeout:
            for name, (_, alert, port) in list(pending.items()):
                fired = (
                    firing(alert, app=name)
                    if port is not None
                    else firing(alert, deployment=name)
                )
                if fired:
                    elapsed = round(time.monotonic() - started)
                    results.append(
                        (f"{alert} ({name})", True, f"firing after {elapsed} s")
                    )
                    del pending[name]
            time.sleep(5)
        for name, (_, alert, _) in pending.items():
            results.append((f"{alert} ({name})", False, "did not fire in time"))

        # Alertmanager received them (queried through the Prometheus pod).
        alertmanager = json.loads(
            subprocess.run(
                [
                    "kubectl",
                    "--context",
                    ctx,
                    "-n",
                    "monitoring",
                    "exec",
                    "deploy/prometheus",
                    "--",
                    "wget",
                    "-qO-",
                    "http://alertmanager.monitoring.svc:9093/api/v2/alerts",
                ],
                capture_output=True,
                text=True,
                check=True,
                timeout=30,
            ).stdout  # fmt: skip
        )
        received = {a["labels"]["alertname"] for a in alertmanager}
        expected = {alert for _, alert, _ in SCENARIOS.values()}
        results.append(
            (
                "alerts reached Alertmanager",
                expected <= received,
                ", ".join(sorted(received & expected)) or "none",
            )
        )
        quiet = not any(
            firing(alert, app="mlops-inference")
            or firing(alert, deployment="mlops-inference")
            for alert in expected
        )
        results.append(("healthy deployment fires nothing", quiet, "mlops-inference"))
    finally:
        stop.set()
        for process in forwards:
            process.terminate()
        for name in SCENARIOS:
            subprocess.run(
                ["kubectl", "--context", ctx, "-n", NAMESPACE, "delete", "deployment", name,
                 "--wait=false"],
                capture_output=True, check=False,
            )  # fmt: skip

    for scenario, passed, detail in results:
        print(f"{'PASS' if passed else 'FAIL'}  {scenario}: {detail}")
    return 0 if results and all(passed for _, passed, _ in results) else 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
