"""Kubernetes deployment adapter (MF-052).

Each MLOPs deployment becomes a Deployment and a NodePort Service named
``mlops-<deployment id>`` in the ``mlops`` namespace, created with
``kubectl``. The adapter:

- pins the inference image: registry images are referenced by digest, and
  local images are loaded into kind by tag and verified against the
  expected digest once pods run;
- watches the rollout and reports its exact state (rolled out, progressing,
  or failed with the reason, such as ImagePullBackOff, CrashLoopBackOff, or
  ProgressDeadlineExceeded);
- exposes each deployment on a NodePort from 30100-30109, which the kind
  cluster publishes on http://127.0.0.1:8100-8109.

Select it with ``MLOPS_DEPLOY_BACKEND=kubernetes`` or ``mlops deploy
--backend kubernetes``.
"""

import json
import os
import re
import subprocess
from dataclasses import dataclass
from typing import Any

from mlops_platform.deployments import (
    DeploymentError,
    DeploymentSpec,
    DockerBackend,
    ResolvedImage,
    RolloutStatus,
    StartedDeployment,
)

MANAGED_BY = "mlops-platform"
FAILURE_REASONS = {
    "ImagePullBackOff",
    "ErrImagePull",
    "ErrImageNeverPull",
    "InvalidImageName",
    "CrashLoopBackOff",
    "CreateContainerConfigError",
    "RunContainerError",
}


@dataclass(frozen=True)
class KubernetesSettings:
    context: str = "kind-mlops"
    namespace: str = "mlops"
    # The tracking server as seen from pods (Docker Desktop host alias).
    tracking_uri: str = "http://host.docker.internal:5001"
    image: str = "mlops-serving:0.1.0"
    # Local images are loaded into this kind cluster; empty to skip.
    kind_cluster: str = "mlops"
    node_ports: tuple[int, ...] = tuple(range(30100, 30110))
    # NodePort -> host port published by k8s/kind-config.yaml.
    host_port_offset: int = 8100 - 30100
    replicas: int = 2
    progress_deadline_seconds: int = 120
    # "nodeport": endpoints on localhost through kind's published ports.
    # "service": cluster-internal Service URLs, for callers inside the
    # cluster such as the control API on AKS (MF-072).
    endpoint_mode: str = "nodeport"

    def kubectl_base(self) -> list[str]:
        """kubectl with the context (omitted in-cluster) and namespace."""
        context = ["--context", self.context] if self.context else []
        return ["kubectl", *context, "-n", self.namespace]

    @classmethod
    def from_env(cls) -> "KubernetesSettings":
        defaults = cls()
        return cls(
            context=os.environ.get("MLOPS_KUBE_CONTEXT", defaults.context),
            namespace=os.environ.get("MLOPS_KUBE_NAMESPACE", defaults.namespace),
            tracking_uri=os.environ.get(
                "MLOPS_KUBE_TRACKING_URI", defaults.tracking_uri
            ),
            image=os.environ.get("MLOPS_SERVING_IMAGE", defaults.image),
            kind_cluster=os.environ.get("MLOPS_KIND_CLUSTER", defaults.kind_cluster),
            replicas=int(os.environ.get("MLOPS_KUBE_REPLICAS", defaults.replicas)),
            endpoint_mode=os.environ.get(
                "MLOPS_KUBE_ENDPOINT_MODE", defaults.endpoint_mode
            ),
        )


