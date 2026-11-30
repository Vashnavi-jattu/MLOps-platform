"""Command-line application entry point built with Typer.

Command handlers stay thin: they parse arguments, call shared core services,
and translate results or safe errors into terminal output and exit codes.
"""

import logging
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from pathlib import Path
from typing import Annotated

import typer

from mlops_platform import __version__
from mlops_platform.config import load_config
from mlops_platform.dataset import validate_iranian_churn_csv
from mlops_platform.errors import MLOPsError
from mlops_platform.logging_config import configure_logging, operation_context

logger = logging.getLogger(__name__)

app = typer.Typer(
    name="mlops",
    help="Manage machine-learning projects with the MLOPs platform.",
    add_completion=False,
    pretty_exceptions_enable=False,
)
config_app = typer.Typer(help="Validate project configuration.", no_args_is_help=True)
data_app = typer.Typer(
    help="Check a training dataset against its schema.", no_args_is_help=True
)
app.add_typer(config_app, name="config")
app.add_typer(data_app, name="data")

ConfigPath = Annotated[
    Path,
    typer.Argument(help="Path to the project's mlops.yaml file."),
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

    Known application errors exit with code 2 and an actionable message.
    Unexpected errors exit with code 1; their text may contain secrets, so the
    message and logs include only the exception type.
    """
    configure_logging()
    with operation_context() as operation_id:
        try:
            yield operation_id
        except MLOPsError as exc:
            logger.warning("CLI operation failed", extra={"error_code": exc.code})
            typer.echo(f"error: {exc} (operation ID: {operation_id})", err=True)
            raise typer.Exit(code=2) from None
        except (typer.Exit, typer.Abort):
            raise
        except Exception:
            logger.exception("Unexpected CLI failure")
            typer.echo(
                f"Unexpected error. Check logs with operation ID {operation_id}.",
                err=True,
            )
            raise typer.Exit(code=1) from None


@config_app.command("validate")
def config_validate(path: ConfigPath = Path("mlops.yaml")) -> None:
    """Validate an mlops.yaml file."""
    with _cli_operation():
        config = load_config(path)
        logger.info(
            "Configuration validated", extra={"project_name": config.project.name}
        )
        # Results go to stdout; structured logs go to stderr.
        typer.echo(f"Configuration is valid: {path}")
        typer.echo(f"Project: {config.project.name}")


@data_app.command("validate")
def data_validate(path: ConfigPath = Path("mlops.yaml")) -> None:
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
