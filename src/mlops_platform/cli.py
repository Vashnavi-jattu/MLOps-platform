"""The ``mlops`` command-line interface, built with Typer.

Command handlers stay thin: they parse arguments, call shared core services,
and translate results or safe errors into terminal output and exit codes.
Exit codes are documented in docs/cli.md and mlops_platform.errors.
"""

import json
import logging
import sys
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager, redirect_stdout
from dataclasses import asdict, is_dataclass
from enum import StrEnum
from pathlib import Path
from typing import Annotated, Any

import typer

from mlops_platform import __version__
from mlops_platform.config import ProjectConfig, load_config
from mlops_platform.dataset import validate_iranian_churn_csv
from mlops_platform.errors import MLOPsError
from mlops_platform.logging_config import configure_logging, operation_context

logger = logging.getLogger(__name__)


class OutputFormat(StrEnum):
    text = "text"
    json = "json"


def _examples(*lines: str) -> str:
    # Rich renders each blank-line-separated paragraph on its own line.
    return "[bold]Examples[/bold]\n\n" + "\n\n".join(f"  $ {line}" for line in lines)


app = typer.Typer(
    name="mlops",
    help="Train, track, register, and promote ML models with MLOPs.",
    epilog=_examples(
        "mlops init my-project",
        "mlops train --config my-project/mlops.yaml",
        "mlops runs list --config my-project/mlops.yaml",
        "mlops models register RUN_ID --config my-project/mlops.yaml",
    )
    + "\n\nExit codes: 0 success, 1 unexpected error, 2 invalid input, "
    "3 service unavailable, 4 lifecycle rule refused, 5 not found.",
    add_completion=False,
    pretty_exceptions_enable=False,
    rich_markup_mode="rich",
)
config_app = typer.Typer(help="Validate project configuration.", no_args_is_help=True)
data_app = typer.Typer(help="Check a training dataset.", no_args_is_help=True)
runs_app = typer.Typer(help="Inspect tracked training runs.", no_args_is_help=True)
models_app = typer.Typer(
    help="Register, inspect, and promote models.", no_args_is_help=True
)
app.add_typer(config_app, name="config")
app.add_typer(data_app, name="data")
app.add_typer(runs_app, name="runs")
app.add_typer(models_app, name="models")

ConfigArgument = Annotated[
    Path, typer.Argument(help="Path to the project's mlops.yaml file.")
]
ConfigOption = Annotated[
    Path,
    typer.Option("--config", "-c", help="Path to the project's mlops.yaml file."),
]
OutputOption = Annotated[
    OutputFormat,
    typer.Option("--output", "-o", help="Output format: text or json."),
]
TrackingOption = Annotated[
    str | None,
    typer.Option(
        "--tracking-uri",
        envvar="MLOPS_TRACKING_URI",
        help="Override tracking.tracking_uri (also read from MLOPS_TRACKING_URI).",
        show_default=False,
    ),
]


def _print_version(value: bool) -> None:
    if value:
        typer.echo(f"mlops {__version__}")
        raise typer.Exit()


@app.callback(invoke_without_command=True)
def _root(
    ctx: typer.Context,
    version: Annotated[
        bool,
        typer.Option(
            "--version",
            callback=_print_version,
            is_eager=True,
            help="Show the version and exit.",
        ),
    ] = False,
) -> None:
    """Show help when no command is given instead of treating it as an error."""
    if ctx.invoked_subcommand is None:
        typer.echo(ctx.get_help())


@contextmanager
def _cli_operation() -> Iterator[str]:
    """Run one command with an operation ID and safe error reporting.

    Known application errors exit with their documented code and an
    actionable message. Unexpected errors exit with code 1; their text may
    contain secrets, so the message and logs include only the exception type.
    """
    configure_logging()
    with operation_context() as operation_id:
        try:
            yield operation_id
        except MLOPsError as exc:
            logger.warning("CLI operation failed", extra={"error_code": exc.code})
            typer.echo(
                f"error: {exc} [{exc.code}] (operation ID: {operation_id})", err=True
            )
            raise typer.Exit(code=exc.exit_code) from None
        except (typer.Exit, typer.Abort):
            raise
        except Exception:
            logger.exception("Unexpected CLI failure")
            typer.echo(
                f"Unexpected error. Check logs with operation ID {operation_id}.",
                err=True,
            )
            raise typer.Exit(code=1) from None


def _load(config_path: Path, tracking_uri: str | None = None) -> ProjectConfig:
    """Load config, apply a tracking override, and check the server is up."""
    from mlops_platform.tracking import ensure_tracking_available

    config = load_config(config_path)
    if tracking_uri:
        tracking = config.tracking.model_copy(update={"tracking_uri": tracking_uri})
        config = config.model_copy(update={"tracking": tracking})
    ensure_tracking_available(config.tracking.tracking_uri)
    return config


def _emit(output: OutputFormat, data: Any, render: Callable[[], None]) -> None:
    if output is OutputFormat.json:
        typer.echo(json.dumps(_plain(data), indent=2, default=str))
    else:
        render()


