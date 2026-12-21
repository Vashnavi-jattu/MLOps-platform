"""MLOPs control API (MF-035).

A thin FastAPI adapter over the shared core: projects, training runs,
registered models, deployments, and tracked asynchronous operations. Every
route lives under ``/api/v1`` and errors use one JSON envelope::

    {"error": {"code": "...", "message": "...", "request_id": "...",
               "details": [...]}}

Long-running work (training, deploying) returns ``202 Accepted`` with an
operation ID to poll at ``GET /api/v1/operations/{id}``.

Run it with ``mlops api`` (default http://127.0.0.1:8000, docs at /docs).
"""

import logging
import os
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Literal
from uuid import uuid4

from fastapi import APIRouter, Depends, FastAPI, Query, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from mlflow.exceptions import MlflowException
from pydantic import BaseModel, ConfigDict, Field

from mlops_platform import __version__
from mlops_platform.auth import (
    ANONYMOUS_READER,
    LOCAL_ADMIN,
    AuthenticationError,
    PermissionDeniedError,
    Principal,
    Role,
    authenticate,
)
from mlops_platform.deployments import (
    DeploymentBackend,
    DeploymentService,
    backend_from_env,
)
from mlops_platform.drift_checks import DriftService
from mlops_platform.errors import (
    TRACKING_UNAVAILABLE_CODES,
    ConfigurationError,
    DatasetValidationError,
    LifecycleError,
    MLOPsError,
    NotFoundError,
    ServiceUnavailableError,
)
from mlops_platform.experiments import get_run_details, list_runs
from mlops_platform.http_security import HardeningMiddleware
from mlops_platform.projects import (
    create_project,
    get_project,
    register_project,
    with_tracking_uri,
)
from mlops_platform.registry import (
    get_model_version,
    list_model_versions,
    list_registered_models,
    register_run,
    resolve_alias,
)
from mlops_platform.releases import ReleaseService
from mlops_platform.store import ConflictError, PlatformStore, default_store_path

logger = logging.getLogger(__name__)


@dataclass
class ApiSettings:
    tracking_uri: str = "http://localhost:5001"
    store_path: Path = field(default_factory=default_store_path)
    projects_dir: Path = field(
        default_factory=lambda: default_store_path().parent / "projects"
    )
    cors_origins: list[str] = field(default_factory=lambda: ["http://localhost:3000"])
    # Require API tokens (MF-042). Disable only for throwaway local setups.
    auth_enabled: bool = True
    # Let anyone read (GET) without a token, e.g. for a public demo.
    public_read: bool = False
    # Folders that project configs and datasets must live in (MF-076).
    # None means unrestricted; from_env defaults to the projects folder and
    # the working directory.
    allowed_roots: list[Path] | None = None
    # Largest request body the API accepts (MF-076).
    max_body_bytes: int = 1_048_576

    @classmethod
    def from_env(cls) -> "ApiSettings":
        defaults = cls()
        origins = os.environ.get("MLOPS_CORS_ORIGINS")
        projects_dir = Path(os.environ.get("MLOPS_PROJECTS_DIR", defaults.projects_dir))
        roots = os.environ.get("MLOPS_ALLOWED_ROOTS")
        return cls(
            tracking_uri=os.environ.get("MLOPS_TRACKING_URI", defaults.tracking_uri),
            store_path=Path(os.environ.get("MLOPS_STORE_PATH", defaults.store_path)),
            projects_dir=projects_dir,
            cors_origins=origins.split(",") if origins else defaults.cors_origins,
            auth_enabled=os.environ.get("MLOPS_AUTH", "enabled").lower() != "disabled",
            public_read=os.environ.get("MLOPS_PUBLIC_READ", "false").lower() == "true",
            allowed_roots=(
                [Path(p) for p in roots.split(os.pathsep) if p]
                if roots
                else [projects_dir, Path.cwd()]
            ),
        )


# ------------------------------------------------------------------ schemas


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class CreateProjectRequest(_Strict):
    """Give either a full ``config`` document or an existing ``config_path``."""

    config: dict[str, Any] | None = None
    config_path: str | None = None


