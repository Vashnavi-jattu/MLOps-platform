"""Deployment management with a pluggable runtime backend (MF-035, MF-036).

``DeploymentService`` owns the lifecycle rules (only registered versions are
deployed, status reflects real health) and records every deployment in the
platform store. ``DockerBackend`` runs each deployment as a container of the
inference image; a Kubernetes backend can implement the same protocol later.
"""

import json
import os
import socket
import subprocess
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from typing import Any, Protocol

from mlops_platform.errors import LifecycleError, MLOPsError, ServiceUnavailableError
from mlops_platform.registry import get_model_version
from mlops_platform.store import DeploymentRecord, PlatformStore


class DeploymentError(MLOPsError):
    code = "deployment_failed"
    exit_code = 3


@dataclass(frozen=True)
class DeploymentSpec:
    deployment_id: str
    model_name: str
    model_version: str
    port: int
    # An immutable image reference; None uses the backend's default image.
    image: str | None = None


@dataclass(frozen=True)
class RolloutStatus:
    """A runtime's view of a deployment: progressing, complete, or failed."""

    state: str
    detail: str


@dataclass(frozen=True)
class ResolvedImage:
    """An image's content digest and a reference that always runs it."""

    digest: str
    reference: str


@dataclass(frozen=True)
class StartedDeployment:
    container_name: str
    endpoint: str


class DeploymentBackend(Protocol):
    def start(self, spec: DeploymentSpec) -> StartedDeployment: ...

    def is_running(self, container_name: str) -> bool: ...

    def stop(self, container_name: str) -> None: ...

    # Optional: runtimes that roll out replicas also implement
    # rollout_status(container_name) -> RolloutStatus.

    def resolve_image(self, image: str | None) -> ResolvedImage: ...


@dataclass(frozen=True)
class DockerSettings:
    """Where deployments run. Defaults match docker-compose.yml."""

    image: str = "mlops-serving:0.1.0"
    network: str = "mlops_default"
    # The tracking URI as seen from inside the deployment container.
    tracking_uri: str = "http://mlflow:5000"

    @classmethod
    def from_env(cls) -> "DockerSettings":
        return cls(
            image=os.environ.get("MLOPS_SERVING_IMAGE", cls.image),
            network=os.environ.get("MLOPS_DOCKER_NETWORK", cls.network),
            tracking_uri=os.environ.get("MLOPS_DEPLOY_TRACKING_URI", cls.tracking_uri),
        )