def _plain(value: Any) -> Any:
    if is_dataclass(value) and not isinstance(value, type):
        return asdict(value)
    if isinstance(value, list):
        return [_plain(item) for item in value]
    return value


def _metric(metrics: dict[str, float], name: str) -> str:
    return f"{metrics[name]:.4f}" if name in metrics else "-"


# ---------------------------------------------------------------- init (MF-025)


@app.command(
    epilog=_examples(
        "mlops init churn-project",
        "mlops init . --name churn --dataset data/churn.csv --force",
    )
)
def init(
    path: Annotated[
        Path, typer.Argument(help="Folder to create the project in.")
    ] = Path("."),
    name: Annotated[
        str | None,
        typer.Option(
            help="Project name (default: the folder name).", show_default=False
        ),
    ] = None,
    dataset: Annotated[
        str, typer.Option(help="Dataset CSV path, relative to the project folder.")
    ] = "data/iranian_churn.csv",
    force: Annotated[
        bool, typer.Option("--force", help="Overwrite existing project files.")
    ] = False,
) -> None:
    """Create mlops.yaml, train.py, and requirements.txt for a new project."""
    from mlops_platform.scaffold import init_project

    with _cli_operation():
        result = init_project(path, name=name, dataset=dataset, force=force)
        for file in result.files:
            typer.echo(f"Created {file}")
        typer.echo(f"Next: place your CSV at {result.directory / dataset}, then run")
        typer.echo(f"  mlops train --config {result.directory / 'mlops.yaml'}")


# ------------------------------------------------------- config and data


@config_app.command(
    "validate", epilog=_examples("mlops config validate examples/mlops.yaml")
)
def config_validate(path: ConfigArgument = Path("mlops.yaml")) -> None:
    """Validate an mlops.yaml file."""
    with _cli_operation():
        config = load_config(path)
        logger.info(
            "Configuration validated", extra={"project_name": config.project.name}
        )
        # Results go to stdout; structured logs go to stderr.
        typer.echo(f"Configuration is valid: {path}")
        typer.echo(f"Project: {config.project.name}")


@data_app.command(
    "validate", epilog=_examples("mlops data validate examples/mlops.yaml")
)
def data_validate(path: ConfigArgument = Path("mlops.yaml")) -> None:
    """Validate the dataset referenced by an mlops.yaml file."""
    with _cli_operation():
        # Loading the config also resolves the dataset path relative to it.
        config = load_config(path)
        result = validate_iranian_churn_csv(
            config.dataset.path, target_column=config.dataset.target
        )
        logger.info("Dataset validated", extra={"project_name": config.project.name})
        typer.echo(f"Dataset is valid: {result.path}")
        typer.echo(f"Rows: {result.row_count}; columns: {result.column_count}")
        typer.echo(f"Target: {result.target_column}")


# ---------------------------------------------------------- train (MF-026)


@app.command(
    epilog=_examples(
        "mlops train --config examples/mlops.yaml",
        "mlops train -c mlops.yaml --seed 7 --output json",
        "MLOPS_TRACKING_URI=http://mlflow:5000 mlops train -c mlops.yaml",
    )
)
def train(
    config_path: ConfigOption = Path("mlops.yaml"),
    seed: Annotated[
        int | None,
        typer.Option(min=0, help="Override training.random_seed.", show_default=False),
    ] = None,
    tracking_uri: TrackingOption = None,
    output: OutputOption = OutputFormat.text,
) -> None:
    """Validate config and data, train every configured model, and log runs."""
    from mlops_platform.training import run_training

    with _cli_operation():
        config = _load(config_path, tracking_uri)
        # MLflow prints "View run" links to stdout; send them to stderr so
        # stdout carries only this command's result (valid JSON with -o json).
        with redirect_stdout(sys.stderr):
            result = run_training(config, config_path=config_path, seed_override=seed)

        def render() -> None:
            typer.echo(
                f"Trained {len(result.runs)} model(s) in experiment "
                f"'{config.tracking.experiment_name}' "
                f"(session {result.session_id})."
            )
            for run in result.runs:
                metrics = run.test_metrics.scalar_metrics()
                typer.echo(
                    f"  {run.model_name:20} run {run.run_id}  "
                    f"test_roc_auc={_metric(metrics, 'roc_auc')}  "
                    f"test_f1={_metric(metrics, 'f1')}  "
                    f"({run.duration_seconds:.1f}s)"
                )
            typer.echo("Register one with: mlops models register RUN_ID")

        _emit(output, result, render)


# ---------------------------------------------------------- runs (MF-027)


@runs_app.command("list", epilog=_examples("mlops runs list -c mlops.yaml --limit 5"))
def runs_list(
    config_path: ConfigOption = Path("mlops.yaml"),
    limit: Annotated[int, typer.Option(min=1, max=1000, help="Maximum runs.")] = 20,
    sort: Annotated[
        str, typer.Option(help="Metric to rank by, best first.")
    ] = "test_roc_auc",
    tracking_uri: TrackingOption = None,
    output: OutputOption = OutputFormat.text,
) -> None:
    """List runs in the project's experiment, ranked by a metric."""
    from mlops_platform.experiments import format_comparison, list_runs

    with _cli_operation():
        config = _load(config_path, tracking_uri)
        runs = list_runs(
            config.tracking.tracking_uri,
            config.tracking.experiment_name,
            sort_metric=sort,
            limit=limit,
        )

        def render() -> None:
            if not runs:
                typer.echo("No runs yet. Start one with: mlops train")
            else:
                typer.echo(format_comparison(runs))

        _emit(output, runs, render)


