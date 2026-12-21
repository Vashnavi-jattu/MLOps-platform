"""FastAPI inference service (MF-031, MF-032).

Endpoints:

- ``POST /predict``: validate instances against the model signature and
  return labels and churn probabilities.
- ``GET /health``: the process is alive (always 200 while it runs).
- ``GET /ready``: 200 once the pinned model is loaded, otherwise 503.
- ``GET /metadata``: the immutable model name, version, run ID, and inputs.

Configuration comes from environment variables (see ``ServingSettings``), so
the same image can serve any compatible registered model.
"""

import asyncio
import logging
import os
import random
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass
from typing import Any
from uuid import uuid4

from fastapi import FastAPI, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field, ValidationError, create_model

from mlops_platform import __version__
from mlops_platform.errors import MLOPsError
from mlops_platform.http_security import HardeningMiddleware
from mlops_platform.serving.aggregates import InputAggregates
from mlops_platform.serving.metrics import ServiceMetrics
from mlops_platform.serving.metrics import install as install_metrics
from mlops_platform.serving.model_loader import (
    LoadedModel,
    ModelReference,
    load_registered_model,
)

logger = logging.getLogger(__name__)
MAX_INSTANCES = 1000


@dataclass(frozen=True)
class ServingSettings:
    tracking_uri: str
    reference: ModelReference

    @classmethod
    def from_env(cls) -> "ServingSettings":
        name = os.environ.get("MLOPS_MODEL_NAME", "")
        if not name:
            raise MLOPsError("Set MLOPS_MODEL_NAME to the registered model to serve.")
        return cls(
            tracking_uri=os.environ.get("MLOPS_TRACKING_URI", "http://localhost:5001"),
            reference=ModelReference(
                name=name,
                version=os.environ.get("MLOPS_MODEL_VERSION") or None,
                alias=os.environ.get("MLOPS_MODEL_ALIAS") or None,
            ),
        )


@dataclass(frozen=True)
class FaultInjection:
    """Test-only faults for exercising alerts (MF-059); off unless set.

    MLOPS_FAULT_DELAY_SECONDS adds latency to every /predict call, and
    MLOPS_FAULT_ERROR_RATE (0 to 1) makes that share of /predict calls fail
    with HTTP 500. Never set these on a real deployment.
    """

    delay_seconds: float = 0.0
    error_rate: float = 0.0

    @classmethod
    def from_env(cls) -> "FaultInjection":
        try:
            delay = float(os.environ.get("MLOPS_FAULT_DELAY_SECONDS", "0") or 0)
            rate = float(os.environ.get("MLOPS_FAULT_ERROR_RATE", "0") or 0)
        except ValueError:
            return cls()
        return cls(max(0.0, min(delay, 30.0)), max(0.0, min(rate, 1.0)))

    @property
    def active(self) -> bool:
        return self.delay_seconds > 0 or self.error_rate > 0


class Prediction(BaseModel):
    label: int | str | bool
    probability: float | None = Field(
        description="Probability of the positive class, when the model supports it."
    )


class PredictResponse(BaseModel):
    predictions: list[Prediction]
    model_name: str
    model_version: str
    run_id: str
    request_id: str


class ServiceState:
    """What the service knows about its model; filled in at start-up."""

    def __init__(self) -> None:
        self.model: LoadedModel | None = None
        self.aggregates: InputAggregates | None = None
        self.load_error: str | None = None
        self.request_model: type[BaseModel] | None = None


