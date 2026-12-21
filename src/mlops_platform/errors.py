"""Safe application errors shared by the CLI and core services.

Each error has a stable ``code`` for logs and future API responses, and an
``exit_code`` that the CLI returns (documented in docs/cli.md):

- ``2``: invalid input, configuration, or data that the user can correct.
- ``3``: a required service, such as the MLflow tracking server, is
  unreachable.
- ``4``: a lifecycle rule refused the request (for example a quality gate).
- ``5``: a referenced run, model, or version does not exist.
"""


class MLOPsError(Exception):
    """Base class for errors that are safe to show to a user."""

    # Callers can handle error categories without parsing the human-readable message.
    code = "application_error"
    exit_code = 2


class ConfigurationError(MLOPsError):
    """A readable error raised when project configuration cannot be loaded."""

    # This code is included in structured logs for configuration failures.
    code = "invalid_configuration"


class DatasetValidationError(MLOPsError):
    """A readable error raised when a training dataset violates its schema."""

    # A stable code lets the CLI and future API report this error consistently.
    code = "invalid_dataset"


class ServiceUnavailableError(MLOPsError):
    """A dependency such as the MLflow tracking server cannot be reached."""

    code = "service_unavailable"
    exit_code = 3


# MLflow error codes that mean the tracking server is down or failing rather
# than that the run or model is missing (MF-077).
TRACKING_UNAVAILABLE_CODES = frozenset(
    {"INTERNAL_ERROR", "TEMPORARILY_UNAVAILABLE", "REQUEST_LIMIT_EXCEEDED"}
)


def raise_if_tracking_unavailable(exc: Exception) -> None:
    """Turn an MLflow outage into ServiceUnavailableError.

    Without this an unreachable server looked like a missing model (404) or
    an unexpected failure (500), and callers could not tell to retry.
    """
    if getattr(exc, "error_code", None) in TRACKING_UNAVAILABLE_CODES:
        raise ServiceUnavailableError(
            "The MLflow tracking server is unavailable or failed; try again shortly."
        ) from exc


class LifecycleError(MLOPsError):
    """A lifecycle rule, such as a quality gate, refused an operation."""

    code = "invalid_lifecycle_transition"
    exit_code = 4


class NotFoundError(MLOPsError):
    """A referenced run, model, version, or alias does not exist."""

    code = "not_found"
    exit_code = 5


class ProjectExistsError(MLOPsError):
    """``mlops init`` would overwrite existing files without ``--force``."""

    code = "project_exists"