@runs_app.command("show", epilog=_examples("mlops runs show RUN_ID -c mlops.yaml"))
def runs_show(
    run_id: Annotated[str, typer.Argument(help="Run ID from 'mlops runs list'.")],
    config_path: ConfigOption = Path("mlops.yaml"),
    tracking_uri: TrackingOption = None,
    output: OutputOption = OutputFormat.text,
) -> None:
    """Show a run's parameters, metrics, lineage, and artifacts."""
    from mlops_platform.experiments import get_run_details

    with _cli_operation():
        config = _load(config_path, tracking_uri)
        details = get_run_details(config.tracking.tracking_uri, run_id)

        def render() -> None:
            typer.echo(f"Run {details['run_id']} ({details['run_name']})")
            typer.echo(f"Status: {details['status']}")
            typer.echo(
                f"Started: {details['start_time']}  Ended: {details['end_time']}"
            )
            for section in ("params", "metrics", "lineage"):
                typer.echo(f"{section.capitalize()}:")
                for key, value in details[section].items():
                    shown = f"{value:.4f}" if isinstance(value, float) else value
                    typer.echo(f"  {key}: {shown}")
            typer.echo(f"Artifacts: {', '.join(details['artifacts']) or '-'}")

        _emit(output, details, render)


# -------------------------------------------------------- models (MF-027)


@models_app.command("list", epilog=_examples("mlops models list -c mlops.yaml"))
def models_list(
    config_path: ConfigOption = Path("mlops.yaml"),
    tracking_uri: TrackingOption = None,
    output: OutputOption = OutputFormat.text,
) -> None:
    """List registered models with their latest version and aliases."""
    from mlops_platform.registry import list_registered_models

    with _cli_operation():
        config = _load(config_path, tracking_uri)
        models = list_registered_models(config.tracking.tracking_uri)

        def render() -> None:
            if not models:
                typer.echo("No registered models yet.")
            for model in models:
                aliases = ", ".join(f"{k}=v{v}" for k, v in model["aliases"].items())
                typer.echo(
                    f"{model['name']}  latest v{model['latest_version']}"
                    f"  aliases: {aliases or '-'}"
                )

        _emit(output, models, render)


@models_app.command(
    "show",
    epilog=_examples(
        "mlops models show iranian-churn-classifier",
        "mlops models show iranian-churn-classifier 2",
        "mlops models show iranian-churn-classifier --alias champion",
    ),
)
def models_show(
    name: Annotated[str, typer.Argument(help="Registered model name.")],
    version: Annotated[
        str | None,
        typer.Argument(
            help="Version number (default: all versions).", show_default=False
        ),
    ] = None,
    alias: Annotated[
        str | None,
        typer.Option(help="Show the version this alias points to.", show_default=False),
    ] = None,
    config_path: ConfigOption = Path("mlops.yaml"),
    tracking_uri: TrackingOption = None,
    output: OutputOption = OutputFormat.text,
) -> None:
    """Show model versions with source run, data fingerprint, and metrics."""
    from mlops_platform.registry import (
        get_model_version,
        list_model_versions,
        resolve_alias,
    )

    with _cli_operation():
        if version and alias:
            raise MLOPsError("Give either a VERSION or --alias, not both.")
        config = _load(config_path, tracking_uri)
        uri = config.tracking.tracking_uri
        if alias:
            versions = [resolve_alias(uri, name, alias)]
        elif version:
            versions = [get_model_version(uri, name, version)]
        else:
            versions = list_model_versions(uri, name)

        def render() -> None:
            for item in versions:
                aliases = ", ".join(item.aliases) or "-"
                typer.echo(f"{item.name} v{item.version}  aliases: {aliases}")
                typer.echo(f"  model: {item.model_type}  created: {item.created_at}")
                typer.echo(f"  source run: {item.source_run_id}")
                typer.echo(f"  dataset sha256: {item.dataset_sha256}")
                typer.echo(f"  git sha: {item.git_sha}")
                typer.echo(
                    "  test_roc_auc="
                    f"{_metric(item.metrics, 'test_roc_auc')}  "
                    f"test_f1={_metric(item.metrics, 'test_f1')}"
                )

        _emit(output, versions, render)


