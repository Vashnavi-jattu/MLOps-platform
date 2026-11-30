"""Generate a starter MLOPs project for ``mlops init`` (MF-025)."""

import re
from dataclasses import dataclass
from pathlib import Path

from mlops_platform import __version__
from mlops_platform.config import load_config
from mlops_platform.errors import ConfigurationError, ProjectExistsError
from mlops_platform.reproducibility import package_versions

CONFIG_FILE = "mlops.yaml"
TRAIN_FILE = "train.py"
REQUIREMENTS_FILE = "requirements.txt"
PROJECT_FILES = (CONFIG_FILE, TRAIN_FILE, REQUIREMENTS_FILE)

CONFIG_TEMPLATE = """\
# MLOPs project configuration. Validate with: mlops config validate {config}
schema_version: 1

project:
  name: {name}
  description: Binary churn classification project created by mlops init

dataset:
  # Relative paths are resolved from this file's folder.
  path: {dataset}
  target: Churn

training:
  task: classification
  test_size: 0.2
  validation_size: 0.2
  random_seed: 42
  models:
    - logistic_regression
    - random_forest

tracking:
  experiment_name: {name}
  # The Docker Compose MLflow server from the MLOPs repository.
  tracking_uri: http://localhost:5001

registry:
  model_name: {name}-classifier

quality_gates:
  min_metrics:
    test_roc_auc: 0.75
    test_f1: 0.5
  max_regression:
    test_roc_auc: 0.01
    test_f1: 0.02
"""

TRAIN_TEMPLATE = '''\
"""Train this project's configured models and log them to MLflow.

Usage: python train.py [CONFIG]   (default: mlops.yaml next to this file)

This is equivalent to `mlops train --config mlops.yaml`.
"""

import sys
from pathlib import Path

from mlops_platform.config import load_config
from mlops_platform.training import run_training


def main(argv: list[str]) -> int:
    default = Path(__file__).with_name("mlops.yaml")
    config_path = Path(argv[1]) if len(argv) > 1 else default
    result = run_training(load_config(config_path), config_path=config_path)
    for run in result.runs:
        auc = run.test_metrics.roc_auc
        score = f"{auc:.4f}" if auc is not None else "n/a"
        print(f"{run.model_name}: run {run.run_id} test_roc_auc={score}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
'''

REQUIREMENTS_HEADER = """\
# Install MLOPs from its repository first, for example:
#   pip install -e /path/to/MLOps-platform
# The pins below record the versions used when this project was created.
"""


@dataclass(frozen=True)
class InitResult:
    directory: Path
    files: list[Path]


def default_project_name(directory: Path) -> str:
    """Turn a folder name into a valid project identifier."""
    name = re.sub(r"[^A-Za-z0-9_-]+", "-", directory.resolve().name).strip("-")
    return name or "mlops-project"


def init_project(
    directory: str | Path = ".",
    *,
    name: str | None = None,
    dataset: str = "data/iranian_churn.csv",
    force: bool = False,
) -> InitResult:
    """Write mlops.yaml, train.py and requirements.txt, then validate them."""
    target = Path(directory).expanduser()
    project_name = name or default_project_name(target)
    if not re.fullmatch(r"[A-Za-z0-9_-]+", project_name):
        raise ConfigurationError(
            "Project name may contain only letters, numbers, '_' and '-'."
        )
    existing = [target / f for f in PROJECT_FILES if (target / f).exists()]
    if existing and not force:
        names = ", ".join(path.name for path in existing)
        raise ProjectExistsError(
            f"{names} already exist in '{target}'. Use --force to overwrite."
        )

    target.mkdir(parents=True, exist_ok=True)
    contents = {
        CONFIG_FILE: CONFIG_TEMPLATE.format(
            name=project_name, dataset=dataset, config=CONFIG_FILE
        ),
        TRAIN_FILE: TRAIN_TEMPLATE,
        REQUIREMENTS_FILE: _requirements(),
    }
    written = []
    for filename, text in contents.items():
        path = target / filename
        path.write_text(text, encoding="utf-8")
        written.append(path)
    # Fail loudly if the template and the config schema ever drift apart.
    load_config(target / CONFIG_FILE)
    return InitResult(directory=target, files=written)


def _requirements() -> str:
    versions = package_versions(("scikit-learn", "pandas", "numpy", "mlflow"))
    lines = [f"mlops-platform=={__version__}"]
    lines += [f"{name}=={version}" for name, version in sorted(versions.items())]
    return REQUIREMENTS_HEADER + "\n".join(lines) + "\n"
