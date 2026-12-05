"""Pod recovery and failed-rollout detection on Kubernetes (MF-053).

Usage: python scripts/k8s_recovery_check.py MODEL VERSION [--context kind-mlops]

Creates a two-replica deployment through the MLOPS Kubernetes adapter, then:

1. recovery   Deletes one pod while sending predictions. Kubernetes replaces
              it, the Service keeps answering, and both replicas are ready
              again.
2. bad image  Rolls out an image that cannot be pulled. The adapter reports
              the failure (ImagePullBackOff), the old pods keep serving
              (maxUnavailable: 0), and a rollback restores the rollout.
3. bad model  Rolls out a model version that does not exist. New pods never
              become ready, the adapter reports ProgressDeadlineExceeded, the
              old pods keep serving, and a rollback restores the rollout.

Predictions must succeed after every recovery. The deployment is deleted
at the end.
"""

import argparse
import json
import sys
import threading
import time
import urllib.error
import urllib.request
from uuid import uuid4

from mlops_platform.deployments import DeploymentSpec
from mlops_platform.kubernetes import KubernetesBackend, KubernetesSettings

SAMPLE = {
    "Call Failure": 8, "Complains": 0, "Subscription Length": 38, "Charge Amount": 0,
    "Seconds of Use": 4370, "Frequency of use": 71, "Frequency of SMS": 5,
    "Distinct Called Numbers": 17, "Age Group": 3, "Tariff Plan": 1, "Status": 1,
    "Age": 30, "Customer Value": 197.64,
}  # fmt: skip


def predict(endpoint: str) -> bool:
    request = urllib.request.Request(
        f"{endpoint}/predict",
        data=json.dumps({"instances": [SAMPLE]}).encode(),
        headers={"Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(request, timeout=5) as response:
            return response.status == 200
    except (urllib.error.URLError, OSError):
        return False


class TrafficProbe:
    """Sends a prediction every 0.2 s in the background and counts results."""

    def __init__(self, endpoint: str) -> None:
        self.endpoint = endpoint
        self.ok = 0
        self.failed = 0
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, daemon=True)

    def _run(self) -> None:
        while not self._stop.is_set():
            if predict(self.endpoint):
                self.ok += 1
            else:
                self.failed += 1
            time.sleep(0.2)

    def __enter__(self) -> "TrafficProbe":
        self._thread.start()
        return self

    def __exit__(self, *_: object) -> None:
        self._stop.set()
        self._thread.join()


def wait_for_state(
    kube: KubernetesBackend, name: str, states: set[str], timeout: float
) -> str:
    deadline = time.monotonic() + timeout
    status = kube.rollout_status(name)
    while status.state not in states and time.monotonic() < deadline:
        time.sleep(3)
        status = kube.rollout_status(name)
    return f"{status.state}: {status.detail}"


def kubectl(kube: KubernetesBackend, *args: str) -> str:
    return kube._kubectl(*args)


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("model")
    parser.add_argument("version")
    parser.add_argument("--context", default="kind-mlops")
    args = parser.parse_args(argv[1:])
    settings = KubernetesSettings(context=args.context, progress_deadline_seconds=30)
    kube = KubernetesBackend(settings)
    started = kube.start(
        DeploymentSpec(f"recovery-{uuid4().hex[:6]}", args.model, args.version, 0)
    )
    name, endpoint = started.container_name, started.endpoint
    results: list[tuple[str, bool, str]] = []
    try:
        state = wait_for_state(kube, name, {"complete", "failed"}, 240)
        ready = state.startswith("complete") and predict(endpoint)
        results.append(("initial rollout", ready, state))
        if not ready:
            raise RuntimeError("initial rollout failed")

        # 1. Recovery after losing a pod.
        pods = json.loads(
            kubectl(
                kube,
                "get",
                "pods",
                "-l",
                f"app.kubernetes.io/instance={name}",
                "-o",
                "json",
            )
        )["items"]
        victim = pods[0]["metadata"]["name"]
        with TrafficProbe(endpoint) as traffic:
            kubectl(kube, "delete", "pod", victim, "--wait=false")
            time.sleep(3)
            state = wait_for_state(kube, name, {"complete"}, 180)
            time.sleep(2)
        replaced = victim not in kubectl(
            kube,
            "get",
            "pods",
            "-l",
            f"app.kubernetes.io/instance={name}",
            "-o",
            "name",
        )
        ok = (
            state.startswith("complete")
            and replaced
            and traffic.ok > 0
            and predict(endpoint)
        )
        results.append(
            (
                "pod recovery",
                ok,
                f"{state}; during: {traffic.ok} ok, {traffic.failed} failed",
            )
        )

        # 2 and 3. Failed rollouts are detected, old pods keep serving, undo works.
        for label, patch in [
            (
                "bad image rollout",
                {"image": "ghcr.io/mlops-example/does-not-exist:missing"},
            ),
            (
                "bad model rollout",
                {"env": [{"name": "MLOPS_MODEL_VERSION", "value": "999999"}]},
            ),
        ]:
            container_patch = {"name": "inference", **patch}
            body = {"spec": {"template": {"spec": {"containers": [container_patch]}}}}
            with TrafficProbe(endpoint) as traffic:
                kubectl(
                    kube,
                    "patch",
                    "deployment",
                    name,
                    "--type",
                    "strategic",
                    "-p",
                    json.dumps(body),
                )
                time.sleep(5)
                failure = wait_for_state(kube, name, {"failed"}, 150)
                serving_during = predict(endpoint)
                kube.rollback(name)
                time.sleep(3)
                recovered = wait_for_state(kube, name, {"complete"}, 180)
            ok = (
                failure.startswith("failed")
                and serving_during
                and recovered.startswith("complete")
                and predict(endpoint)
            )
            results.append(
                (
                    label,
                    ok,
                    f"detected [{failure}]; old pods served={serving_during}; "
                    f"after undo [{recovered}]; traffic {traffic.ok} ok, {traffic.failed} failed",
                )
            )
    except RuntimeError:
        pass
    finally:
        kube.stop(name)

    for scenario, passed, detail in results:
        print(f"{'PASS' if passed else 'FAIL'}  {scenario}: {detail}")
    return 0 if results and all(passed for _, passed, _ in results) else 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
