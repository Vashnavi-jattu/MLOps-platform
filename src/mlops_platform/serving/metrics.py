"""Prometheus metrics for the inference service (MF-054).

Exposed at ``GET /metrics``. Every label has a small, fixed set of values so
the number of time series stays bounded:

- ``endpoint``: the route template (``/predict``, ``/ready``, ...) or
  ``other`` for unknown paths; raw URLs are never used.
- ``method``: the HTTP method.
- ``status``: the status code for the codes the service returns
  (200, 400, 404, 405, 422, 500, 503), otherwise its class (``2xx`` ...).
- ``model_version``: the single version this process serves (on every
  request metric, so versions can be compared during a canary).

Metrics:

- ``mlops_inference_requests_total`` (counter): requests by endpoint,
  method, and status.
- ``mlops_inference_request_duration_seconds`` (histogram): latency by
  endpoint; use ``histogram_quantile`` for P50/P95/P99.
- ``mlops_inference_errors_total`` (counter): responses with status >= 400.
- ``mlops_inference_predictions_total`` (counter): predicted instances.
- ``mlops_inference_model_info`` (gauge, always 1): name and version served.
- ``mlops_inference_model_ready`` (gauge): 1 once the model is loaded.
"""

import time
from collections.abc import Awaitable, Callable

from fastapi import FastAPI, Request, Response
from prometheus_client import (
    CONTENT_TYPE_LATEST,
    CollectorRegistry,
    Counter,
    Gauge,
    Histogram,
    generate_latest,
)
from starlette.routing import Match

KNOWN_STATUSES = {200, 400, 404, 405, 422, 500, 503}
# Prediction latency is milliseconds to seconds; buckets cover both.
LATENCY_BUCKETS = (0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0, 10.0)


class ServiceMetrics:
    """One registry per app, so test apps never share global state."""

    def __init__(self) -> None:
        self.registry = CollectorRegistry()
        self.requests = Counter(
            "mlops_inference_requests_total",
            "HTTP requests handled by the inference service.",
            ["endpoint", "method", "status", "model_version"],
            registry=self.registry,
        )
        self.latency = Histogram(
            "mlops_inference_request_duration_seconds",
            "Time to handle a request, by endpoint.",
            ["endpoint", "model_version"],
            buckets=LATENCY_BUCKETS,
            registry=self.registry,
        )
        self.errors = Counter(
            "mlops_inference_errors_total",
            "Responses with an error status (>= 400).",
            ["endpoint", "status", "model_version"],
            registry=self.registry,
        )
        self.predictions = Counter(
            "mlops_inference_predictions_total",
            "Instances predicted.",
            ["model_version"],
            registry=self.registry,
        )
        self.model_info = Gauge(
            "mlops_inference_model_info",
            "The registered model version this process serves (value is 1).",
            ["model_name", "model_version"],
            registry=self.registry,
        )
        # Drift monitoring counts (MF-067): bins come from the training
        # reference (at most 10 per feature), never from raw values.
        self.feature_bins = Counter(
            "mlops_inference_feature_bin_total",
            "Inputs per feature bin of the training reference.",
            ["feature", "bin"],
            registry=self.registry,
        )
        self.prediction_bins = Counter(
            "mlops_inference_prediction_bin_total",
            "Predicted probabilities per 0.1-wide bin.",
            ["bin"],
            registry=self.registry,
        )
        self.model_ready = Gauge(
            "mlops_inference_model_ready",
            "1 when the model is loaded and predictions can be served.",
            registry=self.registry,
        )

    # Every request is labelled with the one version this process serves, so
    # champion and challenger can be compared (MF-063) without unbounded
    # labels; it is "none" until a model loads.
    version = "none"

    def model_loaded(self, name: str, version: str) -> None:
        self.version = version
        self.model_info.labels(model_name=name, model_version=version).set(1)
        self.model_ready.set(1)


def install(app: FastAPI, metrics: ServiceMetrics) -> None:
    """Add request instrumentation and the /metrics endpoint to ``app``."""

    @app.middleware("http")
    async def measure(
        request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        endpoint = _route_template(app, request)
        started = time.perf_counter()
        status = 500
        try:
            response = await call_next(request)
            status = response.status_code
            return response
        finally:
            label = str(status) if status in KNOWN_STATUSES else f"{status // 100}xx"
            version = metrics.version
            metrics.latency.labels(endpoint=endpoint, model_version=version).observe(
                time.perf_counter() - started
            )
            metrics.requests.labels(
                endpoint=endpoint,
                method=request.method,
                status=label,
                model_version=version,
            ).inc()
            if status >= 400:
                metrics.errors.labels(
                    endpoint=endpoint, status=label, model_version=version
                ).inc()

    @app.get("/metrics", include_in_schema=False)
    def prometheus_metrics() -> Response:
        return Response(
            generate_latest(metrics.registry), media_type=CONTENT_TYPE_LATEST
        )


def _route_template(app: FastAPI, request: Request) -> str:
    for route in app.router.routes:
        match, _ = route.matches(request.scope)
        if match == Match.FULL:
            return str(getattr(route, "path", "other"))
    return "other"