@models_app.command(
    "register",
    epilog=_examples(
        "mlops models register RUN_ID -c mlops.yaml",
        "mlops models register RUN_ID --name churn-classifier",
    ),
)
def models_register(
    run_id: Annotated[str, typer.Argument(help="Finished run to register.")],
    name: Annotated[
        str | None,
        typer.Option(
            help="Model name (default: registry.model_name).", show_default=False
        ),
    ] = None,
    config_path: ConfigOption = Path("mlops.yaml"),
    tracking_uri: TrackingOption = None,
    output: OutputOption = OutputFormat.text,
) -> None:
    """Register a finished run's model as a new model version."""
    from mlops_platform.registry import register_run

    with _cli_operation():
        config = _load(config_path, tracking_uri)
        version = register_run(
            config.tracking.tracking_uri, run_id, name or config.registry.model_name
        )

        def render() -> None:
            typer.echo(
                f"Registered {version.name} version {version.version} "
                f"from run {version.source_run_id}."
            )
            typer.echo(
                f"Promote it with: mlops models promote {version.name} "
                f"{version.version} -c {config_path}"
            )

        _emit(output, version, render)


@models_app.command(
    "promote",
    epilog=_examples("mlops models promote iranian-churn-classifier 2 -c mlops.yaml"),
)
def models_promote(
    name: Annotated[str, typer.Argument(help="Registered model name.")],
    version: Annotated[str, typer.Argument(help="Version to make champion.")],
    config_path: ConfigOption = Path("mlops.yaml"),
    tracking_uri: TrackingOption = None,
    output: OutputOption = OutputFormat.text,
) -> None:
    """Make a version champion if it passes the configured quality gates."""
    from mlops_platform.preprocessing import feature_spec_from_schema
    from mlops_platform.quality_gates import PromotionRejectedError, promote_version

    with _cli_operation():
        config = _load(config_path, tracking_uri)
        features = list(feature_spec_from_schema().all_features)
        try:
            result = promote_version(
                config.tracking.tracking_uri,
                name,
                version,
                config.quality_gates,
                features,
            )
        except PromotionRejectedError as exc:
            for check in exc.report.checks:
                mark = "PASS" if check.passed else "FAIL"
                typer.echo(f"  {mark} {check.name}: {check.reason}", err=True)
            raise

        def render() -> None:
            for check in result.report.checks:
                typer.echo(f"  PASS {check.name}: {check.reason}")
            previous = result.previous_champion
            typer.echo(
                f"{name} v{version} is now champion"
                + (f" (was v{previous})." if previous else ".")
            )

        _emit(output, result, render)


# ---------------------------------------------------------- serve (MF-031)


@app.command(
    epilog=_examples(
        "mlops serve iranian-churn-classifier --alias champion",
        "mlops serve iranian-churn-classifier --version 2 --port 8081",
    )
)
def serve(
    name: Annotated[str, typer.Argument(help="Registered model name.")],
    version: Annotated[
        str | None,
        typer.Option(help="Version to serve.", show_default=False),
    ] = None,
    alias: Annotated[
        str | None,
        typer.Option(
            help="Alias to pin at start-up, e.g. champion.", show_default=False
        ),
    ] = None,
    host: Annotated[str, typer.Option(help="Interface to bind.")] = "127.0.0.1",
    port: Annotated[int, typer.Option(min=1, max=65535, help="Port.")] = 8080,
    tracking_uri: Annotated[
        str,
        typer.Option(envvar="MLOPS_TRACKING_URI", help="MLflow tracking server."),
    ] = "http://localhost:5001",
) -> None:
    """Run the inference API for one pinned registered model version."""
    import os

    import uvicorn

    from mlops_platform.serving.model_loader import ModelReference
    from mlops_platform.tracking import ensure_tracking_available

    with _cli_operation():
        ModelReference(name, version=version, alias=alias)  # validates the choice
        ensure_tracking_available(tracking_uri)
        os.environ.update(
            {
                "MLOPS_TRACKING_URI": tracking_uri,
                "MLOPS_MODEL_NAME": name,
                "MLOPS_MODEL_VERSION": version or "",
                "MLOPS_MODEL_ALIAS": alias or "",
            }
        )
        uvicorn.run(
            "mlops_platform.serving.app:app_from_env",
            factory=True,
            host=host,
            port=port,
            log_level="info",
        )


# ------------------------------------------------------------ api (MF-035)


@app.command(
    "api",
    epilog=_examples(
        "mlops api",
        "MLOPS_CORS_ORIGINS=http://localhost:3000 mlops api --port 8000",
        "MLOPS_PUBLIC_READ=true mlops api   # read-only demo without tokens",
    ),
)
def api_server(
    host: Annotated[str, typer.Option(help="Interface to bind.")] = "127.0.0.1",
    port: Annotated[int, typer.Option(min=1, max=65535, help="Port.")] = 8000,
    tracking_uri: Annotated[
        str,
        typer.Option(envvar="MLOPS_TRACKING_URI", help="MLflow tracking server."),
    ] = "http://localhost:5001",
) -> None:
    """Run the control REST API (OpenAPI docs at /docs).

    Requests need a token from 'mlops auth create-token' unless
    MLOPS_PUBLIC_READ=true (reads only) or MLOPS_AUTH=disabled (local only).
    """
    import os

    import uvicorn

    with _cli_operation():
        os.environ["MLOPS_TRACKING_URI"] = tracking_uri
        uvicorn.run(
            "mlops_platform.api.app:app_from_env",
            factory=True,
            host=host,
            port=port,
            log_level="info",
        )


