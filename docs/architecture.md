# MLOPs architecture

This describes the system as built in v1.0. Earlier drafts planned it in
stages; the [design decisions](design-decisions.md) record why each choice
was made, and the [product specification](product-specification.md) the
scope.

## Components

```mermaid
flowchart TB
    subgraph Clients[User interfaces]
        CLI[Typer CLI<br/>mlops]
        WEB[Next.js dashboard]
    end

    API[Control API<br/>FastAPI, roles, audit log]

    subgraph Core[Python core: mlops_platform]
        PROJECTS[Projects and config]
        TRAIN[Training and evaluation]
        REG[Registry and quality gates]
        REL[Releases, canaries, rollback]
        DEP[Deployment adapters<br/>Docker and Kubernetes]
        DRIFT[Drift checks]
    end

    subgraph Data[State]
        MLFLOW[MLflow<br/>runs and registry]
        PDB[(Platform DB<br/>SQLite or PostgreSQL)]
        MDB[(MLflow DB<br/>PostgreSQL)]
        OBJ[(Artifacts<br/>SeaweedFS S3 or Azure Blob)]
    end

    subgraph Runtime[Serving runtime]
        INFER[Inference service<br/>FastAPI, one pinned model]
        GATE[Canary gateway<br/>weighted routing]
        PROM[Prometheus, Grafana, Alertmanager]
    end

    CLI --> Core
    WEB -->|REST, bearer token| API
    API --> Core
    TRAIN --> MLFLOW
    REG <--> MLFLOW
    REL --> DEP
    REL --> PDB
    PROJECTS --> PDB
    DRIFT --> INFER
    DRIFT --> PDB
    MLFLOW --> MDB
    MLFLOW --> OBJ
    DEP --> INFER
    GATE --> INFER
    INFER -->|load pinned version| MLFLOW
    PROM -->|scrape| INFER
```

| Component | What it does | Code |
| --- | --- | --- |
| CLI | Every lifecycle action from a terminal, with JSON output and stable exit codes | `cli.py` |
| Control API | The same actions over REST for the dashboard and automation; tokens, roles, audit log, async operations | `api/app.py`, `auth.py` |
| Dashboard | Projects, experiments, models, deployments, releases, and drift through the API only | `web/` |
| Core services | Configuration, dataset checks, training, registry, quality gates, releases, canaries, drift | `src/mlops_platform/` |
| MLflow | Experiment runs, metrics, artifacts, and the model registry with aliases | `docker/mlflow` |
| Platform database | Projects, operations, tokens, audit log, deployments, releases, canary runs, drift checks; versioned by Alembic | `database.py`, `store.py`, `migrations/` |
| Inference service | Loads one registered version at start-up, validates payloads against its signature, predicts, exports metrics and input aggregates | `serving/` |
| Canary gateway | Splits traffic between champion and challenger by weight | `canary.py`, `k8s/inference` |
| Monitoring | Prometheus scrapes inference and cAdvisor; Grafana dashboards; alerts for errors, latency, and unavailable pods | `k8s/monitoring` |

## Boundaries

1. **The dashboard talks only to the API.** It never reaches MLflow, the
   databases, or Kubernetes directly.
2. **The CLI and API share the core.** Both are thin; rules such as quality
   gates and two-person release approval live in the core, so they hold no
   matter which entry point is used.
3. **Control plane and inference are separate processes.** The API starts,
   pins, and stops inference services; inference handles only predictions
   and health, so each scales and fails on its own.
4. **Training and serving use the same pipeline.** The fitted
   preprocessing and model are one MLflow model; serving never refits.
5. **MLflow owns its schema; the platform owns its own.** They can share a
   PostgreSQL server but use separate databases.
6. **Raw inputs are not stored.** Inference keeps only binned counts for
   drift checks, so prediction payloads never reach a database.

## Data flows

### Train and register

1. A user gives a project config (`mlops.yaml`) and dataset, through the
   CLI or `POST /api/v1/projects` and `/runs`.
2. The core validates the config and the dataset schema, splits the data
   with a fixed seed, fits preprocessing on the training split only, and
   trains each configured model.
3. Each run logs parameters, metrics, the dataset fingerprint, the code
   version, a dependency snapshot, evaluation plots, and the reference
   distributions for drift.
4. A user registers the best run as a model version and promotes it. The
   quality gates compare it with the current champion before the alias
   moves.

### Release and serve

1. An operator requests a release of a version; the image is pinned by
   digest. Another admin approves it.
2. The deployment adapter starts the inference service (a Docker container
   or a Kubernetes Deployment with probes, limits, and autoscaling).
3. A challenger receives a share of traffic through the canary gateway.
   The progressive rollout raises the share in steps and checks error rate
   and latency at each step, rolling back on its own if a gate fails.
4. Prometheus records request, error, latency, and per-version metrics;
   drift checks compare the binned inputs with the training reference.

## Where it runs

| Piece | Laptop | Azure |
| --- | --- | --- |
| CLI, training | Host Python or the training image | GitHub Actions or a workstation |
| API | `mlops api` or the API image | AKS, behind HTTPS ingress |
| Dashboard | `npm run dev` | App Service |
| MLflow | Docker Compose | AKS, cluster-internal |
| Databases | Compose PostgreSQL; SQLite for the platform by default | Azure Database for PostgreSQL, private |
| Artifacts | SeaweedFS (S3) | Blob Storage, private endpoint |
| Inference | Docker or kind | AKS with autoscaling |
| Secrets | Ignored local files | Key Vault through the CSI driver and workload identity |

Azure details are in [Azure architecture](azure-architecture.md) and
[Azure deployment](azure-deployment.md); security controls in
[security](security.md).

## Interfaces

- **Configuration:** `mlops.yaml`, validated by Pydantic; fields in the
  [contracts](api-contract.md).
- **CLI:** [reference](reference/cli.md), generated from the code.
- **Control API:** [reference](reference/api.md) and
  [`openapi.json`](reference/openapi.json), generated from the code.
- **Inference API:** `POST /predict`, `GET /health`, `/ready`,
  `/metadata`, `/monitoring/aggregates`, and `/metrics`; the request schema comes from the model's
  signature.

## Decisions still open

- The API runs background work in a thread pool. A durable queue would
  survive restarts mid-training; it has not been needed at this scale.
- The inference service is public in the demo. A deployment that needs
  private inference should add a token or gateway in front.