def create_app(loader: Callable[[], LoadedModel] | None = None) -> FastAPI:
    """Build the app. ``loader`` defaults to reading ServingSettings from env."""
    state = ServiceState()
    metrics = ServiceMetrics()
    faults = FaultInjection.from_env()
    if faults.active:
        logger.warning("Fault injection is enabled; use only for alert tests")

    def default_loader() -> LoadedModel:
        settings = ServingSettings.from_env()
        return load_registered_model(settings.tracking_uri, settings.reference)

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        try:
            state.model = (loader or default_loader)()
            state.request_model = _request_model(state.model)
            metrics.model_loaded(state.model.name, state.model.version)
            if state.model.reference is not None:
                state.aggregates = InputAggregates(state.model.reference)
            logger.info("Model loaded")
        except MLOPsError as exc:
            # Stay up so /health and /ready can report the problem.
            state.load_error = str(exc)
            logger.error("Model failed to load", extra={"error_code": exc.code})
        except Exception as exc:
            state.load_error = f"Unexpected {type(exc).__name__} while loading."
            logger.exception("Model failed to load")
        yield

    app = FastAPI(
        title="MLOPs inference service",
        version=__version__,
        lifespan=lifespan,
    )
    app.state.service = state
    app.state.metrics = metrics
    install_metrics(app, metrics)

    @app.exception_handler(RequestValidationError)
    async def validation_error(
        request: Request, exc: RequestValidationError
    ) -> JSONResponse:
        return _validation_response(exc.errors())

    @app.get("/health")
    def health() -> dict[str, Any]:
        """Liveness: the process is running."""
        return {"status": "ok", "service_version": __version__}

    @app.get("/ready", responses={503: {"description": "Model not loaded"}})
    def ready() -> Any:
        """Readiness: the pinned model is loaded and can predict."""
        if state.model is None:
            return _error(
                503, "not_ready", state.load_error or "The model is still loading."
            )
        return {"status": "ready", "model_version": state.model.version}

    @app.get(
        "/monitoring/aggregates",
        responses={404: {"description": "No training reference"}},
    )
    def aggregates(window_hours: int = 1) -> Any:
        """Bin counts of recent inputs and predictions (no raw values)."""
        model = state.model
        if model is None:
            return _error(503, "not_ready", state.load_error or "No model loaded.")
        if state.aggregates is None:
            return _error(
                404,
                "no_reference",
                "This model version has no training reference for drift monitoring.",
            )
        snapshot = state.aggregates.snapshot(window_hours)
        snapshot["model_name"] = model.name
        snapshot["model_version"] = model.version
        return snapshot

    @app.get("/metadata", responses={503: {"description": "Model not loaded"}})
    def metadata() -> Any:
        """The immutable model version this process serves."""
        model = state.model
        if model is None:
            return _error(503, "not_ready", state.load_error or "No model loaded.")
        return {
            "model_name": model.name,
            "model_version": model.version,
            "run_id": model.run_id,
            "model_uri": model.model_uri,
            "resolved_from_alias": model.resolved_from_alias,
            "loaded_at": model.loaded_at,
            "supports_probability": model.supports_probability,
            "inputs": [{"name": c.name, "type": c.mlflow_type} for c in model.inputs],
            "service_version": __version__,
        }

    @app.post(
        "/predict",
        response_model=PredictResponse,
        responses={
            422: {"description": "Invalid instances"},
            503: {"description": "Model not loaded"},
        },
    )
    async def predict(request: Request) -> Any:
        """Predict churn for 1 to 1000 instances.

        Each instance must contain exactly the model's input columns, for
        example ``{"instances": [{"Call Failure": 8, ...}]}``.
        """
        model = state.model
        if model is None or state.request_model is None:
            return _error(503, "not_ready", state.load_error or "No model loaded.")
        if faults.delay_seconds:
            await asyncio.sleep(faults.delay_seconds)
        if faults.error_rate and random.random() < faults.error_rate:  # noqa: S311
            return _error(500, "injected_fault", "Injected test failure.")
        try:
            body = await request.json()
        except ValueError:
            return _error(400, "malformed_request", "The body must be valid JSON.")
        try:
            parsed = state.request_model.model_validate(body)
        except ValidationError as exc:
            return _validation_response(exc.errors())
        records = [
            instance.model_dump(by_alias=True)
            for instance in parsed.instances  # type: ignore[attr-defined]
        ]
        request_id = uuid4().hex
        # Run the CPU-bound model off the event loop so health checks and
        # other requests are not blocked while it works.
        predicted = await run_in_threadpool(model.predict, records)
        metrics.predictions.labels(model_version=model.version).inc(len(records))
        if state.aggregates is not None:
            probabilities = [p["probability"] for p in predicted]
            for bins in state.aggregates.observe(records, probabilities):
                for feature, index in bins.items():
                    label = "unseen" if index is None else str(index)
                    metrics.feature_bins.labels(feature=feature, bin=label).inc()
            for probability in probabilities:
                if probability is not None:
                    bin_ = state.aggregates.prediction_bin(probability)
                    metrics.prediction_bins.labels(bin=str(bin_)).inc()
        return PredictResponse(
            predictions=[Prediction(**p) for p in predicted],
            model_name=model.name,
            model_version=model.version,
            run_id=model.run_id,
            request_id=request_id,
        )

    # 1000 instances of the churn schema are well under 2 MiB (MF-076).
    app.add_middleware(HardeningMiddleware, max_body_bytes=2 * 1024 * 1024)
    return app


def _request_model(model: LoadedModel) -> type[BaseModel]:
    """Build a strict request schema from the model signature."""
    fields: dict[str, Any] = {
        f"f{index}": (column.python_type, Field(alias=column.name))
        for index, column in enumerate(model.inputs)
    }
    instance: Any = create_model(
        "Instance",
        __config__=ConfigDict(extra="forbid", strict=False),
        **fields,
    )
    request: type[BaseModel] = create_model(
        "PredictRequest",
        __config__=ConfigDict(extra="forbid"),
        instances=(list[instance], Field(min_length=1, max_length=MAX_INSTANCES)),
    )
    return request


def _validation_response(errors: Any) -> JSONResponse:
    # Report where each problem is without echoing the submitted values.
    details = [
        {
            "field": ".".join(str(p) for p in error["loc"] if p != "body"),
            "message": error["msg"],
        }
        for error in errors
    ]
    return _error(422, "validation_error", "The request is invalid.", details)


def _error(
    status: int,
    code: str,
    message: str,
    details: list[dict[str, Any]] | None = None,
) -> JSONResponse:
    body: dict[str, Any] = {
        "error": {"code": code, "message": message, "request_id": uuid4().hex}
    }
    if details:
        body["error"]["details"] = details
    return JSONResponse(status_code=status, content=body)


def app_from_env() -> FastAPI:
    """Uvicorn factory: ``uvicorn --factory mlops_platform.serving.app:app_from_env``."""
    return create_app()