# ------------------------------------------ deploy and predict (MF-036)

deployments_app = typer.Typer(
    help="Inspect and stop model deployments.", no_args_is_help=True
)
app.add_typer(deployments_app, name="deployments")


def _deployment_service(tracking_uri: str = "", backend: str | None = None) -> Any:
    from mlops_platform.deployments import DeploymentService, backend_from_env
    from mlops_platform.store import PlatformStore

    return DeploymentService(PlatformStore(), backend_from_env(backend), tracking_uri)


def _render_deployment(record: Any) -> None:
    typer.echo(
        f"{record.id}  {record.model_name} v{record.model_version}  "
        f"{record.status:8}  {record.endpoint or '-'}"
    )
    if record.error:
        typer.echo(f"  error: {record.error}")


@app.command(
    epilog=_examples(
        "mlops deploy iranian-churn-classifier 1 -c examples/mlops.yaml",
        "mlops deploy iranian-churn-classifier 2 --port 8081 --no-wait",
    )
)
def deploy(
    name: Annotated[str, typer.Argument(help="Registered model name.")],
    version: Annotated[str, typer.Argument(help="Version to deploy.")],
    config_path: ConfigOption = Path("mlops.yaml"),
    port: Annotated[
        int | None,
        typer.Option(
            min=1024,
            max=65535,
            help="Local port (default: any free port).",
            show_default=False,
        ),
    ] = None,
    wait: Annotated[
        bool, typer.Option(help="Wait until the deployment is healthy.")
    ] = True,
    timeout: Annotated[
        float, typer.Option(min=1, help="Seconds to wait for health.")
    ] = 120,
    backend: Annotated[
        str | None,
        typer.Option(
            envvar="MLOPS_DEPLOY_BACKEND",
            help="Runtime: docker (default) or kubernetes.",
            show_default=False,
        ),
    ] = None,
    tracking_uri: TrackingOption = None,
    output: OutputOption = OutputFormat.text,
) -> None:
    """Start an inference service (Docker container or Kubernetes Deployment)."""
    from mlops_platform.errors import ServiceUnavailableError

    with _cli_operation():
        config = _load(config_path, tracking_uri)
        service = _deployment_service(config.tracking.tracking_uri, backend)
        record = service.deploy(name, version, port)
        if wait:
            record = service.wait_until_healthy(record.id, timeout=timeout)
            if record.status != "healthy":
                _emit(output, record, lambda: _render_deployment(record))
                raise ServiceUnavailableError(
                    f"Deployment {record.id} is {record.status}: "
                    f"{record.error or 'not healthy before the timeout'}."
                )

        def render() -> None:
            _render_deployment(record)
            typer.echo(
                f"Predict with: mlops predict {record.id} --input-file rows.json"
            )

        _emit(output, record, render)


@deployments_app.command(
    "status",
    epilog=_examples("mlops deployments status", "mlops deployments status ID"),
)
def deployments_status(
    deployment_id: Annotated[
        str | None,
        typer.Argument(help="Deployment ID (default: all).", show_default=False),
    ] = None,
    output: OutputOption = OutputFormat.text,
) -> None:
    """Show deployment status, refreshed from the container and /ready."""
    with _cli_operation():
        service = _deployment_service()
        if deployment_id:
            records = [service.refresh(deployment_id)]
        else:
            records = [service.refresh(r.id) for r in service.store.list_deployments()]

        def render() -> None:
            if not records:
                typer.echo("No deployments yet. Create one with: mlops deploy")
            for record in records:
                _render_deployment(record)

        _emit(output, records, render)


@deployments_app.command("stop", epilog=_examples("mlops deployments stop ID"))
def deployments_stop(
    deployment_id: Annotated[str, typer.Argument(help="Deployment ID.")],
    output: OutputOption = OutputFormat.text,
) -> None:
    """Stop and remove a deployment's container."""
    with _cli_operation():
        record = _deployment_service().stop(deployment_id)
        _emit(output, record, lambda: _render_deployment(record))


@app.command(
    epilog=_examples(
        "mlops predict ID --input-file rows.json",
        """mlops predict ID --input '{"instances": [{"Call Failure": 8, ...}]}'""",
    )
)
def predict(
    deployment_id: Annotated[str, typer.Argument(help="Healthy deployment ID.")],
    input_json: Annotated[
        str | None,
        typer.Option(
            "--input", help="JSON with an 'instances' list.", show_default=False
        ),
    ] = None,
    input_file: Annotated[
        Path | None,
        typer.Option(help="File with the same JSON.", show_default=False),
    ] = None,
    output: OutputOption = OutputFormat.text,
) -> None:
    """Send instances to a deployment and print the predictions."""
    with _cli_operation():
        if (input_json is None) == (input_file is None):
            raise MLOPsError("Give exactly one of --input or --input-file.")
        try:
            if input_file is not None:
                text = input_file.read_text("utf-8")
            else:
                text = str(input_json)
            payload = json.loads(text)
        except (OSError, ValueError) as exc:
            raise MLOPsError("The input must be readable, valid JSON.") from exc
        if isinstance(payload, list):
            payload = {"instances": payload}
        status, body = _deployment_service().predict(deployment_id, payload)
        if status != 200:
            error = (body or {}).get("error", {})
            for detail in error.get("details", []):
                typer.echo(f"  {detail['field']}: {detail['message']}", err=True)
            raise MLOPsError(
                f"The deployment rejected the request ({status}): "
                f"{error.get('message', 'no details')}"
            )

        def render() -> None:
            typer.echo(f"{body['model_name']} v{body['model_version']}")
            for index, item in enumerate(body["predictions"]):
                probability = item.get("probability")
                shown = f"{probability:.4f}" if probability is not None else "-"
                typer.echo(f"  [{index}] label={item['label']}  probability={shown}")

        _emit(output, body, render)


