"""Project records shared by the control API and CLI (MF-035).

A project is a validated ``mlops.yaml`` plus a record in the platform store.
Projects can be created from a config document (written under the projects
directory) or by registering an existing ``mlops.yaml`` on disk.
"""

import re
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


def create_project(
    store: PlatformStore,
    projects_dir: Path,
    config: dict[str, Any],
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
        record = store.add_project(
            name, str(path.resolve()), validated.project.description or ""
        )
    except Exception:
        path.unlink(missing_ok=True)
        raise
    return Project(record, validated)


def register_project(store: PlatformStore, config_path: str | Path) -> Project:
    """Record an existing mlops.yaml as a project."""
    path = Path(config_path).expanduser().resolve()
    config = load_config(path)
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
