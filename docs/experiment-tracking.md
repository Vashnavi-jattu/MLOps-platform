# Experiment tracking

MLOPs records training runs and registered models in MLflow. Locally, Docker
Compose runs the tracking stack:

| Service | Image | Role | Reachable at |
| --- | --- | --- | --- |
| `mlflow` | built from `docker/mlflow` (MLflow 3.18) | Tracking API, web UI, artifact proxy, model registry | `http://localhost:5001` (UI and REST API) |
| `postgres` | `postgres:16-alpine` | Run, metric, and registry metadata | Compose network only |
| `objectstore` | `chrislusf/seaweedfs:4.56` | S3-compatible artifact bucket | Compose network only |

MinIO is replaced by SeaweedFS because MinIO's public images are no longer
available (design decision D-008). MLflow serves artifacts itself
(`--serve-artifacts`), so the CLI and training code need only the tracking
URI, never object-store credentials. Ports bind to `127.0.0.1` only.

## Start, check, and stop (MF-015)

```bash
make services-up      # creates .env from .env.example on first run
make services-check   # health, UI, and REST API must all report OK
```

Open the UI at <http://localhost:5001>. Before using the stack for anything
long-lived, change the passwords in `.env` (it is gitignored). `make
services-logs` shows recent logs; `make services-down` stops the containers.

Port 5000 is not used because macOS reserves it for AirPlay Receiver (D-007).
To use another port, change `MLFLOW_PORT` in `.env` and `tracking.tracking_uri`
in `mlops.yaml`.

## Persistence (MF-016)

PostgreSQL data and artifacts live in the named volumes `mlops_postgres-data`
and `mlops_objectstore-data`, so `make services-down` followed by `make
services-up` keeps every run. To verify:

```bash
make services-verify
```

This logs a run with a metric and an artifact, runs `docker compose down` and
`up`, then reads both back. `docker compose down -v` deletes the volumes and
all tracking data; only use it when that is what you want.

## Tests without Docker

Unit tests use a temporary SQLite tracking store
(`sqlite:///<tmp>/mlflow.db`), so `make test` does not need the Compose stack.
Any `tracking.tracking_uri` that MLflow accepts works the same way.

## What each training run records (MF-017, MF-018)

`mlops_platform.training.run_training(config, config_path=...)` trains every
model in `training.models` and creates one MLflow run per model, grouped by
an `mlops.session_id` tag. `mlops train` (see `docs/cli.md`) calls it for
you.

| Kind | Recorded |
| --- | --- |
| Parameters | `model`, `random_seed`, `test_size`, `validation_size`, `target`, `train_rows`, and every `model.<hyperparameter>` |
| Metrics | `validation_*` and `test_*` precision, recall, F1, ROC-AUC, row count; `duration_seconds` |
| Status | MLflow run status (`FINISHED`/`FAILED`) and `mlops.status`; failures record only `mlops.error_type` |
| Lineage tags | `mlops.git_sha`, `mlops.git_dirty`, `mlops.dataset_sha256`, `mlops.dataset_path`, `mlops.random_seed`, `mlops.python_version`, `mlops.model_uri` |
| Artifacts | `evaluation/` confusion matrices and ROC curve (JSON + PNG), `lineage/environment.json`, `lineage/mlops.yaml`, `bundle/` (MF-014 joblib pipeline, metadata, requirements) |
| Model | The sklearn pipeline as an MLflow logged model with signature and input example (`models:/<model_id>`, stored in `mlops.model_uri`) |

The Git SHA is the commit of the MLOPs code that trained the model; a
`git_dirty` of `true` means tracked files had uncommitted changes.

## Compare runs and restore artifacts (MF-019)

```bash
make services-up
make data
python scripts/compare_experiments.py examples/mlops.yaml
```

The script trains the configured models twice (config hyperparameters, then a
regularized class-balanced variant), prints every run in the experiment
ranked by `test_roc_auc`, and restores each new run's MLflow model and bundle,
checking that both reproduce the logged test metrics. In the UI, select runs
in the experiment and choose **Compare** to see parameters and metrics side by
side. From Python, use `mlops_platform.experiments.list_runs`,
`format_comparison`, `restore_model`, and `restore_bundle`.

## Register a run (MF-020)

```python
from mlops_platform.config import load_config
from mlops_platform.experiments import list_runs
from mlops_platform.registry import register_run

config = load_config("examples/mlops.yaml")
best = list_runs(config.tracking.tracking_uri, config.tracking.experiment_name)[0]
version = register_run(
    config.tracking.tracking_uri, best.run_id, config.registry.model_name
)
print(version.name, version.version, version.source_run_id)
```

Only runs that finished successfully and logged a model can be registered.
Each version keeps its source run ID (MLflow's `run_id` and the
`mlops.source_run_id` tag). From the shell, use `mlops models register
RUN_ID`, then `mlops models promote NAME VERSION` to apply the quality gates
and move the `champion` alias (MF-021 to MF-024, see `docs/cli.md`).

## Known limitations

- The published dataset has 300 exact duplicate rows, which can appear in
  both training and held-out partitions and slightly inflate held-out scores
  (see `docs/dataset.md`).
- Models are saved with cloudpickle/joblib; only load models from a tracking
  server you trust.
- The local stack has no authentication and binds to localhost only.