# ---------------------------------------------------------- auth (MF-042)

auth_app = typer.Typer(help="Manage control API tokens.", no_args_is_help=True)
app.add_typer(auth_app, name="auth")


@auth_app.command(
    "create-token",
    epilog=_examples(
        "mlops auth create-token dashboard --role operator",
        "mlops auth create-token alice --role admin",
    ),
)
def auth_create_token(
    name: Annotated[str, typer.Argument(help="A unique name for the token's owner.")],
    role: Annotated[str, typer.Option(help="viewer, operator, or admin.")] = "viewer",
    expires_days: Annotated[
        int, typer.Option(min=0, help="Days until the token expires; 0 = never.")
    ] = 90,
) -> None:
    """Create an API token. It is printed once; store it somewhere safe."""
    from mlops_platform.auth import ROLES, create_token
    from mlops_platform.store import PlatformStore

    with _cli_operation():
        if role not in ROLES:
            raise MLOPsError(f"--role must be one of: {', '.join(ROLES)}.")
        token = create_token(PlatformStore(), name, role, expires_days)
        lifetime = (
            f"expires in {expires_days} days" if expires_days else "never expires"
        )
        typer.echo(
            f"Created {role} token '{name}' ({lifetime}). It will not be shown again:"
        )
        typer.echo(token)


@auth_app.command("list-tokens")
def auth_list_tokens(output: OutputOption = OutputFormat.text) -> None:
    """List token names, roles, expiry, and whether they are revoked."""
    from mlops_platform.store import PlatformStore, utc_now

    with _cli_operation():
        tokens = PlatformStore().list_tokens()

        def render() -> None:
            if not tokens:
                typer.echo("No tokens yet. Create one with: mlops auth create-token")
            for token in tokens:
                if token["revoked_at"]:
                    state = f"revoked {token['revoked_at']}"
                elif token["expires_at"] and token["expires_at"] <= utc_now():
                    state = f"expired {token['expires_at']}"
                elif token["expires_at"]:
                    state = f"active, expires {token['expires_at']}"
                else:
                    state = "active, never expires"
                typer.echo(f"{token['name']:20} {token['role']:9} {state}")

        _emit(output, tokens, render)


@auth_app.command("revoke-token")
def auth_revoke_token(
    name: Annotated[str, typer.Argument(help="Token name to revoke.")],
) -> None:
    """Revoke a token immediately."""
    from mlops_platform.store import PlatformStore

    with _cli_operation():
        PlatformStore().revoke_token(name)
        typer.echo(f"Revoked token '{name}'.")


# -------------------------------------------- canary (MF-061 to MF-065)

canary_app = typer.Typer(
    help="Route traffic between champion and challenger on Kubernetes.",
    no_args_is_help=True,
)
app.add_typer(canary_app, name="canary")


def _service_name(deployment_id: str) -> str:
    """The Kubernetes Service of an adapter-managed deployment."""
    from mlops_platform.store import PlatformStore

    record = PlatformStore().get_deployment(deployment_id)
    if record.backend != "kubernetes" or not record.container_name:
        raise MLOPsError(
            f"Deployment {deployment_id} is not a Kubernetes deployment; "
            "deploy with --backend kubernetes."
        )
    return str(record.container_name)


@canary_app.command(
    "route",
    epilog=_examples(
        "mlops canary route CHAMPION_ID CHALLENGER_ID --percent 10",
        "mlops canary route CHAMPION_ID --percent 0",
    ),
)
def canary_route(
    champion: Annotated[str, typer.Argument(help="Champion deployment ID.")],
    challenger: Annotated[
        str | None,
        typer.Argument(help="Challenger deployment ID.", show_default=False),
    ] = None,
    percent: Annotated[
        int, typer.Option(min=0, max=100, help="Share of traffic for the challenger.")
    ] = 10,
    output: OutputOption = OutputFormat.text,
) -> None:
    """Send PERCENT of gateway traffic to the challenger, the rest to champion."""
    from mlops_platform.canary import GATEWAY_URL, CanaryGateway, Route

    with _cli_operation():
        route = CanaryGateway().route(
            Route(
                champion=_service_name(champion),
                challenger=_service_name(challenger) if challenger else None,
                challenger_percent=percent if challenger else 0,
            )
        )

        def render() -> None:
            typer.echo(
                f"Gateway {GATEWAY_URL}: {route.champion_percent}% -> {route.champion}"
                + (
                    f", {route.challenger_percent}% -> {route.challenger}"
                    if route.challenger
                    else ""
                )
            )

        _emit(output, route, render)