class StartRunRequest(_Strict):
    seed: int | None = Field(default=None, ge=0)


class RegisterModelRequest(_Strict):
    run_id: str = Field(min_length=1)
    name: str | None = Field(default=None, min_length=1)
    project_id: str | None = None


class PromoteRequest(_Strict):
    project_id: str = Field(min_length=1, description="Project whose gates apply.")


class CreateDeploymentRequest(_Strict):
    model_name: str = Field(min_length=1)
    model_version: str = Field(min_length=1)
    port: int | None = Field(default=None, ge=1024, le=65535)


class CreateReleaseRequest(_Strict):
    model_name: str = Field(min_length=1)
    model_version: str = Field(min_length=1)
    environment: Literal["staging", "production"] = "production"
    role: Literal["champion", "challenger"] = "champion"
    notes: str = Field(default="", max_length=2000)


class RollbackRequest(_Strict):
    model_name: str = Field(min_length=1)
    environment: Literal["staging", "production"] = "production"
    role: Literal["champion", "challenger"] = "champion"
    reason: str = Field(min_length=1, max_length=2000)


class DecisionRequest(_Strict):
    reason: str = Field(min_length=1, max_length=2000)


class PredictionRequest(_Strict):
    instances: list[dict[str, Any]] = Field(min_length=1, max_length=1000)


_STATUS_BY_ERROR: list[tuple[type[MLOPsError], int]] = [
    (AuthenticationError, 401),
    (PermissionDeniedError, 403),
    (NotFoundError, 404),
    (ConflictError, 409),
    (LifecycleError, 409),
    (ConfigurationError, 422),
    (DatasetValidationError, 422),
    (ServiceUnavailableError, 503),
]


