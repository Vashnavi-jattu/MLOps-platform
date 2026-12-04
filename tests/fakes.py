"""Test doubles shared by API and CLI tests."""

from fastapi.testclient import TestClient

from mlops_platform.deployments import (
    DeploymentSpec,
    ResolvedImage,
    StartedDeployment,
)
from mlops_platform.serving.app import create_app
from mlops_platform.serving.model_loader import ModelReference, load_registered_model


class ImmediateExecutor:
    """Runs submitted work synchronously so tests see final states."""

    def submit(self, fn):
        fn()


class InProcessBackend:
    def __init__(self, tracking_uri):
        self.tracking_uri = tracking_uri
        self.clients: dict[str, TestClient] = {}

    def start(self, spec: DeploymentSpec) -> StartedDeployment:
        self.started_images = [*getattr(self, "started_images", []), spec.image]
        ref = ModelReference(spec.model_name, version=spec.model_version)
        app = create_app(lambda: load_registered_model(self.tracking_uri, ref))
        client = TestClient(app)
        client.__enter__()  # run the lifespan so the model loads
        endpoint = f"http://fake-{spec.deployment_id}"
        self.clients[endpoint] = client
        return StartedDeployment(f"fake-{spec.deployment_id}", endpoint)

    def resolve_image(self, image):
        name = image or "mlops-serving:0.1.0"
        digest = "sha256:" + "ab" * 32
        return ResolvedImage(digest, f"{name.split(':')[0]}@{digest}")

    def is_running(self, container_name):
        return any(container_name in url for url in self.clients)

    def stop(self, container_name):
        for url in [u for u in self.clients if container_name in u]:
            self.clients.pop(url).__exit__(None, None, None)

    def call(self, url, payload=None):
        endpoint, _, path = url.partition("//")[2].partition("/")
        client = self.clients.get(f"http://{endpoint}")
        if client is None:
            return None
        response = (
            client.get(f"/{path}")
            if payload is None
            else client.post(f"/{path}", json=payload)
        )
        return response.status_code, response.json()
