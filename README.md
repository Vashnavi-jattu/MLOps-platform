# MLOPs

MLOPs is a self-service platform for managing a machine-learning model through training, experiment tracking, evaluation, versioning, deployment, and monitoring. The goal is to build a working, production-style project that demonstrates software engineering, machine-learning engineering, MLOps, and cloud infrastructure.

The platform is planned to include a Python CLI, a FastAPI control API, and a Next.js dashboard. The first releases focus on a reliable local Python workflow; Kubernetes, advanced release strategies, and Azure deployment come later.

## Project status

The product specification is drafted in [`docs/product-specification.md`](docs/product-specification.md). User stories MF-004 through MF-070 are implemented and verified locally:

- **Foundation (MF-004–MF-010):** package scaffold, Ruff/mypy/pytest/pre-commit, typed YAML configuration, structured logging, Makefile and CI, the Iranian Churn dataset, and dataset schema validation.
- **Baseline ML pipeline (MF-011–MF-014):** stratified train/validation/test splits, a leakage-safe scikit-learn preprocessing pipeline, logistic regression and random forest with configurable seed and hyperparameters, held-out metrics, and reloadable model bundles with dataset SHA256 and a dependency snapshot.
- **Experiment tracking (MF-015–MF-019):** a Docker Compose MLflow server backed by PostgreSQL and an S3-compatible store (SeaweedFS, because MinIO images are no longer public), persistence across restarts, per-run parameters, metrics, duration, status, lineage, and evaluation artifacts, plus run comparison and artifact restore.
- **Model registry and validation gates (MF-020–MF-024):** finished runs become MLflow model versions with their source run, data fingerprint, and metrics; champion/challenger aliases with recorded history; configurable quality gates (minimum metrics, regression limits, input schema) that must pass before a version becomes champion.
- **CLI and containerized training (MF-025–MF-030):** `mlops init`, `train`, `runs list/show`, and `models list/show/register/promote`, with help examples, JSON output, and documented exit codes ([`docs/cli.md`](docs/cli.md)); a digest-pinned training image with an end-to-end container test.

- **Serving and control plane (MF-031–MF-036):** a FastAPI inference service (`/predict`, `/health`, `/ready`, `/metadata`) that loads any compatible registered version, a reusable inference image, a control REST API under `/api/v1` with tracked asynchronous operations, and `mlops deploy`, `deployments status/stop`, and `predict` backed by a Docker deployment adapter, verified end to end.
- **Dashboard (MF-037–MF-040):** a Next.js app in [`web/`](web/README.md) for projects (create, train), experiments (run comparison charts, lineage), and the model registry (versions, register, quality-gated promotion), all through the control API.

- **Operations and delivery (MF-041–MF-047):** a deployments page with predictions and status history; API tokens with viewer, operator, and admin roles, an audit log, and an optional read-only public mode; backend, frontend, image (Trivy-scanned, published to GHCR by digest), and staging smoke-test workflows ([`docs/ci-cd.md`](docs/ci-cd.md)); and digest-pinned releases that need an admin's approval.
- **Local Kubernetes (MF-048–MF-050):** a kind cluster, a two-replica inference Deployment and Service, and startup, readiness, and liveness probes verified under controlled failures ([`docs/kubernetes.md`](docs/kubernetes.md)).

- **Kubernetes operations (MF-051–MF-053):** hardened manifests with resources, ConfigMap, Secret, and least-privilege service accounts; `mlops deploy --backend kubernetes`, which pins images and reports exact rollout status; and recovery and failed-rollout tests with rollback.
- **Observability and scale (MF-054–MF-060):** Prometheus metrics, a Grafana dashboard, CPU autoscaling, k6 load tests, a recorded autoscaling report, alerts verified under controlled faults ([`docs/monitoring.md`](docs/monitoring.md)), and champion and challenger releases tracked by release ID, registry alias, and deployment.

- **Safe releases and drift (MF-061–MF-069):** a weighted canary gateway, progressive 10/25/50/100% rollouts with health gates and automatic rollback, per-version metrics, release rollback, training reference distributions, privacy-conscious input aggregates, PSI drift checks, and a drift dashboard ([`docs/releases-and-drift.md`](docs/releases-and-drift.md)).
- **Azure design (MF-070):** architecture, security, and a cost estimate from current list prices ([`docs/azure-architecture.md`](docs/azure-architecture.md)).

Provisioning Azure with Terraform and the cloud release come next (MF-071 onward). The backlog contains 80 user stories, MF-001 through MF-080, tracked as GitHub issues. A feature is considered implemented only after it works and has been verified; roadmap entries are not claims of existing functionality.

## Development plan

Work through one user story at a time, in dependency order. Dataset details are in [`docs/dataset.md`](docs/dataset.md); the tracking stack, training runs, comparison, and registration are described in [`docs/experiment-tracking.md`](docs/experiment-tracking.md).