@canary_app.command("status")
def canary_status(output: OutputOption = OutputFormat.text) -> None:
    """Show the gateway's current split."""
    from mlops_platform.canary import GATEWAY_URL, CanaryGateway

    with _cli_operation():
        route = CanaryGateway().current()

        def render() -> None:
            if route is None:
                typer.echo("No gateway yet. Create one with: mlops canary route")
                return
            typer.echo(
                f"Gateway {GATEWAY_URL}: champion {route.champion} "
                f"{route.champion_percent}%, challenger {route.challenger or '-'} "
                f"{route.challenger_percent}%"
            )

        _emit(output, route, render)


@canary_app.command(
    "rollout",
    epilog=_examples(
        "mlops canary rollout CHAMPION_ID CHALLENGER_ID",
        "mlops canary rollout CHAMPION_ID CHALLENGER_ID --stages 10,50,100 --window 60",
    ),
)
def canary_rollout(
    champion: Annotated[str, typer.Argument(help="Champion deployment ID.")],
    challenger: Annotated[str, typer.Argument(help="Challenger deployment ID.")],
    stages: Annotated[
        str, typer.Option(help="Challenger traffic percentages, ending at 100.")
    ] = "10,25,50,100",
    window: Annotated[
        int, typer.Option(min=5, help="Seconds to observe each stage.")
    ] = 30,
    max_error_rate: Annotated[
        float, typer.Option(min=0, max=1, help="Highest allowed 5xx share.")
    ] = 0.02,
    max_p95_ms: Annotated[
        float, typer.Option(min=1, help="Highest allowed P95 (ms).")
    ] = 500,
    min_requests: Annotated[
        int, typer.Option(min=0, help="Requests the challenger must serve per stage.")
    ] = 10,
    output: OutputOption = OutputFormat.text,
) -> None:
    """Shift traffic in stages, checking health gates; roll back on failure."""
    from mlops_platform.progressive import CanaryPolicy, ProgressiveRollout
    from mlops_platform.store import PlatformStore

    with _cli_operation():
        try:
            percents = tuple(int(part) for part in stages.split(","))
        except ValueError as exc:
            raise MLOPsError("--stages must be comma-separated integers.") from exc
        policy = CanaryPolicy(
            percents, window, max_error_rate, max_p95_ms, min_requests
        )
        quiet = output is OutputFormat.json
        engine = ProgressiveRollout(
            PlatformStore(), log=(lambda _: None) if quiet else typer.echo
        )
        run = engine.run(champion, challenger, policy)
        if quiet:
            _emit(output, run, lambda: None)
        if run.status != "promoted":
            from mlops_platform.errors import LifecycleError

            raise LifecycleError(f"Canary {run.id} {run.status}: {run.failure_reason}")


@canary_app.command("history")
def canary_history(output: OutputOption = OutputFormat.text) -> None:
    """List canary runs with their stages, outcome, and recovery time."""
    from mlops_platform.progressive import ProgressiveRollout
    from mlops_platform.store import PlatformStore

    with _cli_operation():
        runs = ProgressiveRollout(PlatformStore()).history()

        def render() -> None:
            if not runs:
                typer.echo("No canary runs yet.")
            for run in runs:
                reached = [str(s["percent"]) for s in run["stages"]]
                recovery = (
                    f", recovered in {run['recovery_seconds']} s"
                    if run["recovery_seconds"] is not None
                    else ""
                )
                typer.echo(
                    f"{run['id']}  {run['status']:12} {run['champion_deployment']} -> "
                    f"{run['challenger_deployment']}  stages {'/'.join(reached)}%"
                    f"{recovery}"
                )
                if run["failure_reason"]:
                    typer.echo(f"  {run['failure_reason']}")

        _emit(output, runs, render)


@canary_app.command(
    "compare",
    epilog=_examples(
        "mlops canary compare 1 2", "mlops canary compare 1 2 --window 5m"
    ),
)
def canary_compare(
    versions: Annotated[list[str], typer.Argument(help="Model versions to compare.")],
    window: Annotated[
        str, typer.Option(help="Prometheus range, e.g. 1m or 15m.")
    ] = "5m",
    prometheus_url: Annotated[
        str | None,
        typer.Option(
            envvar="MLOPS_PROMETHEUS_URL",
            help="Prometheus base URL.",
            show_default=False,
        ),
    ] = None,
    output: OutputOption = OutputFormat.text,
) -> None:
    """Compare request count, error rate, and latency per model version."""
    from mlops_platform.monitoring import Prometheus

    with _cli_operation():
        stats = Prometheus(prometheus_url).compare_versions(versions, window)

        def render() -> None:
            typer.echo(
                f"{'version':8} {'requests':>9} {'rps':>7} {'5xx':>7} {'p50 ms':>8} {'p95 ms':>8}"
            )
            for item in stats:
                errors = "-" if item.error_rate is None else f"{item.error_rate:.2%}"
                p50 = "-" if item.p50_ms is None else f"{item.p50_ms:.1f}"
                p95 = "-" if item.p95_ms is None else f"{item.p95_ms:.1f}"
                typer.echo(
                    f"v{item.model_version:7} {item.requests:9.0f} "
                    f"{item.requests_per_second:7.2f} {errors:>7} {p50:>8} {p95:>8}"
                )

        _emit(output, stats, render)


