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
