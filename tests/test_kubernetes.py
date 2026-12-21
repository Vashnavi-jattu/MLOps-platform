"""Kubernetes adapter logic with kubectl replaced by canned responses (MF-052)."""

import json

import pytest

from mlops_platform.deployments import DeploymentError, DeploymentSpec
from mlops_platform.kubernetes import (
    KubernetesBackend,
    KubernetesSettings,
    _is_registry_reference,
)

DIGEST = "sha256:" + "cd" * 32
REGISTRY_IMAGE = f"ghcr.io/acme/mlops-serving@{DIGEST}"


class FakeKubectl:
    """Records kubectl calls and answers from a dict of canned objects."""

    def __init__(self, objects=None, services=None):
        self.calls = []
        self.applied = None
        self.objects = objects or {}
        self.services = services or []

    def __call__(self, *args, stdin=None):
        self.calls.append(args)
        if args[0] == "apply":
            self.applied = json.loads(stdin)
            return ""
        if args[:2] == ("get", "services"):
            return json.dumps({"items": self.services})
        if args[:2] == ("get", "pods"):
            return json.dumps({"items": self.objects.get("pods", [])})
        if args[0] == "get":
            key = f"{args[1]}/{args[2]}"
            if key not in self.objects:
                raise DeploymentError("not found")
            return json.dumps(self.objects[key])
        return ""


@pytest.fixture
def backend(monkeypatch):
    kube = KubernetesBackend(KubernetesSettings(kind_cluster=""))
    fake = FakeKubectl()
    monkeypatch.setattr(kube, "_kubectl", fake)
    return kube, fake


def deployment(replicas=2, ready=2, updated=2, available=2, conditions=(), digest=None):
    annotations = {"mlops.platform/image-digest": digest} if digest else {}
    return {
        "metadata": {"generation": 3, "annotations": annotations},
        "spec": {"replicas": replicas},
        "status": {
            "observedGeneration": 3,
            "replicas": replicas,
            "readyReplicas": ready,
            "updatedReplicas": updated,
            "availableReplicas": available,
            "conditions": list(conditions),
        },
    }


def pod(waiting=None, image_id=f"ghcr.io/acme/mlops-serving@{DIGEST}", ready=True):
    state = {"waiting": waiting} if waiting else {"running": {}}
    return {
        "metadata": {"name": "mlops-abc-1"},
        "status": {
            "containerStatuses": [{"state": state, "imageID": image_id, "ready": ready}]
        },
    }


def test_registry_detection():
    assert _is_registry_reference(REGISTRY_IMAGE)
    assert _is_registry_reference("localhost/mlops-serving:1")
    assert not _is_registry_reference("mlops-serving:1.0.0")
    assert not _is_registry_reference("mlops-serving@" + DIGEST)


def test_start_applies_pinned_deployment_and_service(backend):
    kube, fake = backend
    fake.services = [{"spec": {"ports": [{"nodePort": 30100}]}}]

    started = kube.start(DeploymentSpec("abc123", "churn", "4", 0, REGISTRY_IMAGE))

    assert started.container_name == "mlops-abc123"
    assert started.endpoint == "http://127.0.0.1:8101"  # 30100 is taken
    deploy, service = fake.applied["items"]
    container = deploy["spec"]["template"]["spec"]["containers"][0]
    assert container["image"] == REGISTRY_IMAGE
    env = {e["name"]: e["value"] for e in container["env"]}
    assert (env["MLOPS_MODEL_NAME"], env["MLOPS_MODEL_VERSION"]) == ("churn", "4")
    assert deploy["metadata"]["annotations"]["mlops.platform/image-digest"] == DIGEST
    assert container["securityContext"]["readOnlyRootFilesystem"] is True
    assert {"startupProbe", "readinessProbe", "livenessProbe"} <= set(container)
    assert service["spec"]["ports"][0]["nodePort"] == 30101


def test_all_ports_in_use_is_reported(backend):
    kube, fake = backend
    fake.services = [
        {"spec": {"ports": [{"nodePort": p}]}} for p in range(30100, 30110)
    ]
    with pytest.raises(DeploymentError, match="ports"):
        kube.start(DeploymentSpec("abc", "churn", "1", 0, REGISTRY_IMAGE))


def test_rollout_complete(backend):
    kube, fake = backend
    fake.objects = {"deployment/mlops-abc": deployment(digest=DIGEST), "pods": [pod()]}
    status = kube.rollout_status("mlops-abc")
    assert (status.state, status.detail) == (
        "complete",
        "Rolled out: 2/2 ready, 2 updated.",
    )


def test_rollout_progressing(backend):
    kube, fake = backend
    fake.objects = {"deployment/mlops-abc": deployment(ready=1, updated=1, available=1)}
    assert kube.rollout_status("mlops-abc").state == "progressing"


@pytest.mark.parametrize("reason", ["ImagePullBackOff", "CrashLoopBackOff"])
def test_rollout_failure_reasons_are_reported(backend, reason):
    kube, fake = backend
    fake.objects = {
        "deployment/mlops-abc": deployment(ready=0, available=0),
        "pods": [pod(waiting={"reason": reason, "message": "details"})],
    }
    status = kube.rollout_status("mlops-abc")
    assert status.state == "failed"
    assert status.detail.startswith(f"{reason}: details")


def test_progress_deadline_is_a_failure(backend):
    kube, fake = backend
    stalled = deployment(
        ready=1,
        conditions=[
            {
                "type": "Progressing",
                "reason": "ProgressDeadlineExceeded",
                "message": "ReplicaSet has timed out progressing.",
            }
        ],
    )
    fake.objects = {"deployment/mlops-abc": stalled}
    assert "ProgressDeadlineExceeded" in kube.rollout_status("mlops-abc").detail


def test_wrong_image_digest_is_a_failure(backend):
    kube, fake = backend
    fake.objects = {
        "deployment/mlops-abc": deployment(digest=DIGEST),
        "pods": [pod(image_id="ghcr.io/acme/mlops-serving@sha256:" + "ee" * 32)],
    }
    status = kube.rollout_status("mlops-abc")
    assert status.state == "failed" and "not the pinned" in status.detail


def test_missing_deployment_is_not_running(backend):
    kube, _ = backend
    assert kube.is_running("mlops-gone") is False


def test_in_cluster_mode_uses_service_urls_and_no_context(monkeypatch):
    kube = KubernetesBackend(
        KubernetesSettings(context="", kind_cluster="", endpoint_mode="service")
    )
    fake = FakeKubectl()
    monkeypatch.setattr(kube, "_kubectl", fake)
    started = kube.start(DeploymentSpec("abc", "churn", "1", 0, REGISTRY_IMAGE))
    assert started.endpoint == "http://mlops-abc.mlops.svc.cluster.local"
    assert kube.settings.kubectl_base() == ["kubectl", "-n", "mlops"]
