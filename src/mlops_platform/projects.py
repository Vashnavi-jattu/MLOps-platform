"""Project records shared by the control API and CLI (MF-035).

A project is a validated ``mlops.yaml`` plus a record in the platform store.
Projects can be created from a config document (written under the projects
directory) or by registering an existing ``mlops.yaml`` on disk.
"""

import re
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

from mlops_platform.config import ProjectConfig, load_config
from mlops_platform.errors import ConfigurationError
from mlops_platform.store import ConflictError, PlatformStore, ProjectRecord


@dataclass(frozen=True)
class Project:
    record: ProjectRecord
    config: ProjectConfig


def ensure_allowed_path(
    path: Path, allowed_roots: Sequence[Path] | None, what: str
) -> None:
    """Refuse paths outside ``allowed_roots`` (MF-076).

    The control API runs with secrets mounted on disk, so letting a caller
    point a project or dataset at any file would let an operator read files
    the API can see. ``None`` means no restriction (local CLI use).
    Symlinks are resolved first, so a link cannot escape a root.
    """
    if allowed_roots is None:
        return
    resolved = Path(path).expanduser().resolve()
    for root in allowed_roots:
        if resolved.is_relative_to(Path(root).expanduser().resolve()):
            return
    raise ConfigurationError(
        f"The {what} must be inside one of the allowed folders (MLOPS_ALLOWED_ROOTS)."
    )


def create_project(
    store: PlatformStore,
    projects_dir: Path,
    config: dict[str, Any],
    allowed_roots: Sequence[Path] | None = None,
) -> Project:
    """Validate a config document, save it as mlops.yaml, and record it.

    The file is written to ``<projects_dir>/<project name>/mlops.yaml``, so a
    relative ``dataset.path`` is resolved from that folder.
    """
    project = config.get("project")
    name = project.get("name") if isinstance(project, dict) else None
    if not isinstance(name, str) or not re.fullmatch(r"[A-Za-z0-9_-]+", name):
        raise ConfigurationError(
            "project.name is required and may contain only letters, numbers, "
            "'_' and '-'."
        )
    folder = projects_dir / name
    path = folder / "mlops.yaml"
    if path.exists():
        raise ConflictError(f"Project '{name}' already exists.")
    folder.mkdir(parents=True, exist_ok=True)
    path.write_text(yaml.safe_dump(config, sort_keys=False), "utf-8")
    try:
        validated = load_config(path)
        ensure_allowed_path(validated.dataset.path, allowed_roots, "dataset path")
        record = store.add_project(
            name, str(path.resolve()), validated.project.description or ""
        )
    except Exception:
        path.unlink(missing_ok=True)
        raise
    return Project(record, validated)


def register_project(
    store: PlatformStore,
    config_path: str | Path,
    allowed_roots: Sequence[Path] | None = None,
) -> Project:
    """Record an existing mlops.yaml as a project."""
    path = Path(config_path).expanduser().resolve()
    ensure_allowed_path(path, allowed_roots, "config path")
    config = load_config(path)
    ensure_allowed_path(config.dataset.path, allowed_roots, "dataset path")
    record = store.add_project(
        config.project.name, str(path), config.project.description or ""
    )
    return Project(record, config)


def get_project(store: PlatformStore, project_id: str) -> Project:
    record = store.get_project(project_id)
    return Project(record, load_config(record.config_path))


def with_tracking_uri(config: ProjectConfig, tracking_uri: str) -> ProjectConfig:
    """Use the platform's tracking server instead of the file's setting."""
    tracking = config.tracking.model_copy(update={"tracking_uri": tracking_uri})
    return config.model_copy(update={"tracking": tracking})