### Phase 1 goal

Establish a maintainable Python package with validated configuration, consistent logging and errors, developer quality checks, and repeatable local setup and CI.

### Phase 1 user stories

| Issue | User story | Acceptance criteria |
| --- | --- | --- |
| MF-004 | As a developer, I want a maintainable repository so code remains organized. | Create `src/mlops_platform`, `tests`, `pyproject.toml`, package entry points, and a successful import check. |
| MF-005 | As a developer, I want automated quality checks so mistakes are caught early. | Ruff, mypy, pytest, and pre-commit run successfully; add sample tests. |
| MF-006 | As a developer, I want typed YAML configuration so projects can be configured safely. | Pydantic validates required fields, defaults, ranges, and invalid input with actionable errors. |
| MF-007 | As a developer, I want structured logs and understandable errors so failures are easy to debug. | Logs include timestamps, levels, and operation IDs; exceptions provide safe, clear details. |
| MF-008 | As a contributor, I want consistent setup commands and CI so the repository is easy to work with. | README setup instructions, Makefile commands, and GitHub Actions Python lint/type/test checks all work. |

### Planned Phase 1 technology

- Python package using a `src/` layout
- `pyproject.toml` for package metadata and development tools
- Pydantic-validated YAML configuration
- Ruff, mypy, pytest, and pre-commit
- Makefile commands and GitHub Actions checks

These are planned choices for this phase; they are not all implemented yet.

### Validate project configuration

Start from [`examples/mlops.yaml`](examples/mlops.yaml), then run:

```bash
mlops config validate examples/mlops.yaml
```

The dataset path is resolved relative to the configuration file. This command validates the configuration structure; it does not inspect or train on the dataset contents.

Download the CSV to the configured path (`examples/data/iranian_churn.csv`) and check it:

```bash
make data
```

Then validate its contents with:

```bash
mlops data validate examples/mlops.yaml
```

This checks the selected Iranian Churn schema. It does not train a model or
make every dataset type compatible; support for additional dataset schemas can
be added in later stories.

### Serve and deploy

```bash
make serving-build                                   # inference image
mlops deploy iranian-churn-classifier 1 -c examples/mlops.yaml
mlops deployments status
mlops predict DEPLOYMENT_ID --input-file rows.json
mlops deployments stop DEPLOYMENT_ID
```

`mlops serve NAME --alias champion` runs the inference API without Docker, and `mlops api` starts the control API. The API needs a token: create one with `mlops auth create-token NAME --role operator` and paste it into the dashboard's sign-in. The control API (OpenAPI docs at http://127.0.0.1:8000/docs) used by the dashboard in [`web/`](web/README.md).

### Train, register, and promote

```bash
make services-up                  # MLflow on http://localhost:5001
mlops train -c examples/mlops.yaml
mlops runs list -c examples/mlops.yaml
mlops models register RUN_ID -c examples/mlops.yaml
mlops models promote iranian-churn-classifier 1 -c examples/mlops.yaml
```

`mlops init my-project` scaffolds a new project, and `make docker-train` runs the same training in the pinned Docker image. See [`docs/cli.md`](docs/cli.md) for every command and its exit codes.

See [`docs/experiment-tracking.md`](docs/experiment-tracking.md) for what each run records, persistence checks, and model registration.

### Logs and errors

CLI commands write structured JSON logs to stderr. Each operation has an ID shown in error messages and included in related logs. Expected errors include a safe explanation; unexpected errors show a short message while logs record only the exception type, not its text or traceback.

### Set up Python development checks

Create and activate a virtual environment, then install the project and its development tools:

```bash
python3 -m venv .venv
source .venv/bin/activate
make install
pre-commit install
```

Run individual checks or the full local check set:

```bash
make lint
make format-check
make typecheck
make test
make check
```

GitHub Actions runs `make install` and `make check` for pushes and pull requests on Python 3.11, 3.12, and 3.13.

## Longer-term direction

After the foundation, the backlog moves on to a reproducible scikit-learn training pipeline, experiment tracking with MLflow, model registration, inference serving, a FastAPI backend, and a web dashboard. Later releases add container orchestration, monitoring, canary releases, rollback, and Azure infrastructure. See [`docs/product-specification.md`](docs/product-specification.md) for product scope and release boundaries, [`docs/architecture.md`](docs/architecture.md) for the system design, [`docs/api-contract.md`](docs/api-contract.md) for planned interfaces, and [`docs/design-decisions.md`](docs/design-decisions.md) for recorded decisions.

## Working agreement

For each story, inspect the existing code and its acceptance criteria, implement only that story, add and run the relevant checks, update documentation, and report what was actually verified. Keep completed, in-progress, planned, and optional work distinct. Do not add credentials to the repository or claim unmeasured performance results.