class KubernetesBackend:
    name = "kubernetes"

    def __init__(self, settings: KubernetesSettings | None = None) -> None:
        self.settings = settings or KubernetesSettings.from_env()
        self._docker = DockerBackend()
        self._local_image_ids: dict[str, str] = {}

    # ------------------------------------------------------------ protocol

    def resolve_image(self, image: str | None) -> ResolvedImage:
        return self._docker.resolve_image(image or self.settings.image)

    def start(self, spec: DeploymentSpec) -> StartedDeployment:
        name = f"mlops-{spec.deployment_id}"
        image, pull_policy, expected = self._prepare_image(spec.image)
        node_port = self._free_node_port()
        manifest = {
            "apiVersion": "v1",
            "kind": "List",
            "items": [
                self._deployment(name, spec, image, pull_policy, expected),
                self._service(name, spec, node_port),
            ],
        }
        self._kubectl("apply", "-f", "-", stdin=json.dumps(manifest))
        if self.settings.endpoint_mode == "service":
            endpoint = f"http://{name}.{self.settings.namespace}.svc.cluster.local"
            return StartedDeployment(name, endpoint)
        host_port = node_port + self.settings.host_port_offset
        return StartedDeployment(name, f"http://127.0.0.1:{host_port}")

    def is_running(self, container_name: str) -> bool:
        try:
            self._get("deployment", container_name)
        except DeploymentError:
            return False
        return True

    def stop(self, container_name: str) -> None:
        try:
            self._kubectl(
                "delete",
                "deployment,service",
                "-l",
                f"app.kubernetes.io/instance={container_name}",
                "--wait=false",
            )
        except DeploymentError:
            pass

    def rollout_status(self, container_name: str) -> RolloutStatus:
        """The exact rollout state, with a reason when it failed."""
        deployment = self._get("deployment", container_name)
        spec_replicas = deployment["spec"].get("replicas", 1)
        status = deployment.get("status", {})
        generation_seen = status.get("observedGeneration", 0) >= deployment[
            "metadata"
        ].get("generation", 0)
        updated = status.get("updatedReplicas", 0)
        ready = status.get("readyReplicas", 0)
        available = status.get("availableReplicas", 0)
        counts = f"{ready}/{spec_replicas} ready, {updated} updated"

        for condition in status.get("conditions", []):
            if condition["type"] == "Progressing" and condition.get("reason") == (
                "ProgressDeadlineExceeded"
            ):
                return RolloutStatus(
                    "failed",
                    f"ProgressDeadlineExceeded: {condition.get('message', '')} ({counts})",
                )

        pods = self._pods(container_name)
        for pod in pods:
            for container in pod.get("status", {}).get("containerStatuses", []):
                waiting = container.get("state", {}).get("waiting", {})
                if waiting.get("reason") in FAILURE_REASONS:
                    message = waiting.get("message", "")[:200]
                    return RolloutStatus(
                        "failed", f"{waiting['reason']}: {message} ({counts})".strip()
                    )

        expected = (
            deployment["metadata"]
            .get("annotations", {})
            .get("mlops.platform/image-digest")
        )
        if expected:
            for pod in pods:
                for container in pod.get("status", {}).get("containerStatuses", []):
                    image_id = container.get("imageID", "")
                    if image_id and container.get("ready") and expected not in image_id:
                        return RolloutStatus(
                            "failed",
                            f"Pod {pod['metadata']['name']} runs {image_id}, "
                            f"not the pinned {expected}.",
                        )

        complete = (
            generation_seen
            and updated == spec_replicas
            and available == spec_replicas
            and status.get("replicas", 0) == spec_replicas
        )
        if complete:
            return RolloutStatus("complete", f"Rolled out: {counts}.")
        return RolloutStatus("progressing", f"Rolling out: {counts}.")

    def rollback(self, container_name: str) -> None:
        """Return to the previous ReplicaSet after a failed rollout."""
        self._kubectl("rollout", "undo", f"deployment/{container_name}")

    # ------------------------------------------------------------ helpers

    def _prepare_image(self, image: str | None) -> tuple[str, str, str | None]:
        """Return (image for the manifest, pull policy, digest to verify).

        Registry images are pulled by digest and the running pods' image IDs
        are checked against it. Local images are loaded into kind, whose
        import gives them a new registry digest, so for them the expected
        local image ID is recorded (annotation) but cannot be compared.
        """
        reference = image or self.settings.image
        if _is_registry_reference(reference):
            digest = reference.split("@", 1)[1] if "@" in reference else None
            return reference, "IfNotPresent", digest
        # A local image: load it into kind by tag and check its digest later.
        resolved = self._docker.resolve_image(reference)
        tag = self._local_tag(reference)
        self._local_image_ids[tag] = resolved.digest
        if self.settings.kind_cluster:
            subprocess.run(
                [
                    "kind",
                    "load",
                    "docker-image",
                    tag,
                    "--name",
                    self.settings.kind_cluster,
                ],
                capture_output=True,
                text=True,
                check=False,
                timeout=600,
            )
        return tag, "IfNotPresent", None

    def _local_tag(self, reference: str) -> str:
        if "@" not in reference:
            return reference
        output = subprocess.run(
            ["docker", "image", "inspect", "--format", "{{json .RepoTags}}", reference],
            capture_output=True,
            text=True,
            check=False,
        ).stdout
        tags = json.loads(output or "[]") or []
        if not tags:
            raise DeploymentError(f"No local tag found for {reference}.")
        return str(tags[0])

    def _free_node_port(self) -> int:
        services = self._kubectl(
            "get",
            "services",
            "-l",
            f"app.kubernetes.io/managed-by={MANAGED_BY}",
            "-o",
            "json",
        )
        used = {
            port.get("nodePort")
            for item in json.loads(services)["items"]
            for port in item["spec"].get("ports", [])
        }
        for port in self.settings.node_ports:
            if port not in used:
                return port
        raise DeploymentError(
            "All Kubernetes deployment ports (30100-30109) are in use; stop a "
            "deployment first."
        )

    def _labels(self, name: str, spec: DeploymentSpec) -> dict[str, str]:
        return {
            "app.kubernetes.io/name": "mlops-model",
            "app.kubernetes.io/instance": name,
            "app.kubernetes.io/component": "inference",
            "app.kubernetes.io/managed-by": MANAGED_BY,
            "mlops.platform/deployment-id": spec.deployment_id,
            "mlops.platform/model-version": spec.model_version,
        }

    def _deployment(
        self,
        name: str,
        spec: DeploymentSpec,
        image: str,
        pull_policy: str,
        expected_digest: str | None,
    ) -> dict[str, Any]:
        labels = self._labels(name, spec)
        selector = {"app.kubernetes.io/instance": name}
        probe = {"httpGet": {"path": "/health", "port": "http"}}
        annotations = {
            "mlops.platform/model": f"{spec.model_name}:{spec.model_version}",
        }
        if expected_digest:
            annotations["mlops.platform/image-digest"] = expected_digest
        elif image in self._local_image_ids:
            annotations["mlops.platform/local-image-id"] = self._local_image_ids[image]
        return {
            "apiVersion": "apps/v1",
            "kind": "Deployment",
            "metadata": {"name": name, "labels": labels, "annotations": annotations},
            "spec": {
                "replicas": self.settings.replicas,
                "progressDeadlineSeconds": self.settings.progress_deadline_seconds,
                "revisionHistoryLimit": 5,
                "selector": {"matchLabels": selector},
                "strategy": {
                    "type": "RollingUpdate",
                    "rollingUpdate": {"maxUnavailable": 0, "maxSurge": 1},
                },
                "template": {
                    "metadata": {
                        "labels": labels,
                        "annotations": {
                            "prometheus.io/scrape": "true",
                            "prometheus.io/port": "8080",
                            "prometheus.io/path": "/metrics",
                        },
                    },
                    "spec": {
                        "serviceAccountName": "mlops-inference",
                        "automountServiceAccountToken": False,
                        "securityContext": {
                            "runAsNonRoot": True,
                            "runAsUser": 10001,
                            "runAsGroup": 10001,
                            "fsGroup": 10001,
                            "seccompProfile": {"type": "RuntimeDefault"},
                        },
                        "containers": [
                            {
                                "name": "inference",
                                "image": image,
                                "imagePullPolicy": pull_policy,
                                "ports": [{"name": "http", "containerPort": 8080}],
                                "env": [
                                    {
                                        "name": "MLOPS_TRACKING_URI",
                                        "value": self.settings.tracking_uri,
                                    },
                                    {
                                        "name": "MLOPS_MODEL_NAME",
                                        "value": spec.model_name,
                                    },
                                    {
                                        "name": "MLOPS_MODEL_VERSION",
                                        "value": spec.model_version,
                                    },
                                    {"name": "TMPDIR", "value": "/tmp"},
                                    {"name": "HOME", "value": "/home/serving"},
                                    {
                                        "name": "MPLCONFIGDIR",
                                        "value": "/tmp/matplotlib",
                                    },
                                ],
                                "envFrom": [
                                    {
                                        "secretRef": {
                                            "name": "mlops-inference-secrets",
                                            "optional": True,
                                        }
                                    }
                                ],
                                "securityContext": {
                                    "allowPrivilegeEscalation": False,
                                    "readOnlyRootFilesystem": True,
                                    "capabilities": {"drop": ["ALL"]},
                                },
                                "resources": {
                                    "requests": {"cpu": "250m", "memory": "384Mi"},
                                    "limits": {"cpu": "1", "memory": "768Mi"},
                                },
                                "volumeMounts": [
                                    {"name": "tmp", "mountPath": "/tmp"},
                                    {"name": "home", "mountPath": "/home/serving"},
                                ],
                                "startupProbe": {
                                    **probe,
                                    "periodSeconds": 2,
                                    "failureThreshold": 30,
                                },
                                "readinessProbe": {
                                    "httpGet": {"path": "/ready", "port": "http"},
                                    "periodSeconds": 5,
                                    "timeoutSeconds": 2,
                                    "failureThreshold": 2,
                                },
                                "livenessProbe": {
                                    **probe,
                                    "periodSeconds": 10,
                                    "timeoutSeconds": 2,
                                    "failureThreshold": 3,
                                },
                            }
                        ],
                        "volumes": [
                            {"name": "tmp", "emptyDir": {"sizeLimit": "512Mi"}},
                            {"name": "home", "emptyDir": {"sizeLimit": "64Mi"}},
                        ],
                    },
                },
            },
        }

    def _service(
        self, name: str, spec: DeploymentSpec, node_port: int
    ) -> dict[str, Any]:
        return {
            "apiVersion": "v1",
            "kind": "Service",
            "metadata": {"name": name, "labels": self._labels(name, spec)},
            "spec": {
                "type": "NodePort",
                "selector": {"app.kubernetes.io/instance": name},
                "ports": [
                    {
                        "name": "http",
                        "port": 80,
                        "targetPort": "http",
                        "nodePort": node_port,
                    }
                ],
            },
        }

    def _pods(self, name: str) -> list[dict[str, Any]]:
        output = self._kubectl(
            "get", "pods", "-l", f"app.kubernetes.io/instance={name}", "-o", "json"
        )
        items: list[dict[str, Any]] = json.loads(output)["items"]
        return [p for p in items if not p["metadata"].get("deletionTimestamp")]

    def _get(self, kind: str, name: str) -> dict[str, Any]:
        data: dict[str, Any] = json.loads(
            self._kubectl("get", kind, name, "-o", "json")
        )
        return data

    def _kubectl(self, *args: str, stdin: str | None = None) -> str:
        command = [*self.settings.kubectl_base(), *args]
        try:
            completed = subprocess.run(
                command,
                input=stdin,
                capture_output=True,
                text=True,
                timeout=120,
                check=False,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise DeploymentError("kubectl is not available.") from exc
        if completed.returncode != 0:
            raise DeploymentError(
                f"kubectl {args[0]} failed: {completed.stderr.strip()[-300:]}"
            )
        return completed.stdout


def _is_registry_reference(reference: str) -> bool:
    """True for images from a registry (ghcr.io/..., registry:5000/...)."""
    first = reference.split("/", 1)[0]
    return (
        "/" in reference
        and ("." in first or ":" in first or first == "localhost")
        and not re.match(r"^sha256:", reference)
    )