def create_api(
    settings: ApiSettings | None = None,
    *,
    backend: DeploymentBackend | None = None,
    executor: ThreadPoolExecutor | None = None,
) -> FastAPI:
    settings = settings or ApiSettings.from_env()
    store = PlatformStore(settings.store_path)
    pool = executor or ThreadPoolExecutor(max_workers=2, thread_name_prefix="mlops-op")
    deployments = DeploymentService(
        store, backend or backend_from_env(), settings.tracking_uri
    )
    uri = settings.tracking_uri

    app = FastAPI(
        title="MLOPs control API",
        version=__version__,
        description="Projects, runs, models, deployments, and operations.",
    )
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_methods=["GET", "POST", "DELETE"],
        allow_headers=["Content-Type", "Authorization"],
    )

    def principal_for(request: Request) -> Principal | None:
        """Who is calling: a token's owner, or None when no token was sent."""
        if not settings.auth_enabled:
            return LOCAL_ADMIN
        header = request.headers.get("authorization", "")
        scheme, _, token = header.partition(" ")
        if not header:
            return None
        if scheme.lower() != "bearer" or not token:
            raise AuthenticationError("Use 'Authorization: Bearer <token>'.")
        return authenticate(store, token.strip())

    def authorize(request: Request) -> Principal:
        """Reads need a viewer (or public read); writes need an operator."""
        required: Role = "viewer" if request.method == "GET" else "operator"
        try:
            principal = principal_for(request)
        except AuthenticationError:
            request.state.actor = None
            raise
        if principal is None:
            if required == "viewer" and settings.public_read:
                principal = ANONYMOUS_READER
            else:
                request.state.actor = None
                raise AuthenticationError(
                    "This API requires a token. Create one with "
                    "'mlops auth create-token NAME --role operator'."
                )
        request.state.actor = principal
        if not principal.allows(required):
            raise PermissionDeniedError(
                f"The '{principal.role}' role cannot {request.method} this resource; "
                f"'{required}' is required."
            )
        return principal

    def require_admin(principal: Principal = Depends(authorize)) -> Principal:
        if not principal.allows("admin"):
            raise PermissionDeniedError("This action requires the 'admin' role.")
        return principal

    @app.middleware("http")
    async def audit(request: Request, call_next: Any) -> Any:
        """Record every write and every denied request with its actor."""
        response = await call_next(request)
        is_api = request.url.path.startswith("/api/v1/")
        denied = response.status_code in (401, 403)
        if is_api and (request.method not in ("GET", "HEAD", "OPTIONS") or denied):
            actor: Principal | None = getattr(request.state, "actor", None)
            try:
                store.record_audit(
                    actor=actor.name if actor else "anonymous",
                    role=actor.role if actor else None,
                    method=request.method,
                    path=request.url.path,
                    status_code=response.status_code,
                    request_id=response.headers.get("x-request-id", uuid4().hex),
                )
            except ServiceUnavailableError:
                # The database is down, so the write itself failed too. Keep
                # the record in the logs rather than turning 503 into 500.
                logger.error(
                    "Audit record not stored: %s %s -> %s by %s",
                    request.method,
                    request.url.path,
                    response.status_code,
                    actor.name if actor else "anonymous",
                )
        return response

    app.state.store = store
    app.state.executor = pool
    app.state.deployments = deployments
    drift = DriftService(store, deployments, settings.tracking_uri)
    releases = ReleaseService(
        store,
        deployments,
        settings.tracking_uri,
        os.environ.get("MLOPS_SERVING_IMAGE", "mlops-serving:0.1.0"),
    )

    @app.exception_handler(MLOPsError)
    async def mlops_error(_: Request, exc: MLOPsError) -> JSONResponse:
        status = next(
            (code for kind, code in _STATUS_BY_ERROR if isinstance(exc, kind)), 400
        )
        return _error(status, exc.code, str(exc))

    @app.exception_handler(RequestValidationError)
    async def validation_error(_: Request, exc: RequestValidationError) -> JSONResponse:
        details = [
            {
                "field": ".".join(str(p) for p in e["loc"] if p != "body"),
                "message": e["msg"],
            }
            for e in exc.errors()
        ]
        return _error(422, "validation_error", "The request is invalid.", details)

    @app.exception_handler(MlflowException)
    async def tracking_error(_: Request, exc: MlflowException) -> JSONResponse:
        """MLflow failures not handled closer to the call (MF-077)."""
        if exc.error_code in TRACKING_UNAVAILABLE_CODES:
            logger.warning("MLflow unavailable: %s", exc)
            return _error(
                503,
                ServiceUnavailableError.code,
                "The MLflow tracking server is unavailable; try again shortly.",
            )
        logger.exception("Unexpected MLflow failure")
        return _error(500, "internal_error", "Unexpected server error.")

    @app.exception_handler(Exception)
    async def unexpected_error(_: Request, exc: Exception) -> JSONResponse:
        logger.exception("Unexpected API failure")
        return _error(500, "internal_error", "Unexpected server error.")

    public = APIRouter(prefix="/api/v1")
    router = APIRouter(prefix="/api/v1", dependencies=[Depends(authorize)])

    def submit(
        kind: str,
        project_id: str | None,
        work: Callable[[], Any],
        **extra: Any,
    ) -> JSONResponse:
        """Record an operation, run ``work`` in the background, return 202."""
        operation = store.create_operation(kind, project_id)

        def run() -> None:
            store.update_operation(operation.id, "running")
            try:
                result = work()
                store.update_operation(operation.id, "succeeded", result=result)
            except MLOPsError as exc:
                store.update_operation(operation.id, "failed", error=str(exc))
            except MlflowException as exc:
                if exc.error_code not in TRACKING_UNAVAILABLE_CODES:
                    logger.exception("Operation failed")
                store.update_operation(
                    operation.id,
                    "failed",
                    error=(
                        "The MLflow tracking server is unavailable; try again shortly."
                        if exc.error_code in TRACKING_UNAVAILABLE_CODES
                        else "Unexpected MLflow failure; see server logs."
                    ),
                )
            except Exception as exc:
                logger.exception("Operation failed")
                store.update_operation(
                    operation.id,
                    "failed",
                    error=f"Unexpected {type(exc).__name__}; see server logs.",
                )

        pool.submit(run)
        return JSONResponse(
            status_code=202,
            content={
                "operation_id": operation.id,
                "status": operation.status,
                "status_url": f"/api/v1/operations/{operation.id}",
                **extra,
            },
        )

    # ---------------------------------------------------------- health

    @public.get("/health", tags=["health"])
    def health() -> dict[str, Any]:
        from mlops_platform.tracking import ensure_tracking_available

        try:
            ensure_tracking_available(uri, timeout=2)
            tracking = "ok"
        except ServiceUnavailableError:
            tracking = "unavailable"
        return {
            # Still 200: the API itself is up and can serve auth, projects,
            # and operations; "degraded" tells callers MLflow is not.
            "status": "ok" if tracking == "ok" else "degraded",
            "service_version": __version__,
            "tracking": {"uri": uri, "status": tracking},
            "auth": {
                "enabled": settings.auth_enabled,
                "public_read": settings.public_read,
            },
        }

    @router.get("/auth/me", tags=["auth"])
    def me(request: Request) -> dict[str, Any]:
        principal: Principal = request.state.actor
        return {"name": principal.name, "role": principal.role}

    @router.get("/audit", tags=["auth"])
    def audit_log(
        limit: int = Query(default=200, ge=1, le=1000),
        _: Principal = Depends(require_admin),
    ) -> list[dict[str, Any]]:
        return store.audit_log(limit)

    # -------------------------------------------------------- projects

    def project_summary(project_id: str) -> dict[str, Any]:
        project = get_project(store, project_id)
        config = project.config
        return {
            "id": project.record.id,
            "description": project.record.description,
            "created_at": project.record.created_at,
            "config_path": project.record.config_path,
            "experiment_name": config.tracking.experiment_name,
            "model_name": config.registry.model_name,
            "dataset": {
                "path": str(config.dataset.path),
                "target": config.dataset.target,
            },
            "models": list(config.training.models),
            "config": config.model_dump(mode="json"),
        }

    @router.get("/projects", tags=["projects"])
    def projects() -> list[dict[str, Any]]:
        return [project_summary(record.id) for record in store.list_projects()]

    @router.post("/projects", status_code=201, tags=["projects"])
    def new_project(body: CreateProjectRequest) -> dict[str, Any]:
        if (body.config is None) == (body.config_path is None):
            raise ConfigurationError("Give exactly one of 'config' or 'config_path'.")
        if body.config is not None:
            project = create_project(
                store, settings.projects_dir, body.config, settings.allowed_roots
            )
        else:
            project = register_project(
                store, str(body.config_path), settings.allowed_roots
            )
        return project_summary(project.record.id)

    @router.get("/projects/{project_id}", tags=["projects"])
    def project(project_id: str) -> dict[str, Any]:
        return project_summary(project_id)

    @router.post("/projects/{project_id}/runs", status_code=202, tags=["runs"])
    def start_run(project_id: str, body: StartRunRequest | None = None) -> Any:
        from mlops_platform.training import run_training

        project = get_project(store, project_id)
        config = with_tracking_uri(project.config, uri)
        seed = body.seed if body else None

        def work() -> Any:
            result = run_training(
                config,
                config_path=Path(project.record.config_path),
                seed_override=seed,
            )
            return asdict(result)

        return submit("train", project_id, work)

    # ------------------------------------------------------------ runs

    @router.get("/runs", tags=["runs"])
    def runs(
        project_id: str = Query(min_length=1),
        limit: int = Query(default=50, ge=1, le=500),
        sort: str = "test_roc_auc",
    ) -> list[dict[str, Any]]:
        config = get_project(store, project_id).config
        found = list_runs(
            uri, config.tracking.experiment_name, sort_metric=sort, limit=limit
        )
        return [asdict(run) for run in found]

    @router.get("/runs/{run_id}", tags=["runs"])
    def run(run_id: str) -> dict[str, Any]:
        return get_run_details(uri, run_id)

    # ---------------------------------------------------------- models

    @router.get("/models", tags=["models"])
    def models() -> list[dict[str, Any]]:
        return list_registered_models(uri)

    @router.post("/models", status_code=201, tags=["models"])
    def register(body: RegisterModelRequest) -> dict[str, Any]:
        name = body.name
        if name is None:
            if body.project_id is None:
                raise ConfigurationError("Give a model 'name' or a 'project_id'.")
            name = get_project(store, body.project_id).config.registry.model_name
        return asdict(register_run(uri, body.run_id, name))

    @router.get("/models/{name}/versions", tags=["models"])
    def versions(name: str) -> list[dict[str, Any]]:
        return [asdict(v) for v in list_model_versions(uri, name)]

    @router.get("/models/{name}/versions/{version}", tags=["models"])
    def version(name: str, version: str) -> dict[str, Any]:
        return asdict(get_model_version(uri, name, version))

    @router.post("/models/{name}/versions/{version}/promote", tags=["models"])
    def promote(name: str, version: str, body: PromoteRequest) -> Any:
        from mlops_platform.preprocessing import feature_spec_from_schema
        from mlops_platform.quality_gates import PromotionRejectedError, promote_version

        gates = get_project(store, body.project_id).config.quality_gates
        features = list(feature_spec_from_schema().all_features)
        try:
            result = promote_version(uri, name, version, gates, features)
        except PromotionRejectedError as exc:
            report = asdict(exc.report)
            return _error(409, exc.code, str(exc), report["checks"])
        return asdict(result)

    # ----------------------------------------------------- deployments

    @router.get("/deployments", tags=["deployments"])
    def list_deployments() -> list[dict[str, Any]]:
        return [asdict(deployments.refresh(d.id)) for d in store.list_deployments()]

    @router.post("/deployments", status_code=202, tags=["deployments"])
    def deploy(body: CreateDeploymentRequest) -> Any:
        record = deployments.deploy(body.model_name, body.model_version, body.port)

        def work() -> Any:
            return asdict(deployments.wait_until_healthy(record.id))

        return submit("deploy", None, work, deployment=asdict(record))

    @router.get("/deployments/{deployment_id}", tags=["deployments"])
    def deployment(deployment_id: str) -> dict[str, Any]:
        return asdict(deployments.refresh(deployment_id))

    @router.get("/deployments/{deployment_id}/events", tags=["deployments"])
    def deployment_events(deployment_id: str) -> list[dict[str, Any]]:
        return store.deployment_events(deployment_id)

    @router.get("/deployments/{deployment_id}/metadata", tags=["deployments"])
    def deployment_metadata(deployment_id: str) -> Any:
        return deployments.metadata(deployment_id)

    @router.get("/deployments/{deployment_id}/drift", tags=["drift"])
    def deployment_drift(deployment_id: str, limit: int = 50) -> dict[str, Any]:
        """Latest drift check and history for a deployment (MF-069)."""
        store.get_deployment(deployment_id)
        checks = [asdict(c) for c in drift.history(deployment_id, limit)]
        return {
            "latest": checks[0] if checks else None,
            "history": [
                {
                    k: c[k]
                    for k in (
                        "id",
                        "checked_at",
                        "status",
                        "rows",
                        "window_hours",
                        "model_version",
                    )
                }
                | {
                    "flagged": [
                        f["feature"]
                        for f in c["features"]
                        if f["status"] in ("warning", "drift")
                    ]
                }
                for c in checks
            ],
        }

    @router.post("/deployments/{deployment_id}/drift/check", tags=["drift"])
    def check_drift(deployment_id: str, window_hours: int = 1) -> dict[str, Any]:
        """Compare recent inputs with the training reference now (MF-068)."""
        return asdict(drift.check(deployment_id, window_hours))

    @router.get("/drift", tags=["drift"])
    def drift_overview(limit: int = 200) -> list[dict[str, Any]]:
        """Recent drift checks across deployments, newest first."""
        return [
            {k: v for k, v in asdict(c).items() if k != "features"}
            | {
                "flagged": [
                    f["feature"]
                    for f in c.features
                    if f["status"] in ("warning", "drift")
                ]
            }
            for c in drift.history(None, limit)
        ]

    @router.delete("/deployments/{deployment_id}", tags=["deployments"])
    def stop_deployment(deployment_id: str) -> dict[str, Any]:
        return asdict(deployments.stop(deployment_id))

    @router.post("/deployments/{deployment_id}/predictions", tags=["deployments"])
    def predictions(deployment_id: str, body: PredictionRequest) -> Any:
        status, payload = deployments.predict(deployment_id, body.model_dump())
        return JSONResponse(status_code=status, content=payload)

    # -------------------------------------------------------- releases

    @router.get("/releases", tags=["releases"])
    def list_releases() -> list[dict[str, Any]]:
        return [asdict(r) for r in releases.list_releases()]

    @router.get("/release-slots", tags=["releases"])
    def release_slots(
        environment: str | None = None, model_name: str | None = None
    ) -> list[dict[str, Any]]:
        """Which immutable release serves as champion and challenger."""
        result = []
        for slot in releases.slots(environment, model_name):
            entry = asdict(slot)
            entry["deployment_status"] = deployments.refresh(slot.deployment_id).status
            try:
                version = resolve_alias(uri, slot.model_name, slot.registry_alias)
                entry["alias_version"] = version.version
            except NotFoundError:
                entry["alias_version"] = None
            result.append(entry)
        return result

    @router.post("/releases/rollback", tags=["releases"])
    def rollback_release(body: RollbackRequest, request: Request) -> dict[str, Any]:
        """Restore the previous healthy release in a slot (audited)."""
        result = releases.rollback(
            request.state.actor,
            body.environment,
            body.model_name,
            body.role,
            body.reason,
        )
        return asdict(result)

    @router.get("/releases/{release_id}", tags=["releases"])
    def get_release(release_id: str) -> dict[str, Any]:
        return asdict(releases.get(release_id))

    @router.post("/releases", status_code=201, tags=["releases"])
    def request_release(body: CreateReleaseRequest, request: Request) -> dict[str, Any]:
        release = releases.request(
            request.state.actor,
            body.model_name,
            body.model_version,
            body.environment,
            body.notes,
            role=body.role,
        )
        return asdict(release)

    @router.post("/releases/{release_id}/approve", tags=["releases"])
    def approve_release(
        release_id: str, body: DecisionRequest, request: Request
    ) -> dict[str, Any]:
        return asdict(
            releases.decide(request.state.actor, release_id, True, body.reason)
        )

    @router.post("/releases/{release_id}/reject", tags=["releases"])
    def reject_release(
        release_id: str, body: DecisionRequest, request: Request
    ) -> dict[str, Any]:
        return asdict(
            releases.decide(request.state.actor, release_id, False, body.reason)
        )

    @router.post("/releases/{release_id}/deploy", status_code=202, tags=["releases"])
    def deploy_release(release_id: str, request: Request) -> Any:
        principal = request.state.actor
        release = releases.get(release_id)
        releases.ensure_deployable(release)

        def work() -> Any:
            return asdict(releases.deploy(principal, release_id))

        return submit("release", None, work, release=asdict(release))

    # ------------------------------------------------------ operations

    @router.get("/operations", tags=["operations"])
    def operations(project_id: str | None = None) -> list[dict[str, Any]]:
        return [asdict(op) for op in store.list_operations(project_id)]

    @router.get("/operations/{operation_id}", tags=["operations"])
    def operation(operation_id: str) -> dict[str, Any]:
        return asdict(store.get_operation(operation_id))

    app.include_router(public)
    app.include_router(router)
    if not settings.auth_enabled:
        logger.warning(
            "MLOPS_AUTH=disabled: every caller is treated as an admin. "
            "Use this only on a machine nobody else can reach."
        )
    # Added last so it wraps everything, including CORS and the audit log.
    app.add_middleware(
        HardeningMiddleware,
        max_body_bytes=settings.max_body_bytes,
        no_store_prefix="/api/v1/",
    )
    return app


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
    """Uvicorn factory: ``uvicorn --factory mlops_platform.api.app:app_from_env``."""
    return create_api()
