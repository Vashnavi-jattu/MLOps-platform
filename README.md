# MLOPs

MLOPs is a self-service platform that takes a scikit-learn model from a
dataset to a monitored production service. It trains and tracks
experiments, registers and promotes models behind quality gates, deploys
them to Docker or Kubernetes, releases them with approvals, canaries, and
rollback, and watches them for errors, latency, and input drift.

It is built as a production-style portfolio project: a Python CLI and core
library, a FastAPI control API, a Next.js dashboard, MLflow, Kubernetes,
Prometheus and Grafana, and Terraform for Azure.

```mermaid
flowchart LR
  subgraph clients[Clients]
    CLI[mlops CLI]
    UI[Next.js dashboard]
  end
  CLI --> Core
  UI -->|REST + token| API[Control API<br/>FastAPI]
  API --> Core[Core services<br/>training, registry, releases, drift]
  Core --> MLflow[(MLflow<br/>runs + registry)]
  Core --> DB[(Platform DB<br/>SQLite or PostgreSQL)]
  MLflow --> Store[(Artifacts<br/>S3 or Blob Storage)]
  Core -->|deploy| K8s[Kubernetes or Docker]
  K8s --> Inference[Inference service<br/>FastAPI]
  Inference -->|metrics| Prom[Prometheus + Grafana]
```

## What works

Every feature below runs and is covered by tests; the checks are listed in
each linked document.

| Area | Highlights | Docs |
| --- | --- | --- |
| Training | Typed `mlops.yaml`, dataset schema checks, leak-free preprocessing, seeded logistic regression and random forest, reproducible bundles | [experiment tracking](docs/experiment-tracking.md), [dataset](docs/dataset.md) |
| Tracking and registry | MLflow on PostgreSQL with S3 or Azure Blob artifacts, run comparison, champion and challenger aliases, quality gates | [experiment tracking](docs/experiment-tracking.md) |
| Serving | One inference image for any compatible model, strict payload validation, health and readiness probes, Prometheus metrics | [Kubernetes](docs/kubernetes.md) |
| Control plane | Typer CLI, REST API with async operations, Next.js dashboard, roles, expiring tokens, audit log | [CLI](docs/cli.md), [API reference](docs/reference/api.md), [dashboard](web/README.md) |
| Releases | Digest-pinned releases, two-person approval, weighted canary, progressive rollout with automatic rollback | [releases and drift](docs/releases-and-drift.md), [CI/CD](docs/ci-cd.md) |
| Operations | kind cluster, autoscaling, k6 load tests, alerts, PSI drift checks | [monitoring](docs/monitoring.md) |
| Cloud | Terraform for AKS, PostgreSQL, Blob Storage, Key Vault, and ACR with private networking; AKS manifests; hosted dashboard | [Azure architecture](docs/azure-architecture.md), [Azure deployment](docs/azure-deployment.md) |
| Security | Path limits, request limits, secret, configuration, and image scans in CI | [security](docs/security.md) |

The Azure setup is validated with Terraform tests and manifest checks but
has not yet been applied to a live subscription.

**See it run:** the [lifecycle demonstration](docs/demo/README.md) trains,
registers, deploys, predicts, canaries, rolls back, and monitors a model on
the local cluster, with the real metrics and screenshots from that run.

## Quick start

You need Python 3.11 or newer, Docker, and Git. Node 22 is needed only for
the dashboard, and kind only for Kubernetes.

```bash
git clone https://github.com/Vashnavi-jattu/MLOps-platform.git
cd MLOps-platform
python3 -m venv .venv && source .venv/bin/activate
make install          # the package, CLI, and development tools
make data             # download the Iranian Churn dataset (CC BY 4.0)
make services-up      # MLflow, PostgreSQL, and SeaweedFS on localhost
```

Train, register, promote, and serve a model:

```bash
mlops train -c examples/mlops.yaml
mlops runs list -c examples/mlops.yaml                 # pick the best RUN_ID
mlops models register RUN_ID -c examples/mlops.yaml
mlops models promote iranian-churn-classifier 1 -c examples/mlops.yaml
make serving-build
mlops deploy iranian-churn-classifier 1 -c examples/mlops.yaml
mlops predict DEPLOYMENT_ID --input-file examples/predict.json
```

Open MLflow at http://localhost:5001. To use the API and dashboard:

```bash
mlops auth create-token me --role admin     # printed once
mlops api                                   # http://127.0.0.1:8000/docs
cd web && npm install && npm run dev        # http://localhost:3000
```

To run on Kubernetes with monitoring, follow [Kubernetes](docs/kubernetes.md)
and then [monitoring](docs/monitoring.md); the short version is
`make kind-up k8s-deploy monitoring-up`.

## Documentation

- **Using the platform:** [CLI guide](docs/cli.md),
  [CLI reference](docs/reference/cli.md),
  [REST API reference](docs/reference/api.md),
  [dashboard](web/README.md)
- **Running it:** [operations guide](docs/operations.md),
  [troubleshooting](docs/troubleshooting.md), [security](docs/security.md)
- **How it works:** [architecture](docs/architecture.md) and the full
  [documentation index](docs/README.md)
- **Contributing:** [CONTRIBUTING.md](CONTRIBUTING.md)

## Project status

All 80 user stories (MF-001 to MF-080) are tracked as GitHub issues. Every
story except the live Azure check (MF-075) is implemented and verified
locally. Known limitations are listed in the [release notes](CHANGELOG.md).

## License and data

The repository does not include a code license yet. The Iranian Churn
dataset is from the UCI Machine Learning Repository under CC BY 4.0; see
[dataset](docs/dataset.md).
