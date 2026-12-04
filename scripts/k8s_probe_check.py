"""Demonstrate the inference health probes under controlled failures (MF-050).

Usage: python scripts/k8s_probe_check.py [--context kind-mlops]

Requires `make k8s-deploy` first. Each scenario runs as a separate one-pod
Deployment copied from mlops-inference but with its own labels, so the real
Service never routes to it, and it is deleted afterwards.

Scenarios and the behaviour they must show:

1. healthy        The real Deployment's pods are Ready and the Service has
                  endpoints.
2. readiness      A pod pinned to a model version that does not exist starts
                  (/health is fine) but never becomes Ready (/ready is 503),
                  and is not restarted: it would receive no traffic.
3. liveness       A pod whose liveness check fails (probe path answers 404)
                  is restarted by the kubelet.
4. startup        A container that never starts listening fails its startup
                  probe and is restarted before liveness/readiness run.
"""

import argparse
import copy
import json
import subprocess
import sys
import time
from collections.abc import Callable
from typing import Any

NAMESPACE = "mlops"
BASE = "mlops-inference"


class Kube:
    def __init__(self, context: str) -> None:
        self.context = context

    def run(self, *args: str, stdin: str | None = None) -> str:
        completed = subprocess.run(
            ["kubectl", "--context", self.context, "-n", NAMESPACE, *args],
            input=stdin,
            capture_output=True,
            text=True,
            timeout=120,
            check=False,
        )
        if completed.returncode != 0:
            raise RuntimeError(completed.stderr.strip() or completed.stdout.strip())
        return completed.stdout

    def json(self, *args: str) -> Any:
        return json.loads(self.run(*args, "-o", "json"))

    def pods(self, app: str) -> list[dict[str, Any]]:
        items: list[dict[str, Any]] = self.json(
            "get", "pods", "-l", f"app.kubernetes.io/name={app}"
        )["items"]
        return [p for p in items if not p["metadata"].get("deletionTimestamp")]


def ready(pod: dict[str, Any]) -> bool:
    conditions = pod.get("status", {}).get("conditions", [])
    return any(c["type"] == "Ready" and c["status"] == "True" for c in conditions)


def restarts(pod: dict[str, Any]) -> int:
    statuses = pod.get("status", {}).get("containerStatuses", [])
    return sum(int(s.get("restartCount", 0)) for s in statuses)


def running(pod: dict[str, Any]) -> bool:
    statuses = pod.get("status", {}).get("containerStatuses", [])
    return bool(statuses) and "running" in statuses[0].get("state", {})


def wait_for(check: Callable[[], bool], timeout: float, interval: float = 3) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if check():
            return True
        time.sleep(interval)
    return False


def scenario_deployment(
    kube: Kube, name: str, change: Callable[[dict[str, Any]], None]
) -> None:
    """Create a one-pod copy of the inference Deployment with its own labels."""
    base = kube.json("get", "deployment", BASE)
    spec = copy.deepcopy(base["spec"])
    spec["replicas"] = 1
    spec["selector"] = {"matchLabels": {"app.kubernetes.io/name": name}}
    spec["template"]["metadata"] = {"labels": {"app.kubernetes.io/name": name}}
    container = spec["template"]["spec"]["containers"][0]
    change(container)
    manifest = {
        "apiVersion": "apps/v1",
        "kind": "Deployment",
        "metadata": {"name": name, "namespace": NAMESPACE},
        "spec": spec,
    }
    kube.run("apply", "-f", "-", stdin=json.dumps(manifest))


def delete(kube: Kube, name: str) -> None:
    try:
        kube.run("delete", "deployment", name, "--wait=false")
    except RuntimeError:
        pass


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--context", default="kind-mlops")
    args = parser.parse_args(argv[1:])
    kube = Kube(args.context)
    results: list[tuple[str, bool, str]] = []

    # 1. Healthy baseline.
    pods = kube.pods(BASE)
    slices = json.loads(
        subprocess.run(
            [
                "kubectl",
                "--context",
                args.context,
                "-n",
                NAMESPACE,
                "get",
                "endpointslices",
                "-l",
                f"kubernetes.io/service-name={BASE}",
                "-o",
                "json",
            ],
            capture_output=True,
            text=True,
            check=True,
        ).stdout
    )["items"]
    ready_endpoints = sum(
        1
        for s in slices
        for e in s.get("endpoints") or []
        if e.get("conditions", {}).get("ready")
    )
    ok = bool(pods) and all(ready(p) for p in pods) and ready_endpoints == len(pods)
    results.append(
        ("healthy", ok, f"{len(pods)} pods ready, {ready_endpoints} endpoints")
    )

    # 2. Readiness: unknown model version.
    name = "probe-readiness"

    def missing_model(container: dict[str, Any]) -> None:
        container["env"] = [{"name": "MLOPS_MODEL_VERSION", "value": "999999"}]

    scenario_deployment(kube, name, missing_model)
    try:
        wait_for(lambda: any(running(p) for p in kube.pods(name)), 120)
        time.sleep(30)  # several readiness periods
        pods = kube.pods(name)
        ok = (
            bool(pods)
            and running(pods[0])
            and not ready(pods[0])
            and restarts(pods[0]) == 0
        )
        detail = (
            f"running={running(pods[0])} ready={ready(pods[0])} restarts={restarts(pods[0])}"
            if pods
            else "no pod"
        )
        results.append(("readiness", ok, detail))
    finally:
        delete(kube, name)

    # 3. Liveness: the probe path answers 404.
    name = "probe-liveness"

    def broken_liveness(container: dict[str, Any]) -> None:
        container["livenessProbe"]["httpGet"]["path"] = "/missing-endpoint"
        container["livenessProbe"]["periodSeconds"] = 3
        container["livenessProbe"]["failureThreshold"] = 2

    scenario_deployment(kube, name, broken_liveness)
    try:
        ok = wait_for(lambda: any(restarts(p) >= 1 for p in kube.pods(name)), 180)
        pods = kube.pods(name)
        results.append(
            ("liveness", ok, f"restarts={restarts(pods[0]) if pods else 'n/a'}")
        )
    finally:
        delete(kube, name)

    # 4. Startup: the process never listens.
    name = "probe-startup"

    def never_starts(container: dict[str, Any]) -> None:
        container["command"] = ["sleep", "3600"]
        container.pop("args", None)
        container["startupProbe"]["failureThreshold"] = 5

    scenario_deployment(kube, name, never_starts)
    try:
        ok = wait_for(lambda: any(restarts(p) >= 1 for p in kube.pods(name)), 180)
        pods = kube.pods(name)
        detail = (
            f"restarts={restarts(pods[0])} ready={ready(pods[0])}" if pods else "no pod"
        )
        ok = ok and bool(pods) and not ready(pods[0])
        results.append(("startup", ok, detail))
    finally:
        delete(kube, name)

    for scenario, passed, detail in results:
        print(f"{'PASS' if passed else 'FAIL'}  {scenario}: {detail}")
    return 0 if all(passed for _, passed, _ in results) else 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