class DockerBackend:
    """Run deployments with the Docker CLI."""

    name = "docker"

    def __init__(self, settings: DockerSettings | None = None) -> None:
        self.settings = settings or DockerSettings.from_env()

    def start(self, spec: DeploymentSpec) -> StartedDeployment:
        name = f"mlops-deploy-{spec.deployment_id}"
        self._docker(
            "run",
            "--detach",
            "--name",
            name,
            "--network",
            self.settings.network,
            "--publish",
            f"127.0.0.1:{spec.port}:8080",
            "--label",
            f"mlops.deployment_id={spec.deployment_id}",
            "--restart",
            "unless-stopped",
            "--env",
            f"MLOPS_TRACKING_URI={self.settings.tracking_uri}",
            "--env",
            f"MLOPS_MODEL_NAME={spec.model_name}",
            "--env",
            f"MLOPS_MODEL_VERSION={spec.model_version}",
            spec.image or self.settings.image,
        )
        return StartedDeployment(name, f"http://127.0.0.1:{spec.port}")

    def is_running(self, container_name: str) -> bool:
        try:
            output = self._docker(
                "inspect", "--format", "{{.State.Running}}", container_name
            )
        except DeploymentError:
            return False
        return output.strip() == "true"

    def stop(self, container_name: str) -> None:
        try:
            self._docker("rm", "--force", container_name)
        except DeploymentError:
            pass  # Already gone.

    def resolve_image(self, image: str | None) -> ResolvedImage:
        """Find the image's digest: its registry digest when it was pulled or
        pushed, otherwise the local image ID."""
        name = image or self.settings.image
        output = self._docker(
            "image", "inspect", "--format", "{{json .RepoDigests}}|{{.Id}}", name
        ).strip()
        repo_digests_json, _, image_id = output.rpartition("|")
        repo_digests: list[str] = json.loads(repo_digests_json or "[]") or []
        if repo_digests:
            reference = repo_digests[0]
            return ResolvedImage(reference.split("@", 1)[1], reference)
        return ResolvedImage(image_id, image_id)

    @staticmethod
    def _docker(*args: str) -> str:
        try:
            completed = subprocess.run(
                ["docker", *args],
                capture_output=True,
                text=True,
                timeout=120,
                check=False,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise DeploymentError("Docker is not available.") from exc
        if completed.returncode != 0:
            # Docker's own message names images/containers, not secrets.
            lines = [
                line
                for line in completed.stderr.strip().splitlines()
                if line and "--help' for more information" not in line
            ]
            message = " ".join(lines)[-300:] or "unknown error"
            raise DeploymentError(f"Docker {args[0]} failed: {message}")
        return completed.stdout


def backend_from_env(name: str | None = None) -> DeploymentBackend:
    """The runtime chosen by ``name`` or ``MLOPS_DEPLOY_BACKEND``."""
    choice = (name or os.environ.get("MLOPS_DEPLOY_BACKEND", "docker")).lower()
    if choice == "docker":
        return DockerBackend()
    if choice in ("kubernetes", "k8s"):
        from mlops_platform.kubernetes import KubernetesBackend

        return KubernetesBackend()
    raise MLOPsError("The deployment backend must be 'docker' or 'kubernetes'.")


def backend_name(backend: object) -> str:
    return str(getattr(backend, "name", "docker"))


class DeploymentService:
    def __init__(
        self,
        store: PlatformStore,
        backend: DeploymentBackend,
        tracking_uri: str,
    ) -> None:
        self.store = store
        self.backend = backend
        self.tracking_uri = tracking_uri
        self._backends: dict[str, DeploymentBackend] = {backend_name(backend): backend}

    def backend_for(self, record: DeploymentRecord) -> DeploymentBackend:
        """The runtime that owns a deployment, even if the default changed."""
        name = record.backend or "docker"
        if name not in self._backends:
            self._backends[name] = backend_from_env(name)
        return self._backends[name]

    def deploy(
        self,
        model_name: str,
        model_version: str,
        port: int | None = None,
        image: str | None = None,
        backend: str | None = None,
    ) -> DeploymentRecord:
        """Start serving a registered version; returns the 'starting' record.

        ``backend`` picks a runtime by name (used by rollbacks to redeploy on
        the runtime a release originally used); the default is the service's.
        """
        details = get_model_version(self.tracking_uri, model_name, model_version)
        if details.status != "READY":
            raise LifecycleError(
                f"{model_name} v{model_version} is {details.status}, not READY."
            )
        runtime = self.backend
        if backend and backend != backend_name(self.backend):
            runtime = self._backends.setdefault(backend, backend_from_env(backend))
        record = self.store.create_deployment(
            model_name, str(model_version), backend=backend_name(runtime)
        )
        chosen_port = port or _free_port()
        try:
            started = runtime.start(
                DeploymentSpec(
                    record.id, model_name, str(model_version), chosen_port, image
                )
            )
        except MLOPsError as exc:
            self.store.update_deployment(record.id, status="failed", error=str(exc))
            raise
        return self.store.update_deployment(
            record.id,
            status="starting",
            endpoint=started.endpoint,
            container_name=started.container_name,
            port=chosen_port,
        )

    def refresh(self, deployment_id: str) -> DeploymentRecord:
        """Update status from the container and the service's /ready."""
        record = self.store.get_deployment(deployment_id)
        if record.status in ("stopped", "failed") or not record.container_name:
            return record
        backend = self.backend_for(record)
        if not backend.is_running(record.container_name):
            return self.store.update_deployment(
                deployment_id, status="failed", error="The container is not running."
            )
        rollout: RolloutStatus | None = None
        if hasattr(backend, "rollout_status"):
            rollout = backend.rollout_status(record.container_name)
            if rollout.state == "failed":
                return self.store.update_deployment(
                    deployment_id, status="failed", error=rollout.detail
                )
        ready = _get_json(f"{record.endpoint}/ready")
        if rollout is not None and rollout.state != "complete":
            # Not healthy until every replica runs the pinned version.
            return record
        if ready is not None and ready[0] == 200:
            if record.status != "healthy":
                return self.store.update_deployment(
                    deployment_id, status="healthy", error=None
                )
            return record
        if ready is not None and ready[0] == 503 and record.status == "healthy":
            return self.store.update_deployment(
                deployment_id, status="failed", error="The model is not ready."
            )
        if ready is not None and ready[0] == 503:
            message = ready[1].get("error", {}).get("message")
            # A model that failed to load will not recover by waiting.
            if message and "loading" not in message:
                return self.store.update_deployment(
                    deployment_id, status="failed", error=message
                )
        return record

    def wait_until_healthy(
        self, deployment_id: str, timeout: float = 120, interval: float = 1.0
    ) -> DeploymentRecord:
        deadline = time.monotonic() + timeout
        record = self.refresh(deployment_id)
        while record.status == "starting" and time.monotonic() < deadline:
            time.sleep(interval)
            record = self.refresh(deployment_id)
        return record

    def stop(self, deployment_id: str) -> DeploymentRecord:
        record = self.store.get_deployment(deployment_id)
        if record.container_name:
            self.backend_for(record).stop(record.container_name)
        return self.store.update_deployment(deployment_id, status="stopped")

    def metadata(self, deployment_id: str) -> Any:
        """The serving process's /metadata (model version, run ID, inputs)."""
        record = self.refresh(deployment_id)
        if record.status != "healthy" or not record.endpoint:
            raise LifecycleError(
                f"Deployment '{deployment_id}' is {record.status}; metadata is "
                "available once it is healthy."
            )
        result = _get_json(f"{record.endpoint}/metadata")
        if result is None or result[0] != 200:
            raise ServiceUnavailableError(
                f"Deployment '{deployment_id}' did not return its metadata."
            )
        return result[1]

    def predict(self, deployment_id: str, payload: dict[str, Any]) -> tuple[int, Any]:
        """Forward a prediction request; returns (HTTP status, JSON body)."""
        record = self.refresh(deployment_id)
        if record.status != "healthy" or not record.endpoint:
            raise LifecycleError(
                f"Deployment '{deployment_id}' is {record.status}; it must be "
                "healthy to predict."
            )
        result = _post_json(f"{record.endpoint}/predict", payload)
        if result is None:
            raise ServiceUnavailableError(
                f"Deployment '{deployment_id}' did not respond."
            )
        return result


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port: int = sock.getsockname()[1]
        return port


def _get_json(url: str) -> tuple[int, Any] | None:
    return _request(urllib.request.Request(url))


def _post_json(url: str, payload: dict[str, Any]) -> tuple[int, Any] | None:
    request = urllib.request.Request(
        url,
        data=json.dumps(payload).encode(),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    return _request(request)


def _request(request: urllib.request.Request) -> tuple[int, Any] | None:
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            return response.status, json.loads(response.read() or b"null")
    except urllib.error.HTTPError as error:
        try:
            return error.code, json.loads(error.read() or b"null")
        except ValueError:
            return error.code, None
    except (OSError, ValueError):
        return None