# ------------------------------------------------------ rollback (MF-064)

releases_app = typer.Typer(help="Manage approved releases.", no_args_is_help=True)
app.add_typer(releases_app, name="releases")


@releases_app.command(
    "rollback",
    epilog=_examples(
        'mlops releases rollback iranian-churn-classifier --reason "errors after release"',
        "mlops releases rollback churn --environment staging --role challenger --reason test",
    ),
)
def releases_rollback(
    model_name: Annotated[str, typer.Argument(help="Registered model name.")],
    reason: Annotated[str, typer.Option(help="Why you are rolling back (recorded).")],
    environment: Annotated[
        str, typer.Option(help="staging or production.")
    ] = "production",
    role: Annotated[str, typer.Option(help="champion or challenger.")] = "champion",
    config_path: ConfigOption = Path("mlops.yaml"),
    tracking_uri: TrackingOption = None,
    output: OutputOption = OutputFormat.text,
) -> None:
    """Restore the previous healthy release: same image, model, and runtime."""
    import getpass
    import os

    from mlops_platform.auth import Principal
    from mlops_platform.releases import ReleaseService

    with _cli_operation() as operation_id:
        if role not in ("champion", "challenger"):
            raise MLOPsError("--role must be champion or challenger.")
        config = _load(config_path, tracking_uri)
        service = _deployment_service(config.tracking.tracking_uri)
        releases = ReleaseService(
            service.store,
            service,
            config.tracking.tracking_uri,
            os.environ.get("MLOPS_SERVING_IMAGE", "mlops-serving:0.1.0"),
        )
        actor = Principal(f"cli:{getpass.getuser()}", "admin")
        status_code = 500
        try:
            result = releases.rollback(actor, environment, model_name, role, reason)  # type: ignore[arg-type]
            status_code = 200
        finally:
            # The control API audits its own calls; CLI rollbacks are
            # written to the same audit log here.
            service.store.record_audit(
                actor=actor.name,
                role=actor.role,
                method="CLI",
                path=f"releases rollback {environment}/{model_name}/{role}",
                status_code=status_code,
                request_id=operation_id,
            )

        def render() -> None:
            typer.echo(
                f"Rolled back {model_name} {role} in {environment}: release "
                f"{result.rolled_back_release} -> {result.restored_release} "
                f"(v{result.restored_version}, {result.image_digest[:19]}…)"
            )
            typer.echo(
                f"Deployment {result.deployment_id} is {result.deployment_status}; "
                f"test prediction HTTP {result.prediction_status}; "
                f"took {result.duration_seconds} s."
            )

        _emit(output, result, render)


# --------------------------------------------------------- drift (MF-068)

drift_app = typer.Typer(help="Check deployments for input drift.", no_args_is_help=True)
app.add_typer(drift_app, name="drift")


@drift_app.command(
    "check",
    epilog=_examples(
        "mlops drift check DEPLOYMENT_ID", "mlops drift check ID --window-hours 6"
    ),
)
def drift_check(
    deployment_id: Annotated[str, typer.Argument(help="Healthy deployment ID.")],
    window_hours: Annotated[
        int, typer.Option(min=1, max=168, help="Hours of inputs to compare.")
    ] = 1,
    config_path: ConfigOption = Path("mlops.yaml"),
    tracking_uri: TrackingOption = None,
    output: OutputOption = OutputFormat.text,
) -> None:
    """Compare recent inputs with the training reference (PSI per feature)."""
    from mlops_platform.drift_checks import DriftService

    with _cli_operation():
        config = _load(config_path, tracking_uri)
        service = _deployment_service(config.tracking.tracking_uri)
        check = DriftService(
            service.store, service, config.tracking.tracking_uri
        ).check(deployment_id, window_hours)

        def render() -> None:
            typer.echo(
                f"{check.model_name} v{check.model_version}: {check.status.upper()} "
                f"({check.rows} inputs in the last {check.window_hours} h)"
            )
            for feature in sorted(check.features, key=lambda f: -(f["psi"] or 0)):
                value = "-" if feature["psi"] is None else f"{feature['psi']:.3f}"
                typer.echo(
                    f"  {feature['feature']:24} PSI {value:>6}  {feature['status']}"
                )

        _emit(output, check, render)


def main(argv: Sequence[str] | None = None) -> int:
    """Run the CLI and return 0 on success.

    Failures raise ``SystemExit`` with a nonzero code, matching the behaviour
    of a normal console script. Passing ``argv`` makes the CLI easy to test.
    """
    command: Callable[..., object] = app
    try:
        command(
            args=list(argv) if argv is not None else None,
            prog_name="mlops",
            standalone_mode=True,
        )
    except SystemExit as exc:
        if exc.code in (0, None):
            return 0
        raise
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
